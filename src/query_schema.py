"""
query_schema — Pydantic-constrained read-only SQL query layer.

Callers build a QueryRequest from validated enums.  build_query() compiles it
into a parameterised SELECT with a mandatory LIMIT cap so the agent cannot issue
free-form SQL, write statements, or reference columns that do not exist.

Allowed tables: suppliers, sessions_bom, audit_logs.
Column names are drawn exclusively from the schema defined in db_manager.py.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator


# ---------------------------------------------------------------------------
# Table enum
# ---------------------------------------------------------------------------

class AllowedTable(str, Enum):
    suppliers    = "suppliers"
    sessions_bom = "sessions_bom"
    audit_logs   = "audit_logs"


# ---------------------------------------------------------------------------
# Per-table column enums (exact names from db_manager.py CREATE TABLE)
# ---------------------------------------------------------------------------

class SuppliersColumn(str, Enum):
    supplier_id      = "supplier_id"
    name             = "name"
    category         = "category"
    is_platform      = "is_platform"
    channel          = "channel"
    region           = "region"
    moq              = "moq"
    certifications   = "certifications"
    cert_expiry_date = "cert_expiry_date"
    business_type    = "business_type"
    tax_invoice      = "tax_invoice"
    unit_price_min   = "unit_price_min"
    unit_price_max   = "unit_price_max"
    currency         = "currency"
    lead_time_days   = "lead_time_days"
    notes            = "notes"
    status           = "status"


class SessionsBomColumn(str, Enum):
    session_id        = "session_id"
    session_group_id  = "session_group_id"
    bom_filename      = "bom_filename"
    bom_version       = "bom_version"
    case_dir          = "case_dir"
    batch_qty         = "batch_qty"
    bom_lines         = "bom_lines"
    processes         = "processes"
    total_line_items  = "total_line_items"
    gap_categories    = "gap_categories"
    confirmed_answers = "confirmed_answers"
    pipeline_status   = "pipeline_status"
    created_at        = "created_at"
    updated_at        = "updated_at"


class AuditLogsColumn(str, Enum):
    id               = "id"
    session_id       = "session_id"
    policy_version   = "policy_version"
    supplier_id      = "supplier_id"
    category         = "category"
    screening_outcome = "screening_outcome"
    rejection_reason = "rejection_reason"
    rule_code        = "rule_code"
    created_at       = "created_at"


# Union type used for type hints only.
AnyColumn = SuppliersColumn | SessionsBomColumn | AuditLogsColumn

# Map each AllowedTable to its column enum class so callers can enumerate them.
TABLE_COLUMNS: dict[AllowedTable, type[Enum]] = {
    AllowedTable.suppliers:    SuppliersColumn,
    AllowedTable.sessions_bom: SessionsBomColumn,
    AllowedTable.audit_logs:   AuditLogsColumn,
}


# ---------------------------------------------------------------------------
# Operator enum
# ---------------------------------------------------------------------------

class Operator(str, Enum):
    eq   = "="
    neq  = "!="
    gt   = ">"
    lt   = "<"
    gte  = ">="
    lte  = "<="
    like = "LIKE"


# ---------------------------------------------------------------------------
# Filter and query models
# ---------------------------------------------------------------------------

class ColumnFilter(BaseModel):
    """A single WHERE predicate: <column> <operator> <value>."""

    column:   str       # validated against the table's column enum in QueryRequest
    operator: Operator
    value:    Any

    model_config = {"frozen": True}


HARD_LIMIT = 500   # absolute row cap; callers may request fewer


class QueryRequest(BaseModel):
    """
    A fully validated read-only query against one of the three allowed tables.

    Fields
    ------
    table   : one of AllowedTable
    columns : columns to SELECT; empty list means SELECT *
    filters : zero or more WHERE predicates (ANDed together)
    order_by: optional column to ORDER BY
    order_desc: when True, ORDER BY ... DESC
    limit   : row cap, 1–HARD_LIMIT inclusive (default HARD_LIMIT)
    """

    table:      AllowedTable
    columns:    list[str] = Field(default_factory=list)
    filters:    list[ColumnFilter] = Field(default_factory=list)
    order_by:   str | None = None
    order_desc: bool = False
    limit:      int = Field(default=HARD_LIMIT, ge=1, le=HARD_LIMIT)

    model_config = {"frozen": True}

    @model_validator(mode="after")
    def _validate_columns_and_filters(self) -> "QueryRequest":
        col_enum = TABLE_COLUMNS[self.table]
        allowed = {c.value for c in col_enum}

        for col in self.columns:
            if col not in allowed:
                raise ValueError(
                    f"Column '{col}' is not a valid column for table "
                    f"'{self.table.value}'. Allowed: {sorted(allowed)}"
                )

        for f in self.filters:
            if f.column not in allowed:
                raise ValueError(
                    f"Filter column '{f.column}' is not a valid column for "
                    f"table '{self.table.value}'. Allowed: {sorted(allowed)}"
                )

        if self.order_by is not None and self.order_by not in allowed:
            raise ValueError(
                f"order_by column '{self.order_by}' is not a valid column for "
                f"table '{self.table.value}'. Allowed: {sorted(allowed)}"
            )

        return self


# ---------------------------------------------------------------------------
# Query compiler
# ---------------------------------------------------------------------------

def build_query(request: QueryRequest) -> tuple[str, list[Any]]:
    """
    Compile a QueryRequest into a parameterised (sql, params) pair.

    The SQL is always a read-only SELECT with a LIMIT clause.  Column and
    table names are taken from validated enum values so they cannot be
    injected.  Only filter values are bound as parameters.

    Returns
    -------
    (sql_string, params_list)
    """
    table = request.table.value

    # SELECT clause
    if request.columns:
        # Column names are already validated against the enum; safe to interpolate.
        select_clause = ", ".join(request.columns)
    else:
        select_clause = "*"

    sql = f"SELECT {select_clause} FROM {table}"

    params: list[Any] = []

    # WHERE clause
    if request.filters:
        clauses = []
        for f in request.filters:
            clauses.append(f"{f.column} {f.operator.value} ?")
            params.append(f.value)
        sql += " WHERE " + " AND ".join(clauses)

    # ORDER BY clause
    if request.order_by is not None:
        direction = "DESC" if request.order_desc else "ASC"
        sql += f" ORDER BY {request.order_by} {direction}"

    # LIMIT is always present
    sql += f" LIMIT {request.limit}"

    return sql, params


def columns_for_table(table: AllowedTable) -> list[str]:
    """Return the list of valid column names for a given table."""
    return [c.value for c in TABLE_COLUMNS[table]]
