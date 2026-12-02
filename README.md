# Proto2Batch

Universal BOM-to-RFQ agent for hardware pilot runs. An early hardware team drops in an electronic-product BOM and a one-page requirements file. Proto2Batch writes factory-quotable inquiry packs and does not send them.

This repository is the Proto2Batch entry for the IBM AI Builders Challenge.

## What it does

Unstructured reading and deterministic engineering stay apart.

Docling reads `requirements.pdf` into text. Python then does the work a quote depends on: finished-unit count, purchase quantity, process split, glossary match, and supplier screening. The model does not invent a hardness, a price, a model number, a third quantity, or a missing minimum order.

When a quote-blocking field is empty, `parse_bom` returns `needs_human` and a `questions` list. The person answers in order. Each answer is repeated and confirmed, then written to the file named in that question. A missing key is still unanswered. An empty string is the choice to leave that item blank. The four writing tools run again only after those files are saved.

`AGENTS.md` is the instruction file for an MCP client. It states the tool order, the answer files, and the rule that a rejected supplier is not added back.

## Architecture

```text
requirements.pdf  -- Docling --> text
bom.csv           -- Python  --> purchase qty, questions, process split
glossary.yaml     -- Python  --> ready requirements, or a gap left empty
policy.yaml       -- Python  --> certification and minimum-order rules
suppliers.json    -- seed  --> supply_chain.db
                                      |
                                      +-- filter_suppliers writes audit_logs
                                      +-- query_supply_chain_history reads only
draft_rfq writes out/<case>/ and does not send the files
```

There is no `pyproject.toml`. The import root is `src/`. There is no large-model API key in this repository. The MCP client, if you use one, brings its own model.

## Five MCP tools

The server is `python -m supplychain.server`. It registers these tools:

| Tool | Role |
| --- | --- |
| `parse_bom` | Read the BOM and the finished-unit count. Return `needs_human` and `questions` when two counts conflict, a model is unspecified, a unit is not per piece, a design field is empty, or a requirements sentence matches no glossary entry. Purchase quantity is omitted until the count and the unit rule are known. |
| `normalize_process` | Map colloquial sentences from the requirements page onto `glossary.yaml`. A `ready` entry can be copied into an inquiry. `SPI-FINISH` stays unselected until a person chooses a surface grade. An unmatched sentence is a gap with value `null`. It is not rewritten. |
| `filter_suppliers` | Screen the catalog by process, certification, and minimum order. Records are loaded from `supply_chain.db`. Every decision is written to `audit_logs`. Price does not accept or reject a supplier. If `parse_bom` is not `pass`, this tool returns the questions and does not screen. |
| `draft_rfq` | Write one inquiry pack for each kind of work on the BOM: bare board, SMT assembly fee, purchased parts, and injection. A missing process writes no empty pack. The SMT quote asks only for the assembly fee. The part list on that pack is a reference sheet and is not priced. The component pack asks for part unit prices. Unit price, processing fee, lead time, and minimum order stay blank for the factory. Recipients for the letters are read from `suppliers.json`. The tool does not send the files. |
| `query_supply_chain_history` | Read-only lookup over `supply_chain.db`. It is not part of the writing sequence. |

`query_supply_chain_history` accepts a JSON object with an `action` field. No free-form SQL is accepted, and nothing is written.

- `query` runs a parameterised `SELECT` against `suppliers`, `sessions_bom`, or `audit_logs`. Column names and operators come from Pydantic enums in `src/query_schema.py`. `LIMIT` is capped at 500.
- `diff_bom` compares two stored BOM versions for one case directory.
- `baseline_anomaly` compares a proposed MOQ or unit price with the historical average for a process category and returns `needs_human` when the proposal is more than 25 percent above that average.
- `list_columns` returns the allowed column names for one table.

### SQLite

`supply_chain.db` is created at the repository root on first use. It is local output and is gitignored. `suppliers.json` remains the catalog source. `ensure_db` creates three tables and seeds suppliers that are not already present:

- `suppliers` holds the catalog.
- `sessions_bom` holds one row per parse or clarification run, including the BOM lines and pipeline status.
- `audit_logs` holds one row per supplier screening decision, with the rule code.

## Run it

Install once from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Docling reads the requirements PDF. The first run can download its layout models. That download is not an API key for this project.

### MCP server

Any MCP client can launch the server over stdio. No model key is set in this repository. Point `PYTHONPATH` at `src/` and use the Python from the virtual environment you just created.

`mcp.json`:

```json
{
  "mcpServers": {
    "proto2batch": {
      "command": "/absolute/path/to/Proto2Batch/.venv/bin/python",
      "args": ["-m", "supplychain.server"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/Proto2Batch/src"
      }
    }
  }
}
```

The same shape works for IBM Bob, Claude Desktop, and Cursor. Replace both absolute paths. Do not put a bearer token or a model API key in this file.

Give the client `AGENTS.md`, or open this repository so the client reads it. The working instruction is short: run `cases/esp32_desktop_robot`, call `parse_bom`, `normalize_process`, `filter_suppliers`, then `draft_rfq`, and stop to ask when a tool returns `needs_human`.

### Command line

The command-line runner calls the four writing tools in order. It does not call `query_supply_chain_history`. If `parse_bom` returns `needs_human`, the run stops and writes no inquiry.

```bash
PYTHONPATH=src python -m supplychain run cases/esp32_desktop_robot
```

Output goes to `out/esp32_desktop_robot/`: `trace.json`, `report.html`, and one directory per pack that the BOM actually contains.

## Verification case

`cases/esp32_desktop_robot` is a 500-unit ESP32 desktop robot. `bom.csv` has 59 component rows. The requirements page states the same finished-unit count, so the batch question is not asked unless the two counts differ. `firmware.yaml` names the chip. `batch_choice.yaml` is used only when the person must choose between two counts, or when neither document states a count.

Shared inputs live at the repository root:

| Path | Role |
| --- | --- |
| `policy.yaml` | Certification list, maximum MOQ, and commercial terms. The agent does not edit these rules. |
| `glossary.yaml` | Process phrases. An unmatched sentence stays empty until a person answers. |
| `suppliers.json` | Catalog source. Screening reads the SQLite copy seeded from this file. |
| `AGENTS.md` | Tool order and answer-file rules for the MCP client. |
| `src/supplychain/server.py` | MCP server entry. |
| `src/supplychain/__main__.py` | CLI entry: `python -m supplychain run <case_dir>`. |
| `src/query_schema.py` | Pydantic enums for the read-only query tool. |
| `src/db_manager.py` | SQLite schema, supplier seed, session rows, and audit rows. |

A second product is a second directory under `cases/`. Its answers and its `out/<case-name>/` directory stay separate. Running the same case again overwrites that case's inquiry files.

The program writes the inquiry files and stops. It does not email them, and it does not turn a quote into a purchase order.
