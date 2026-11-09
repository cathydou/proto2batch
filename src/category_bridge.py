import json
from pathlib import Path

import yaml


def load_bridge(root):
    path = Path(root) / "category_bridge.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data["links"]


def load_suppliers(root):
    path = Path(root) / "suppliers.json"
    return json.loads(path.read_text(encoding="utf-8"))


def bridge_rule(bom_process, links):
    for link in links:
        if link.get("bom_process") == bom_process:
            return link
    return None


def line_rule(line_no, links):
    number = int(line_no)
    for link in links:
        if number in (link.get("bom_lines") or []):
            return link
    return None


def match_rule(rule, suppliers):
    if rule is None:
        return []
    allowed = set(rule["supplier_categories"])
    required_types = set(rule.get("business_types") or [])
    matched = []
    for supplier in suppliers:
        if supplier["category"] not in allowed:
            continue
        if required_types and not required_types.intersection(supplier.get("business_type") or []):
            continue
        matched.append(supplier)
    return matched


def match_suppliers(bom_process, suppliers, links):
    return match_rule(bridge_rule(bom_process, links), suppliers)


def match_line(line_no, suppliers, links):
    return match_rule(line_rule(line_no, links), suppliers)


if __name__ == "__main__":
    import csv

    root = Path(__file__).resolve().parents[1]
    links = load_bridge(root)
    suppliers = load_suppliers(root)
    with (root / "cases" / "esp32_desktop_robot" / "bom.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    processes = []
    for row in rows:
        process = row["process_category"]
        if process not in processes:
            processes.append(process)

    for process in processes:
        matched = match_suppliers(process, suppliers, links)
        line_count = sum(1 for row in rows if row["process_category"] == process)
        names = [item["supplier_id"] for item in matched]
        print(f"{process} bom_lines={line_count} suppliers={len(matched)} {names}")

    for line_no in (46, 49, 51, 56, 57, 59):
        matched = match_line(line_no, suppliers, links)
        names = [item["supplier_id"] for item in matched]
        print(f"line {line_no} suppliers={len(matched)} {names}")
