"""
SupplyChain-Agent MCP Server — Sprint 3

Registers five tools:
  1. parse_bom
  2. normalize_process
  3. filter_suppliers
  4. draft_rfq
  5. query_supply_chain_history

Run with:  python -m supplychain.server
"""

import asyncio
import json
from mcp.server.mcpserver import MCPServer
from supplychain.tools.parse_bom import parse_bom
from supplychain.tools.normalize_process import normalize_process_tool
from supplychain.tools.filter_suppliers import filter_suppliers_tool
from supplychain.tools.draft_rfq import draft_rfq_tool
from supplychain.tools.query_history import query_supply_chain_history_tool

server = MCPServer(
    name="supplychain-agent",
    version="0.3.0",
    description=(
        "Supply chain decision agent for early-stage hardware teams. "
        "Sprint 3: parse_bom -> normalize_process -> filter_suppliers -> draft_rfq "
        "+ query_supply_chain_history for read-only SQL analytics and BOM diffs."
    ),
)


@server.tool(
    name="parse_bom",
    description=(
        "Parse a case directory containing requirements.pdf and a BOM file "
        "named bom.csv, bom.xlsx, or bom.xls. "
        "Reads the BOM and the finished-unit count. "
        "Returns status='needs_human' and questions when the workbook sheet, "
        "header row, or a required column is not determined, two counts conflict, "
        "a quote-blocking field is empty, a model is unspecified, a unit is not per piece, "
        "or a requirements sentence matches no glossary entry. "
        "Does not choose the answer. demand_qty is omitted until the finished-unit count "
        "and that line's unit rule are known."
    ),
)
def tool_parse_bom(case_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf and a BOM file named bom.csv, bom.xlsx, or bom.xls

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
      lines                  [object] — one BOM row; demand_qty only when status == "pass"
      lot_unit_lines         [object] — rows whose unit is not per piece
      unset_part_lines       [object] — manufacturer is unspecified, or mpn is empty
      chip                   {firmware, bom_line_1_mpn}
      processes_not_inquired [str] — BOM processes absent from the requirements process line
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
        "Screen the supplier catalog by process, certification, and minimum order. "
        "Records are loaded from supply_chain.db. "
        "Returns needs_human and questions when parse_bom is not pass. "
        "Otherwise returns each screened supplier's status and rule, and logs "
        "every decision to audit_logs. "
        "Price does not accept or reject a supplier. "
        "Call after normalize_process."
    ),
)
def tool_filter_suppliers(case_dir: str) -> str:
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
      suppliers  list[{supplier_id, status, rule}]  — only when status == "pass"
    """
    return filter_suppliers_tool(case_dir)


@server.tool(
    name="draft_rfq",
    description=(
        "Write an inquiry pack for each kind of work present on the BOM: "
        "bare board, SMT assembly fee, purchased parts, and injection. "
        "Recipients come from suppliers.json. "
        "A missing process writes no empty pack and does not fail the other packs. "
        "Returns needs_human and writes nothing while questions are open. "
        "Does not send the files. Call after filter_suppliers."
    ),
)
def tool_draft_rfq(case_dir: str, out_dir: str) -> str:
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
      packages  dict  — {folder_name: {process, recipients, hold, rejected}}
    """
    return draft_rfq_tool(case_dir, out_dir)


@server.tool(
    name="query_supply_chain_history",
    description=(
        "Read-only SQL analytics over supply_chain.db. "
        "Accepts a JSON payload with an 'action' field. "
        "Actions: "
        "'query' — parameterised SELECT against suppliers, sessions_bom, or audit_logs "
        "(column names and operators validated by Pydantic enum, LIMIT capped at 500, no writes); "
        "'diff_bom' — compare two stored BOM versions for a case_dir and return added, "
        "removed, changed, and unchanged line items; "
        "'baseline_anomaly' — aggregate historical MOQ and unit price baselines for a "
        "process category and flag a needs_human warning when a proposed value deviates "
        "more than 25% above the category average (configurable); "
        "'list_columns' — return the allowed column names for a given table. "
        "No free-form SQL is accepted. No data is written."
    ),
)
def tool_query_supply_chain_history(payload_json: str, case_dir: str = "") -> str:
    """
    Parameters
    ----------
    payload_json : str
        JSON object with key 'action' and action-specific fields.

        action='query'
          table      : 'suppliers' | 'sessions_bom' | 'audit_logs'
          columns    : list of column names (omit for SELECT *)
          filters    : list of {column, operator, value}
                       operator: '=' | '!=' | '>' | '<' | '>=' | '<=' | 'LIKE'
          order_by   : column name
          order_desc : bool
          limit      : 1-500 (default 500)

        action='diff_bom'
          case_dir       : path to the case directory
          base_version   : e.g. 'v1'
          target_version : e.g. 'v2'

        action='baseline_anomaly'
          process_category : e.g. 'PCB_Assembly'
          proposed_moq     : int (optional)
          proposed_price   : float (optional)
          threshold        : float deviation fraction (default 0.25)

        action='list_columns'
          table : 'suppliers' | 'sessions_bom' | 'audit_logs'

    case_dir : str, optional
        Any case directory path; used to locate supply_chain.db.

    Returns
    -------
    JSON string with key 'status' and action-specific result keys.
    """
    return query_supply_chain_history_tool(payload_json, case_dir)


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
