# SupplyChain-Agent Gap & PRD Fix Plan

## Overview

Four functional bugs were identified by reviewing the PRD against the hardware
development workflow (EVT→DVT→PVT→MP) and the live codebase:

| ID  | Bug | Severity |
|-----|-----|----------|
| F-1 | RFQ packages are written even when design-critical gaps are open, with no DRAFT marker | 🔴 |
| F-2 | Two types of gaps (design-parameter missing vs phrase-unmatched) are mixed together in the cover letter | 🔴 |
| F-3 | Component-level MOQ risk is not checked; BOM has no MOQ column; PRD does not declare this omission | 🔴 |
| F-4 | report.html and PRD overstate the traceability claim ("locked BOM", "oral quotes untraceable") | 🟠 |

**Not in scope** (confirmed take-tradeoffs, no code change needed):
- Budget ceiling 50 CNY is intentionally not a supplier filter (PRD §3.3 explicit)
- Certificate verification reads supplier's own text (PRD §4.3 explicit)
- No ECN version tracking (PRD §1.3 Not Done)
- No combined multi-process RFQ package (PRD design intent)
- No email send or inbound-quote handling (PRD §1.3 Not Done)

**Constraint**: `expected.json` is frozen. No change may alter the six supplier
verdicts or the rfq_recipients. All fixes are display/metadata only.

---

## Sub-task 1 — Distinguish two gap types in cover letter (F-2)

**Status**: [x] done

### Intent

`questions_for()` in `src/draft_rfq.py` currently mixes two conceptually
different gap types into a single flat list:
1. **Design-gap** — hardcoded in `GAP_QUESTIONS` dict: material, wall
   thickness, draft angle, tolerance, PCB layers. These represent parameters
   that a DVT design has not yet produced. Sending an RFQ while these are open
   is premature.
2. **Phrase-gap** — `phrase_result["gaps"]`: sentences from requirements.pdf
   that the glossary could not match. These only mean the glossary needs
   expanding; they do not block a valid RFQ.

Mixing them hides which gaps are truly blocking and which are cosmetic.

### Expected Outcomes

- Cover letter `01_cover.txt` Confirmation questions section shows
  `[DESIGN-GAP]` prefix for design parameters and `[PHRASE-GAP]` prefix for
  unmatched phrases.
- `normalize_process_tool` return value unchanged structurally (matches/gaps
  keys stay); no change to expected.json.
- All 11 filenames in FILENAMES list unchanged.

### Todo List

- [ ] In `src/draft_rfq.py` `questions_for()`: prefix each line from
  `GAP_QUESTIONS` with `[DESIGN-GAP] ` and each line from
  `phrase_result["gaps"]` with `[PHRASE-GAP] `.
- [ ] Verify the test case: run `draft_rfq` on `cases/esp32_desktop_robot` and
  confirm `01_cover.txt` shows the two prefixes under Confirmation questions.
- [ ] Confirm `expected.json` supplier verdicts are unchanged (run
  `filter_suppliers_tool` and compare).

### Relevant Context

- `src/draft_rfq.py` lines 229–252 — `questions_for()` function
- `src/draft_rfq.py` lines 297–322 — `cover_body()` assembles the cover file
- `src/draft_rfq.py` lines 33–39 — `GAP_QUESTIONS` dict (design-parameter gaps)
- `src/normalize_process.py` lines 81–100 — `normalize_phrases()` returns
  `{"matches": [...], "gaps": [...]}`; gaps here are phrase-gaps

---

## Sub-task 2 — DRAFT marker when design gaps are open (F-1)

**Status**: [x] done

### Intent

`draft_rfq()` writes a complete 11-file package regardless of whether any
design-critical (DESIGN-GAP) parameters are still empty. A downstream user
or evaluator receives what looks like a sendable inquiry package but it
contains `Value: empty` for Material, Wall thickness, and Draft angle — fields
that every injection mold shop requires before quoting.

The fix adds a single `[DRAFT]` banner line at the top of `01_cover.txt` when
any design-gap questions exist, making the draft status unmistakeable.
It also surfaces a `has_open_gaps` boolean in the MCP tool return JSON so that
`report.html` (and any future orchestration layer) can act on it.

### Expected Outcomes

- When `GAP_QUESTIONS` contributes any lines to the cover, `01_cover.txt` first
  line is:
  `[DRAFT: design parameters unconfirmed — confirm before sending]`
- When all design gaps are resolved, the DRAFT line does not appear.
- `draft_rfq_tool` JSON now includes `"has_open_gaps": true` (or `false`).
- File count (11), filenames, and supplier verdicts are unchanged.
- `report.html` "What this version does not do" section gains one sentence
  noting that `has_open_gaps: true` means the pack is a draft.

### Todo List

- [ ] In `src/draft_rfq.py` `cover_body()`: add a `has_design_gaps: bool`
  parameter; when `True`, prepend the `[DRAFT: ...]` line before the
  `"RFQ summary"` line.
- [ ] In `src/draft_rfq.py` `draft_rfq()`: compute `has_design_gaps` as
  `bool(any line from GAP_QUESTIONS)` per process, pass to `cover_body()`,
  and include it in the `written[folder_name]` dict.
- [ ] In `src/supplychain/tools/draft_rfq.py` `draft_rfq_tool()`: read
  `has_design_gaps` from `written` and surface it in the returned JSON under
  each package and as a top-level `has_open_gaps` boolean.
- [ ] In `src/report.py` `render_report()`: in the "What this version does not
  do" paragraph, add: "A pack whose cover begins with [DRAFT] contains open
  design parameters. A person confirms those values before the pack is sent."
- [ ] Verify: run full pipeline, check `01_cover.txt` first line, check MCP
  tool JSON for `has_open_gaps`.

### Relevant Context

- Sub-task 1 must complete first (prefix labels make it unambiguous which
  questions are design gaps).
- `src/draft_rfq.py` lines 297–322 — `cover_body()` to modify
- `src/draft_rfq.py` lines 499–576 — `draft_rfq()` main loop
- `src/supplychain/tools/draft_rfq.py` lines 39–68 — `draft_rfq_tool()`
- `src/report.py` lines 438–446 — "What this version does not do" paragraph

---

## Sub-task 3 — PRD and report.html wording corrections (F-3 declaration + F-4)

**Status**: [x] done

### Intent

Two wording problems overstate the tool's capabilities to evaluators:

**F-3 (declaration)**: The BOM has no component-level MOQ column.
`filter_suppliers` only checks factory MOQ. For a 500-unit batch, component
MOQ risk (e.g. ESP32-S3R8 MOQ often 2000+) is the real procurement blocker.
The PRD never mentions this gap. It needs a Not Done entry so evaluators
understand the scope honestly.

**F-4 (overstatement)**: Two specific phrases mislead:
1. `report.html` Problem section: *"a locked electronic BOM"* — "locked"
   implies frozen PBOM, but the tool is designed for the pre-DVT working BOM.
2. PRD §1.1 pain point: *"工厂口头报价无法追溯"* — the tool only traces
   outbound inquiries, not inbound quotes. The claim is partially true but
   stated without the qualifier.

### Expected Outcomes

- `SupplyChain-Agent-PRD-V3.md` §1.3 Not Done list gains one bullet:
  "元器件层级 MOQ 校验（BOM 行无 MOQ 字段；首批小批量的芯片 MOQ 风险须工程师自查）"
- `SupplyChain-Agent-PRD-V3.md` §1.1 痛点量化 entry for oral-quote traceability
  is qualified with: "（本工具追踪我方发出的询价；工厂回传报价需人工录入）"
- `src/report.py` Problem paragraph: `"a locked electronic BOM"` →
  `"a working electronic BOM"`.
- `src/report.py` "What this version does not do" paragraph gains one sentence:
  "Component-level MOQ is not checked. Each line in the BOM has no MOQ field;
   a person verifies that each part is available at the required quantity."

### Todo List

- [ ] Edit `SupplyChain-Agent-PRD-V3.md` §1.3 Not Done: add component MOQ
  bullet.
- [ ] Edit `SupplyChain-Agent-PRD-V3.md` §1.1 pain-point bullet for oral-quote
  traceability: add qualifier in parentheses.
- [ ] Edit `src/report.py` line ~368: change `"a locked electronic BOM"` to
  `"a working electronic BOM"`.
- [ ] Edit `src/report.py` "What this version does not do" paragraph (~line 440):
  append component-MOQ sentence.
- [ ] Verify: render report.html, confirm new sentence appears; grep PRD for
  updated bullets.

### Relevant Context

- `SupplyChain-Agent-PRD-V3.md` lines 63–72 — §1.3 Not Done list
- `SupplyChain-Agent-PRD-V3.md` lines 49–52 — §1.1 痛点量化 list
- `src/report.py` lines 366–374 — Problem paragraph (contains "locked electronic BOM")
- `src/report.py` lines 438–446 — "What this version does not do" paragraph
