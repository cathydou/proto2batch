"""
db_manager — SQLite persistence and screening layer for SupplyChain-Agent.

Three tables:
  suppliers     Catalog seeded from suppliers.json.  Read by filter_suppliers.
  sessions_bom  One row per parse_bom / clarification run.  Resumable sessions.
  audit_logs    One row per supplier screening decision made by filter_suppliers.

The database file is supply_chain.db at the project root (the same directory
that contains suppliers.json and policy.yaml).

All public functions accept a root path so callers that live in src/ can pass
project_root() without the caller needing to know where the DB lives.
"""

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DB_FILENAME = "supply_chain.db"

# Rule codes from filter_suppliers.py mapped to human-readable audit codes.
RULE_TO_REJECTION_REASON = {
    "R1": "MOQ_EXCEEDED",
    "R2": "CERT_EXPIRED",
    "R5": "PROCESS_MISMATCH",
    "R6": "MOQ_EXCEEDED",
}


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _db_path(root: Path) -> Path:
    return Path(root) / DB_FILENAME


def open_connection(root: Path) -> sqlite3.Connection:
    """Return an open connection with WAL mode and row_factory set."""
    conn = sqlite3.connect(str(_db_path(root)))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# ---------------------------------------------------------------------------
# Schema creation
# ---------------------------------------------------------------------------

def init_db(root: Path) -> None:
    """
    Create all three tables if they do not already exist (idempotent).

    sessions_bom schema note
    ------------------------
    session_id       is unique per row (PRIMARY KEY).
    session_group_id is a stable UUID shared across all versions of the same
                     case_dir so that diff_bom_versions can retrieve both v1
                     and v2 as separate rows.  The column is added via
                     ALTER TABLE when upgrading an existing database.
    """
    conn = open_connection(root)
    with conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS suppliers (
                supplier_id          TEXT PRIMARY KEY,
                name                 TEXT NOT NULL,
                category             TEXT NOT NULL,
                is_platform          INTEGER NOT NULL DEFAULT 0,
                channel              TEXT,
                region               TEXT,
                moq                  INTEGER,
                certifications       TEXT NOT NULL DEFAULT '[]',
                cert_expiry_date     TEXT,
                business_type        TEXT NOT NULL DEFAULT '[]',
                tax_invoice          TEXT,
                unit_price_min       REAL,
                unit_price_max       REAL,
                currency             TEXT,
                lead_time_days       INTEGER,
                notes                TEXT,
                status               TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive'))
            );

            CREATE TABLE IF NOT EXISTS sessions_bom (
                session_id           TEXT PRIMARY KEY,
                session_group_id     TEXT NOT NULL DEFAULT '',
                bom_filename         TEXT NOT NULL,
                bom_version          TEXT NOT NULL DEFAULT 'v1',
                case_dir             TEXT NOT NULL,
                batch_qty            INTEGER,
                bom_lines            TEXT NOT NULL DEFAULT '[]',
                processes            TEXT NOT NULL DEFAULT '[]',
                total_line_items     INTEGER,
                gap_categories       TEXT NOT NULL DEFAULT '[]',
                confirmed_answers    TEXT NOT NULL DEFAULT '{}',
                pipeline_status      TEXT NOT NULL DEFAULT 'needs_human'
                    CHECK (pipeline_status IN ('pass', 'needs_human', 'error')),
                created_at           TEXT NOT NULL,
                updated_at           TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id                   INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id           TEXT NOT NULL,
                policy_version       TEXT,
                supplier_id          TEXT NOT NULL,
                category             TEXT,
                screening_outcome    TEXT NOT NULL
                    CHECK (screening_outcome IN ('passed', 'rejected', 'incomplete')),
                rejection_reason     TEXT
                    CHECK (
                        rejection_reason IS NULL OR
                        rejection_reason IN (
                            'PROCESS_MISMATCH',
                            'CERT_EXPIRED',
                            'MOQ_EXCEEDED'
                        )
                    ),
                rule_code            TEXT,
                created_at           TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_sessions_case_dir
                ON sessions_bom (case_dir);

            CREATE INDEX IF NOT EXISTS idx_sessions_group
                ON sessions_bom (session_group_id);

            CREATE INDEX IF NOT EXISTS idx_sessions_case_version
                ON sessions_bom (case_dir, bom_version);

            CREATE INDEX IF NOT EXISTS idx_audit_session
                ON audit_logs (session_id);

            CREATE INDEX IF NOT EXISTS idx_audit_outcome
                ON audit_logs (screening_outcome);
        """)
    conn.close()

    # Idempotent column migration: add session_group_id to existing databases
    # that were created before this column existed.
    conn = open_connection(root)
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions_bom)").fetchall()}
    if "session_group_id" not in existing_cols:
        with conn:
            conn.execute(
                "ALTER TABLE sessions_bom ADD COLUMN session_group_id TEXT NOT NULL DEFAULT ''"
            )
    conn.close()


# ---------------------------------------------------------------------------
# Seed suppliers from suppliers.json (idempotent)
# ---------------------------------------------------------------------------

def seed_suppliers(root: Path) -> int:
    """
    Read suppliers.json and insert every record that is not already present.

    Records already in the table (matched by supplier_id) are left unchanged.
    Returns the count of newly inserted rows.
    """
    suppliers_path = Path(root) / "suppliers.json"
    records = json.loads(suppliers_path.read_text(encoding="utf-8"))
    conn = open_connection(root)
    inserted = 0
    with conn:
        for record in records:
            existing = conn.execute(
                "SELECT 1 FROM suppliers WHERE supplier_id = ?",
                (record["supplier_id"],),
            ).fetchone()
            if existing is not None:
                continue
            conn.execute(
                """
                INSERT INTO suppliers (
                    supplier_id, name, category, is_platform, channel, region,
                    moq, certifications, cert_expiry_date, business_type,
                    tax_invoice, unit_price_min, unit_price_max, currency,
                    lead_time_days, notes, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["supplier_id"],
                    record["name"],
                    record["category"],
                    1 if record.get("is_platform") else 0,
                    record.get("channel"),
                    record.get("region"),
                    record.get("moq"),
                    json.dumps(record.get("certifications") or [], ensure_ascii=False),
                    None,  # cert_expiry_date — not present in suppliers.json
                    json.dumps(record.get("business_type") or [], ensure_ascii=False),
                    record.get("tax_invoice"),
                    record.get("unit_price_min"),
                    record.get("unit_price_max"),
                    record.get("currency"),
                    record.get("lead_time_days"),
                    record.get("notes"),
                    "active",
                ),
            )
            inserted += 1
    conn.close()
    return inserted


def ensure_db(root: Path) -> None:
    """Create the schema and seed suppliers in one call.  Safe to call repeatedly."""
    init_db(root)
    seed_suppliers(root)


# ---------------------------------------------------------------------------
# Supplier queries
# ---------------------------------------------------------------------------

def _row_to_supplier(row: sqlite3.Row) -> dict:
    """Convert a suppliers table row back to the same dict shape as suppliers.json."""
    return {
        "supplier_id": row["supplier_id"],
        "name": row["name"],
        "category": row["category"],
        "is_platform": bool(row["is_platform"]),
        "channel": row["channel"],
        "region": row["region"],
        "moq": row["moq"],
        "certifications": json.loads(row["certifications"]),
        "cert_expiry_date": row["cert_expiry_date"],
        "business_type": json.loads(row["business_type"]),
        "tax_invoice": row["tax_invoice"],
        "unit_price_min": row["unit_price_min"],
        "unit_price_max": row["unit_price_max"],
        "currency": row["currency"],
        "lead_time_days": row["lead_time_days"],
        "notes": row["notes"],
        "status": row["status"],
    }


def load_suppliers_from_db(root: Path) -> list[dict]:
    """
    Return all active suppliers from the database.

    The returned dicts match the shape of suppliers.json records so they are
    drop-in compatible with the existing category_bridge and filter_suppliers
    logic.
    """
    conn = open_connection(root)
    rows = conn.execute(
        "SELECT * FROM suppliers WHERE status = 'active' ORDER BY supplier_id"
    ).fetchall()
    conn.close()
    return [_row_to_supplier(row) for row in rows]


def load_active_suppliers_for_category(root: Path, category: str) -> list[dict]:
    """
    Return active suppliers whose category matches the given value.

    Certification validity is enforced at the SQL level: rows where
    cert_expiry_date is not null and is in the past are excluded.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    conn = open_connection(root)
    rows = conn.execute(
        """
        SELECT * FROM suppliers
        WHERE status = 'active'
          AND category = ?
          AND (cert_expiry_date IS NULL OR cert_expiry_date >= ?)
        ORDER BY supplier_id
        """,
        (category, today),
    ).fetchall()
    conn.close()
    return [_row_to_supplier(row) for row in rows]


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _gap_categories_from_questions(questions: list[dict]) -> list[str]:
    """
    Extract the gap category prefix from each question id.

    Question id formats (from case_questions.py):
      batch, chip, layer_count,
      lot:<line_no>, part:<line_no>,
      phrase:<sentence>, process:<name>,
      design:<key>
    """
    seen = []
    for q in questions:
        qid = q.get("id") or ""
        category = qid.split(":")[0] if ":" in qid else qid
        if category and category not in seen:
            seen.append(category)
    return seen


def upsert_session(
    root: Path,
    case_dir: str,
    bom_filename: str,
    bom_result: dict,
) -> str:
    """
    Insert a new sessions_bom row for each pipeline run on the same case_dir.

    Every row gets a unique session_id (PRIMARY KEY) so that all BOM versions
    are individually retrievable by diff_bom_versions.  The session_group_id
    is a stable UUID shared across all versions of the same case_dir so callers
    can correlate runs.

    Returns the session_id of the newly inserted row.
    """
    case_dir = str(Path(case_dir).resolve())
    conn = open_connection(root)
    now = _now_iso()

    # Look up the latest existing row to determine the next version number
    # and to retrieve the stable session_group_id.
    latest = conn.execute(
        """
        SELECT session_group_id, bom_version
        FROM sessions_bom
        WHERE case_dir = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (case_dir,),
    ).fetchone()

    questions = bom_result.get("questions") or []
    gap_cats = _gap_categories_from_questions(questions)

    if latest is None:
        session_group_id = str(uuid.uuid4())
        bom_version = "v1"
    else:
        session_group_id = latest["session_group_id"] or str(uuid.uuid4())
        old_ver = latest["bom_version"]
        try:
            ver_num = int(old_ver.lstrip("v")) + 1
        except ValueError:
            ver_num = 2
        bom_version = f"v{ver_num}"

    # Always insert a new row so every version is independently queryable.
    session_id = str(uuid.uuid4())
    with conn:
        conn.execute(
            """
            INSERT INTO sessions_bom (
                session_id, session_group_id, bom_filename, bom_version, case_dir,
                batch_qty, bom_lines, processes, total_line_items,
                gap_categories, confirmed_answers, pipeline_status,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                session_group_id,
                bom_filename,
                bom_version,
                case_dir,
                bom_result.get("batch_qty"),
                json.dumps(bom_result.get("lines") or [], ensure_ascii=False),
                json.dumps(bom_result.get("processes") or [], ensure_ascii=False),
                bom_result.get("total_line_items"),
                json.dumps(gap_cats, ensure_ascii=False),
                json.dumps({}, ensure_ascii=False),
                bom_result.get("status", "needs_human"),
                now,
                now,
            ),
        )

    conn.close()
    return session_id


def update_session_answers(root: Path, session_id: str, answers: dict) -> None:
    """Merge new confirmed answers into the session row."""
    conn = open_connection(root)
    existing_row = conn.execute(
        "SELECT confirmed_answers FROM sessions_bom WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    if existing_row is None:
        conn.close()
        return
    current = json.loads(existing_row["confirmed_answers"])
    current.update(answers)
    with conn:
        conn.execute(
            "UPDATE sessions_bom SET confirmed_answers = ?, updated_at = ? WHERE session_id = ?",
            (json.dumps(current, ensure_ascii=False), _now_iso(), session_id),
        )
    conn.close()


def load_session(root: Path, case_dir: str) -> dict | None:
    """Return the most recent session row for a case_dir, or None if not found."""
    case_dir = str(Path(case_dir).resolve())
    conn = open_connection(root)
    row = conn.execute(
        """
        SELECT * FROM sessions_bom
        WHERE case_dir = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (case_dir,),
    ).fetchone()
    conn.close()
    if row is None:
        return None
    return dict(row)


# ---------------------------------------------------------------------------
# Audit log writers
# ---------------------------------------------------------------------------

def log_screening_results(
    root: Path,
    session_id: str,
    judged: list[dict],
    policy_version: str | None = None,
) -> None:
    """
    Append one audit_logs row per screened supplier.

    judged is the list produced by judge_category or judge_matched:
      [{"supplier": {...}, "supplier_id": str, "status": str, "rule": str|None}]

    status values:
      "pass"       -> screening_outcome = "passed"
      "reject"     -> screening_outcome = "rejected"
      "incomplete" -> screening_outcome = "incomplete"
    """
    now = _now_iso()
    outcome_map = {
        "pass": "passed",
        "reject": "rejected",
        "incomplete": "incomplete",
    }
    conn = open_connection(root)
    with conn:
        for item in judged:
            supplier = item.get("supplier") or {}
            supplier_id = item.get("supplier_id") or supplier.get("supplier_id", "")
            category = supplier.get("category")
            raw_status = item.get("status", "")
            outcome = outcome_map.get(raw_status, "incomplete")
            rule = item.get("rule")
            rejection_reason = RULE_TO_REJECTION_REASON.get(rule) if rule else None
            conn.execute(
                """
                INSERT INTO audit_logs (
                    session_id, policy_version, supplier_id, category,
                    screening_outcome, rejection_reason, rule_code, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    policy_version,
                    supplier_id,
                    category,
                    outcome,
                    rejection_reason,
                    rule,
                    now,
                ),
            )
    conn.close()


# ---------------------------------------------------------------------------
# Aggregation / monitoring helpers
# ---------------------------------------------------------------------------

def top_gap_categories(root: Path, limit: int = 20) -> list[dict]:
    """
    Return gap categories ranked by how often they triggered human-in-the-loop
    questions, across all sessions_bom rows.

    Each element in the returned list:
      {"gap_category": str, "session_count": int}

    gap_categories is stored as a JSON array; this query unnests it with a
    JSON each table-valued function (available in SQLite 3.38+).
    For compatibility with older SQLite builds the unnesting is done in Python.
    """
    conn = open_connection(root)
    rows = conn.execute(
        "SELECT gap_categories FROM sessions_bom WHERE gap_categories != '[]'"
    ).fetchall()
    conn.close()

    counts: dict[str, int] = {}
    for row in rows:
        cats = json.loads(row["gap_categories"])
        for cat in cats:
            counts[cat] = counts.get(cat, 0) + 1

    ranked = sorted(counts.items(), key=lambda pair: pair[1], reverse=True)
    return [
        {"gap_category": cat, "session_count": cnt}
        for cat, cnt in ranked[:limit]
    ]


def rejection_reason_distribution(root: Path) -> list[dict]:
    """
    Return the count of each rejection_reason code across all audit_logs rows.

    Each element:
      {"rejection_reason": str, "count": int}

    Rows with no rejection_reason (passed or incomplete suppliers) are excluded.
    """
    conn = open_connection(root)
    rows = conn.execute(
        """
        SELECT rejection_reason, COUNT(*) AS cnt
        FROM audit_logs
        WHERE rejection_reason IS NOT NULL
        GROUP BY rejection_reason
        ORDER BY cnt DESC
        """
    ).fetchall()
    conn.close()
    return [{"rejection_reason": row["rejection_reason"], "count": row["cnt"]} for row in rows]


def session_summary(root: Path, case_dir: str) -> dict | None:
    """
    Return a combined view of the latest session and its audit counts.

    Returns None when no session exists for the given case_dir.
    """
    session = load_session(root, case_dir)
    if session is None:
        return None

    sid = session["session_id"]
    conn = open_connection(root)
    counts = conn.execute(
        """
        SELECT screening_outcome, COUNT(*) AS cnt
        FROM audit_logs
        WHERE session_id = ?
        GROUP BY screening_outcome
        """,
        (sid,),
    ).fetchall()
    conn.close()

    outcome_counts = {row["screening_outcome"]: row["cnt"] for row in counts}
    return {
        "session_id": sid,
        "case_dir": session["case_dir"],
        "bom_version": session["bom_version"],
        "pipeline_status": session["pipeline_status"],
        "batch_qty": session["batch_qty"],
        "gap_categories": json.loads(session["gap_categories"]),
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "audit_passed": outcome_counts.get("passed", 0),
        "audit_rejected": outcome_counts.get("rejected", 0),
        "audit_incomplete": outcome_counts.get("incomplete", 0),
    }


# ---------------------------------------------------------------------------
# BOM version diff
# ---------------------------------------------------------------------------

def diff_bom_versions(
    root: Path,
    case_dir: str,
    base_version: str,
    target_version: str,
) -> dict:
    """
    Compare two stored BOM snapshots for the same case_dir.

    base_version and target_version are bom_version strings (e.g. 'v1', 'v2').
    The comparison is performed entirely in Python over the JSON arrays stored
    in bom_lines; there is no second table of line-item rows so set arithmetic
    is done after deserialising both snapshots.

    Returns a dict with keys:
      status          "ok" | "not_found" | "insufficient_versions"
      base_version    str
      target_version  str
      added           list[dict]  — lines present in target but absent from base
      removed         list[dict]  — lines present in base but absent from target
      changed         list[dict]  — lines present in both with different fields
      unchanged_count int         — lines identical in both versions
    """
    case_dir = str(Path(case_dir).resolve())
    conn = open_connection(root)
    rows = conn.execute(
        """
        SELECT bom_version, bom_lines
        FROM sessions_bom
        WHERE case_dir = ?
          AND bom_version IN (?, ?)
        """,
        (case_dir, base_version, target_version),
    ).fetchall()
    conn.close()

    by_version = {row["bom_version"]: json.loads(row["bom_lines"]) for row in rows}

    if not by_version:
        return {
            "status": "not_found",
            "base_version": base_version,
            "target_version": target_version,
            "message": f"No session found for case_dir '{case_dir}'.",
        }

    missing = [v for v in (base_version, target_version) if v not in by_version]
    if missing:
        return {
            "status": "insufficient_versions",
            "base_version": base_version,
            "target_version": target_version,
            "message": (
                f"Version(s) {missing} not found for case_dir '{case_dir}'. "
                f"Available: {sorted(by_version)}."
            ),
        }

    base_lines   = by_version[base_version]
    target_lines = by_version[target_version]

    # Index by line_no for set comparisons.
    base_by_no   = {str(item.get("line_no", "")): item for item in base_lines}
    target_by_no = {str(item.get("line_no", "")): item for item in target_lines}

    base_nos   = set(base_by_no)
    target_nos = set(target_by_no)

    added   = [target_by_no[n] for n in sorted(target_nos - base_nos)]
    removed = [base_by_no[n]   for n in sorted(base_nos - target_nos)]

    changed         = []
    unchanged_count = 0
    for no in sorted(base_nos & target_nos):
        b = base_by_no[no]
        t = target_by_no[no]
        diffs = {}
        all_keys = set(b) | set(t)
        for key in all_keys:
            bval = b.get(key)
            tval = t.get(key)
            if bval != tval:
                diffs[key] = {"base": bval, "target": tval}
        if diffs:
            changed.append({"line_no": no, "changes": diffs})
        else:
            unchanged_count += 1

    return {
        "status": "ok",
        "base_version": base_version,
        "target_version": target_version,
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged_count": unchanged_count,
    }


# ---------------------------------------------------------------------------
# Baseline anomaly check
# ---------------------------------------------------------------------------

# Default deviation threshold (fraction).  25% above average triggers a warning.
_DEFAULT_THRESHOLD = 0.25


def check_baseline_anomaly(
    root: Path,
    process_category: str,
    proposed_moq: int | None = None,
    proposed_price: float | None = None,
    threshold: float = _DEFAULT_THRESHOLD,
) -> dict:
    """
    Aggregate historical supplier baselines for a process category and flag
    deviations that exceed the threshold.

    SQL aggregation over the suppliers table yields AVG, MIN, MAX for moq,
    unit_price_min, and unit_price_max for active suppliers in the given
    category.  Audit logs are also scanned for rejection frequency.

    Returns a dict with keys:
      status                "ok" | "needs_human" | "insufficient_baseline"
      process_category      str
      baseline              {supplier_count, avg_moq, min_moq, max_moq,
                             avg_price_min, avg_price_max,
                             rejection_count, rejection_rate}
      proposed_moq          int | null
      proposed_price        float | null
      anomalies             list[str]  — human-readable warning strings
      message               str        — present when status == "insufficient_baseline"
    """
    conn = open_connection(root)

    # Supplier-level aggregation for the category.
    agg = conn.execute(
        """
        SELECT
            COUNT(*)                          AS supplier_count,
            AVG(moq)                          AS avg_moq,
            MIN(moq)                          AS min_moq,
            MAX(moq)                          AS max_moq,
            AVG(unit_price_min)               AS avg_price_min,
            AVG(unit_price_max)               AS avg_price_max
        FROM suppliers
        WHERE status = 'active'
          AND category = ?
          AND moq IS NOT NULL
        """,
        (process_category,),
    ).fetchone()

    # Audit log rejection frequency for this category.
    audit_counts = conn.execute(
        """
        SELECT
            SUM(CASE WHEN screening_outcome = 'rejected' THEN 1 ELSE 0 END) AS rejected,
            COUNT(*) AS total
        FROM audit_logs
        WHERE category = ?
        """,
        (process_category,),
    ).fetchone()
    conn.close()

    supplier_count = agg["supplier_count"] if agg else 0

    if supplier_count == 0:
        return {
            "status": "insufficient_baseline",
            "process_category": process_category,
            "proposed_moq": proposed_moq,
            "proposed_price": proposed_price,
            "baseline": None,
            "anomalies": [],
            "message": (
                f"No active suppliers with recorded MOQ data found for "
                f"category '{process_category}'. "
                "Baseline comparison is not possible."
            ),
        }

    total_audits = audit_counts["total"] if audit_counts else 0
    rejected     = audit_counts["rejected"] if audit_counts else 0
    rejection_rate = (rejected / total_audits) if total_audits > 0 else None

    baseline = {
        "supplier_count": supplier_count,
        "avg_moq":        round(agg["avg_moq"], 2) if agg["avg_moq"] is not None else None,
        "min_moq":        agg["min_moq"],
        "max_moq":        agg["max_moq"],
        "avg_price_min":  round(agg["avg_price_min"], 4) if agg["avg_price_min"] is not None else None,
        "avg_price_max":  round(agg["avg_price_max"], 4) if agg["avg_price_max"] is not None else None,
        "rejection_count": rejected,
        "rejection_rate":  round(rejection_rate, 4) if rejection_rate is not None else None,
    }

    anomalies: list[str] = []

    # MOQ anomaly check.
    if proposed_moq is not None and baseline["avg_moq"] is not None:
        avg_moq = baseline["avg_moq"]
        upper = avg_moq * (1 + threshold)
        if proposed_moq > upper:
            pct = round(((proposed_moq - avg_moq) / avg_moq) * 100, 1)
            anomalies.append(
                f"Proposed MOQ {proposed_moq} is {pct}% above the category "
                f"average {avg_moq} for '{process_category}' "
                f"(threshold {int(threshold * 100)}%)."
            )

    # Price anomaly check against avg_price_min.
    if proposed_price is not None and baseline["avg_price_min"] is not None:
        avg_p = baseline["avg_price_min"]
        upper = avg_p * (1 + threshold)
        if proposed_price > upper:
            pct = round(((proposed_price - avg_p) / avg_p) * 100, 1)
            anomalies.append(
                f"Proposed price {proposed_price} is {pct}% above the category "
                f"average unit_price_min {avg_p} for '{process_category}' "
                f"(threshold {int(threshold * 100)}%)."
            )
    elif proposed_price is not None and baseline["avg_price_min"] is None:
        anomalies.append(
            f"No historical unit price data exists for '{process_category}'. "
            "Price comparison skipped."
        )

    return {
        "status": "needs_human" if anomalies else "ok",
        "process_category": process_category,
        "proposed_moq": proposed_moq,
        "proposed_price": proposed_price,
        "baseline": baseline,
        "anomalies": anomalies,
    }
