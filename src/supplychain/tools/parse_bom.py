"""
parse_bom — Sprint 1 Tool 1

Reads a case directory that contains:
  - requirements.pdf  (read by Docling into markdown, then the batch line is extracted)
  - a BOM file named bom.csv, bom.xlsx, or bom.xls, in any letter case

Returns a dict:
  {
    "status": "pass" | "needs_human",
    "declared_qty": int,          # from requirements.pdf
    "calculated_qty": int,        # from BOM notes (or same as declared if absent)
    "source_mismatch_reason": str | None,
    "batch_qty": int,             # authoritative qty to use downstream (only when status==pass)
    "processes": [str, ...],      # unique process_category values found in BOM
    "total_line_items": int,
    "lines": [line, ...],         # one record per BOM row; demand_qty only when status==pass
    "lot_unit_lines": [line, ...],# rows whose unit is not per piece; demand_qty waits for multiply or once
    "unset_part_lines": [line, ...], # manufacturer is unspecified, or mpn is empty
    "chip": {"firmware": str | None, "bom_line_1_mpn": str | None},
    "processes_not_inquired": [str, ...]  # BOM processes absent from the requirements process line
  }

status is needs_human while a contradiction or a quote-blocking gap is still open.
demand_qty is present only for a line whose finished-unit count and unit rule are known.
A unit that is not per piece has no demand_qty until the engineer chooses multiply or once.
"""

import re
from pathlib import Path

from bom_ingestor import ingest_bom
from case_questions import collect_questions, line_purchase_qty, load_answers
from parse_requirements import PROSE_TO_PROCESS, declared_batch_qty, read_requirements
from parser import load_batch_choice, resolve_batch


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_declared_qty(case_dir: Path) -> tuple[int, str]:
    """
    Extract the batch quantity from requirements.pdf.

    The batch line is "First batch quantity: <number>" or
    "Trial production quantity: <number>".
    A confirmed batch_qty in batch_choice.yaml is used when this line is absent.
    The requirements text is returned with it so the process line can be
    read from the same Docling result.
    """
    req_path = case_dir / "requirements.pdf"
    if not req_path.exists():
        raise FileNotFoundError(f"requirements.pdf not found in {case_dir}")

    text = read_requirements(req_path)
    return declared_batch_qty(text), text


def _bom_processes(rows: list[dict]) -> list[str]:
    found = []
    for row in rows:
        process = row.get("process_category", "").strip()
        if process and process not in found:
            found.append(process)
    return found


def _batch_hint(rows: list[dict]) -> int | None:
    """
    Notes such as '500 台批量' are the BOM's own batch declaration.
    One distinct count is a hint. None means the notes do not state one count.
    """
    hints: set[int] = set()
    for row in rows:
        for match in re.finditer(r"(\d{2,6})\s*台", row.get("notes") or ""):
            hints.add(int(match.group(1)))
    if len(hints) == 1:
        return hints.pop()
    return None


def _inquired_processes(text: str) -> list[str] | None:
    """Processes named on the requirements Process line. None when that line cannot be mapped."""
    prose = {key.casefold(): value for key, value in PROSE_TO_PROCESS.items()}
    for line in text.splitlines():
        if not line.strip().startswith("Process"):
            continue
        parts = re.split(r"[:：]", line, maxsplit=1)
        if len(parts) != 2:
            return None
        names = []
        for item in re.split(r"[,，]", parts[1]):
            key = item.strip().replace(" ", "").casefold()
            if key == "":
                continue
            if key not in prose:
                return None
            names.append(prose[key])
        return names
    return None


def _firmware_chip(case_dir: Path) -> str | None:
    path = case_dir / "firmware.yaml"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("chip:"):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def _bom_line_1_mpn(rows: list[dict]) -> str | None:
    for row in rows:
        if (row.get("line_no") or "").strip() == "1":
            value = (row.get("mpn") or "").strip()
            return value or None
    return None


def _line_view(row: dict, batch_qty: int | None, answers: dict) -> dict:
    from draft_rfq import english_component_name, english_mpn, english_unit

    manufacturer = (row.get("manufacturer") or "").strip()
    view = {
        "line_no": (row.get("line_no") or "").strip(),
        "component_name": english_component_name(row),
        "process": (row.get("process_category") or "").strip(),
        "mpn": english_mpn(row),
        "manufacturer": "unspecified" if manufacturer == "待定" else manufacturer,
        "unit": english_unit((row.get("unit") or "").strip()),
    }
    qty_text = (row.get("quantity_per_unit") or "").strip()
    loss_text = (row.get("loss_buffer_pct") or "").strip()
    qty = int(qty_text) if qty_text.isdigit() else None
    loss = int(loss_text) if loss_text.isdigit() else None
    if qty is not None:
        view["quantity_per_unit"] = qty
    if loss is not None:
        view["loss_buffer_pct"] = loss
    demand = line_purchase_qty(row, batch_qty, answers)
    if demand is not None:
        view["demand_qty"] = demand
    return view


def _line_lists(rows: list[dict], batch_qty: int | None, answers: dict) -> tuple[list[dict], list[dict], list[dict]]:
    lines = [_line_view(row, batch_qty, answers) for row in rows]
    lot_unit_lines = [item for item in lines if item["unit"] not in {"pcs", "set"}]
    unset_part_lines = [
        item for item in lines if item["manufacturer"] == "unspecified" or item["mpn"] == ""
    ]
    return lines, lot_unit_lines, unset_part_lines


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_bom(case_dir: str) -> dict:
    """
    Parse a case directory and return a structured batch-check result.

    Parameters
    ----------
    case_dir : str
        Path to the case directory (must contain requirements.pdf and a BOM file).

    Returns
    -------
    dict with keys: status, declared_qty, calculated_qty,
                    source_mismatch_reason, batch_qty, processes, total_line_items,
                    lines, lot_unit_lines, unset_part_lines, chip, processes_not_inquired
    """
    path = Path(case_dir)

    # --- Step 1: declared qty from requirements.pdf ---
    declared_qty, requirements_text = _read_declared_qty(path)

    # --- Step 2: BOM rows, batch hint, and process list ---
    ingested = ingest_bom(path)
    if ingested["status"] != "pass":
        return {
            "status": "needs_human",
            "declared_qty": declared_qty,
            "calculated_qty": None,
            "source_mismatch_reason": ingested["ask"],
            "processes": [],
            "total_line_items": 0,
            "lines": [],
            "lot_unit_lines": [],
            "unset_part_lines": [],
            "chip": {"firmware": _firmware_chip(path), "bom_line_1_mpn": None},
            "processes_not_inquired": [],
            "questions": ingested["questions"],
            "ask": ingested["ask"],
            "bom_filename": ingested.get("bom_filename") or "",
        }
    rows = ingested["rows"]
    bom_hint = _batch_hint(rows)
    seen = _bom_processes(rows)
    processes = sorted(seen)

    # --- Step 3: cross-check ---
    # "calculated_qty" is the BOM's own batch signal (from notes).
    # One stated count is used. Two different counts are a question.
    # No stated count is a question, unless the engineer already wrote batch_qty.
    calculated_qty = bom_hint  # may be None
    decision = {}
    batch_question = None
    chosen = load_batch_choice(path)

    if declared_qty is None and calculated_qty is None:
        if isinstance(chosen, int) and chosen > 0:
            status = "pass"
            mismatch_reason = None
            authoritative_qty = chosen
        else:
            status = "needs_human"
            mismatch_reason = "No finished-unit count is stated."
            authoritative_qty = None
            batch_question = {
                "id": "batch",
                "ask": "No finished-unit count is stated. How many finished units are in this batch?",
                "write": {"file": "batch_choice.yaml", "path": ["batch_qty"]},
            }
    elif calculated_qty is None:
        status = "pass"
        mismatch_reason = None
        authoritative_qty = declared_qty
    elif declared_qty is None or declared_qty == calculated_qty:
        status = "pass"
        mismatch_reason = None
        authoritative_qty = calculated_qty if declared_qty is None else declared_qty
    else:
        decision = resolve_batch(
            declared_qty,
            [calculated_qty],
            chosen,
            path,
        )
        status = decision["status"]
        mismatch_reason = decision.get("source_mismatch_reason")
        authoritative_qty = decision.get("batch_qty")
        if status == "needs_human":
            batch_question = {
                "id": "batch",
                "ask": decision["ask"],
                "choices": decision["choices"],
                "write": {"file": "batch_choice.yaml", "path": ["batch_qty"]},
            }

    answers = load_answers(path)
    chip = {
        "firmware": _firmware_chip(path),
        "bom_line_1_mpn": _bom_line_1_mpn(rows),
    }
    questions = collect_questions(
        path,
        rows,
        requirements_text,
        chip["firmware"],
        chip["bom_line_1_mpn"],
    )
    if batch_question is not None:
        questions = [batch_question] + questions
    if questions:
        status = "needs_human"

    lines, lot_unit_lines, unset_part_lines = _line_lists(rows, authoritative_qty, answers)
    inquired = _inquired_processes(requirements_text)
    if inquired is None:
        not_inquired = []
    else:
        inquired_set = set(inquired)
        not_inquired = [name for name in seen if name not in inquired_set]

    result = {
        "status": status,
        "declared_qty": declared_qty,
        "calculated_qty": calculated_qty if calculated_qty is not None else declared_qty,
        "source_mismatch_reason": mismatch_reason,
        "processes": processes,
        "total_line_items": len(rows),
        "lines": lines,
        "lot_unit_lines": lot_unit_lines,
        "unset_part_lines": unset_part_lines,
        "chip": chip,
        "processes_not_inquired": not_inquired,
        "bom_filename": ingested["bom_filename"],
    }
    if questions:
        result["questions"] = questions
        result["ask"] = questions[0]["ask"] if len(questions) == 1 else (
            "Several items are missing. Ask each question in questions, in order."
        )
    if batch_question is not None and batch_question.get("choices"):
        result["choices"] = batch_question["choices"]
    if authoritative_qty is not None:
        result["batch_qty"] = authoritative_qty
    if decision.get("answer") is not None and not questions:
        result["ask"] = decision["ask"]
        result["answer"] = decision["answer"]
    elif decision.get("answer") is not None:
        result["answer"] = decision["answer"]

    return result
