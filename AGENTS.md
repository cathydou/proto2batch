# SupplyChain-Agent

Bob calls the four writing tools in order: `parse_bom`, `normalize_process`, `filter_suppliers`, `draft_rfq`. `query_supply_chain_history` is a separate read-only tool. It does not choose an answer and it does not write an inquiry.

The robot folder is one example BOM. The same rules apply to any electronic-product case.

When a tool returns `needs_human`, read `questions`. Ask each one in English, in order. Repeat the person's answer and wait for confirmation. Then write that answer to the file named in that question. Do not pick an answer. Do not invent a third wording. Do not write a hardness, a price, or a model before the person answers.

`batch_choice.yaml` holds `batch_qty`. When `choices` are present, the number must be one of those two counts. When the question has no choices, write the finished-unit count the person gives.

`design_params.yaml` holds Material, Wall thickness, Draft angle, Tolerance grade, and Surface grade. Ask only the keys whose `value` is empty. For Surface grade, the only candidates are the `candidates` on that question. Copy the person's words under the same keys.

`engineer_answers.yaml` holds the other answers:

- `chip`: one of the two names on that question
- `lot_lines`: the line number, then `multiply` or `once`
- `parts`: the line number, then the model the person gives, or an empty string when the person says leave blank
- `phrases`: the original sentence, then the requirement the person gives, or an empty string when the person says leave blank
- `processes`: the process name, then the person's note
- `layer_count`: the layer count the person gives

A missing key is still unanswered. An empty string is the person's choice to leave that item blank. Call the four tools again after the files are saved.

Order size and certification rules stay in `policy.yaml`. Bob does not decide them.

`filter_suppliers` screens the supplier catalog by process, certification, and minimum order. The catalog is stored in `supply_chain.db` and seeded from `suppliers.json`. Rejected records keep their rule number. Bob does not add a supplier the screen rejected. Price is not a reason to add or reject a supplier.

`draft_rfq` writes an inquiry file only for work the BOM contains: a bare-board pack, an SMT pack for the assembly fee, a component pack for the purchased parts, and an injection pack. It does not write an empty pack, and a missing process does not fail the other packs. The SMT quote asks only for the assembly fee. The part list on that pack is a reference sheet and is not priced. The component pack asks distributors for part unit prices. The inquiry copies the person's confirmed words. It leaves unit price, processing fee, lead time, and minimum order blank for the factory. The program does not send the files.
