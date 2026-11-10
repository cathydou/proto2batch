"""
SupplyChain-Agent MCP Server — Sprint 1

Registers exactly ONE tool: parse_bom.
Run with:  python -m supplychain.server
"""

import asyncio
import json
from mcp.server.mcpserver import MCPServer
from supplychain.tools.parse_bom import parse_bom

server = MCPServer(
    name="supplychain-agent",
    version="0.1.0",
    description="Supply chain decision agent for early-stage hardware teams. Sprint 1: BOM parsing only.",
)


@server.tool(
    name="parse_bom",
    description=(
        "Parse a case directory containing requirements.pdf and bom.csv. "
        "Cross-checks the batch quantity declared in requirements.pdf against "
        "the quantity referenced in bom.csv notes. "
        "Returns status='pass' when both agree (or BOM has no batch hint), "
        "or status='needs_human' when they conflict — in which case no "
        "procurement calculations should proceed."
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


if __name__ == "__main__":
    asyncio.run(server.run_stdio_async())
