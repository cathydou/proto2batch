import csv
import re
from pathlib import Path

from parse_requirements import parse_requirements


def line_demand(qty_per_unit, loss_buffer_pct, batch_qty):
    total = qty_per_unit * batch_qty * (100 + loss_buffer_pct)
    return (total + 99) // 100


def bom_batch_quantities(rows):
    found = []
    for row in rows:
        for match in re.finditer(r"(\d+)\s*台", row.get("notes") or ""):
            found.append(int(match.group(1)))
    return sorted(set(found))


def resolve_batch(declared_qty, bom_batches):
    if len(bom_batches) != 1:
        listed = ", ".join(str(item) for item in bom_batches) or "none"
        return {
            "status": "needs_human",
            "declared_qty": declared_qty,
            "calculated_qty": None,
            "source_mismatch_reason": f"bom.csv does not state one batch quantity: {listed}",
        }
    calculated_qty = bom_batches[0]
    if calculated_qty != declared_qty:
        return {
            "status": "needs_human",
            "declared_qty": declared_qty,
            "calculated_qty": calculated_qty,
            "source_mismatch_reason": (
                f"requirements.pdf declared batch_qty is {declared_qty}, "
                f"but bom.csv states {calculated_qty}"
            ),
        }
    return {
        "status": "pass",
        "declared_qty": declared_qty,
        "calculated_qty": calculated_qty,
        "batch_qty": declared_qty,
    }


def read_chip(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("chip:"):
            return line.split(":", 1)[1].strip()
    raise ValueError(f"missing chip in {path}")


def parse_bom(case_dir):
    case_dir = Path(case_dir)
    bom_path = case_dir / "bom.csv"
    pdf_path = case_dir / "requirements.pdf"
    firmware_path = case_dir / "firmware.yaml"

    requirements = parse_requirements(pdf_path)
    chip = read_chip(firmware_path)
    with bom_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    batch_check = resolve_batch(requirements["batch_qty"], bom_batch_quantities(rows))
    batch_qty = batch_check.get("batch_qty")

    components = []
    processes = []
    for row in rows:
        process = row["process_category"]
        if process not in processes:
            processes.append(process)
        qty_per_unit = int(row["quantity_per_unit"])
        loss_buffer_pct = int(row["loss_buffer_pct"])
        demand = None
        if batch_qty is not None:
            demand = line_demand(qty_per_unit, loss_buffer_pct, batch_qty)
        components.append(
            {
                "line_no": int(row["line_no"]),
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
        "source_files": [bom_path.name, pdf_path.name, firmware_path.name],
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
