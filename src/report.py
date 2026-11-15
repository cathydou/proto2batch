import csv
import html
from pathlib import Path

from openpyxl import load_workbook

from draft_rfq import (
    CLARIFICATION,
    FILENAMES,
    INQUIRY_LETTER,
    PACKAGES,
    SCRIPTED_SUPPLIERS,
    colloquial_sentences,
    judge_case,
    known_cost_rows,
    load_design_params,
    split_for_process,
)
from filter_suppliers import certification_met, load_policy
from normalize_process import load_glossary, normalize_phrases
from parse_requirements import PROSE_TO_PROCESS
from parser import parse_bom

SECTION_HEADINGS = (
    "Recipients",
    "On hold (not recipients)",
    "Rejections (not recipients)",
    "Confirmation questions",
)

BLANK_QUOTE_COLUMNS = (
    "unit_price",
    "currency",
    "nre",
    "lead_time_days",
    "moq",
    "exceptions",
)


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def active_processes(requirements):
    prose = {key.casefold(): value for key, value in PROSE_TO_PROCESS.items()}
    names = []
    for item in requirements["prose_processes"]:
        key = item.replace(" ", "").casefold()
        if key not in prose:
            raise ValueError(f"requirements process has no category: {item}")
        names.append(prose[key])
    if not names:
        raise ValueError("requirements text has no process line")
    return names


def read_body(path):
    text = path.read_text(encoding="utf-8")
    marker = "\n\nSHA-256:"
    if marker not in text:
        raise ValueError(f"{path} has no SHA-256 footer")
    return text.split(marker, 1)[0].strip()


def cover_sections(text):
    found = {}
    current = None
    bucket = []
    for line in text.splitlines():
        if line in SECTION_HEADINGS:
            if current is not None:
                found[current] = bucket
            current = line
            bucket = []
            continue
        if current is not None:
            bucket.append(line)
    if current is not None:
        found[current] = bucket
    missing = [name for name in SECTION_HEADINGS if name not in found]
    if missing:
        raise ValueError(f"cover is missing {', '.join(missing)}")
    return found


def ids_in(lines):
    found = []
    for line in lines:
        if line.startswith("ID: "):
            found.append(line.split(": ", 1)[1].strip())
    return found


def bom_rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        rows = [row for row in csv.DictReader(handle) if row["line_no"] != "checksum"]
    if not rows:
        raise ValueError(f"{path} has no component rows")
    return rows


def quote_sheet(path):
    book = load_workbook(path, read_only=True, data_only=True)
    sheet = book["Quote"]
    rows = list(sheet.iter_rows(values_only=True))
    book.close()
    header = list(rows[0])
    data = rows[1:]
    missing = [name for name in BLANK_QUOTE_COLUMNS if name not in header]
    if missing:
        raise ValueError(f"{path} quote sheet is missing {', '.join(missing)}")
    indexes = [header.index(name) for name in BLANK_QUOTE_COLUMNS]
    filled = []
    for row in data:
        for index in indexes:
            if row[index] is not None:
                filled.append(row[header[0]])
                break
    return {
        "header": header,
        "data": data,
        "filled_blank_columns": filled,
    }


def rule_detail(item, policy, batch_qty, active):
    supplier = item["supplier"]
    status = item["status"]
    rule = item["rule"]
    if status == "pass":
        return "Passes the order-size and certification rules. No quote is stored on the factory record."
    if rule == "R5":
        asked = [role_name(name) for name in active]
        if len(asked) > 1:
            asked_text = ", ".join(asked[:-1]) + " and " + asked[-1]
        else:
            asked_text = asked[0]
        return (
            f"This factory does {role_name(supplier['category'])}. "
            f"This run asks only {asked_text} factories."
        )
    if rule == "R2":
        missing = [
            required
            for required in policy["certifications_required"]
            if not certification_met(supplier, required)
        ]
        return (
            "The factory record does not declare "
            + ", ".join(missing)
            + ". ISO9001 is the factory quality system. RoHS is a product-compliance statement on the same record."
        )
    if rule == "R1":
        return (
            f"Minimum order is {supplier['moq']} finished units, "
            f"above the team ceiling of {policy['max_moq']} finished units."
        )
    if rule == "R6":
        return (
            f"Minimum order is {supplier['moq']} finished units, "
            f"above this batch of {batch_qty} finished units."
        )
    if status == "incomplete":
        return "A required number is missing, so later rules were not applied."
    raise ValueError(f"unknown judgment for {supplier['supplier_id']}: {status} {rule}")


def rows_html(headers, records):
    head = "".join(f"<th>{esc(name)}</th>" for name in headers)
    body = []
    for record in records:
        cells = "".join(f"<td>{cell}</td>" for cell in record)
        body.append(f"<tr>{cells}</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


ROLE = {
    "Injection_Molding": "injection molding",
    "PCB_Assembly": "PCB assembly",
    "CNC_Machining": "CNC machining",
    "Assembly": "assembly",
    "Packaging": "packaging",
    "Hardware": "hardware",
}

def role_name(process):
    return ROLE.get(process, process)


def english_join(items):
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + ", and " + items[-1]


def factory_label(supplier):
    return f"{supplier['supplier_id']} {supplier['name']}"


def labels_for(ids, judged):
    by_id = {item["supplier_id"]: item for item in judged}
    names = [factory_label(by_id[supplier_id]["supplier"]) for supplier_id in ids]
    return ", ".join(names) if names else "none"


def pack_line(pack, judged):
    text = (
        f"{pack['folder']}, {pack['line_count']} lines. "
        f"Recipients: {labels_for(pack['recipients'], judged)}."
    )
    if pack["rejected"]:
        text += f" Not recipients: {labels_for(pack['rejected'], judged)}."
    if pack["held"]:
        text += f" On hold: {labels_for(pack['held'], judged)}."
    return text


def outside_line(judged, asked_phrase):
    outside = [
        item for item in judged
        if item["supplier"]["category"] not in PACKAGES
    ]
    if not outside:
        return ""
    names = ", ".join(factory_label(item["supplier"]) for item in outside)
    if len(outside) == 1:
        lead = f"{names} is not a recipient of either pack."
    else:
        lead = f"{names} are not recipients of either pack."
    return f"{lead} This run asks only {asked_phrase} factories."


def package_block(process, folder, judged, out_dir):
    package_dir = out_dir / folder
    missing = [name for name in FILENAMES if not (package_dir / name).is_file()]
    if missing:
        raise ValueError(f"{folder} is missing {', '.join(missing)}")
    cover = read_body(package_dir / FILENAMES[0])
    sections = cover_sections(cover)
    passed, held, rejected = split_for_process(judged, process)
    expected = {
        "Recipients": [item["supplier_id"] for item in passed],
        "On hold (not recipients)": [item["supplier_id"] for item in held],
        "Rejections (not recipients)": [item["supplier_id"] for item in rejected],
    }
    for heading, ids in expected.items():
        found = ids_in(sections[heading])
        if found != ids:
            raise ValueError(f"{folder} {heading} is {found}, judgment is {ids}")
    questions = [line for line in sections["Confirmation questions"] if line.strip()]
    components = bom_rows(package_dir / FILENAMES[1])
    quote = quote_sheet(package_dir / FILENAMES[10])
    shown = [components[0]]
    for row in components:
        if int(row["quantity_per_unit"]) > 1:
            shown.append(row)
            break
    header = quote["header"]
    first = quote["data"][0]
    return {
        "process": process,
        "folder": folder,
        "line_count": len(components),
        "recipients": expected["Recipients"],
        "held": expected["On hold (not recipients)"],
        "rejected": expected["Rejections (not recipients)"],
        "questions": questions,
        "rows": shown,
        "quality": read_body(package_dir / FILENAMES[3]),
        "tests": read_body(package_dir / FILENAMES[4]),
        "quote_filled": quote["filled_blank_columns"],
        "quote_example": {
            "line_no": first[header.index("line_no")],
            "mpn": first[header.index("mpn")],
            "component_name": first[header.index("component_name")],
            "demand_qty": first[header.index("demand_qty")],
        },
    }


def decision_rows(judged, policy, batch_qty, active):
    records = []
    for item in judged:
        supplier = item["supplier"]
        status = item["status"]
        label = status if item["rule"] is None else f"{status} {item['rule']}"
        records.append((
            esc(factory_label(supplier)),
            esc(role_name(supplier["category"])),
            esc(f"{supplier.get('moq')} finished units"),
            f'<span class="status-{esc(status)}">{esc(label)}</span>',
            esc(rule_detail(item, policy, batch_qty, active)),
        ))
    return records


def phrase_summary(phrases):
    sentences = []
    for item in phrases["matches"]:
        sentence = str(item["source_phrase"]).rstrip(".")
        if item["status"] == "ready":
            sentences.append(
                f"\"{sentence}\" is written as {item['glossary_id']}: {item['requirement']}"
            )
        else:
            sentences.append(
                f"\"{sentence}\" matches {item['glossary_id']}. {item['requirement']} No grade is selected."
            )
    for item in phrases["gaps"]:
        sentence = str(item["source_phrase"]).rstrip(".")
        sentences.append(f"\"{sentence}\" matches no entry, so its value stays empty.")
    return " ".join(sentences)


def render_report(case_dir, suppliers, out_dir):
    case_dir = Path(case_dir)
    out_dir = Path(out_dir)
    root = case_dir.parents[1] if case_dir.parent.name == "cases" else case_dir.parents[0]
    if not (root / "policy.yaml").exists():
        root = case_dir.resolve().parents[1]
    parsed = parse_bom(case_dir)
    policy = load_policy(root)
    glossary = load_glossary(root)
    requirements = parsed["requirements"]
    active = active_processes(requirements)
    phrases = normalize_phrases(
        colloquial_sentences(parsed["requirements_text"]),
        glossary["entries"],
    )
    batch = parsed["batch_check"]
    line_counts = {}
    for component in parsed["components"]:
        line_counts[component["process"]] = line_counts.get(component["process"], 0) + 1
    left_order = ["Assembly", "Packaging", "Hardware"]
    left_names = [name for name in line_counts if name not in PACKAGES]
    left_names.sort(key=lambda name: left_order.index(name) if name in left_order else 99)
    left_out_phrase = english_join([
        f"{line_counts[name]} {role_name(name)} lines" for name in left_names
    ])
    asked_phrase = english_join([role_name(name) for name in active])
    total_lines = sum(line_counts.values())
    ceiling = f"{policy['finished_robot_cost_ceiling']} {policy['currency']}"
    moq_ceiling = policy["max_moq"]
    injection_lines = line_counts.get("Injection_Molding", 0)
    smt_lines = line_counts.get("PCB_Assembly", 0)
    design_items = load_design_params(case_dir, glossary)
    design_ready = all(item["value"] for item in design_items)
    if design_ready:
        design_sentence = (
            "The person wrote material PC-ABS, wall thickness 1.8 mm, draft angle 1°, "
            "tolerance grade MT3, and surface grade SPI-B1 into design_params.yaml. "
            "The injection inquiry copies those words."
        )
        injection_sentence = (
            f"The injection pack has the {injection_lines} molded lines. "
            "It copies the five values from design_params.yaml into an inquiry letter to the mold shops that passed."
        )
        grade_sentence = "Those five values are the person's words, copied into the letter."
    else:
        design_sentence = (
            "Material grade, wall thickness, and draft angle are unconfirmed on this case for the same reason. "
            "This version does not calculate them from a drawing."
        )
        injection_sentence = (
            f"The injection pack has the {injection_lines} molded lines and a clarification list for the engineer. "
            "It does not write an inquiry to a mold shop."
        )
        grade_sentence = "Material grade, wall thickness, draft angle, and surface grade stay blank for a person."
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>SupplyChain-Agent</title>",
        "<style>",
        "html { color-scheme: light; }",
        "body { margin: 0 auto; max-width: 1200px; padding: 32px 24px 64px; background: #fff; font: 18px/1.5 Georgia, serif; color: #1a1a1a; }",
        "h1 { font-size: 34px; line-height: 1.2; margin-bottom: 8px; }",
        "h2 { font-size: 24px; margin-top: 36px; }",
        ".columns { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; align-items: start; }",
        ".stack h2 { margin-top: 0; }",
        ".stack pre + h2 { margin-top: 28px; }",
        "pre { white-space: pre-wrap; margin: 0; font: 14px/1.45 ui-monospace, monospace; background: #f7f7f7; padding: 12px; border: 1px solid #ccc; }",
        "table { border-collapse: collapse; width: 100%; margin: 12px 0 20px; font: 15px/1.4 ui-sans-serif, sans-serif; }",
        "th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; vertical-align: top; overflow-wrap: break-word; }",
        "th { background: #f3f3f3; }",
        "@media (max-width: 800px) { .columns { grid-template-columns: 1fr; } }",
        "</style>",
        "</head>",
        "<body>",
        "<h1>SupplyChain-Agent</h1>",
        "<h2>Problem</h2>",
        "<p>A team can have a working prototype and a working electronic BOM and still have no written inquiry for the first batch. "
        f"This version stops when that inquiry is written. This case is {esc(batch.get('batch_qty', batch['declared_qty']))} finished robots, a {esc(total_lines)}-line BOM, and factories for {esc(asked_phrase)}.</p>",
        "<p>The requirements are ordinary sentences. \"The surface should be smooth\" does not select SPI-B1 or SPI-C1. "
        "\"The ears should be a little soft\" does not name a hardness. Rewriting either sentence as a selected grade would put a choice in the pack that the team did not make. "
        + design_sentence + "</p>",
        "<p>A pack can be addressed to a factory that cannot take the batch. A mold shop with a minimum of 5,000 cannot take "
        f"{esc(batch.get('batch_qty', batch['declared_qty']))}. A record that does not declare RoHS is not a recipient. A CNC shop is not part of a buy that asks for {esc(asked_phrase)}. "
        "The purchase quantity is not the batch size. Each line has its own quantity and its own scrap allowance.</p>",
        "<h2>How it runs</h2>",
        "<p>IBM Bob runs this job. It does not draft the inquiry and it does not pick a grade. "
        "Context Forge is the one MCP endpoint Bob connects to. Bob calls four tools there, in order. Each tool reads files and returns a result.</p>",
        "<p><strong>parse_bom</strong> reads the requirements page, the BOM, and the firmware note. "
        "When both batch declarations agree, that quantity is the batch. For every line it computes the purchase quantity: the batch times the quantity on that line, plus that line's scrap allowance. "
        "When the two declarations disagree, this tool stops and no pack is written.</p>",
        "<p><strong>normalize_process</strong> reads glossary.yaml. A sentence is copied into the inquiry only when that file has a finished requirement. "
        + esc(phrase_summary(phrases))
        + " The model is not asked to fill the missing grade.</p>",
        "<p><strong>filter_suppliers</strong> reads policy.yaml. The first matching rule is the reason. "
        f"The factory must be doing {esc(asked_phrase)} for this buy. Its record must list ISO9001, the factory quality system. "
        "Its record must declare RoHS, a product-compliance statement on that record, not a third-party certificate attached here. "
        f"Its minimum order must not be above {esc(moq_ceiling)} finished robots. A factory that fails is not a recipient. "
        f"Price is not a reason to refuse a factory. {esc(ceiling)} is the ceiling for one finished robot.</p>",
        "<p><strong>draft_rfq</strong> writes two packs when the batch check passes, 11 files each. "
        f"The SMT pack has the {esc(smt_lines)} assembly lines. When the bare-board line states the layer count, it also writes an inquiry letter to the assembly shop that passed. "
        + injection_sentence + " "
        + (
            f"The {esc(left_out_phrase)} are not in either pack, because this buy does not ask for those processes. "
            if left_out_phrase else ""
        )
        + "Unit price, NRE, lead time, and minimum order are blank for the factory. "
        + grade_sentence + " "
        "When the PCB line states the layer count, the SMT cover copies that bare-board specification and does not open with [DRAFT]. "
        "The factory is asked for the bare-board price and the assembly fee. Component unit prices stay blank, and the assembly fee does not include the parts.</p>",
        "<p>When the batch check passes, the same case files produce the same packs. The glossary, the rules, and the quantities come from those files and from the tools, not from a paragraph Bob composed.</p>",
    ]
    if parsed["status"] != "pass":
        parts.extend([
            "<h2>This case</h2>",
            f"<p>{esc(batch['source_mismatch_reason'])}</p>",
            "<p>Factory decisions and inquiry packs are not written while the batch quantity conflicts.</p>",
            "</body></html>",
        ])
        return "\n".join(parts) + "\n"

    judged, _by_id = judge_case(suppliers, policy, parsed["batch_qty"], active)
    for process, folder in PACKAGES.items():
        package_block(process, folder, judged, out_dir)
    letter = read_body(out_dir / "rfq_smt" / INQUIRY_LETTER)
    injection_letter_path = out_dir / "rfq_injection" / INQUIRY_LETTER
    if injection_letter_path.is_file():
        injection_title = "Injection inquiry letter"
        injection_body = read_body(injection_letter_path)
    else:
        injection_title = "Injection clarification"
        injection_body = read_body(out_dir / "rfq_injection" / CLARIFICATION)
    parts.extend([
        "<h2>This case</h2>",
        *(
            [
                "<h2>Quantity decision</h2>",
                "<pre>"
                + esc(f"Question: {batch['ask']}\nAnswer: {batch['answer']}")
                + "</pre>",
                f"<p>Purchase quantities use {esc(batch['answer'])} finished units.</p>",
            ]
            if batch.get("answer") is not None
            else [
                f"<p>The requirements page and the BOM notes both say {esc(batch['declared_qty'])} finished robots, so that quantity is used.</p>",
            ]
        ),
        "<p>The six factories below are the demonstration set, not the whole catalog. None of them has a quote on record.</p>",
        '<div class="columns">',
        "<section>",
        "<h2>Factory screen</h2>",
        rows_html(
            ["Factory", "Work", "Minimum order", "Result", "Reason"],
            decision_rows(judged, policy, parsed["batch_qty"], active),
        ),
        "</section>",
        '<section class="stack">',
        "<h2>SMT inquiry letter</h2>",
        f"<pre>{esc(letter)}</pre>",
        f"<h2>{esc(injection_title)}</h2>",
        f"<pre>{esc(injection_body)}</pre>",
        "</section>",
        "</div>",
        *([
            "<p>" + esc(outside_line(judged, asked_phrase)) + "</p>",
        ] if outside_line(judged, asked_phrase) else []),
        "<p>Buyer cost notes for this robot. They are not quotes from those factories.</p>",
        rows_html(
            ["Thing", "Cost note"],
            [
                (esc(item), esc(f"{price}. {scope}"))
                for item, price, scope in known_cost_rows(policy)
            ],
        ),
        "<h2>What this version does not do</h2>",
        "<p>The packs are written. They are not sent. There is no connection to a live supplier and no automatic email. "
        "A returned quote is not compared. Lead time is not negotiated. Mold cost is not split. "
        f"Price is not a reason to refuse a factory, and {esc(ceiling)} is not used as a screen. "
        "The certification check reads the text on the factory record. On the sample records that text is the supplier's own statement, and this version does not verify a certificate. "
        "Delay, quality drift, and shortage chasing after production are outside this run. "
        "A pack whose cover begins with [DRAFT] contains open design parameters; a person confirms those values before the pack is sent. "
        "Component-level MOQ is not checked. The BOM has no MOQ field per line; a person verifies that each part is available at the required quantity before committing to an order. "
        + (
            "The five values in the injection letter were written by the person. A person reviews that letter before it is sent, and confirms a returned quote before any order."
            if design_ready else
            "A person still confirms the empty grades before a tool is cut, and confirms a returned quote before any order."
        )
        + "</p>",
        "</body></html>",
    ])
    return "\n".join(parts) + "\n"


def write_report(case_dir, suppliers, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "report.html"
    path.write_text(render_report(case_dir, suppliers, out_dir), encoding="utf-8")
    return path


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    case_dir = root / "cases" / "esp32_desktop_robot"
    out_dir = root / "out" / "esp32_desktop_robot"
    path = write_report(case_dir, SCRIPTED_SUPPLIERS, out_dir)
    print(path)
