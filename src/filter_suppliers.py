from pathlib import Path

import yaml

from category_bridge import load_bridge, load_suppliers, match_suppliers

CERT_ABSENT = ("未核到", "未检索到", "缺少", "未核")


def load_policy(root):
    path = Path(root) / "policy.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def certification_met(supplier, required):
    for item in supplier.get("certifications") or []:
        text = str(item)
        if required not in text:
            continue
        if any(flag in text for flag in CERT_ABSENT):
            continue
        return True
    return False


def screen_supplier(supplier, policy, batch_qty):
    """Process is selected by the caller. Price is not a screen. A missing MOQ is not invented."""
    for required in policy["certifications_required"]:
        if not certification_met(supplier, required):
            return "reject", "R2"
    moq = supplier.get("moq")
    if isinstance(moq, int):
        if moq > policy["max_moq"]:
            return "reject", "R1"
        if batch_qty is not None and moq > batch_qty:
            return "reject", "R6"
    return "pass", None


def judge_category(suppliers, policy, batch_qty, category):
    judged = []
    for supplier in suppliers:
        if supplier.get("category") != category:
            continue
        status, rule = screen_supplier(supplier, policy, batch_qty)
        judged.append({
            "supplier": supplier,
            "supplier_id": supplier["supplier_id"],
            "status": status,
            "rule": rule,
        })
    return judged


def judge_matched(supplier, policy, batch_qty, active_processes):
    if supplier.get("category") not in active_processes:
        return "reject", "R5"
    for required in policy["certifications_required"]:
        if not certification_met(supplier, required):
            return "reject", "R2"
    moq = supplier.get("moq")
    if moq is None:
        return "incomplete", None
    if moq > policy["max_moq"]:
        return "reject", "R1"
    if moq > batch_qty:
        return "reject", "R6"
    if supplier.get("screen_on_price") is False:
        return "pass", None
    if supplier.get("unit_price_min") is None:
        return "incomplete", None
    return "pass", None


def filter_suppliers(bom_process, suppliers, policy, batch_qty, links, active_processes):
    judged = []
    for supplier in match_suppliers(bom_process, suppliers, links):
        status, rule = judge_matched(supplier, policy, batch_qty, active_processes)
        judged.append({
            "supplier_id": supplier["supplier_id"],
            "status": status,
            "rule": rule,
        })
    return judged


def load_active_processes(pdf_path):
    import re

    from parse_requirements import PROSE_TO_PROCESS, read_requirements

    prose = {key.casefold(): value for key, value in PROSE_TO_PROCESS.items()}
    text = read_requirements(pdf_path)
    for line in text.splitlines():
        if not line.strip().startswith("Process"):
            continue
        raw = re.split(r"[:：]", line, maxsplit=1)[1]
        names = []
        for item in re.split(r"[,，]", raw):
            key = item.strip().replace(" ", "").casefold()
            if key not in prose:
                raise ValueError(f"requirements process has no category: {item.strip()}")
            names.append(prose[key])
        return names
    raise ValueError("requirements text has no process line")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    policy = load_policy(root)
    links = load_bridge(root)
    suppliers = load_suppliers(root)
    glossary = yaml.safe_load((root / "glossary.yaml").read_text(encoding="utf-8"))
    batch_qty = glossary["batch_qty"]
    active = load_active_processes(root / "cases" / "esp32_desktop_robot" / "requirements.pdf")
    print("active_processes", active)
    for link in links:
        process = link.get("bom_process")
        if process is None:
            continue
        judged = filter_suppliers(process, suppliers, policy, batch_qty, links, active)
        counts = {}
        for item in judged:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        print(f"{process} {counts}")
        for item in judged:
            rule = item["rule"] or "-"
            print(f"  {item['supplier_id']} {item['status']} {rule}")
