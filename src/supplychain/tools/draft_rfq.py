"""
draft_rfq — Sprint 2 Tool 4

Reads a case directory, runs the full RFQ drafting pipeline using
SCRIPTED_SUPPLIERS, and writes the inquiry packages to out_dir.

Batch check must be status='pass'. If not, returns an error and writes nothing.

Returns JSON with keys:
  status      "pass" | "error"
  out_dir     str — path where packages were written (only when status == "pass")
  packages    dict[folder_name -> {process, recipients, hold, rejected}]
"""

import json
from pathlib import Path

from supplychain.tools.parse_bom import parse_bom
from draft_rfq import draft_rfq, SCRIPTED_SUPPLIERS


def draft_rfq_tool(case_dir: str, out_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf, bom.csv, firmware.yaml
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
            raise ValueError(
                bom_result.get("source_mismatch_reason", "Batch check failed — not proceeding with RFQ.")
            )

        # Step 2: run the full draft_rfq pipeline
        written = draft_rfq(path, SCRIPTED_SUPPLIERS, Path(out_dir))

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
