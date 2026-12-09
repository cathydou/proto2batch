"""
filter_suppliers — Sprint 2 Tool 3

Reads a case directory and screens the supplier catalog by process, certification,
and MOQ.  Catalog records are loaded from the SQLite database (supply_chain.db).
Price is not a screen.  A missing MOQ is not invented.

Rejected suppliers are logged to audit_logs with their exact rejection reason code.

If parse_bom is needs_human, returns that status and the questions.  No supplier
is screened.
"""

import json
from pathlib import Path

from db_manager import (
    ensure_db,
    load_suppliers_from_db,
    log_screening_results,
    upsert_session,
)
from supplychain.tools.parse_bom import parse_bom
from filter_suppliers import judge_category, load_policy
from case_questions import load_design_params, packs_for_rows, project_root
from normalize_process import load_glossary


def filter_suppliers_tool(case_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf and a BOM file named bom.csv, bom.xlsx, or bom.xls

    Returns
    -------
    JSON string with keys:
      status     "pass" | "needs_human"
      questions  list — when status == "needs_human"
      suppliers  list[{supplier_id, name, category, status, rule}] — when status == "pass"
    """
    try:
        path = Path(case_dir)
        root = project_root(path)

        # Ensure the database and supplier catalog exist before any query.
        ensure_db(root)

        bom_result = parse_bom(case_dir)
        if bom_result["status"] != "pass":
            # Persist the session even when needs_human so it can be resumed.
            bom_filename = bom_result.get("bom_filename") or ""
            upsert_session(root, str(path.resolve()), bom_filename, bom_result)
            return json.dumps({
                "status": "needs_human",
                "message": bom_result.get("ask") or bom_result.get("source_mismatch_reason"),
                "questions": bom_result.get("questions") or [],
                "declared_qty": bom_result.get("declared_qty"),
                "calculated_qty": bom_result.get("calculated_qty"),
                "choices": bom_result.get("choices"),
            }, ensure_ascii=False, indent=2)

        batch_qty = bom_result["batch_qty"]
        policy = load_policy(root)

        # Load the catalog from SQLite instead of reading suppliers.json directly.
        catalog = load_suppliers_from_db(root)

        from draft_rfq import english_supplier_name

        # Persist the session and obtain the session_id for audit logging.
        bom_filename = bom_result.get("bom_filename") or ""
        session_id = upsert_session(
            root, str(path.resolve()), bom_filename, bom_result
        )

        suppliers_result = []
        packs = packs_for_rows(bom_result["lines"])
        for pack in packs:
            judged = judge_category(catalog, policy, batch_qty, pack["category"])
            # Log every screening decision for this pack to audit_logs.
            log_screening_results(root, session_id, judged)
            for item in judged:
                supplier = item["supplier"]
                suppliers_result.append({
                    "supplier_id": supplier["supplier_id"],
                    "name": english_supplier_name(supplier),
                    "category": supplier["category"],
                    "status": item["status"],
                    "rule": item["rule"],
                })

        glossary = load_glossary(root)
        payload = {
            "status": "pass",
            "suppliers": suppliers_result,
        }
        if any(pack["kind"] == "injection" for pack in packs):
            payload["injection_design_items"] = load_design_params(path, glossary)
        return json.dumps(payload, ensure_ascii=False, indent=2)

    except (FileNotFoundError, ValueError) as exc:
        return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)
