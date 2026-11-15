"""
SupplyChain-Agent MCP Server — Sprint 2

Registers four tools in pipeline order:
  1. parse_bom
  2. normalize_process
  3. filter_suppliers
  4. draft_rfq

Run with:  python -m supplychain.server
"""

import asyncio
import json
from mcp.server.mcpserver import MCPServer
from supplychain.tools.parse_bom import parse_bom
from supplychain.tools.normalize_process import normalize_process_tool
from supplychain.tools.filter_suppliers import filter_suppliers_tool
from supplychain.tools.draft_rfq import draft_rfq_tool

server = MCPServer(
    name="supplychain-agent",
    version="0.2.0",
    description=(
        "Supply chain decision agent for early-stage hardware teams. "
        "Sprint 2: parse_bom → normalize_process → filter_suppliers → draft_rfq."
    ),
)


@server.tool(
    name="parse_bom",
    description=(
        "Parse a case directory containing requirements.pdf and bom.csv. "
        "Cross-checks the batch quantity declared in requirements.pdf against "
        "the quantity referenced in bom.csv notes. "
        "Returns status='pass' when both agree (or BOM has no batch hint), "
        "or status='needs_human' when they conflict. "
        "The result asks the engineer to choose one of the two quantities "
        "and write it to batch_choice.yaml. After that file is saved, call this tool again."
    ),
)
def tool_parse_bom(case_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf, bom.csv

    Returns
    -------
    JSON string with keys:
      status                 "pass" | "needs_human"
      declared_qty           int   — batch qty from requirements.pdf
      calculated_qty         int   — batch qty from BOM notes (or same as declared if absent)
      source_mismatch_reason str | null
      batch_qty              int   — only present when status == "pass"
      processes              [str] — unique process_category values in BOM
      total_line_items       int
    """
    try:
        result = parse_bom(case_dir)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except (FileNotFoundError, ValueError) as exc:
        return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)


@server.tool(
    name="normalize_process",
    description=(
        "Map colloquial requirement sentences from requirements.pdf to glossary entries. "
        "Only entries with status='ready' are written requirements. "
        "SPI-FINISH remains needs_human (surface grade unselected). "
        "Sentences with no matching glossary entry go into gaps with value=null. "
        "Call after parse_bom returns status='pass'."
    ),
)
def tool_normalize_process(case_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf

    Returns
    -------
    JSON string with keys:
      matches  list[{source_phrase, glossary_id, requirement, status}]
      gaps     list[{source_phrase, value}]
    """
    return normalize_process_tool(case_dir)


@server.tool(
    name="filter_suppliers",
    description=(
        "Filter SCRIPTED_SUPPLIERS against policy.yaml rules for the given case directory. "
        "Reads BOM and requirements.pdf to determine batch_qty and active processes. "
        "Returns needs_human if batch check fails. "
        "Otherwise returns each supplier's status and rejection rule (R1/R2/R5/R6). "
        "Call after normalize_process."
    ),
)
def tool_filter_suppliers(case_dir: str) -> str:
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
    return filter_suppliers_tool(case_dir)


@server.tool(
    name="draft_rfq",
    description=(
        "Generate RFQ packages for all active processes and write them to out_dir. "
        "Uses SCRIPTED_SUPPLIERS (the frozen demo cast). "
        "Returns error without writing files if batch check fails. "
        "Call after filter_suppliers."
    ),
)
def tool_draft_rfq(case_dir: str, out_dir: str) -> str:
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
      packages  dict  — {folder_name: {process, recipients, hold, rejected}}
    """
    return draft_rfq_tool(case_dir, out_dir)


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
