"""Turn a case BOM file into the canonical row schema before parse_bom.

Accepts one file whose name is bom.csv, bom.xlsx, or bom.xls in any letter case.
A workbook with more than one BOM sheet, a header that is not unique, or a
required column with no single header becomes questions. Nothing in this module
fills in a missing quantity, unit, or part number.
"""

import csv
import re
from datetime import datetime
from pathlib import Path

ANSWERS_FILE = "engineer_answers.yaml"

CANONICAL_COLUMNS = (
    "line_no",
    "component_name",
    "process_category",
    "specification",
    "mpn",
    "manufacturer",
    "quantity_per_unit",
    "unit",
    "rohs_status",
    "loss_buffer_pct",
    "source_sheet",
    "notes",
    "lineage",
)

REQUIRED_COLUMNS = (
    "component_name",
    "quantity_per_unit",
    "unit",
    "process_category",
)

ALIASES = {
    "component_name": (
        "component_name",
        "part name",
        "partname",
        "component name",
        "component",
        "item name",
        "description",
        "物料名称",
        "名称",
        "品名",
        "元件名称",
        "零件名称",
        "物料描述",
        "描述",
    ),
    "mpn": (
        "mpn",
        "manufacturer part number",
        "manufacturer part no",
        "mfr part number",
        "mfr part no",
        "part number",
        "part no",
        "comment",
        "value",
        "规格型号",
        "型号",
        "料号",
        "物料编码",
        "原厂型号",
        "制造商料号",
    ),
    "specification": (
        "specification",
        "spec",
        "footprint",
        "package",
        "规格",
        "封装",
        "封装规格",
    ),
    "quantity_per_unit": (
        "quantity_per_unit",
        "qty",
        "quantity",
        "qty per",
        "quantity per",
        "单套用量",
        "数量",
        "用量",
        "单机用量",
        "单台用量",
    ),
    "unit": ("unit", "uom", "单位"),
    "process_category": (
        "process_category",
        "process",
        "工艺",
        "类别",
        "加工类别",
        "工序",
    ),
    "manufacturer": (
        "manufacturer",
        "mfr",
        "mfg",
        "vendor",
        "制造商",
        "厂家",
        "品牌",
        "原厂",
    ),
    "line_no": (
        "line_no",
        "line",
        "lineno",
        "item no",
        "item number",
        "序号",
        "行号",
    ),
    "level": ("level", "bom level", "层级", "层次", "级别"),
    "parent": ("parent", "parent item", "parent part", "父项", "父件", "上级"),
    "designators": (
        "designator",
        "designators",
        "reference",
        "ref",
        "refdes",
        "位号",
        "元件位号",
        "参考标号",
    ),
    "rohs_status": ("rohs_status", "rohs", "环保", "环保属性"),
    "loss_buffer_pct": (
        "loss_buffer_pct",
        "loss",
        "attrition",
        "损耗",
        "备损",
        "损耗率",
    ),
    "notes": ("notes", "note", "remark", "remarks", "备注", "说明"),
    "source_sheet": ("source_sheet", "sheet", "来源"),
}

PROCESS_TOKENS = {
    "pcbassembly": "PCB_Assembly",
    "smt": "PCB_Assembly",
    "pcba": "PCB_Assembly",
    "贴片": "PCB_Assembly",
    "贴片组装": "PCB_Assembly",
    "injectionmolding": "Injection_Molding",
    "injection": "Injection_Molding",
    "注塑": "Injection_Molding",
    "注塑件": "Injection_Molding",
    "pcbfabrication": "PCB_Fabrication",
    "制板": "PCB_Fabrication",
    "裸板": "PCB_Fabrication",
    "assembly": "Assembly",
    "packaging": "Packaging",
    "hardware": "Hardware",
    "componentdistribution": "Component_Distribution",
    "nonbomcost": "Non_BOM_Cost",
    "non_bom_cost": "Non_BOM_Cost",
    "人工费": "Non_BOM_Cost",
    "测试费": "Non_BOM_Cost",
    "运费": "Non_BOM_Cost",
    "其它": "Non_BOM_Cost",
    "其他": "Non_BOM_Cost",
}

TOTAL_LABELS = {"total", "sum", "grandtotal", "subtotal", "合计", "总计", "小计", "合计数量"}

SENSITIVE_FIELDS = {"quantity_per_unit", "mpn", "component_name", "line_no", "level"}

MAPPED_FIELDS = (
    "component_name",
    "mpn",
    "specification",
    "quantity_per_unit",
    "unit",
    "process_category",
    "manufacturer",
    "line_no",
    "level",
    "parent",
    "designators",
    "rohs_status",
    "loss_buffer_pct",
    "notes",
    "source_sheet",
)


def _norm(text):
    text = str(text).strip().lower().replace("\u3000", "")
    return re.sub(r"[\s_\-./\\()（）:：,，]+", "", text)


def _alias_index():
    index = {}
    for field, names in ALIASES.items():
        for name in names:
            key = _norm(name)
            if key in index and index[key] != field:
                raise RuntimeError(f"BOM header alias {_norm(name)!r} maps to two columns")
            index[key] = field
    return index


ALIAS_TO_FIELD = _alias_index()


def _question(question_id, ask, write_path, choices=None):
    item = {
        "id": question_id,
        "ask": ask,
        "write": {"file": ANSWERS_FILE, "path": list(write_path)},
    }
    if choices is not None:
        item["choices"] = list(choices)
    return item


def _answers(case_dir):
    from case_questions import load_answers

    return load_answers(case_dir)


def _mapping(answers, name):
    raw = answers.get(name) or {}
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ANSWERS_FILE} {name} must be a mapping")
    return {str(key): value for key, value in raw.items()}


def _cell_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return format(value, "f").rstrip("0").rstrip(".")
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return str(value).strip()


def _whole_number(text):
    text = str(text).strip()
    if re.fullmatch(r"\d+", text):
        return int(text)
    return None


def _level_tuple(text):
    text = str(text).strip()
    if re.fullmatch(r"\d+(?:\.\d+)*", text):
        return tuple(int(part) for part in text.split("."))
    return None


def _level_text(code):
    return ".".join(str(part) for part in code)


def bom_files(case_dir):
    case_dir = Path(case_dir)
    found = []
    for path in sorted(case_dir.iterdir(), key=lambda item: item.name.lower()):
        if path.is_file() and path.stem.lower() == "bom" and path.suffix.lower() in {".csv", ".xlsx", ".xls"}:
            found.append(path)
    return found


def _trim(grid):
    while grid and not any(cell != "" for cell in grid[-1]):
        grid.pop()
    if not grid:
        return grid
    width = max(len(row) for row in grid)
    for row in grid:
        if len(row) < width:
            row.extend([""] * (width - len(row)))
    last = width
    while last > 0 and all(row[last - 1] == "" for row in grid):
        last -= 1
    return [row[:last] for row in grid]


def _load_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        grid = [[_cell_text(cell) for cell in row] for row in csv.reader(handle)]
    return [{"name": path.name, "grid": _trim(grid), "merges": []}]


def _load_xlsx(path):
    import openpyxl

    book = openpyxl.load_workbook(path, data_only=True)
    sheets = []
    for name in book.sheetnames:
        worksheet = book[name]
        grid = []
        max_row = worksheet.max_row or 0
        max_col = worksheet.max_column or 0
        if max_row and max_col:
            for row in worksheet.iter_rows(max_row=max_row, max_col=max_col):
                grid.append([_cell_text(cell.value) for cell in row])
        merges = [
            (item.min_row - 1, item.max_row - 1, item.min_col - 1, item.max_col - 1)
            for item in worksheet.merged_cells.ranges
        ]
        sheets.append({"name": name, "grid": _trim(grid), "merges": merges})
    book.close()
    return sheets


def _load_xls(path):
    try:
        import xlrd
    except ImportError as exc:
        raise ImportError("Reading .xls requires xlrd<2") from exc

    book = xlrd.open_workbook(str(path), formatting_info=True)
    sheets = []
    for worksheet in book.sheets():
        grid = []
        for row_index in range(worksheet.nrows):
            grid.append([
                _xls_text(worksheet.cell(row_index, column), book.datemode)
                for column in range(worksheet.ncols)
            ])
        merges = [
            (rlo, rhi - 1, clo, chi - 1)
            for rlo, rhi, clo, chi in getattr(worksheet, "merged_cells", [])
        ]
        sheets.append({"name": worksheet.name, "grid": _trim(grid), "merges": merges})
    return sheets


def _xls_text(cell, datemode):
    import xlrd

    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if cell.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate_as_datetime(cell.value, datemode).isoformat(sep=" ")
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return "TRUE" if cell.value else "FALSE"
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(cell.value, "")
    return _cell_text(cell.value)


def _load(path):
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _load_csv(path)
    if suffix == ".xlsx":
        return _load_xlsx(path)
    if suffix == ".xls":
        return _load_xls(path)
    raise ValueError(f"{path.name} is not a csv, xlsx, or xls BOM")


def _header_scores(grid):
    scores = []
    for index, row in enumerate(grid):
        score = 0
        for cell in row:
            if cell and _norm(cell) in ALIAS_TO_FIELD:
                score += 1
        scores.append(score)
    return scores


def _confirmed_header_row(answers, sheet_name, grid):
    raw = answers.get("header_row")
    if raw is None or raw == "":
        return None
    if isinstance(raw, dict):
        raw = raw.get(sheet_name)
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).strip()
    if not text.isdigit():
        return None
    row_number = int(text)
    if row_number < 1 or row_number > len(grid):
        return None
    return row_number - 1


def _select_header(grid, answers, sheet_name):
    confirmed = _confirmed_header_row(answers, sheet_name, grid)
    if confirmed is not None:
        return confirmed, []
    scores = _header_scores(grid)
    best = max(scores) if scores else 0
    if best < 2:
        choices = [str(index + 1) for index, row in enumerate(grid) if any(row)]
        preview = ", ".join(choices[:30])
        return None, [
            _question(
                f"header_row:{sheet_name}",
                (
                    f"No header row is determined in {sheet_name}. "
                    f"Non-empty rows: {preview}. Which row number is the header?"
                ),
                ["header_row", sheet_name],
                choices,
            )
        ]
    winners = [index for index, score in enumerate(scores) if score == best]
    if len(winners) == 1:
        return winners[0], []
    listed = ", ".join(str(index + 1) for index in winners)
    return None, [
        _question(
            f"header_row:{sheet_name}",
            (
                f"More than one row in {sheet_name} could be the header (rows {listed}). "
                "Which row number is the header?"
            ),
            ["header_row", sheet_name],
            [str(index + 1) for index in winners],
        )
    ]


def _headers_of(grid, header_index):
    headers = []
    seen = {}
    for cell in grid[header_index]:
        text = cell.strip()
        if text == "":
            headers.append("")
            continue
        count = seen.get(text, 0) + 1
        seen[text] = count
        headers.append(text if count == 1 else f"{text} #{count}")
    return headers


def _alias_of(header):
    base = re.sub(r" #\d+$", "", header)
    return ALIAS_TO_FIELD.get(_norm(base))


# Sentinel value: engineer chose "NONE" for process_category column
_PROCESS_NONE = "NONE"


def _resolve_columns(headers, answers):
    confirmed = _mapping(answers, "column_map")
    present = [header for header in headers if header]
    assigned = {}
    used = set()
    rejected = set()
    for field in MAPPED_FIELDS:
        if field not in confirmed:
            continue
        chosen = str(confirmed[field]).strip()
        if chosen == "":
            continue
        # Special case: engineer confirmed the BOM has no process column
        if field == "process_category" and chosen == _PROCESS_NONE:
            assigned[field] = _PROCESS_NONE
            continue
        if chosen not in present:
            rejected.add(field)
            continue
        assigned[field] = chosen
        used.add(chosen)

    candidates = {field: [] for field in MAPPED_FIELDS}
    for header in present:
        if header in used:
            continue
        field = _alias_of(header)
        if field and field not in assigned:
            candidates[field].append(header)

    questions = []
    for field in MAPPED_FIELDS:
        if field in assigned:
            continue
        options = candidates[field]
        if field not in rejected and len(options) == 1:
            assigned[field] = options[0]
            continue
        if field in rejected or field in REQUIRED_COLUMNS or len(options) > 1:
            questions.append(_column_question(field, present, options))
    return assigned, questions


def _column_question(field, headers, options):
    listed = ", ".join(headers) if headers else "(none)"
    label = field.replace("_", " ")
    # process_category can be intentionally absent — offer NONE as a choice
    if field == "process_category":
        if options:
            choices = options + ["NONE"]
            ask = (
                f"The {label} column is not determined. "
                f"These headers could be it: {', '.join(options)}. "
                f"All headers: {listed}. "
                f"Which header should be read as {field}? "
                f"Choose NONE if the original table has no process column."
            )
        else:
            choices = (headers or []) + ["NONE"]
            ask = (
                f"No header maps to {label}. "
                f"Headers on this sheet: {listed}. "
                f"Which header should be read as {field}? "
                f"Choose NONE if the original table has no process column."
            )
        return _question(f"column:{field}", ask, ["column_map", field], choices)
    if options:
        ask = (
            f"The {label} column is not determined. "
            f"These headers could be it: {', '.join(options)}. "
            f"All headers: {listed}. "
            f"Which header should be read as {field}?"
        )
        choices = options
    else:
        ask = (
            f"No header maps to {label}. "
            f"Headers on this sheet: {listed}. "
            f"Which header should be read as {field}?"
        )
        choices = headers or None
    return _question(f"column:{field}", ask, ["column_map", field], choices)


def _range_key(sheet_name, merge):
    r1, r2, c1, c2 = merge
    return f"{sheet_name}|R{r1 + 1}C{c1 + 1}:R{r2 + 1}C{c2 + 1}"


def _merge_values(grid, merge):
    r1, r2, c1, c2 = merge
    values = []
    for row_index in range(r1, r2 + 1):
        if row_index >= len(grid):
            continue
        row = grid[row_index]
        for column in range(c1, c2 + 1):
            if column >= len(row):
                continue
            text = row[column]
            if text != "" and text not in values:
                values.append(text)
    return values


def _apply_merges(grid, merges, header_index, headers, assigned, answers, sheet_name):
    saved = _mapping(answers, "merged_cells")
    questions = []
    pending = []
    column_field = {}
    for field, header in assigned.items():
        for index, cell in enumerate(headers):
            if cell == header:
                column_field[index] = field
    for merge in merges:
        r1, r2, c1, c2 = merge
        if r1 == r2 and r2 == header_index:
            continue
        if r2 <= header_index or r1 >= len(grid):
            continue
        values = _merge_values(grid, merge)
        key = _range_key(sheet_name, merge)
        field = column_field.get(c1, "")
        crosses_header = r1 <= header_index < r2
        spans_columns = c1 != c2
        sensitive = field in SENSITIVE_FIELDS or crosses_header or spans_columns
        if len(values) > 1:
            choice = str(saved.get(key, "")).strip()
            if choice in values:
                pending.append((merge, choice))
            else:
                questions.append(
                    _question(
                        f"merge:{key}",
                        (
                            f"Merged cells {key} contain more than one value: "
                            f"{', '.join(values)}. Which value should be kept?"
                        ),
                        ["merged_cells", key],
                        values,
                    )
                )
            continue
        if not sensitive:
            pending.append((merge, values[0] if values else ""))
            continue
        choice = str(saved.get(key, "")).strip()
        if choice == "propagate":
            pending.append((merge, values[0] if values else ""))
        elif choice == "leave blank":
            continue
        else:
            shown = values[0] if values else ""
            questions.append(
                _question(
                    f"merge:{key}",
                    (
                        f"Merged cells {key} sit on {field or 'an unmapped column'}. "
                        f"The top-left value is {shown!r}. "
                        "propagate copies that value into the other cells. "
                        "leave blank keeps it only in the top-left cell."
                    ),
                    ["merged_cells", key],
                    ["propagate", "leave blank"],
                )
            )
    if questions:
        return questions
    for merge, value in pending:
        r1, r2, c1, c2 = merge
        for row_index in range(max(r1, header_index + 1), min(r2, len(grid) - 1) + 1):
            row = grid[row_index]
            for column in range(c1, min(c2, len(row) - 1) + 1):
                if row[column] == "":
                    row[column] = value
    return []


def _is_total(row):
    return any(_norm(cell) in TOTAL_LABELS for cell in row if cell)


def _process_text(text):
    cleaned = str(text).strip()
    if cleaned == "":
        return ""
    token = PROCESS_TOKENS.get(_norm(cleaned))
    if token:
        return token
    return cleaned


def _process_vocabulary(case_dir):
    from case_questions import project_root
    from normalize_process import load_glossary

    names = []
    for item in load_glossary(project_root(case_dir)).get("processes") or []:
        text = str(item).strip()
        if text and text not in names:
            names.append(text)
    if not names:
        raise ValueError("glossary.yaml has no processes")
    return names


def _resolve_processes(rows, answers, vocabulary):
    saved = _mapping(answers, "process_lines")
    questions = []
    for row in rows:
        current = _process_text(row.get("process_category") or "")
        if current in vocabulary:
            row["process_category"] = current
            continue
        line = str(row.get("line_no") or "").strip()
        chosen = _process_text(str(saved.get(line, "")).strip())
        if chosen in vocabulary:
            row["process_category"] = chosen
            continue
        name = row.get("component_name") or ""
        cell = str(row.get("process_category") or "").strip()
        listed = ", ".join(vocabulary)
        if cell == "":
            ask = (
                f"Line {line} {name}: the process cell is empty. "
                f"Which process is it? Choices: {listed}."
            )
        else:
            ask = (
                f"Line {line} {name}: the process cell is {cell!r}. "
                f"It is not a process in the glossary. Which process is it? "
                f"Choices: {listed}."
            )
        questions.append(
            _question(
                f"process_line:{line}",
                ask,
                ["process_lines", line],
                vocabulary,
            )
        )
    return questions


def _sheet_rows(sheet, assigned, sheet_label):
    header_index = sheet["header_index"]
    headers = sheet["headers"]
    index_of = {}
    for field, header in assigned.items():
        for column, cell in enumerate(headers):
            if cell == header:
                index_of[field] = column
                break
    rows = []
    for row in sheet["grid"][header_index + 1 :]:
        if not any(cell != "" for cell in row):
            continue
        if _is_total(row):
            continue

        def take(field):
            column = index_of.get(field)
            if column is None or column >= len(row):
                return ""
            return row[column].strip()

        name = take("component_name")
        mpn = take("mpn")
        qty = take("quantity_per_unit")
        if name == "" and mpn == "" and qty == "" and take("designators") == "":
            continue
        notes = take("notes")
        designators = take("designators")
        if designators:
            notes = designators if notes == "" else f"{notes} | {designators}"
        source = take("source_sheet") or sheet_label
        # When engineer confirmed process column is NONE, all rows start with empty process
        if assigned.get("process_category") == _PROCESS_NONE:
            proc_raw = ""
        else:
            proc_raw = take("process_category")
        rows.append(
            {
                "line_no": take("line_no"),
                "component_name": name,
                "process_category": _process_text(proc_raw),
                "specification": take("specification"),
                "mpn": mpn,
                "manufacturer": take("manufacturer"),
                "quantity_per_unit": qty,
                "unit": take("unit"),
                "rohs_status": take("rohs_status"),
                "loss_buffer_pct": take("loss_buffer_pct"),
                "source_sheet": source,
                "notes": notes,
                "lineage": "",
                "_level": take("level"),
                "_parent": take("parent"),
            }
        )
    return rows


def _assembly_qty(answers, code):
    saved = _mapping(answers, "assembly_qty")
    return _whole_number(saved.get(code, ""))


def _flatten_levels(rows, answers):
    coded = []
    for row in rows:
        code = _level_tuple(row["_level"]) or _level_tuple(row["line_no"])
        coded.append((code, row))
    if not any(code and len(code) > 1 for code, _row in coded):
        return rows, []
    by_code = {}
    for code, row in coded:
        if code is not None and code not in by_code:
            by_code[code] = row
    questions = []
    asked = set()
    leaves = []
    for code, row in coded:
        if code is None:
            row["lineage"] = ""
            leaves.append(row)
            continue
        if any(other[: len(code)] == code and len(other) > len(code) for other in by_code):
            continue
        factors = []
        names = []
        leaf_code = _level_text(code)
        node = code
        blocked = False
        while node is not None:
            key = _level_text(node)
            parent = by_code.get(node)
            qty = _whole_number(parent["quantity_per_unit"]) if parent else None
            if qty is None:
                qty = _assembly_qty(answers, key)
            if qty is None:
                blocked = True
                if key not in asked:
                    asked.add(key)
                    label = parent["component_name"] if parent else ""
                    questions.append(
                        _question(
                            f"assembly_qty:{key}",
                            (
                                f"Assembly {key} {label} has no whole-number quantity, "
                                "so the child quantities cannot be calculated. "
                                "How many of this assembly are on one finished unit?"
                            ),
                            ["assembly_qty", key],
                        )
                    )
                break
            factors.append(qty)
            if parent:
                names.append(f"{key} {parent['component_name']}".strip())
            else:
                names.append(key)
            node = node[:-1] if len(node) > 1 else None
        if blocked:
            continue
        product = 1
        for factor in factors:
            product *= factor
        row["quantity_per_unit"] = str(product)
        ancestors = list(reversed(names[1:]))
        row["lineage"] = " > ".join(ancestors)
        row["_code"] = leaf_code
        leaves.append(row)
    if questions:
        return [], questions
    return leaves, []


def _parent_index(rows, answers):
    saved = _mapping(answers, "parent_line")
    by_line = {}
    by_name = {}
    for row in rows:
        line = row["line_no"].strip()
        if line and line not in by_line:
            by_line[line] = row
        name = row["component_name"].strip()
        if name:
            by_name.setdefault(name, []).append(row)
    questions = []
    resolved = {}
    for row in rows:
        text = row["_parent"].strip()
        line = row["line_no"].strip() or row["component_name"].strip()
        override = str(saved.get(line, "")).strip()
        if override:
            if override not in by_line:
                questions.append(
                    _question(
                        f"parent:{line}",
                        (
                            f"Row {line} records parent {override}, and that line is not on this sheet. "
                            "Which line is the parent?"
                        ),
                        ["parent_line", line],
                        [item["line_no"] for item in rows if item["line_no"] and item is not row],
                    )
                )
                continue
            resolved[id(row)] = by_line[override]
            continue
        if text == "":
            continue
        if text in by_line:
            resolved[id(row)] = by_line[text]
            continue
        named = by_name.get(text, [])
        if len(named) == 1:
            resolved[id(row)] = named[0]
            continue
        choices = [item["line_no"] for item in rows if item["line_no"] and item is not row]
        questions.append(
            _question(
                f"parent:{line}",
                (
                    f"Row {line} names parent {text!r}, and that parent is not one line on this sheet. "
                    "Which line is the parent?"
                ),
                ["parent_line", line],
                choices,
            )
        )
    return resolved, questions


def _flatten_parents(rows, answers):
    if not any(row["_parent"].strip() for row in rows):
        return rows, []
    resolved, questions = _parent_index(rows, answers)
    if questions:
        return [], questions
    children = {}
    for row in rows:
        parent = resolved.get(id(row))
        if parent is not None:
            children.setdefault(id(parent), []).append(row)
    questions = []
    leaves = []
    for row in rows:
        if children.get(id(row)):
            continue
        factors = []
        names = []
        seen = set()
        current = row
        blocked = False
        while current is not None:
            marker = id(current)
            if marker in seen:
                key = current["line_no"].strip() or current["component_name"].strip()
                raise ValueError(f"The parent chain for row {key} loops")
            seen.add(marker)
            key = current["line_no"].strip() or current["component_name"].strip()
            qty = _whole_number(current["quantity_per_unit"])
            if qty is None:
                qty = _assembly_qty(answers, key)
            if qty is None:
                questions.append(
                    _question(
                        f"assembly_qty:{key}",
                        (
                            f"Assembly {key} {current['component_name']} has no whole-number quantity, "
                            "so the child quantities cannot be calculated. "
                            "How many of this assembly are on one finished unit?"
                        ),
                        ["assembly_qty", key],
                    )
                )
                blocked = True
                break
            factors.append(qty)
            names.append(f"{key} {current['component_name']}".strip())
            current = resolved.get(marker)
        if blocked:
            continue
        product = 1
        for factor in factors:
            product *= factor
        row["quantity_per_unit"] = str(product)
        row["lineage"] = " > ".join(reversed(names[1:]))
        leaves.append(row)
    if questions:
        return [], questions
    return leaves, []


def _flatten(rows, answers):
    leveled, questions = _flatten_levels(rows, answers)
    if questions:
        return [], questions
    if leveled is not rows:
        return leveled, []
    return _flatten_parents(rows, answers)


def _lineage_has(lineage, token):
    for part in lineage.split(" > "):
        if part == token or part.split(" ", 1)[0] == token:
            return True
    return False


def _number_lines(rows, hierarchy):
    if hierarchy:
        for index, row in enumerate(rows, start=1):
            original = row["line_no"].strip()
            code = str(row.get("_code") or "").strip()
            row["line_no"] = str(index)
            for token in (code, original):
                if token and token != str(index) and not _lineage_has(row["lineage"], token):
                    row["lineage"] = token if row["lineage"] == "" else f"{row['lineage']} > {token}"
        return
    seen = set()
    duplicate = False
    for row in rows:
        line = row["line_no"].strip()
        if line == "":
            continue
        if line in seen:
            duplicate = True
            break
        seen.add(line)
    next_number = 1
    if not duplicate:
        for row in rows:
            if row["line_no"].strip() == "":
                while str(next_number) in seen:
                    next_number += 1
                row["line_no"] = str(next_number)
                seen.add(row["line_no"])
                next_number += 1
        return
    for index, row in enumerate(rows, start=1):
        original = row["line_no"].strip()
        row["line_no"] = str(index)
        if original and original != str(index):
            prefix = f"line {original}"
            row["lineage"] = prefix if row["lineage"] == "" else f"{prefix} | {row['lineage']}"


def _finish(rows):
    finished = []
    for row in rows:
        finished.append({column: row.get(column, "") for column in CANONICAL_COLUMNS})
    return finished


def _row_fields(row):
    fields = set()
    for cell in row:
        field = ALIAS_TO_FIELD.get(_norm(cell))
        if field:
            fields.add(field)
    return fields


def _candidate_sheets(sheets):
    names = []
    identity = {"component_name", "mpn", "designators"}
    for sheet in sheets:
        for row in sheet["grid"]:
            fields = _row_fields(row)
            if len(fields) >= 2 and "quantity_per_unit" in fields and (identity & fields):
                names.append(sheet["name"])
                break
    return names


def _chosen_sheets(path, sheets, answers):
    if len(sheets) == 1:
        return sheets, []
    candidates = _candidate_sheets(sheets)
    by_name = {sheet["name"]: sheet for sheet in sheets}
    if len(candidates) == 1:
        return [by_name[candidates[0]]], []
    pool = candidates or [sheet["name"] for sheet in sheets]
    raw = answers.get("bom_sheets")
    if isinstance(raw, list):
        selected = [str(item).strip() for item in raw if str(item).strip()]
    elif raw is None or str(raw).strip() == "":
        selected = []
    else:
        selected = [item.strip() for item in re.split(r"[,，]", str(raw)) if item.strip()]
    if selected and all(name in by_name and name in pool for name in selected):
        return [by_name[name] for name in selected], []
    listed = ", ".join(pool)
    return [], [
        _question(
            "bom_sheets",
            (
                f"{path.name} has more than one BOM sheet: {listed}. "
                "Which sheet or sheets should be read? "
                "Reply with the sheet names, separated by commas when more than one."
            ),
            ["bom_sheets"],
            pool,
        )
    ]


def _needs_human(questions, filename):
    ask = questions[0]["ask"] if len(questions) == 1 else (
        "The BOM file needs an answer before it can be read. Ask each question in questions, in order."
    )
    return {
        "status": "needs_human",
        "rows": [],
        "questions": questions,
        "ask": ask,
        "bom_filename": filename,
    }


def ingest_bom(case_dir):
    """Read the case BOM into canonical rows, or return needs_human questions."""
    case_dir = Path(case_dir)
    files = bom_files(case_dir)
    if not files:
        raise FileNotFoundError(
            f"No bom.csv, bom.xlsx, or bom.xls file in {case_dir}"
        )
    answers = _answers(case_dir)
    if len(files) > 1:
        chosen = str(answers.get("bom_file") or "").strip()
        names = [path.name for path in files]
        match = [path for path in files if path.name == chosen]
        if not match:
            return _needs_human(
                [
                    _question(
                        "bom_file",
                        (
                            "This case has more than one BOM file: "
                            + ", ".join(names)
                            + ". Which file should be read?"
                        ),
                        ["bom_file"],
                        names,
                    )
                ],
                "",
            )
        path = match[0]
    else:
        path = files[0]

    sheets = _load(path)
    if not sheets or all(not sheet["grid"] for sheet in sheets):
        raise ValueError(f"{path.name} has no rows")
    selected, questions = _chosen_sheets(path, sheets, answers)
    if questions:
        return _needs_human(questions, path.name)

    prepared = []
    for sheet in selected:
        grid = sheet["grid"]
        if not grid:
            raise ValueError(f"{path.name} sheet {sheet['name']} has no rows")
        header_index, header_questions = _select_header(grid, answers, sheet["name"])
        if header_questions:
            return _needs_human(header_questions, path.name)
        headers = _headers_of(grid, header_index)
        assigned, column_questions = _resolve_columns(headers, answers)
        if column_questions:
            return _needs_human(column_questions, path.name)
        merge_questions = _apply_merges(
            grid, sheet["merges"], header_index, headers, assigned, answers, sheet["name"]
        )
        if merge_questions:
            return _needs_human(merge_questions, path.name)
        prepared.append(
            {
                "grid": grid,
                "header_index": header_index,
                "headers": headers,
                "assigned": assigned,
                "label": sheet["name"],
            }
        )

    rows = []
    for sheet in prepared:
        rows.extend(_sheet_rows(sheet, sheet["assigned"], sheet["label"]))
    if not rows:
        raise ValueError(f"{path.name} has no component rows")
    def _code_of(row):
        return _level_tuple(row["_level"]) or _level_tuple(row["line_no"])

    hierarchy = any(_code_of(row) and len(_code_of(row)) > 1 for row in rows)
    flat, hierarchy_questions = _flatten(rows, answers)
    if hierarchy_questions:
        return _needs_human(hierarchy_questions, path.name)
    if not flat:
        raise ValueError(f"{path.name} has no component rows")
    _number_lines(flat, hierarchy)
    process_questions = _resolve_processes(flat, answers, _process_vocabulary(case_dir))
    if process_questions:
        return _needs_human(process_questions, path.name)
    return {
        "status": "pass",
        "rows": _finish(flat),
        "questions": [],
        "ask": None,
        "bom_filename": path.name,
    }
