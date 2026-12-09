"""Deterministic keyword-based pre-fill suggestions for missing process and MPN.

Rules are pure regex / substring matches — no LLM calls, no guessing.
All results carry status='suggested' and are only shown as drafts.
They must never be written to engineer_answers.yaml without explicit human confirmation.

Exported functions
------------------
suggest_process(row)   -> str | None   e.g. "Injection_Molding" or None
suggest_mpn(row)       -> str | None   e.g. "1N5817" or "leave blank"
batch_suggestions(rows) -> list[dict]  one suggestion record per row
"""

import re

# ---------------------------------------------------------------------------
# Process suggestion rules (ordered — first match wins)
# Each rule is (description, test_fn) -> process_name
# ---------------------------------------------------------------------------

# MPN patterns that imply a standard part number is embedded in the name.
# No \b word-boundary because Chinese characters are not ASCII word chars.
# We use (?<![A-Za-z0-9]) lookbehind so the token is not part of a longer ASCII run.
_MPN_PART_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])("
    r"1N\d{4}[A-Z]*"            # 1N4148, 1N5817 …
    r"|S\d{4}[A-Z]*"            # S8050, S9013 …
    r"|BC\d{3}[A-Z]*"           # BC547 …
    r"|2N\d{4}[A-Z]*"           # 2N3904 …
    r"|KCD\d+"                  # KCD1, KCD2 …
    r"|013L"                    # specific part number
    r"|GL\d{4}"                 # GL5549 …
    r"|AMS\d+"                  # AMS1117 …
    r"|LM\d{3,4}[A-Z]*"        # LM317, LM358 …
    r"|ESP\d+[A-Z\-]*\w*"       # ESP32, ESP8266 …
    r"|STM\d+[A-Za-z\d\-]*"    # STM32F103 …
    r"|CH\d{3,4}[A-Z]*"        # CH340, CH341 …
    r"|CP\d{4}[A-Z]*"          # CP2102 …
    r")",
    re.IGNORECASE,
)

# Keywords: notes that hint Injection_Molding (material + weight)
_INJ_NOTES_PATTERN = re.compile(
    r"(?:ABS|PC|PP|PETG|PA|NYLON|HDPE|LDPE)[^。\n]*?(?:\d+\s*(?:克|g)\b)",
    re.IGNORECASE,
)

# Component name keyword sets
_PCB_KEYWORDS = frozenset([
    "线路板", "pcb", "led", "电阻", "电容", "二极管", "三极管", "集成块",
    "晶体管", "mosfet", "芯片", "ic", "mcu", "贴片", "插件",
])
_PKG_KEYWORDS = frozenset([
    "纸箱", "包装箱", "尼龙袋", "格板", "说明书", "包装袋", "彩盒", "内衬",
])
_HW_KEYWORDS = frozenset([
    "螺丝", "自攻", "支架", "开关", "电瓶", "太阳能板", "线束",
    "排线", "螺母", "垫片", "铆钉", "销钉", "弹片", "弹簧",
    "导线", "电线", "连接线", "端子",
])
_NON_BOM_KEYWORDS = frozenset([
    "人工费", "其它", "其他", "测试费", "运费", "加工费", "管理费",
])
_ASM_KEYWORDS = frozenset(["焊锡丝", "胶水", "助焊剂", "锡膏", "散热硅脂"])


def _norm_name(text: str) -> str:
    return str(text).strip().lower()


def suggest_process(row: dict) -> str | None:
    """Return a suggested process name, or None if no rule fires."""
    name = _norm_name(row.get("component_name") or "")
    notes = str(row.get("notes") or "").strip()
    spec = str(row.get("specification") or "").strip()

    # Non_BOM_Cost (highest priority)
    for kw in _NON_BOM_KEYWORDS:
        if kw.lower() in name:
            return "Non_BOM_Cost"

    # Injection_Molding: notes mention material + weight
    if _INJ_NOTES_PATTERN.search(notes) or _INJ_NOTES_PATTERN.search(spec):
        return "Injection_Molding"

    # Packaging
    for kw in _PKG_KEYWORDS:
        if kw.lower() in name:
            return "Packaging"

    # Hardware
    for kw in _HW_KEYWORDS:
        if kw.lower() in name:
            return "Hardware"

    # Assembly consumables
    for kw in _ASM_KEYWORDS:
        if kw.lower() in name:
            return "Assembly"

    # PCB / electronics
    for kw in _PCB_KEYWORDS:
        if kw.lower() in name:
            return "PCB_Assembly"

    return None


def suggest_mpn(row: dict) -> str | None:
    """Return a suggested MPN from the component name, or 'leave blank', or None."""
    name = str(row.get("component_name") or "").strip()
    mpn_col = str(row.get("mpn") or "").strip()

    # Already has an MPN — no suggestion needed
    if mpn_col:
        return None

    # Try to find a recognisable part number embedded in the name
    match = _MPN_PART_PATTERN.search(name)
    if match:
        return match.group(1).upper()

    # For packaging / non-BOM rows, suggest leave blank
    norm = _norm_name(name)
    for kw in _PKG_KEYWORDS | _NON_BOM_KEYWORDS:
        if kw.lower() in norm:
            return "leave blank"

    return None


def batch_suggestions(rows: list[dict]) -> list[dict]:
    """
    For every row that is missing a process or has no MPN, produce one
    suggestion record. Status is always 'suggested'.

    Returns a list of dicts with keys:
        line_no         str
        component_name  str
        unit            str
        notes           str
        suggested_process  str | None
        suggested_mpn      str | None
    """
    results = []
    for row in rows:
        process = str(row.get("process_category") or "").strip()
        mpn = str(row.get("mpn") or "").strip()
        manufacturer = str(row.get("manufacturer") or "").strip()
        needs_process = not process
        needs_mpn = mpn == "" or manufacturer == "待定"
        if not needs_process and not needs_mpn:
            continue
        entry: dict = {
            "line_no": str(row.get("line_no") or "").strip(),
            "component_name": str(row.get("component_name") or "").strip(),
            "unit": str(row.get("unit") or "").strip(),
            "notes": str(row.get("notes") or "").strip(),
            "status": "suggested",
        }
        if needs_process:
            entry["suggested_process"] = suggest_process(row)
        if needs_mpn:
            entry["suggested_mpn"] = suggest_mpn(row)
        results.append(entry)
    return results
