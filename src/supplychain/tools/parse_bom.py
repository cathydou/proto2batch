"""
parse_bom — Sprint 1 Tool 1

Reads a case directory that contains:
  - requirements.pdf  (binary PDF; batch qty is extracted via pypdf text extraction)
  - bom.csv           (columns: quantity_per_unit, loss_buffer_pct, process_category …)

Returns a dict:
  {
    "status": "pass" | "needs_human",
    "declared_qty": int,          # from requirements.pdf
    "calculated_qty": int,        # from bom.csv notes (or same as declared if absent)
    "source_mismatch_reason": str | None,
    "batch_qty": int,             # authoritative qty to use downstream (only when status==pass)
    "processes": [str, ...],      # unique process_category values found in BOM
    "total_line_items": int
  }

When status == "needs_human" the caller must NOT proceed with procurement calculations.
"""

import csv
import re
import warnings
from pathlib import Path

from pypdf import PdfReader


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_declared_qty(case_dir: Path) -> int:
    """
    Extract the batch quantity from requirements.pdf.

    The batch line is "First batch quantity: <number>".
    """
    req_path = case_dir / "requirements.pdf"
    if not req_path.exists():
        raise FileNotFoundError(f"requirements.pdf not found in {case_dir}")

    # Try PDF extraction first
    raw = req_path.read_bytes()
    if raw[:4] == b"%PDF":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            reader = PdfReader(req_path, strict=False)
            text = "".join(page.extract_text() or "" for page in reader.pages)
    else:
        # Plain-text file (used in test fixtures)
        text = req_path.read_text(encoding="utf-8", errors="replace")

    match = re.search(r"First batch quantity:\s*(\d{2,6})", text)
    if match is None:
        raise ValueError(f"No first batch quantity in {req_path}")
    return int(match.group(1))


def _read_bom_qty(case_dir: Path) -> tuple[int, list[str], int]:
    """
    Read bom.csv and derive:
      - batch_qty: inferred from the first numeric token in the bom Notes
                   that matches a batch reference, OR fall back to a
                   single consistent value across all lines.
        For this project the BOM does not embed batch_qty — it stores
        qty_per_unit.  We return the sum-of-base-quantities sentinel (0)
        so the caller knows the BOM itself doesn't declare a batch.
        The BOM's batch_qty is validated against requirements.pdf, not
        inferred from columns.

    Actually: the BOM contains loss_buffer_pct and quantity_per_unit, but
    NOT an explicit batch_qty column.  The batch size is declared only in
    requirements.pdf.  So this function returns:
      (0, processes, total_lines)  — 0 signals "BOM has no batch declaration"
    """
    bom_path = case_dir / "bom.csv"
    if not bom_path.exists():
        raise FileNotFoundError(f"bom.csv not found in {case_dir}")

    processes: set[str] = set()
    total = 0
    with open(bom_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            total += 1
            proc = row.get("process_category", "").strip()
            if proc:
                processes.add(proc)

    if total == 0:
        raise ValueError(f"bom.csv in {case_dir} is empty")

    return 0, sorted(processes), total


def _extract_bom_batch_hint(case_dir: Path) -> int | None:
    """
    Some BOM notes contain phrases like '500 台批量' — extract that hint
    as the BOM's own batch declaration for cross-check purposes.
    Returns None if no consistent batch hint is found.
    """
    bom_path = case_dir / "bom.csv"
    hints: set[int] = set()
    with open(bom_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            notes = row.get("notes", "")
            # Match patterns like "500台" or "500 台"
            for m in re.finditer(r"(\d{2,6})\s*台", notes):
                hints.add(int(m.group(1)))
    if len(hints) == 1:
        return hints.pop()
    return None  # ambiguous or absent


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_bom(case_dir: str) -> dict:
    """
    Parse a case directory and return a structured batch-check result.

    Parameters
    ----------
    case_dir : str
        Path to the case directory (must contain requirements.pdf and bom.csv).

    Returns
    -------
    dict with keys: status, declared_qty, calculated_qty,
                    source_mismatch_reason, batch_qty, processes, total_line_items
    """
    path = Path(case_dir)

    # --- Step 1: declared qty from requirements.pdf ---
    declared_qty = _read_declared_qty(path)

    # --- Step 2: BOM batch hint from notes column ---
    bom_hint = _extract_bom_batch_hint(path)

    # --- Step 3: process list and line count from bom.csv ---
    _, processes, total_lines = _read_bom_qty(path)

    # --- Step 4: cross-check ---
    # "calculated_qty" is the BOM's own batch signal (from notes).
    # If absent, we treat the BOM as not declaring a batch independently.
    calculated_qty = bom_hint  # may be None

    if calculated_qty is None:
        # BOM has no batch declaration — trust requirements.pdf unconditionally
        status = "pass"
        mismatch_reason = None
        authoritative_qty = declared_qty
    elif declared_qty == calculated_qty:
        status = "pass"
        mismatch_reason = None
        authoritative_qty = declared_qty
    else:
        status = "needs_human"
        mismatch_reason = (
            f"requirements.pdf declares {declared_qty} units "
            f"but BOM notes reference {calculated_qty} units — "
            f"resolve before proceeding with procurement calculations"
        )
        authoritative_qty = None  # do NOT use downstream

    result = {
        "status": status,
        "declared_qty": declared_qty,
        "calculated_qty": calculated_qty if calculated_qty is not None else declared_qty,
        "source_mismatch_reason": mismatch_reason,
        "processes": processes,
        "total_line_items": total_lines,
    }
    if status == "pass":
        result["batch_qty"] = authoritative_qty

    return result
