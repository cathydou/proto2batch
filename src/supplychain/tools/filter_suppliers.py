"""
filter_suppliers — Sprint 2 Tool 3

Reads a case directory, parses BOM and requirements, then runs judge_matched
over SCRIPTED_SUPPLIERS using the existing policy.yaml rules.

Batch check must be status='pass' before suppliers are evaluated.
If batch check is needs_human, returns that status immediately with no suppliers.

Returns JSON with keys:
  status     "pass" | "needs_human"
  suppliers  list[{supplier_id, status, rule}]  (only present when status == "pass")
"""

import json
from pathlib import Path

from supplychain.tools.parse_bom import parse_bom
from filter_suppliers import load_policy, load_active_processes, judge_matched
from draft_rfq import SCRIPTED_SUPPLIERS, load_design_params
from normalize_process import load_glossary


def filter_suppliers_tool(case_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf, bom.csv

    Returns
    -------
    JSON string with keys:
      status     "pass" | "needs_human"
      suppliers  list[{supplier_id, status, rule}]  — only when status == "pass"
    """
    try:
        path = Path(case_dir)

        # Resolve project root
        if path.parent.name == "cases":
            root = path.parents[1]
        else:
            root = path.resolve().parents[1]
        if not (root / "policy.yaml").exists():
            root = Path(__file__).resolve().parents[3]

        # Step 1: parse BOM for batch check and processes
        bom_result = parse_bom(case_dir)
        if bom_result["status"] != "pass":
            return json.dumps({
                "status": "needs_human",
                "message": bom_result.get("ask") or bom_result.get("source_mismatch_reason", "Batch check failed"),
                "declared_qty": bom_result.get("declared_qty"),
                "calculated_qty": bom_result.get("calculated_qty"),
                "choices": bom_result.get("choices"),
            }, ensure_ascii=False, indent=2)

        batch_qty = bom_result["batch_qty"]

        # Step 2: load active processes from requirements.pdf
        active_processes = load_active_processes(path / "requirements.pdf")

        # Step 3: load policy
        policy = load_policy(root)

        # Step 4: judge each SCRIPTED_SUPPLIER
        suppliers_result = []
        for supplier in SCRIPTED_SUPPLIERS:
            status, rule = judge_matched(supplier, policy, batch_qty, active_processes)
            suppliers_result.append({
                "supplier_id": supplier["supplier_id"],
                "status": status,
                "rule": rule,
            })

        glossary = load_glossary(root)
        return json.dumps({
            "status": "pass",
            "suppliers": suppliers_result,
            "injection_design_items": load_design_params(path, glossary),
        }, ensure_ascii=False, indent=2)

    except (FileNotFoundError, ValueError) as exc:
        return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)
