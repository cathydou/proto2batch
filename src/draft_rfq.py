import csv
import hashlib
import io
import re
from pathlib import Path

import yaml

from openpyxl import Workbook

from filter_suppliers import judge_matched, load_active_processes, load_policy
from parse_requirements import read_requirements
from normalize_process import load_glossary, normalize_phrases
from parser import bom_batch_quantities, line_demand, load_batch_choice, read_chip, resolve_batch

PACKAGES = {
    "Injection_Molding": "rfq_injection",
    "PCB_Assembly": "rfq_smt",
}

INQUIRY_LETTER = "inquiry_letter.txt"
CLARIFICATION = "parameter_completion.txt"
DESIGN_PARAMS_FILE = "design_params.yaml"
DESIGN_PARAM_KEYS = ("材料", "壁厚", "拔模角", "公差等级", "表面等级")
DESIGN_PARAM_LABELS = {
    "材料": "Material",
    "壁厚": "Wall thickness",
    "拔模角": "Draft angle",
    "公差等级": "Tolerance grade",
    "表面等级": "Surface grade",
}

FILENAMES = [
    "01_cover.txt",
    "02_expanded_bom.csv",
    "03_manufacturing_files.txt",
    "04_quality_standard.txt",
    "05_test_requirements.txt",
    "06_firmware_flash.txt",
    "07_packaging_and_labels.txt",
    "08_supply_chain_terms.txt",
    "09_commercial_terms.txt",
    "10_schedule.txt",
    "11_quote_response.xlsx",
]

GAP_QUESTIONS = {
    "材料": ("Injection_Molding", "Material is not specified."),
    "壁厚": ("Injection_Molding", "Wall thickness is not specified."),
    "拔模角": ("Injection_Molding", "Draft angle is not specified."),
    "公差等级": ("Injection_Molding", "Tolerance grade is not specified."),
    "PCB 层数": ("PCB_Assembly", "PCB layer count is not specified."),
}

# Costs named by the buyer. These are not factory quotes.
KNOWN_COSTS = [
    ("ESP32-S3R8", "about 9.6 CNY each", "One chip. Included in the soldered-board figure."),
    ("Molded parts of one robot", "a few CNY", "Not a steel tool, and not one accessory at 50 CNY."),
    ("Bus servo", "a few CNY each", "One bus servo."),
    ("Soldered board", "about 30 CNY", "One board with its parts soldered, including the ESP32-S3R8."),
]


def known_cost_rows(policy):
    ceiling = policy["finished_robot_cost_ceiling"]
    currency = policy["currency"]
    return KNOWN_COSTS + [(
        "Finished robot",
        f"not above {ceiling} {currency}",
        "One complete robot. Not a part price and not a factory quote.",
    )]

# Frozen video cast from the PRD. Not the factory catalog in suppliers.json.
# No factory quote is stored here. screen_on_price false means a missing quote
# does not block a pass and is not filled in.
SCRIPTED_SUPPLIERS = [
    {
        "supplier_id": "SUP_IM_01",
        "name": "深圳精塑精密模具厂",
        "category": "Injection_Molding",
        "moq": 300,
        "certifications": ["ISO9001", "RoHS"],
        "lead_time_days": 15,
        "screen_on_price": False,
    },
    {
        "supplier_id": "SUP_IM_02",
        "name": "东莞量产模塑",
        "category": "Injection_Molding",
        "moq": 5000,
        "certifications": ["ISO9001", "RoHS"],
        "lead_time_days": None,
        "screen_on_price": False,
    },
    {
        "supplier_id": "SUP_IM_03",
        "name": "佛山亮面工艺",
        "category": "Injection_Molding",
        "moq": 200,
        "certifications": ["ISO9001", "RoHS"],
        "lead_time_days": None,
        "screen_on_price": False,
    },
    {
        "supplier_id": "SUP_SMT_01",
        "name": "苏州贴片",
        "category": "PCB_Assembly",
        "moq": 100,
        "certifications": ["ISO9001", "RoHS"],
        "lead_time_days": None,
        "screen_on_price": False,
    },
    {
        "supplier_id": "SUP_SMT_02",
        "name": "上海快焊",
        "category": "PCB_Assembly",
        "moq": 100,
        "certifications": ["ISO9001"],
        "lead_time_days": None,
        "screen_on_price": False,
    },
    {
        "supplier_id": "SUP_CNC_01",
        "name": "中山数控",
        "category": "CNC_Machining",
        "moq": 50,
        "certifications": ["ISO9001", "RoHS"],
        "lead_time_days": None,
        "screen_on_price": False,
    },
]


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_text(path, body):
    digest = sha256_text(body)
    path.write_text(body.rstrip() + f"\n\nSHA-256: {digest}\n", encoding="utf-8")
    return digest


def read_declared_qty(pdf_path):
    text = read_requirements(pdf_path)
    match = re.search(r"First batch quantity:\s*(\d{2,6})", text)
    if match is None:
        raise ValueError(f"No first batch quantity in {pdf_path}")
    return int(match.group(1)), text


def colloquial_sentences(text):
    sentences = []
    for line in text.splitlines():
        sentence = line.strip()
        if sentence == "":
            continue
        if sentence.startswith("First batch quantity"):
            continue
        if sentence.startswith("Process"):
            continue
        if sentence.startswith("To be confirmed"):
            continue
        if "BOM" in sentence or "firmware.yaml" in sentence:
            continue
        sentences.append(sentence)
    return sentences


def read_bom(case_dir, batch_qty):
    bom_path = Path(case_dir) / "bom.csv"
    with bom_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    expanded = []
    for row in rows:
        qty = int(row["quantity_per_unit"])
        loss = int(row["loss_buffer_pct"])
        item = dict(row)
        item["demand_qty"] = line_demand(qty, loss, batch_qty)
        expanded.append(item)
    return rows, expanded


def price_band(supplier):
    if supplier.get("screen_on_price") is False:
        return "not on record"
    low = supplier.get("unit_price_min")
    high = supplier.get("unit_price_max")
    currency = supplier.get("currency") or ""
    if low is None:
        return ""
    if high is None:
        return f"{low} {currency}".strip()
    return f"{low}-{high} {currency}".strip()


def cert_text(supplier):
    return ", ".join(str(item) for item in supplier.get("certifications") or [])


def lead_text(supplier):
    value = supplier.get("lead_time_days")
    if value is None:
        return "not stated"
    return f"{value} days"


def recipient_sort_key(supplier):
    lead = supplier.get("lead_time_days")
    moq = supplier.get("moq")
    return (
        lead is None,
        lead if lead is not None else 0,
        moq is None,
        moq if moq is not None else 0,
        supplier["supplier_id"],
    )


def judge_case(suppliers, policy, batch_qty, active_processes):
    judged = []
    by_id = {item["supplier_id"]: item for item in suppliers}
    for supplier in suppliers:
        status, rule = judge_matched(supplier, policy, batch_qty, active_processes)
        judged.append({
            "supplier": supplier,
            "supplier_id": supplier["supplier_id"],
            "status": status,
            "rule": rule,
        })
    return judged, by_id


def split_for_process(judged, process):
    group = [item for item in judged if item["supplier"]["category"] == process]
    passed = [item for item in group if item["status"] == "pass"]
    held = [item for item in group if item["status"] == "hold"]
    rejected = [item for item in group if item["status"] == "reject"]
    passed.sort(key=lambda item: recipient_sort_key(item["supplier"]))
    return passed, held, rejected


def surface_candidates(glossary):
    for entry in glossary["entries"]:
        if entry["id"] != "SPI-FINISH":
            continue
        match = re.search(r"Candidates:\s*(.+)", entry["requirement"])
        if match is None:
            return []
        return [part.strip().rstrip(".") for part in match.group(1).split(",") if part.strip()]
    return []


def load_design_params(case_dir, glossary):
    path = Path(case_dir) / DESIGN_PARAMS_FILE
    saved = {}
    if path.is_file():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{DESIGN_PARAMS_FILE} must be a mapping")
        saved = loaded
    items = []
    for key in DESIGN_PARAM_KEYS:
        raw = saved.get(key)
        value = None if raw is None or str(raw).strip() == "" else str(raw).strip()
        item = {"key": key, "value": value}
        if key == "表面等级":
            item["candidates"] = surface_candidates(glossary)
        items.append(item)
    return items


def states_layer_count(specification):
    text = "".join(str(specification).casefold().split())
    return "四层" in str(specification) or "4层" in text or "4-layer" in text


def bare_board_row(rows):
    for row in rows:
        if row.get("process_category") != "PCB_Assembly":
            continue
        if row.get("mpn") != "PCB Mainboard" and row.get("component_name") != "PCB 主板":
            continue
        if states_layer_count(row.get("specification") or ""):
            return row
    return None


def board_text(row):
    return f"{row['component_name']}: {row['specification']}"


def quote_ask(row, bare_line_no):
    if bare_line_no is not None and int(row["line_no"]) == bare_line_no:
        return "bare board unit price"
    if row.get("mpn") == "SMT Assembly Fee":
        return "assembly fee, parts not included"
    return "leave blank"


def questions_for(process, phrase_result, bare_board=None, design_items=None):
    filled = {item["key"]: item["value"] for item in (design_items or []) if item["value"]}
    lines = []
    for label, (owner, question) in GAP_QUESTIONS.items():
        if owner != process:
            continue
        if label == "PCB 层数" and bare_board is not None:
            continue
        if filled.get(label):
            continue
        lines.append("[DESIGN-GAP] " + question + " Value: empty.")
    for item in phrase_result["matches"]:
        if item["status"] != "needs_human":
            continue
        if process != "Injection_Molding":
            continue
        if item["glossary_id"] == "SPI-FINISH" and filled.get("表面等级"):
            continue
        lines.append(
            f"[DESIGN-GAP] {item['glossary_id']}: {item['requirement']} Value: empty."
        )
    for item in phrase_result["gaps"]:
        if process != "Injection_Molding":
            continue
        lines.append(f"[PHRASE-GAP] {item['source_phrase']} Value: empty.")
    return lines


def ready_entries(process, phrase_result, glossary):
    by_id = {entry["id"]: entry for entry in glossary["entries"]}
    ready = []
    for item in phrase_result["matches"]:
        if item["status"] != "ready":
            continue
        entry = by_id[item["glossary_id"]]
        if entry["applies_to"] != process:
            continue
        ready.append(item)
    return ready


def commercial_text(policy):
    terms = policy["commercial_terms"]
    return "\n".join([
        f"Currency: {policy['currency']}.",
        "Payment: 30% deposit before production. 70% after inspection passes, against a copy of the bill of lading.",
        f"Incoterms: {terms['incoterms']}.",
        f"Quote validity: {terms['quote_validity_days']} days.",
        f"Lead-time tolerance: {terms['lead_time_tolerance_days']} days.",
        f"One finished robot is not above {policy['finished_robot_cost_ceiling']} {policy['currency']}. That is the whole product, not the molded-part price and not the soldered-board price.",
        "Tooling paid by the buyer is owned by the buyer.",
        "Environmental: materials must meet RoHS 2.0 (2011/65/EU) and REACH, with a third-party report shipped with the goods.",
        "Disputes: if a supplier quality problem causes rework or return after delivery, the supplier bears the direct material loss and rework labor, and replaces good parts within 7 days.",
    ])


def clarification_body(batch_qty, questions, passed, rejected):
    lines = [
        "Engineering clarification",
        "This note is for the engineer. It is not an inquiry to a mold shop.",
        f"Project: AICat desktop robot, first batch of {batch_qty} finished units.",
        "",
        "These items are missing. An injection inquiry is not written until they are filled.",
    ]
    lines.extend(questions or ["None."])
    lines.extend([
        "Enclosure 3D model (STEP) is not in the package.",
        "GD&T drawing is not in the package.",
        "",
        "After those items are filled, the injection inquiry goes to:",
    ])
    if passed:
        for item in passed:
            supplier = item["supplier"]
            lines.append(f"{supplier['supplier_id']} {supplier['name']}")
    else:
        lines.append("None.")
    lines.extend(["", "These mold shops stay out after the items are filled:"])
    stayed = [item for item in rejected if item["rule"] == "R1"]
    if stayed:
        for item in stayed:
            supplier = item["supplier"]
            lines.append(
                f"{supplier['supplier_id']} {supplier['name']} stays rejected. "
                f"Minimum order is {supplier.get('moq')}, above this batch."
            )
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def inquiry_letter(batch_qty, recipient, bare_board):
    supplier = recipient["supplier"]
    return "\n".join([
        f"To: {supplier['supplier_id']} {supplier['name']}",
        "",
        "Inquiry",
        "Project: AICat desktop robot, first batch",
        f"Quantity: {batch_qty} finished units",
        "",
        "Please quote the bare-board unit price.",
        board_text(bare_board),
        "",
        "Please quote the SMT assembly fee for this batch.",
        "The assembly fee does not include the cost of the parts.",
        "Leave component unit prices blank.",
        "Enter both prices in 11_quote_response.xlsx.",
        "",
    ]) + "\n"


def injection_inquiry(batch_qty, recipients, design_items):
    lines = [
        f"To: {item['supplier']['supplier_id']} {item['supplier']['name']}"
        for item in recipients
    ]
    lines.extend([
        "",
        "Inquiry",
        "Project: AICat desktop robot, first batch",
        f"Quantity: {batch_qty} finished units",
        "",
        "Please quote the molded parts for this batch.",
    ])
    for item in design_items:
        lines.append(f"{DESIGN_PARAM_LABELS[item['key']]}: {item['value']}")
    lines.extend([
        "",
        "Enter the molded-part unit price and the tool cost in 11_quote_response.xlsx.",
        "",
    ])
    return "\n".join(lines) + "\n"


def supplier_block(item):
    supplier = item["supplier"]
    rule = item["rule"] or "-"
    return "\n".join([
        f"ID: {supplier['supplier_id']}",
        f"Name: {supplier['name']}",
        f"Status: {item['status']} {rule}",
        f"Factory quote: {price_band(supplier)}",
        f"MOQ: {supplier.get('moq')}",
        f"Lead time: {lead_text(supplier)}",
        f"Certifications: {cert_text(supplier)}",
    ])


def cover_body(process, batch_qty, passed, held, rejected, questions, has_design_gaps=False, confirmed_board=None, confirmed_design=None):
    lines = []
    if has_design_gaps:
        lines.append("[DRAFT: design parameters unconfirmed — confirm before sending]")
        lines.append("")
    lines.extend([
        "RFQ summary",
        "Project: AICat desktop robot, first batch",
        f"Process: {process}",
        f"Quantity: {batch_qty} finished units",
    ])
    if confirmed_board:
        lines.extend([
            "",
            "Bare board",
            confirmed_board,
            "Ask for the bare-board unit price and the SMT assembly fee. Component unit prices stay blank.",
        ])
    if confirmed_design:
        lines.extend(["", "Confirmed design parameters"])
        for item in confirmed_design:
            lines.append(f"{DESIGN_PARAM_LABELS[item['key']]}: {item['value']}")
    lines.extend([
        "",
        "Recipients",
    ])
    if passed:
        lines.extend(supplier_block(item) for item in passed)
    else:
        lines.append("No supplier passed the hard rules for this process.")
    lines.extend(["", "On hold (not recipients)"])
    if held:
        lines.extend(supplier_block(item) for item in held)
    else:
        lines.append("None.")
    lines.extend(["", "Rejections (not recipients)"])
    if rejected:
        lines.extend(supplier_block(item) for item in rejected)
    else:
        lines.append("None.")
    lines.extend(["", "Confirmation questions"])
    lines.extend(questions or ["None."])
    return "\n".join(lines) + "\n"


def bom_csv_text(rows):
    fieldnames = [
        "line_no",
        "component_name",
        "specification",
        "mpn",
        "manufacturer",
        "quantity_per_unit",
        "loss_buffer_pct",
        "demand_qty",
        "unit",
        "rohs_status",
        "notes",
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def quality_body(process, ready):
    lines = ["Workmanship and quality"]
    if process == "PCB_Assembly":
        lines.append("Standard: IPC-A-610 Class 2.")
        lines.append("AOI is required for the assembled board.")
    else:
        lines.append("IPC-A-610 Class 2 and AOI apply to the PCB assembly package, not to this molded part.")
    if ready:
        lines.append("")
        lines.append("Ready glossary entries")
        for item in ready:
            lines.append(f"{item['glossary_id']}: {item['requirement']}")
    else:
        lines.append("")
        lines.append("No ready glossary entry applies to this process from the requirements text.")
    return "\n".join(lines) + "\n"


def design_body(process, bare_board=None):
    if process == "Injection_Molding":
        lines = [
            "Design package checklist",
            "The enclosure 3D model is required before tool steel is cut.",
            "Attach that file before sending. It is not in this package.",
            "GD&T is not in this package.",
            "The bare-board specification belongs to the PCB assembly package.",
        ]
    elif bare_board is not None:
        lines = [
            "Bare board",
            board_text(bare_board),
            "Quote the bare-board unit price on this line.",
            "Quote the SMT assembly fee on the assembly-fee line. That fee does not include the parts.",
            "Component unit prices stay blank.",
            "The enclosure 3D model belongs to the injection-molding package.",
        ]
    else:
        lines = [
            "Design package checklist",
            "PCB layer count is not specified.",
            "The enclosure 3D model belongs to the injection-molding package.",
        ]
    return "\n".join(lines) + "\n"


def test_body(process):
    lines = ["Test requirements"]
    if process == "Injection_Molding":
        lines.append("These choices are for the finished product, not mold acceptance.")
        lines.append("None selected means the buyer has not chosen.")
    else:
        lines.append("Select one. None is selected in this draft.")
    lines.extend([
        "[ ] Factory performs the test",
        "[ ] Basic power-on only",
        "[ ] To be added",
    ])
    return "\n".join(lines) + "\n"


def firmware_body(process, chip):
    lines = [
        "Firmware and programming",
        f"Chip from firmware.yaml: {chip}",
    ]
    if process == "PCB_Assembly":
        lines.append("Program this chip on the assembled board.")
        lines.append("The firmware image is not in this package.")
    else:
        lines.append("No firmware is programmed into the molded part.")
        lines.append("The chip is listed so the product identity matches the PCB assembly package.")
    return "\n".join(lines) + "\n"


def packaging_body():
    return "\n".join([
        "Packaging and labeling",
        "Quote the following. No label layout is specified.",
        "- Inner pack, including ESD protection for the assembled board",
        "- Barcode symbology",
        "- Outer carton label fields: part name, quantity, lot code, RoHS mark",
        "",
    ])


def schedule_body(policy):
    days = policy["commercial_terms"]["quote_validity_days"]
    return "\n".join([
        "Schedule",
        f"Quote validity: {days} days.",
        "Reply deadline: to be confirmed by the buyer.",
        "Pilot start date: to be confirmed by the buyer.",
        "Delivery date: to be confirmed by the buyer.",
        "",
    ])


def write_quote_workbook(path, rows, passed, held, rejected, digests, policy, bare_line_no=None):
    book = Workbook()
    quote = book.active
    quote.title = "Quote"
    headers = [
        "line_no",
        "mpn",
        "component_name",
        "demand_qty",
        "ask",
        "unit_price",
        "currency",
        "nre",
        "lead_time_days",
        "moq",
        "exceptions",
    ]
    quote.append(headers)
    for row in rows:
        quote.append([
            int(row["line_no"]),
            row["mpn"],
            row["component_name"],
            row["demand_qty"],
            quote_ask(row, bare_line_no),
            None,
            None,
            None,
            None,
            None,
            None,
        ])
    reference = book.create_sheet("Reference")
    reference.append(["item", "price", "scope"])
    for item, price, scope in known_cost_rows(policy):
        reference.append([item, price, scope])
    reference.append([])
    reference.append(["supplier_id", "name", "factory_quote"])
    for item in passed:
        supplier = item["supplier"]
        reference.append([supplier["supplier_id"], supplier["name"], price_band(supplier)])
    hold = book.create_sheet("Hold")
    hold.append(["supplier_id", "name", "rule", "moq", "certifications"])
    for item in held:
        supplier = item["supplier"]
        hold.append([
            supplier["supplier_id"],
            supplier["name"],
            item["rule"],
            supplier.get("moq"),
            cert_text(supplier),
        ])
    rejections = book.create_sheet("Rejections")
    rejections.append(["supplier_id", "name", "rule"])
    for item in rejected:
        rejections.append([item["supplier_id"], item["supplier"]["name"], item["rule"]])
    manifest = book.create_sheet("Manifest")
    manifest.append(["filename", "sha256"])
    for name, digest in digests:
        manifest.append([name, digest])
    book.save(path)


def draft_rfq(case_dir, suppliers, out_dir):
    case_dir = Path(case_dir)
    out_dir = Path(out_dir)
    root = case_dir.parents[1] if case_dir.parent.name == "cases" else case_dir.parents[0]
    if not (root / "policy.yaml").exists():
        root = case_dir.resolve().parents[1]
    policy = load_policy(root)
    glossary = load_glossary(root)
    active = load_active_processes(case_dir / "requirements.pdf")
    declared, requirements_text = read_declared_qty(case_dir / "requirements.pdf")
    with (case_dir / "bom.csv").open(newline="", encoding="utf-8") as handle:
        raw_rows = list(csv.DictReader(handle))
    batch_check = resolve_batch(
        declared,
        bom_batch_quantities(raw_rows),
        load_batch_choice(case_dir),
        case_dir,
    )
    if batch_check["status"] != "pass":
        raise ValueError(batch_check["source_mismatch_reason"])
    batch_qty = batch_check["batch_qty"]
    expanded = []
    for row in raw_rows:
        item = dict(row)
        item["demand_qty"] = line_demand(
            int(row["quantity_per_unit"]),
            int(row["loss_buffer_pct"]),
            batch_qty,
        )
        expanded.append(item)
    chip = read_chip(case_dir / "firmware.yaml")
    phrase_result = normalize_phrases(colloquial_sentences(requirements_text), glossary["entries"])
    design_items = load_design_params(case_dir, glossary)
    judged, _by_id = judge_case(suppliers, policy, batch_qty, active)
    written = {}
    for process, folder_name in PACKAGES.items():
        if process not in active:
            raise ValueError(f"{process} is not in the requirements process line")
        passed, held, rejected = split_for_process(judged, process)
        bare = bare_board_row(expanded) if process == "PCB_Assembly" else None
        questions = questions_for(process, phrase_result, bare, design_items)
        has_design_gaps = any(q.startswith("[DESIGN-GAP]") for q in questions)
        ready = ready_entries(process, phrase_result, glossary)
        package_dir = out_dir / folder_name
        package_dir.mkdir(parents=True, exist_ok=True)
        process_rows = [row for row in expanded if row["process_category"] == process]
        confirmed = board_text(bare) if bare is not None and not has_design_gaps else None
        confirmed_design = [
            item for item in design_items if item["value"]
        ] if process == "Injection_Molding" else None
        bodies = {
            FILENAMES[0]: cover_body(
                process, batch_qty, passed, held, rejected, questions, has_design_gaps, confirmed, confirmed_design
            ),
            FILENAMES[2]: design_body(process, bare),
            FILENAMES[3]: quality_body(process, ready),
            FILENAMES[4]: test_body(process),
            FILENAMES[5]: firmware_body(process, chip),
            FILENAMES[6]: packaging_body(),
            FILENAMES[7]: "Supply chain terms\n" + commercial_text(policy) + "\n",
            FILENAMES[8]: "Commercial terms\n" + commercial_text(policy) + "\n",
            FILENAMES[9]: schedule_body(policy),
        }
        digests = []
        digest = write_text(package_dir / FILENAMES[0], bodies[FILENAMES[0]])
        digests.append((FILENAMES[0], digest))
        csv_body = bom_csv_text(process_rows)
        csv_digest = sha256_text(csv_body)
        csv_path = package_dir / FILENAMES[1]
        csv_path.write_text(csv_body + f"checksum,{csv_digest}\n", encoding="utf-8")
        digests.append((FILENAMES[1], csv_digest))
        for name in FILENAMES[2:10]:
            digest = write_text(package_dir / name, bodies[name])
            digests.append((name, digest))
        write_quote_workbook(
            package_dir / FILENAMES[10],
            process_rows,
            passed,
            held,
            rejected,
            digests,
            policy,
            None if bare is None else int(bare["line_no"]),
        )
        if process == "PCB_Assembly" and bare is not None and not has_design_gaps:
            for recipient in passed:
                write_text(
                    package_dir / INQUIRY_LETTER,
                    inquiry_letter(batch_qty, recipient, bare),
                )
        if process == "Injection_Molding":
            design_ready = all(item["value"] for item in design_items) and not has_design_gaps and passed
            letter_path = package_dir / INQUIRY_LETTER
            clarification_path = package_dir / CLARIFICATION
            if design_ready:
                if clarification_path.exists():
                    clarification_path.unlink()
                write_text(
                    letter_path,
                    injection_inquiry(batch_qty, passed, design_items),
                )
            else:
                if letter_path.exists():
                    letter_path.unlink()
                write_text(
                    clarification_path,
                    clarification_body(batch_qty, questions, passed, rejected),
                )
        written[folder_name] = {
            "process": process,
            "recipients": [item["supplier_id"] for item in passed],
            "hold": [item["supplier_id"] for item in held],
            "rejected": [item["supplier_id"] for item in rejected],
            "files": FILENAMES,
            "line_count": len(process_rows),
            "has_design_gaps": has_design_gaps,
        }
    return written


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    case_dir = root / "cases" / "esp32_desktop_robot"
    out_dir = root / "out" / "esp32_desktop_robot"
    result = draft_rfq(case_dir, SCRIPTED_SUPPLIERS, out_dir)
    for name, item in result.items():
        print(name, "lines", item["line_count"])
        print("  recipients", item["recipients"])
        print("  hold", item["hold"])
        print("  rejected", item["rejected"])
