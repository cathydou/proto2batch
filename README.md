# Proto2Batch

**Universal BOM-to-RFQ agent for hardware pilot runs.**

An early hardware team drops in an electronic-product BOM (`bom.csv`) and a one-page requirements file (`requirements.pdf`). Proto2Batch converts them into factory-quotable inquiry packs—with human sign-off on missing specifications and zero parameter guesswork—and stops before sending anything.

> Submitted for the **IBM AI Builders Challenge** (AI for Business).

---

## Core Design Principles

* **Unstructured Reading vs. Deterministic Engineering:** Docling extracts text from `requirements.pdf`. Deterministic Python code handles everything a factory quote depends on: finished-unit count, purchase quantity, process split, glossary mapping, and supplier screening.
* **Zero Parameter Guesswork:** The LLM never invents a material hardness, unit price, part number, third quantity, or missing minimum order quantity (MOQ).
* **Human-in-the-Loop Checkpoints:** When a quote-blocking field is missing or ambiguous, `parse_bom` pauses with `needs_human` and an ordered `questions` list. Answers are confirmed and saved to case YAML files before any RFQ pack is written.
* **Model- & Client-Agnostic (MCP):** There is no hardcoded LLM API key in this repository. Any MCP-compatible client (IBM Bob, Claude Desktop, Cursor) brings its own model and connects over stdio.

---

## Architecture

```text
requirements.pdf  ── Docling ──▶ text
bom.csv           ── Python  ──▶ purchase qty, questions, process split
glossary.yaml     ── Python  ──▶ standardized specs, or null gaps
policy.yaml       ── Python  ──▶ certification & MOQ rules
suppliers.json    ── seed    ──▶ supply_chain.db (SQLite)
                                       │
                                       ├── filter_suppliers ──▶ writes audit_logs
                                       └── query_supply_chain_history (read-only)

draft_rfq ──▶ writes out/<case>/ (never sends emails or POs)
```

---

## Five MCP Tools

The MCP server (`python -m supplychain.server`) registers five tools. `AGENTS.md` defines the tool execution order, answer-file conventions, and the rule that a rejected supplier is never added back.

| Tool | Role |
| :--- | :--- |
| **`parse_bom`** | Reads `bom.csv` and the finished-unit count. Returns `needs_human` and `questions` when counts conflict, a part model is unspecified, a unit is not per-piece, a design field is empty, or a requirement matches no glossary entry. Omits purchase quantities until counts and unit rules are resolved. |
| **`normalize_process`** | Maps colloquial sentences from the requirements page onto `glossary.yaml`. Keeps `SPI-FINISH` unselected until a surface grade is chosen. Leaves unmatched sentences as `null` gaps without rewriting them. |
| **`filter_suppliers`** | Screens suppliers from `supply_chain.db` by process capability, certification, and MOQ (`policy.yaml`). Logs every decision and rule code to `audit_logs`. Price never accepts or rejects a supplier. Skips screening if `parse_bom` is not `pass`. |
| **`draft_rfq`** | Writes one inquiry pack per active process on the BOM: bare PCB, SMT assembly fee, purchased components, and injection molding. Skips absent processes. Leaves unit price, processing fee, lead time, and MOQ blank for factories to quote. Does not send files. |
| **`query_supply_chain_history`** | Read-only lookup over `supply_chain.db` (outside the writing sequence). Accepts a JSON `action` (`query`, `diff_bom`, `baseline_anomaly`, `list_columns`) validated by Pydantic enums in `src/query_schema.py`. Rejects free-form SQL and caps `LIMIT` at 500. |

### SQLite Persistence & Guardrails

`supply_chain.db` is created automatically at the repository root on first run (local output, gitignored). `suppliers.json` remains the source of truth:

* **`suppliers`**: Seeded supplier catalog.
* **`sessions_bom`**: One row per parse or clarification run, storing BOM snapshots and pipeline status.
* **`audit_logs`**: One row per supplier screening decision with the corresponding rule code.

---

## Quick Start

### 1. Installation

Clone the repository and install dependencies into a virtual environment (no `pyproject.toml`; import root is `src/`):

```bash
git clone https://github.com/cathydou/proto2batch.git
cd proto2batch

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

*(Note: On first run, Docling may download its local PDF layout models. No external LLM API key is required.)*

---

### 2. Run as an MCP Server (IBM Bob, Claude Desktop, Cursor)

Add the server configuration to your MCP client (`mcp.json`), replacing both absolute paths with your local directory:

```json
{
  "mcpServers": {
    "proto2batch": {
      "command": "/absolute/path/to/proto2batch/.venv/bin/python",
      "args": ["-m", "supplychain.server"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/proto2batch/src"
      }
    }
  }
}
```

Open this repository in your MCP client so it reads `AGENTS.md`, then prompt:

> *"Run `cases/esp32_desktop_robot`: call `parse_bom`, `normalize_process`, `filter_suppliers`, and `draft_rfq` in order, and pause to ask me whenever a tool returns `needs_human`."*

---

### 3. Run via Command Line (Standalone CLI)

The CLI runner executes the four writing tools sequentially without requiring an LLM client. If `parse_bom` returns `needs_human`, execution halts and writes no inquiry files:

```bash
PYTHONPATH=src python -m supplychain run cases/esp32_desktop_robot
```

Outputs are written to `out/esp32_desktop_robot/`: `trace.json`, `report.html`, and one folder per active RFQ pack.

---

## Verification Case & Repository Layout

`cases/esp32_desktop_robot` is a **500-unit ESP32 desktop robot** pilot case with **59 component rows** in `bom.csv`. Both `bom.csv` and `requirements.pdf` declare 500 units, so batch conflict prompts are skipped unless counts diverge (`cases/esp32_desktop_robot_1000` tests count-conflict interruption).

| Path | Role |
| :--- | :--- |
| `policy.yaml` | Certification requirements, maximum MOQ thresholds, and commercial terms (read-only). |
| `glossary.yaml` | Standardized process phrases; unmatched requirements remain `null` until answered. |
| `suppliers.json` | Source supplier catalog used to seed `supply_chain.db`. |
| `AGENTS.md` | Workflow order, answer-file mapping, and supplier non-reinstatement rules for MCP clients. |
| `src/supplychain/server.py` | MCP stdio server entry point (`python -m supplychain.server`). |
| `src/supplychain/__main__.py` | Standalone CLI entry point (`python -m supplychain run <case_dir>`). |
| `src/query_schema.py` | Pydantic enums and validation rules for read-only SQL queries. |
| `src/db_manager.py` | SQLite table initialization, supplier seeding, session tracking, and audit logging. |

To run a new product, create a new directory under `cases/`. Its clarification answers and `out/<case-name>/` artifacts remain isolated.
