from pathlib import Path

import pandas as pd
import yaml

ALIASES = {
    "注塑": "Injection_Molding",
    "注塑外壳": "Injection_Molding",
    "injection_molding": "Injection_Molding",
    "贴片": "PCB_Assembly",
    "smt": "PCB_Assembly",
    "pcb_assembly": "PCB_Assembly",
    "机加工": "CNC_Machining",
    "cnc": "CNC_Machining",
    "cnc_machining": "CNC_Machining",
    "表面处理": "Surface_Treatment",
    "surface_treatment": "Surface_Treatment",
}


def load_defined_processes(root):
    root = Path(root)
    glossary = yaml.safe_load((root / "glossary.yaml").read_text(encoding="utf-8"))
    return set(glossary["processes"])


def classify_process(value, defined_processes):
    if pd.isna(value):
        return "", "missing"
    text = str(value).strip()
    if text == "":
        return "", "missing"
    if text in defined_processes:
        return text, "defined"
    key = text.casefold().replace(" ", "_").replace("-", "_")
    mapped = ALIASES.get(key)
    if mapped in defined_processes:
        return mapped, "defined"
    return text, "undefined"


def normalize_process(components, defined_processes):
    if "process" not in components.columns:
        raise ValueError("components DataFrame requires a process column")
    frame = components.copy()
    classified = [classify_process(value, defined_processes) for value in frame["process"]]
    frame["process_normalized"] = [item[0] for item in classified]
    frame["process_status"] = [item[1] for item in classified]
    return frame


if __name__ == "__main__":
    from parser import parse_bom

    root = Path(__file__).resolve().parents[1]
    case_dir = root / "cases" / "esp32_desktop_robot"
    parsed = parse_bom(case_dir)
    components = pd.DataFrame(parsed["components"])
    defined = load_defined_processes(root)
    result = normalize_process(components, defined)

    print("defined", sorted(defined))
    print(result["process_status"].value_counts().to_string())
    undefined = result.loc[result["process_status"] == "undefined", "process"]
    missing = result.loc[result["process_status"] == "missing", "line_no"]
    print("undefined", undefined.value_counts().to_dict())
    print("missing lines", missing.tolist())
