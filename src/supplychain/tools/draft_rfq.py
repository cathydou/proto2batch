"""
draft_rfq — Sprint 2 Tool 4

Reads a case directory and writes one inquiry pack for each kind of work
present on the BOM: bare board, SMT, and injection. Recipients come from
suppliers.json. A missing process does not write an empty pack and does not
fail the other packs.

If parse_bom is needs_human, returns that status and writes nothing.

Returns JSON with keys:
  status      "pass" | "error"
  out_dir     str — path where packages were written (only when status == "pass")
  packages    dict[folder_name -> {process, recipients, hold, rejected}]
"""

import json
from pathlib import Path

from category_bridge import load_suppliers
from case_questions import project_root
from supplychain.tools.parse_bom import parse_bom
from draft_rfq import draft_rfq


def draft_rfq_tool(case_dir: str, out_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf, firmware.yaml, and a BOM file named bom.csv, bom.xlsx, or bom.xls
    out_dir : str
        Directory where RFQ packages will be written.

    Returns
    -------
    JSON string with keys:
      status    "pass" | "error"
      out_dir   str   — resolved output directory path
      packages  dict  — {folder_name: {process, recipients, hold, rejected, ...}}
    """
    try:
        path = Path(case_dir)

        # Step 1: batch check first — do not write anything if fails
        bom_result = parse_bom(case_dir)
        if bom_result["status"] != "pass":
            return json.dumps({
                "status": "needs_human",
                "message": bom_result.get("ask"),
                "questions": bom_result.get("questions") or [],
            }, ensure_ascii=False, indent=2)

        written = draft_rfq(path, load_suppliers(project_root(path)), Path(out_dir))

        recipients_by_package = {}
        any_open_gaps = False
        for folder_name, item in written.items():
            pkg_gaps = item.get("has_design_gaps", False)
            if pkg_gaps:
                any_open_gaps = True
            recipients_by_package[folder_name] = {
                "process": item["process"],
                "recipients": item["recipients"],
                "hold": item["hold"],
                "rejected": item["rejected"],
                "has_design_gaps": pkg_gaps,
            }

        return json.dumps({
            "status": "pass",
            "has_open_gaps": any_open_gaps,
            "out_dir": str(Path(out_dir).resolve()),
            "packages": recipients_by_package,
        }, ensure_ascii=False, indent=2)

    except (FileNotFoundError, ValueError) as exc:
        return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)
