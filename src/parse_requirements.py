import re
from pathlib import Path

from docling.document_converter import DocumentConverter

PROSE_TO_PROCESS = {
    "injection-moldedenclosure": "Injection_Molding",
    "PCBassembly": "PCB_Assembly",
}

_BATCH_LINE = re.compile(
    r"(?:First batch quantity|Trial production quantity)\s*:\s*(\d{2,6})",
    re.IGNORECASE,
)


def declared_batch_qty(text):
    match = _BATCH_LINE.search(text or "")
    if match is None:
        return None
    return int(match.group(1))


def _is_batch_sentence(sentence):
    return re.match(r"(?i)(?:first batch quantity|trial production quantity)\b", sentence.strip()) is not None


def read_requirements(path):
    result = DocumentConverter().convert(str(path))
    markdown = result.document.export_to_markdown()
    # This one-page file comes back as a single paragraph. Put each sentence
    # on its own line so the batch, process, and colloquial matchers can see them.
    text = re.sub(r"\s+(Process\s*:)", r"\n\1", markdown)
    text = re.sub(r"\s+(To be confirmed\s*:)", r"\n\1", text)
    text = re.sub(r"\.\s+", ".\n", text)
    text = re.sub(r"([a-z])\s+([A-Z][a-z])", r"\1\n\2", text)
    return text


def sentences_from_text(text):
    body = re.sub(r"^#+.*$", "", text, flags=re.M)
    parts = re.split(r"[。\n]+", body)
    return [part.strip() for part in parts if part.strip()]


def parse_requirements(pdf_path):
    text = read_requirements(pdf_path)
    colloquial = []
    prose_processes = []
    gaps = []
    notes = []
    batch_qty = None

    for sentence in sentences_from_text(text):
        if _is_batch_sentence(sentence):
            found = declared_batch_qty(sentence)
            if found is None:
                raise ValueError(f"batch quantity missing in: {sentence}")
            batch_qty = found
        elif sentence.startswith("Process"):
            raw = re.split(r"[：:]", sentence, maxsplit=1)[1]
            prose_processes = [item.strip() for item in re.split(r"[，,]", raw) if item.strip()]
        elif sentence.startswith("To be confirmed"):
            raw = re.split(r"[：:]", sentence, maxsplit=1)[1]
            gaps = [item.strip().rstrip("。.") for item in re.split(r"[、,，]", raw) if item.strip()]
        elif "BOM" in sentence or "firmware.yaml" in sentence:
            notes.append(sentence)
        else:
            colloquial.append(sentence)

    return {
        "source": Path(pdf_path).name,
        "requirements_text": text,
        "batch_qty": batch_qty,
        "prose_processes": prose_processes,
        "colloquial_requirements": colloquial,
        "gaps": gaps,
        "notes": notes,
    }


def complement_bom(parsed):
    requirements = parsed["requirements"]
    counts = {}
    for component in parsed["components"]:
        process = component["process"]
        counts[process] = counts.get(process, 0) + 1

    links = []
    for phrase in requirements["prose_processes"]:
        canonical = PROSE_TO_PROCESS.get(phrase.replace(" ", ""))
        links.append(
            {
                "pdf_phrase": phrase,
                "bom_process": canonical,
                "bom_lines": counts.get(canonical, 0) if canonical else 0,
            }
        )
    return {
        "links": links,
        "only_in_pdf": {
            "colloquial_requirements": requirements["colloquial_requirements"],
            "gaps": requirements["gaps"],
        },
        "only_in_bom": ["component_name", "mpn", "qty_per_unit", "demand"],
    }


if __name__ == "__main__":
    from parser import parse_bom

    case_dir = Path(__file__).resolve().parents[1] / "cases" / "esp32_desktop_robot"
    parsed = parse_bom(case_dir)
    requirements = parsed["requirements"]
    complement = complement_bom(parsed)

    print("--- unstructured text ---")
    print(requirements["requirements_text"])
    print("batch_qty", requirements["batch_qty"])
    print("prose_processes", requirements["prose_processes"])
    print("colloquial", requirements["colloquial_requirements"])
    print("gaps", requirements["gaps"])
    print("notes", requirements["notes"])
    print("--- complement ---")
    print("bom_lines", len(parsed["components"]))
    for link in complement["links"]:
        print(link)
    print("only_in_pdf", complement["only_in_pdf"])
