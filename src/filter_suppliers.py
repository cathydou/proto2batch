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


def judge_matched(supplier, policy, batch_qty):
    if supplier.get("moq") is None or supplier.get("unit_price_min") is None:
        return "incomplete", None
    cap = policy["budget_cap_per_unit"]
    low = supplier["unit_price_min"]
    high = supplier.get("unit_price_max")
    if low > cap:
        return "reject", "R3"
    if high is not None and low <= cap < high:
        return "hold", "R4"
    if supplier["moq"] > policy["max_moq"]:
        return "reject", "R1"
    if supplier["moq"] > batch_qty:
        return "reject", "R6"
    for required in policy["certifications_required"]:
        if not certification_met(supplier, required):
            return "reject", "R2"
    return "pass", None


def filter_suppliers(bom_process, suppliers, policy, batch_qty, links):
    judged = []
    for supplier in match_suppliers(bom_process, suppliers, links):
        status, rule = judge_matched(supplier, policy, batch_qty)
        judged.append({
            "supplier_id": supplier["supplier_id"],
            "status": status,
            "rule": rule,
        })
    return judged


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    policy = load_policy(root)
    links = load_bridge(root)
    suppliers = load_suppliers(root)
    glossary = yaml.safe_load((root / "glossary.yaml").read_text(encoding="utf-8"))
    batch_qty = glossary["batch_qty"]
    for link in links:
        process = link["bom_process"]
        judged = filter_suppliers(process, suppliers, policy, batch_qty, links)
        counts = {}
        for item in judged:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        print(f"{process} {counts}")
        for item in judged:
            rule = item["rule"] or "-"
            print(f"  {item['supplier_id']} {item['status']} {rule}")
