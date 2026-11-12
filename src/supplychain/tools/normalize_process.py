"""
normalize_process — Sprint 2 Tool 2

Reads a case directory, extracts colloquial sentences from requirements.pdf,
then maps them to glossary entries using normalize_phrases().

Only entries with status == "ready" count as written requirements.
SPI-FINISH is needs_human — it remains unselected (no grade chosen).
Sentences with no matching entry go into gaps with value=null.

Returns JSON with keys:
  matches  list of {source_phrase, glossary_id, requirement, status}
  gaps     list of {source_phrase, value}
"""

import json
from pathlib import Path

from parse_requirements import read_requirements
from normalize_process import load_glossary, normalize_phrases
from draft_rfq import colloquial_sentences


def normalize_process_tool(case_dir: str) -> str:
    """
    Parameters
    ----------
    case_dir : str
        Absolute or relative path to the case directory.
        Must contain: requirements.pdf

    Returns
    -------
    JSON string with keys:
      matches  list[{source_phrase, glossary_id, requirement, status}]
      gaps     list[{source_phrase, value}]
    """
    try:
        path = Path(case_dir)
        req_path = path / "requirements.pdf"
        if not req_path.exists():
            raise FileNotFoundError(f"requirements.pdf not found in {path}")

        # Resolve project root (two levels up from case dir when inside cases/)
        if path.parent.name == "cases":
            root = path.parents[1]
        else:
            root = path.resolve().parents[1]
        if not (root / "glossary.yaml").exists():
            root = Path(__file__).resolve().parents[3]

        text = read_requirements(req_path)
        sentences = colloquial_sentences(text)
        glossary = load_glossary(root)
        result = normalize_phrases(sentences, glossary["entries"])

        return json.dumps(result, ensure_ascii=False, indent=2)
    except (FileNotFoundError, ValueError) as exc:
        return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)
