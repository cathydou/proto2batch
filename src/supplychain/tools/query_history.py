"""
query_history — MCP tool: query_supply_chain_history

Exposes a read-only, Pydantic-constrained SQL query interface over the three
tables in supply_chain.db, plus two domain-specific analytics helpers:
  diff_bom_versions        — cross-version BOM line diff
  check_baseline_anomaly   — flag MOQ or price deviations vs historical average

The tool accepts a JSON payload whose 'action' field routes to one of:
  "query"            — execute a QueryRequest against one allowed table
  "diff_bom"         — compare two stored BOM versions
  "baseline_anomaly" — aggregate historical baselines and flag anomalies
  "list_columns"     — return the allowed columns for a given table

No free-form SQL is accepted.  Write operations are not possible.
"""

import json
from pathlib import Path

from case_questions import project_root
from db_manager import (
    check_baseline_anomaly,
    diff_bom_versions,
    ensure_db,
    open_connection,
)
from query_schema import (
    AllowedTable,
    ColumnFilter,
    Operator,
    QueryRequest,
    build_query,
    columns_for_table,
)

from pydantic import ValidationError


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _resolve_root(case_dir: str | None) -> Path:
    """
    Return the project root path.

    When case_dir is provided it is used to locate the root via project_root().
    If that path does not contain policy.yaml (the root sentinel), or if the
    path does not exist, the root is derived from this file's location instead
    (src/supplychain/tools/ -> three levels up).
    """
    fallback = Path(__file__).resolve().parents[3]
    if not case_dir:
        return fallback
    try:
        candidate = Path(project_root(Path(case_dir)))
        if (candidate / "policy.yaml").exists():
            return candidate
    except Exception:
        pass
    return fallback


def _execute_query(root: Path, payload: dict) -> dict:
    """
    Validate a QueryRequest from the payload dict and execute it.

    Payload keys mirror QueryRequest fields:
      table, columns, filters, order_by, order_desc, limit
    """
    # Build filters list from raw dicts.
    raw_filters = payload.get("filters") or []
    filters = []
    for f in raw_filters:
        try:
            filters.append(ColumnFilter(
                column=f["column"],
                operator=Operator(f["operator"]),
                value=f["value"],
            ))
        except (KeyError, ValueError) as exc:
            return {
                "status": "error",
                "message": f"Invalid filter: {exc}",
            }

    try:
        request = QueryRequest(
            table=AllowedTable(payload["table"]),
            columns=payload.get("columns") or [],
            filters=filters,
            order_by=payload.get("order_by"),
            order_desc=bool(payload.get("order_desc", False)),
            limit=int(payload.get("limit", QueryRequest.model_fields["limit"].default)),
        )
    except (ValidationError, ValueError, KeyError) as exc:
        return {
            "status": "error",
            "message": str(exc),
        }

    sql, params = build_query(request)

    ensure_db(root)
    conn = open_connection(root)
    try:
        rows = conn.execute(sql, params).fetchall()
    except Exception as exc:
        conn.close()
        return {"status": "error", "message": str(exc)}
    conn.close()

    return {
        "status": "ok",
        "table": request.table.value,
        "row_count": len(rows),
        "rows": [dict(row) for row in rows],
    }


# ---------------------------------------------------------------------------
# Public tool entry point
# ---------------------------------------------------------------------------

def query_supply_chain_history_tool(payload_json: str, case_dir: str = "") -> str:
    """
    Parameters
    ----------
    payload_json : str
        JSON object with key 'action' and action-specific fields (see below).
    case_dir : str, optional
        Path to any case directory within the project; used to locate the
        project root and supply_chain.db.  Omit when querying from the root.

    Action: "query"
    ---------------
    Execute a constrained SELECT against one allowed table.
      table      : one of "suppliers", "sessions_bom", "audit_logs"  (required)
      columns    : list of column names to SELECT; omit for SELECT *
      filters    : list of {column, operator, value} objects
                   operator must be one of: "=", "!=", ">", "<", ">=", "<=", "LIKE"
      order_by   : column name
      order_desc : bool (default false)
      limit      : integer 1–500 (default 500)

    Action: "diff_bom"
    ------------------
    Compare two stored BOM versions for a case_dir.
      case_dir       : str  (required)
      base_version   : str  e.g. "v1"
      target_version : str  e.g. "v2"

    Action: "baseline_anomaly"
    --------------------------
    Aggregate historical supplier data and flag deviations.
      process_category : str    (required)
      proposed_moq     : int    (optional)
      proposed_price   : float  (optional)
      threshold        : float  deviation fraction, default 0.25

    Action: "list_columns"
    ----------------------
    Return allowed columns for one table.
      table : one of "suppliers", "sessions_bom", "audit_logs"

    Returns
    -------
    JSON string with keys:
      status   "ok" | "needs_human" | "insufficient_baseline" |
               "not_found" | "insufficient_versions" | "error"
      ...      action-specific keys
    """
    try:
        payload = json.loads(payload_json)
    except (json.JSONDecodeError, TypeError) as exc:
        return json.dumps(
            {"status": "error", "message": f"payload_json is not valid JSON: {exc}"},
            ensure_ascii=False,
        )

    action = payload.get("action")
    if not action:
        return json.dumps(
            {"status": "error", "message": "payload_json must contain 'action'."},
            ensure_ascii=False,
        )

    resolved_case_dir = payload.get("case_dir") or (case_dir if case_dir else None)
    root = _resolve_root(resolved_case_dir)

    # Route by action.
    if action == "query":
        result = _execute_query(root, payload)

    elif action == "diff_bom":
        cd = payload.get("case_dir")
        if not cd:
            result = {
                "status": "error",
                "message": "'diff_bom' requires 'case_dir' in the payload.",
            }
        else:
            base = payload.get("base_version", "v1")
            tgt  = payload.get("target_version", "v2")
            ensure_db(root)
            result = diff_bom_versions(root, cd, base, tgt)

    elif action == "baseline_anomaly":
        cat = payload.get("process_category")
        if not cat:
            result = {
                "status": "error",
                "message": "'baseline_anomaly' requires 'process_category' in the payload.",
            }
        else:
            moq   = payload.get("proposed_moq")
            price = payload.get("proposed_price")
            thr   = float(payload.get("threshold", 0.25))
            ensure_db(root)
            result = check_baseline_anomaly(
                root,
                cat,
                proposed_moq=int(moq) if moq is not None else None,
                proposed_price=float(price) if price is not None else None,
                threshold=thr,
            )

    elif action == "list_columns":
        raw_table = payload.get("table")
        if not raw_table:
            result = {
                "status": "error",
                "message": "'list_columns' requires 'table' in the payload.",
            }
        else:
            try:
                tbl = AllowedTable(raw_table)
                result = {
                    "status": "ok",
                    "table": tbl.value,
                    "columns": columns_for_table(tbl),
                }
            except ValueError:
                allowed = [t.value for t in AllowedTable]
                result = {
                    "status": "error",
                    "message": (
                        f"Unknown table '{raw_table}'. "
                        f"Allowed tables: {allowed}"
                    ),
                }

    else:
        allowed_actions = ["query", "diff_bom", "baseline_anomaly", "list_columns"]
        result = {
            "status": "error",
            "message": (
                f"Unknown action '{action}'. "
                f"Allowed actions: {allowed_actions}"
            ),
        }

    return json.dumps(result, ensure_ascii=False, indent=2)
