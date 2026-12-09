"""Questions a factory quote cannot answer from the case files alone.

An empty answer is not a value. A missing key is still unanswered.
A present key whose value is an empty string is the engineer's choice to leave it blank.
"""

import re
from pathlib import Path

import yaml

from normalize_process import load_glossary, normalize_phrases
from parse_requirements import PROSE_TO_PROCESS
from parser import line_demand
from process_suggest import batch_suggestions

ANSWERS_FILE = "engineer_answers.yaml"
DESIGN_PARAMS_FILE = "design_params.yaml"
DESIGN_PARAM_KEYS = ("Material", "Wall thickness", "Draft angle", "Tolerance grade", "Surface grade")
PIECE_UNITS = {"个", "件", "颗", "片", "根", "份", "套"}

PACKS = (
    {
        "folder": "rfq_bare_board",
        "category": "PCB_Fabrication",
        "kind": "bare_board",
    },
    {
        "folder": "rfq_smt",
        "category": "PCB_Assembly",
        "kind": "smt",
    },
    {
        "folder": "rfq_components",
        "category": "Component_Distribution",
        "kind": "components",
    },
    {
        "folder": "rfq_injection",
        "category": "Injection_Molding",
        "kind": "injection",
    },
)


def project_root(case_dir):
    case_dir = Path(case_dir)
    if case_dir.parent.name == "cases":
        root = case_dir.parents[1]
    else:
        root = case_dir.resolve().parents[1]
    if not (root / "policy.yaml").exists():
        root = case_dir.resolve().parents[1]
    return root


def load_answers(case_dir):
    path = Path(case_dir) / ANSWERS_FILE
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"{ANSWERS_FILE} must be a mapping")
    return loaded


def _string_map(answers, name):
    raw = answers.get(name) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ANSWERS_FILE} {name} must be a mapping")
    return {str(key): value for key, value in raw.items()}


def _question(question_id, ask, write_file, write_path, choices=None, candidates=None):
    item = {
        "id": question_id,
        "ask": ask,
        "write": {"file": write_file, "path": write_path},
    }
    if choices is not None:
        item["choices"] = list(choices)
    if candidates is not None:
        item["candidates"] = list(candidates)
    return item


def row_process(row):
    return (row.get("process_category") or row.get("process") or "").strip()


def is_assembly_fee_row(row):
    return (row.get("mpn") or "").strip() == "SMT Assembly Fee"


def is_bare_board_row(row):
    if row_process(row) != "PCB_Assembly":
        return False
    return (row.get("mpn") or "").strip() == "PCB Mainboard" or (
        (row.get("component_name") or "").strip() == "PCB 主板"
    )


def states_layer_count(specification):
    text = "".join(str(specification).casefold().split())
    return "四层" in str(specification) or "4层" in text or "4-layer" in text


def colloquial_sentences(text):
    sentences = []
    for line in text.splitlines():
        sentence = line.strip()
        if sentence == "":
            continue
        if re.match(r"(?i)(?:first batch quantity|trial production quantity)\b", sentence):
            continue
        if sentence.startswith("Process"):
            continue
        if sentence.startswith("To be confirmed"):
            continue
        if "BOM" in sentence or "firmware.yaml" in sentence:
            continue
        sentences.append(sentence)
    return sentences


def surface_candidates(glossary):
    for entry in glossary["entries"]:
        if entry["id"] != "SPI-FINISH":
            continue
        match = re.search(r"Candidates:\s*(.+)", entry["requirement"])
        if match is None:
            return []
        return [part.strip().rstrip(".") for part in match.group(1).split(",") if part.strip()]
    return []


def load_design_params(case_dir, glossary):
    path = Path(case_dir) / DESIGN_PARAMS_FILE
    saved = {}
    if path.is_file():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{DESIGN_PARAMS_FILE} must be a mapping")
        saved = loaded
    items = []
    for key in DESIGN_PARAM_KEYS:
        # A key absent from the file means unanswered (value=None).
        # A key present with an empty string means intentionally left blank (value="").
        if key not in saved:
            value = None
        else:
            raw = saved[key]
            value = "" if raw is None or str(raw).strip() == "" else str(raw).strip()
        item = {"key": key, "value": value}
        if key == "Surface grade":
            item["candidates"] = surface_candidates(glossary)
        items.append(item)
    return items


def requirement_processes(text):
    prose = {key.casefold(): value for key, value in PROSE_TO_PROCESS.items()}
    for line in text.splitlines():
        if not line.strip().startswith("Process"):
            continue
        parts = re.split(r"[:：]", line, maxsplit=1)
        if len(parts) != 2:
            return [], []
        mapped = []
        unknown = []
        for item in re.split(r"[,，]", parts[1]):
            token = item.strip()
            if token == "":
                continue
            key = token.replace(" ", "").casefold()
            if key not in prose:
                unknown.append(token)
                continue
            name = prose[key]
            if name not in mapped:
                mapped.append(name)
        return mapped, unknown
    return [], []


def rows_for_kind(rows, kind):
    if kind == "bare_board":
        return [row for row in rows if is_bare_board_row(row)]
    if kind == "smt":
        return [row for row in rows if is_assembly_fee_row(row)]
    if kind == "components":
        return [
            row for row in rows
            if row_process(row) == "PCB_Assembly"
            and not is_bare_board_row(row)
            and not is_assembly_fee_row(row)
        ]
    if kind == "injection":
        return [row for row in rows if row_process(row) == "Injection_Molding"]
    return []


def packs_for_rows(rows):
    found = []
    for pack in PACKS:
        pack_rows = rows_for_kind(rows, pack["kind"])
        if pack_rows:
            found.append({**pack, "rows": pack_rows})
    return found


def line_purchase_qty(row, batch_qty, answers):
    if batch_qty is None:
        return None
    qty_text = str(row.get("quantity_per_unit") or "").strip()
    loss_text = str(row.get("loss_buffer_pct") or "").strip()
    if not qty_text.isdigit():
        return None
    if loss_text == "":
        loss = 0
    elif loss_text.isdigit():
        loss = int(loss_text)
    else:
        return None
    qty = int(qty_text)
    unit = (row.get("unit") or "").strip()
    if unit in PIECE_UNITS:
        return line_demand(qty, loss, batch_qty)
    choice = _string_map(answers, "lot_lines").get(str(row.get("line_no") or "").strip())
    if choice == "multiply":
        return line_demand(qty, loss, batch_qty)
    if choice == "once":
        return qty
    return None


def _shown_name(row):
    from draft_rfq import english_component_name

    return english_component_name(row)


def _shown_unit(unit):
    from draft_rfq import english_unit

    return english_unit(unit)


def _part_question(row):
    line_no = (row.get("line_no") or "").strip()
    name = _shown_name(row)
    from draft_rfq import english_mpn

    manufacturer = (row.get("manufacturer") or "").strip()
    mpn = (row.get("mpn") or "").strip()
    if manufacturer == "待定" and mpn == "":
        detail = "manufacturer is unspecified and the mpn is empty"
    elif manufacturer == "待定":
        detail = f"manufacturer is unspecified. The mpn on the row is {english_mpn(row)}"
    else:
        detail = "the mpn is empty"
    return _question(
        f"part:{line_no}",
        (
            f"Line {line_no}, {name}: {detail}. "
            "Is the model decided? Give the model to write on the inquiry, or say leave blank."
        ),
        ANSWERS_FILE,
        ["parts", line_no],
    )


def _lot_question(row):
    line_no = (row.get("line_no") or "").strip()
    name = _shown_name(row)
    unit = _shown_unit((row.get("unit") or "").strip())
    return _question(
        f"lot:{line_no}",
        (
            f"Line {line_no}, {name}, is counted in {unit}, not per piece. "
            "Multiply that line by the finished-unit count, or count it once for the whole order?"
        ),
        ANSWERS_FILE,
        ["lot_lines", line_no],
        choices=["multiply", "once"],
    )


# ---------------------------------------------------------------------------
# Batch Review helpers
# ---------------------------------------------------------------------------

def _glossary_process_names(glossary):
    """Return the list of valid process names from glossary.yaml."""
    return [str(p).strip() for p in (glossary.get("processes") or []) if str(p).strip()]


def _build_batch_review(rows, answers, glossary):
    """
    Build a single batch_review question that covers all open process_lines,
    parts, and lot_lines gaps in one go.

    Returns (question_or_None, individual_part_questions, individual_lot_questions).
    individual_* are only populated when their respective gaps are already answered
    in answers so they won't be repeated.  When batch_review covers them, they are
    empty.
    """
    from draft_rfq import english_component_name, english_mpn, english_unit

    parts = _string_map(answers, "parts")
    lots = _string_map(answers, "lot_lines")
    process_lines = _string_map(answers, "process_lines")
    vocabulary = _glossary_process_names(glossary)

    # Gather all unanswered rows
    open_process: list[dict] = []   # rows needing process
    open_parts: list[dict] = []     # rows needing MPN
    open_lots: list[dict] = []      # rows needing lot rule

    for row in rows:
        line_no = (row.get("line_no") or "").strip()
        proc = (row.get("process_category") or "").strip()

        # Process gap
        if proc not in vocabulary and line_no not in process_lines:
            open_process.append(row)

        # Part gap
        manufacturer = (row.get("manufacturer") or "").strip()
        mpn = (row.get("mpn") or "").strip()
        if (manufacturer == "待定" or mpn == "") and line_no not in parts:
            open_parts.append(row)

        # Lot gap
        unit = (row.get("unit") or "").strip()
        if unit not in PIECE_UNITS and (
            line_no not in lots or lots.get(line_no) not in ("multiply", "once")
        ):
            open_lots.append(row)

    if not open_process and not open_parts and not open_lots:
        return None, [], []

    # Build suggestions for missing-process rows
    suggestions = {s["line_no"]: s for s in batch_suggestions(open_process + open_parts)}

    # Build the YAML template the engineer should fill in and paste back
    template_lines = ["# Fill in the values below and return the whole block."]
    template_lines.append("# process_lines: one process name per line, chosen from vocabulary below.")
    template_lines.append("# parts: model number to write on the inquiry, or '' to leave blank.")
    template_lines.append("# lot_lines: 'multiply' or 'once'.")
    template_lines.append(f"# Valid processes: {', '.join(vocabulary)}")
    template_lines.append("")

    if open_process:
        template_lines.append("process_lines:")
        for row in open_process:
            line_no = (row.get("line_no") or "").strip()
            name = english_component_name(row)
            sugg = suggestions.get(line_no, {}).get("suggested_process")
            sugg_comment = f"  # suggested: {sugg}" if sugg else ""
            template_lines.append(f'  "{line_no}": ""  # {name}{sugg_comment}')

    if open_parts:
        template_lines.append("parts:")
        for row in open_parts:
            line_no = (row.get("line_no") or "").strip()
            name = english_component_name(row)
            sugg = suggestions.get(line_no, {}).get("suggested_mpn")
            sugg_comment = f"  # suggested: {sugg}" if sugg else ""
            template_lines.append(f'  "{line_no}": ""  # {name}{sugg_comment}')

    if open_lots:
        template_lines.append("lot_lines:")
        for row in open_lots:
            line_no = (row.get("line_no") or "").strip()
            name = english_component_name(row)
            unit = english_unit((row.get("unit") or "").strip())
            template_lines.append(f'  "{line_no}": ""  # {name}, unit={unit}  choices: multiply, once')

    template_yaml = "\n".join(template_lines)

    # Summary counts
    parts_count = len(open_parts)
    process_count = len(open_process)
    lot_count = len(open_lots)
    summary_parts = []
    if process_count:
        summary_parts.append(f"{process_count} row(s) need a process")
    if parts_count:
        summary_parts.append(f"{parts_count} row(s) need an MPN decision")
    if lot_count:
        summary_parts.append(f"{lot_count} row(s) need a lot-unit rule")

    ask = (
        "Batch Review: " + ", ".join(summary_parts) + ". "
        "Fill in the YAML template below and return it. "
        "Suggested values (marked # suggested:) are pre-filled by keyword rules — "
        "you must confirm or override each one before it takes effect. "
        "Write your answers to engineer_answers.yaml under the keys shown.\n\n"
        + template_yaml
    )

    question = {
        "id": "batch_review",
        "ask": ask,
        "write": {"file": ANSWERS_FILE, "path": ["batch_review"]},
        "batch_review": {
            "open_process_lines": [
                {
                    "line_no": (r.get("line_no") or "").strip(),
                    "component_name": english_component_name(r),
                    "unit": english_unit((r.get("unit") or "").strip()),
                    "notes": (r.get("notes") or "").strip(),
                    "suggested_process": suggestions.get(
                        (r.get("line_no") or "").strip(), {}
                    ).get("suggested_process"),
                    "valid_processes": vocabulary,
                }
                for r in open_process
            ],
            "open_parts": [
                {
                    "line_no": (r.get("line_no") or "").strip(),
                    "component_name": english_component_name(r),
                    "current_mpn": english_mpn(r),
                    "suggested_mpn": suggestions.get(
                        (r.get("line_no") or "").strip(), {}
                    ).get("suggested_mpn"),
                }
                for r in open_parts
            ],
            "open_lot_lines": [
                {
                    "line_no": (r.get("line_no") or "").strip(),
                    "component_name": english_component_name(r),
                    "unit": english_unit((r.get("unit") or "").strip()),
                    "choices": ["multiply", "once"],
                }
                for r in open_lots
            ],
        },
        "template_yaml": template_yaml,
    }
    return question, [], []


def collect_questions(case_dir, rows, requirements_text, firmware_chip, bom_line_1_mpn):
    case_dir = Path(case_dir)
    answers = load_answers(case_dir)
    glossary = load_glossary(project_root(case_dir))
    questions = []

    firmware = (firmware_chip or "").strip()
    bom_mpn = (bom_line_1_mpn or "").strip()
    if firmware and bom_mpn and firmware != bom_mpn:
        chosen = answers.get("chip")
        choices = [firmware, bom_mpn]
        if chosen not in choices:
            questions.append(_question(
                "chip",
                (
                    f"The firmware file names {firmware}. "
                    f"BOM line 1 names {bom_mpn}. "
                    "Which of these two names is the part?"
                ),
                ANSWERS_FILE,
                ["chip"],
                choices=choices,
            ))

    mapped, unknown = requirement_processes(requirements_text)
    processes = _string_map(answers, "processes")
    counts = {}
    for row in rows:
        name = row_process(row)
        if name:
            counts[name] = counts.get(name, 0) + 1
    for name in mapped:
        if counts.get(name, 0) == 0 and name not in processes:
            questions.append(_question(
                f"process:{name}",
                (
                    f"The requirements name {name}, and the BOM has no rows for it. "
                    "Say what to do with that process. No empty pack is written for it."
                ),
                ANSWERS_FILE,
                ["processes", name],
            ))
    for token in unknown:
        if token not in processes:
            questions.append(_question(
                f"process:{token}",
                (
                    f"The requirements name {token}, and that name is not a process on the BOM. "
                    "Say what to do with it. No pack is written from that name."
                ),
                ANSWERS_FILE,
                ["processes", token],
            ))

    has_board_work = any(row_process(row) == "PCB_Assembly" for row in rows)
    board_rows = [row for row in rows if is_bare_board_row(row)]
    layer_source = board_rows or [
        row for row in rows if row_process(row) == "PCB_Assembly"
    ]
    layer_stated = any(states_layer_count(row.get("specification") or "") for row in layer_source)
    layer_answer = answers.get("layer_count")
    layer_filled = layer_answer is not None and str(layer_answer).strip() != ""
    if has_board_work and not layer_stated and not layer_filled:
        questions.append(_question(
            "layer_count",
            "The board row does not state a layer count. What layer count should the inquiry copy?",
            ANSWERS_FILE,
            ["layer_count"],
        ))

    if any(row_process(row) == "Injection_Molding" for row in rows):
        for item in load_design_params(case_dir, glossary):
            if item["value"] is not None:
                continue
            extra = {}
            if item["key"] == "Surface grade":
                extra["candidates"] = item.get("candidates") or []
            questions.append(_question(
                f"design:{item['key']}",
                (
                    f"{item['key']} is empty on the injection rows. "
                    "What should the inquiry copy?"
                ),
                DESIGN_PARAMS_FILE,
                [item["key"]],
                candidates=extra.get("candidates"),
            ))

    # --- Batch Review: process_lines + parts + lot_lines in one question ---
    batch_q, _extra_parts, _extra_lots = _build_batch_review(rows, answers, glossary)
    if batch_q is not None:
        questions.append(batch_q)

    phrases = _string_map(answers, "phrases")
    phrase_result = normalize_phrases(colloquial_sentences(requirements_text), glossary["entries"])
    for item in phrase_result["gaps"]:
        sentence = item["source_phrase"]
        if sentence in phrases:
            continue
        questions.append(_question(
            f"phrase:{sentence}",
            (
                f"This sentence matches no glossary entry: {sentence} "
                "Give the requirement to write on the inquiry, or say leave blank."
            ),
            ANSWERS_FILE,
            ["phrases", sentence],
        ))
    return questions
