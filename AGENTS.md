# SupplyChain-Agent

Bob calls the four writing tools in order: `parse_bom`, `normalize_process`, `filter_suppliers`, `draft_rfq`. `query_supply_chain_history` is a separate read-only tool. It does not choose an answer and it does not write an inquiry.

The robot folder is one example BOM. The same rules apply to any electronic-product case.

A case holds one BOM file named `bom.csv`, `bom.xlsx`, or `bom.xls`, in any letter case. That file is converted to the canonical columns before `parse_bom` reads it. When several BOM files are present, write the chosen file name as `bom_file` in `engineer_answers.yaml`. When a workbook has more than one BOM sheet, write the sheet name, or several sheet names separated by commas, as `bom_sheets`. When more than one row could be the header, write that row number under `header_row` for the sheet name. When a required column (component name, quantity per unit, unit, or process) has no single header, write the chosen header under `column_map` for that column. When the original table has no process column, write `NONE` under `column_map` for `process_category`. When a process cell is empty, or its text is not one of the process names in `glossary.yaml`, write that line's process under `process_lines`. The choices are those process names. `glossary.yaml` includes `Non_BOM_Cost` for non-production charges such as labor, test fees, and freight. When a parent reference is not one line on the sheet, write the parent line number under `parent_line`. A merged cell that carries a quantity, a part number, or a part name is a question too: write `propagate` or `leave blank` under `merged_cells`. An assembly row with a level code such as `1`, `1.1`, or `1.2` is not itself a purchase line. The leaf quantity is the parent quantity times the child quantity, and the parent chain is stored in `lineage`. When an assembly quantity is missing, write that whole number under `assembly_qty` for the level code. A missing quantity, unit, or part number stays blank.

When a tool returns `needs_human`, read `questions`. Ask each one in English, in order. Repeat the person's answer and wait for confirmation. Then write that answer to the file named in that question. Do not pick an answer. Do not invent a third wording. Do not write a hardness, a price, or a model before the person answers. When the question id is `batch_review`, show the whole batch list or YAML template in that one turn. A line marked `# suggested:` is an inactive hint from the deterministic rule engine. Do not adopt it or write it to `engineer_answers.yaml` until the person explicitly confirms it.

`batch_choice.yaml` holds `batch_qty`. When `choices` are present, the number must be one of those two counts. When the question has no choices, write the finished-unit count the person gives.

`design_params.yaml` holds Material, Wall thickness, Draft angle, Tolerance grade, and Surface grade. Ask only the keys whose `value` is empty. For Surface grade, the only candidates are the `candidates` on that question. Copy the person's words under the same keys.

`engineer_answers.yaml` holds the other answers:

- `chip`: one of the two names on that question
- `lot_lines`: the line number, then `multiply` or `once`. `batch_review` may collect this with `parts` and `process_lines`.
- `parts`: the line number, then the model the person gives, or an empty string when the person says leave blank. `batch_review` may collect this with `lot_lines` and `process_lines`.
- `phrases`: the original sentence, then the requirement the person gives, or an empty string when the person says leave blank
- `processes`: the process name, then the person's note
- `process_lines`: the line number, then one process name from the glossary. `batch_review` may collect this with `lot_lines` and `parts`.
- `layer_count`: the layer count the person gives

A missing key is still unanswered. An empty string is the person's choice to leave that item blank. Call the four tools again after the files are saved.

Order size and certification rules stay in `policy.yaml`. Bob does not decide them.

`filter_suppliers` screens the supplier catalog by process, certification, and minimum order. The catalog is stored in `supply_chain.db` and seeded from `suppliers.json`. Rejected records keep their rule number. Bob does not add a supplier the screen rejected. Price is not a reason to add or reject a supplier.

`draft_rfq` writes an inquiry file only for work the BOM contains: a bare-board pack, an SMT pack for the assembly fee, a component pack for the purchased parts, and an injection pack. It does not write an empty pack, and a missing process does not fail the other packs. The SMT quote asks only for the assembly fee. The part list on that pack is a reference sheet and is not priced. The component pack asks distributors for part unit prices. The inquiry copies the person's confirmed words. It leaves unit price, processing fee, lead time, and minimum order blank for the factory. A row marked `Non_BOM_Cost` is excluded from every inquiry pack. The program does not send the files.
