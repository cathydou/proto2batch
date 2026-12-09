import re
from pathlib import Path

import yaml

from parse_requirements import parse_requirements

BATCH_CHOICE_FILE = "batch_choice.yaml"


def line_demand(qty_per_unit, loss_buffer_pct, batch_qty):
    total = qty_per_unit * batch_qty * (100 + loss_buffer_pct)
    return (total + 99) // 100


def bom_batch_quantities(rows):
    found = []
    for row in rows:
        for match in re.finditer(r"(\d+)\s*台", row.get("notes") or ""):
            found.append(int(match.group(1)))
    return sorted(set(found))


def load_batch_choice(case_dir):
    path = Path(case_dir) / BATCH_CHOICE_FILE
    if not path.is_file():
        return None
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"{BATCH_CHOICE_FILE} must be a mapping")
    raw = loaded.get("batch_qty")
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).strip()
    if not text.isdigit():
        return text
    return int(text)


def quantity_for_report(declared_qty, bom_batches, chosen_qty=None, case_dir=None):
    """Use a confirmed batch_qty first. Otherwise use the requirements count or the one BOM count."""
    one_bom = bom_batches[0] if len(bom_batches) == 1 else None
    if declared_qty is not None and one_bom is not None and declared_qty != one_bom:
        return resolve_batch(declared_qty, bom_batches, chosen_qty, case_dir)
    if isinstance(chosen_qty, int) and chosen_qty > 0:
        qty = chosen_qty
    elif declared_qty is not None:
        qty = declared_qty
    elif one_bom is not None:
        qty = one_bom
    else:
        return {
            "status": "needs_human",
            "declared_qty": None,
            "calculated_qty": None,
            "source_mismatch_reason": "No finished-unit count is stated.",
        }
    return {
        "status": "pass",
        "declared_qty": declared_qty if declared_qty is not None else qty,
        "calculated_qty": one_bom if one_bom is not None else qty,
        "batch_qty": qty,
    }


def resolve_batch(declared_qty, bom_batches, chosen_qty=None, case_dir=None):
    if len(bom_batches) != 1:
        listed = ", ".join(str(item) for item in bom_batches) or "none"
        return {
            "status": "needs_human",
            "declared_qty": declared_qty,
            "calculated_qty": None,
            "source_mismatch_reason": f"bom.csv does not state one batch quantity: {listed}",
        }
    calculated_qty = bom_batches[0]
    if calculated_qty == declared_qty:
        return {
            "status": "pass",
            "declared_qty": declared_qty,
            "calculated_qty": calculated_qty,
            "batch_qty": declared_qty,
        }
    choices = [declared_qty, calculated_qty]
    target = Path(case_dir) / BATCH_CHOICE_FILE if case_dir is not None else BATCH_CHOICE_FILE
    if chosen_qty in choices:
        ask = (
            f"The requirements page says {declared_qty} finished units. "
            f"The BOM notes say {calculated_qty}. "
            f"Choose one of these two counts: {declared_qty} or {calculated_qty}."
        )
        return {
            "status": "pass",
            "declared_qty": declared_qty,
            "calculated_qty": calculated_qty,
            "batch_qty": chosen_qty,
            "choices": choices,
            "ask": ask,
            "answer": chosen_qty,
        }
    if chosen_qty is None:
        ask = (
            f"The requirements page says {declared_qty} finished units. "
            f"The BOM notes say {calculated_qty}. "
            f"Choose one of these two counts: {declared_qty} or {calculated_qty}. "
            f"Write that number as batch_qty in {target}."
        )
    else:
        ask = (
            f"{chosen_qty} in {target} is neither {declared_qty} nor {calculated_qty}. "
            f"Use one of those two counts."
        )
    return {
        "status": "needs_human",
        "declared_qty": declared_qty,
        "calculated_qty": calculated_qty,
        "choices": choices,
        "ask": ask,
        "source_mismatch_reason": ask,
    }


def read_chip(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("chip:"):
            return line.split(":", 1)[1].strip()
    raise ValueError(f"missing chip in {path}")


def parse_bom(case_dir):
    from bom_ingestor import ingest_bom

    case_dir = Path(case_dir)
    pdf_path = case_dir / "requirements.pdf"
    firmware_path = case_dir / "firmware.yaml"

    requirements = parse_requirements(pdf_path)
    if firmware_path.is_file():
        try:
            chip = read_chip(firmware_path)
        except ValueError:
            chip = None
    else:
        chip = None
    ingested = ingest_bom(case_dir)
    if ingested["status"] != "pass":
        raise ValueError(ingested.get("ask") or "The BOM file needs an answer before it can be read.")
    rows = ingested["rows"]
    bom_name = ingested["bom_filename"]

    batch_check = quantity_for_report(
        requirements["batch_qty"],
        bom_batch_quantities(rows),
        load_batch_choice(case_dir),
        case_dir,
    )
    batch_qty = batch_check.get("batch_qty")

    components = []
    processes = []
    for row in rows:
        process = row["process_category"]
        if process not in processes:
            processes.append(process)
        qty_text = str(row.get("quantity_per_unit") or "").strip()
        loss_text = str(row.get("loss_buffer_pct") or "").strip()
        line_text = str(row.get("line_no") or "").strip()
        qty_per_unit = int(qty_text) if qty_text.isdigit() else None
        loss_buffer_pct = int(loss_text) if loss_text.isdigit() else None
        demand = None
        if batch_qty is not None and qty_per_unit is not None and loss_buffer_pct is not None:
            demand = line_demand(qty_per_unit, loss_buffer_pct, batch_qty)
        components.append(
            {
                "line_no": int(line_text) if line_text.isdigit() else line_text,
                "component_name": row["component_name"],
                "process": process,
                "qty_per_unit": qty_per_unit,
                "loss_buffer_pct": loss_buffer_pct,
                "demand": demand,
            }
        )

    return {
        "case_id": case_dir.name,
        "status": batch_check["status"],
        "batch_check": batch_check,
        "batch_qty": batch_qty,
        "chip": chip,
        "source_files": [bom_name, pdf_path.name, firmware_path.name],
        "requirements_text": requirements["requirements_text"],
        "requirements": requirements,
        "processes": processes,
        "components": components,
    }


if __name__ == "__main__":
    import json

    case_dir = Path(__file__).resolve().parents[1] / "cases" / "esp32_desktop_robot"
    parsed = parse_bom(case_dir)
    expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))

    print("status", parsed["status"])
    print("batch_check", parsed["batch_check"])
    print("batch_qty", parsed["batch_qty"])
    print("chip", parsed["chip"])
    if parsed["status"] != "pass":
        raise SystemExit(0)
    print("lines", len(parsed["components"]))
    print("processes", parsed["processes"])
    print("--- requirements ---")
    print(parsed["requirements_text"])

    mismatches = []
    for component, row in zip(parsed["components"], expected["line_demands"]):
        if (
            component["line_no"] != row["line_no"]
            or component["component_name"] != row["component_name"]
            or component["demand"] != row["demand_at_500"]
        ):
            mismatches.append((component["line_no"], component["demand"], row["demand_at_500"]))
    print("demand mismatches", len(mismatches))
    for item in mismatches:
        print(item)
