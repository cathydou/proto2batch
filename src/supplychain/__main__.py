"""One local run of the four tools. Writes trace.json, report.html, and the RFQ packs that the BOM contains."""

import json
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from category_bridge import load_suppliers
from draft_rfq import FILENAMES
from report import write_report
from supplychain.tools.draft_rfq import draft_rfq_tool
from supplychain.tools.filter_suppliers import filter_suppliers_tool
from supplychain.tools.normalize_process import normalize_process_tool
from supplychain.tools.parse_bom import parse_bom


def project_root(case_dir):
    case_dir = case_dir.resolve()
    if case_dir.parent.name == "cases":
        return case_dir.parents[1]
    return case_dir.parents[1]


def as_object(value):
    if isinstance(value, str):
        return json.loads(value)
    return value


def step_status(name, output):
    status = output.get("status")
    if status is None and name == "normalize_process" and "matches" in output and "gaps" in output:
        return "pass"
    if status is None:
        return "error"
    return status


def run(case_arg):
    case_dir = Path(case_arg)
    if not case_dir.is_dir():
        raise FileNotFoundError(f"case directory not found: {case_dir}")
    root = project_root(case_dir)
    out_dir = root / "out" / case_dir.resolve().name
    out_dir.mkdir(parents=True, exist_ok=True)
    case_text = str(case_dir)
    tools = []
    overall = "pass"

    def record(name, tool_input, produce):
        nonlocal overall
        started = time.perf_counter()
        try:
            output = as_object(produce())
        except Exception as exc:
            output = {"status": "error", "message": str(exc)}
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        status = step_status(name, output)
        tools.append({
            "name": name,
            "input": tool_input,
            "output": output,
            "elapsed_ms": elapsed_ms,
            "status": status,
        })
        if status != "pass":
            overall = status
        return status

    status = record("parse_bom", {"case_dir": case_text}, lambda: parse_bom(case_text))
    if status == "pass":
        status = record(
            "normalize_process",
            {"case_dir": case_text},
            lambda: normalize_process_tool(case_text),
        )
    if status == "pass":
        status = record(
            "filter_suppliers",
            {"case_dir": case_text},
            lambda: filter_suppliers_tool(case_text),
        )
    if status == "pass":
        status = record(
            "draft_rfq",
            {"case_dir": case_text, "out_dir": str(out_dir)},
            lambda: draft_rfq_tool(case_text, str(out_dir)),
        )
        if status == "pass":
            try:
                write_report(case_dir, load_suppliers(root), out_dir)
            except Exception as exc:
                overall = "error"
                tools.append({
                    "name": "report",
                    "input": {"case_dir": case_text, "out_dir": str(out_dir)},
                    "output": {"status": "error", "message": str(exc)},
                    "elapsed_ms": 0,
                    "status": "error",
                })

    trace_path = out_dir / "trace.json"
    trace_path.write_text(
        json.dumps(
            {
                "case_dir": case_text,
                "out_dir": str(out_dir.resolve()),
                "status": overall,
                "tools": tools,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    if overall != "pass":
        print(trace_path)
        return 1

    draft_out = next(item["output"] for item in tools if item["name"] == "draft_rfq")
    folders = list((draft_out.get("packages") or {}))
    missing = []
    for folder in folders:
        for name in FILENAMES:
            if not (out_dir / folder / name).is_file():
                missing.append(f"{folder}/{name}")
    if missing or not (out_dir / "report.html").is_file():
        print("missing " + ", ".join(missing))
        return 1

    print(trace_path)
    print(out_dir / "report.html")
    for folder in folders:
        print(out_dir / folder)
    return 0


def main(argv):
    if len(argv) != 3 or argv[1] != "run":
        raise SystemExit("usage: python -m supplychain run <case_dir>")
    raise SystemExit(run(argv[2]))


if __name__ == "__main__":
    main(sys.argv)
