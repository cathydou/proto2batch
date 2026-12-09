import csv
import hashlib
import io
import re
from pathlib import Path

import yaml

from openpyxl import Workbook

from case_questions import (
    colloquial_sentences,
    line_purchase_qty,
    load_answers,
    load_design_params,
    packs_for_rows,
    rows_for_kind,
)
from filter_suppliers import judge_category, judge_matched, load_policy
from parse_requirements import read_requirements
from normalize_process import load_glossary, normalize_phrases
from parser import read_chip

PACKAGES = {
    "Injection_Molding": "rfq_injection",
    "PCB_Assembly": "rfq_smt",
}

INQUIRY_LETTER = "inquiry_letter.txt"
CLARIFICATION = "parameter_completion.txt"
DESIGN_PARAMS_FILE = "design_params.yaml"
DESIGN_PARAM_KEYS = ("Material", "Wall thickness", "Draft angle", "Tolerance grade", "Surface grade")
DESIGN_PARAM_LABELS = {key: key for key in DESIGN_PARAM_KEYS}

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
    "Material": ("Injection_Molding", "Material is not specified."),
    "Wall thickness": ("Injection_Molding", "Wall thickness is not specified."),
    "Draft angle": ("Injection_Molding", "Draft angle is not specified."),
    "Tolerance grade": ("Injection_Molding", "Tolerance grade is not specified."),
    "PCB layer count": ("PCB_Assembly", "PCB layer count is not specified."),
}

# Costs named by the buyer. These are not factory quotes.
KNOWN_COSTS = [
    ("ESP32-S3R8", "about 9.6 CNY each", "One chip. Included in the soldered-board figure."),
    ("Molded parts of one product", "a few CNY", "Not a steel tool, and not one accessory price."),
    ("Bus servo", "a few CNY each", "One bus servo."),
    ("Soldered board", "about 30 CNY", "One board with its parts soldered, including the ESP32-S3R8."),
]


def known_cost_rows(policy):
    return list(KNOWN_COSTS)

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


def read_bom(case_dir, batch_qty):
    from bom_ingestor import ingest_bom

    ingested = ingest_bom(case_dir)
    if ingested["status"] != "pass":
        raise ValueError(ingested.get("ask") or "The BOM file needs an answer before it can be read.")
    rows = ingested["rows"]
    answers = load_answers(case_dir)
    expanded = []
    for row in rows:
        item = dict(row)
        item["demand_qty"] = line_purchase_qty(row, batch_qty, answers)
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


CERT_EN = {
    "FSC(需按单确认)": "FSC (confirm per order)",
    "GB/CE/UN/UL(聚合物页自称，证书号未核)": "GB/CE/UN/UL (claimed on the polymer page; certificate number not verified)",
    "IATF16949(原TS16949)": "IATF16949 (formerly TS16949)",
    "IATF16949(官网自称)": "IATF16949 (claimed on the website)",
    "IATF16949(官网自称，证书编号未核)": "IATF16949 (claimed on the website; certificate number not verified)",
    "ISO(官网有证书栏目，证书编号未核到)": "ISO (certificate section on the website; certificate number not verified)",
    "ISO(官网自称)": "ISO (claimed on the website)",
    "ISO(官网自称ISO认证体系，证书号未核到)": "ISO (management system claimed on the website; certificate number not verified)",
    "ISO13485(官网自称)": "ISO13485 (claimed on the website)",
    "ISO14001(历史认证资料)": "ISO14001 (historical certificate record)",
    "ISO9001(官网自称严格执行)": "ISO9001 (claimed as strictly followed on the website)",
    "ISO9001(百科写1999年取得，现行证书未核)": "ISO9001 (encyclopedia says obtained in 1999; current certificate not verified)",
    "ISO9001(集团层面，CNC页证书号未核到)": "ISO9001 (group level; certificate number not found on the CNC page)",
    "ISO9001(集团层面，纸盒页证书号未核到)": "ISO9001 (group level; certificate number not found on the carton page)",
    "ISO9001:2000(官网旧版表述)": "ISO9001:2000 (older wording on the website)",
    "ISO9001:2016(官网自称)": "ISO9001:2016 (claimed on the website)",
    "RoHS(LinkedIn自称+官网无铅工艺)": "RoHS (claimed on LinkedIn; lead-free process on the website)",
    "RoHS(全程ROHS工艺)": "RoHS (lead-free process throughout)",
    "RoHS(官网展示Rohs认证)": "RoHS (certificate shown on the website)",
    "RoHS(官网自称符合)": "RoHS (claimed on the website)",
    "RoHS(平台无铅工艺)": "RoHS (platform lead-free process)",
    "RoHS(店铺自称符合)": "RoHS (claimed by the store)",
    "RoHS(无铅波峰设备，证书未检索到)": "RoHS (lead-free wave equipment; certificate not found)",
    "RoHS(无铅锡膏工艺)": "RoHS (lead-free solder paste)",
    "RoHS(来料检测报告)": "RoHS (incoming-material test report)",
    "RoHS未核到": "RoHS not verified",
    "UL(注塑成型)": "UL (injection molding)",
    "UL(部分材料)": "UL (some materials)",
    "国家印刷示范企业(ISO编号本次未核到)": "National printing demonstration enterprise (ISO number not verified)",
}


def cert_text(supplier):
    shown = [_mapped(CERT_EN, item) for item in supplier.get("certifications") or []]
    return ", ".join(shown)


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


def board_text(row):
    return f"{english_component_name(row)}: {english_specification(row)}"


def quote_ask(row, pack_category):
    if pack_category == "PCB_Fabrication":
        return "bare board unit price"
    if pack_category == "Component_Distribution":
        return "component unit price"
    if row.get("mpn") == "SMT Assembly Fee":
        return "assembly fee, parts not included"
    if pack_category == "Injection_Molding":
        return "unit price and tool cost"
    return "leave blank"


def questions_for(process, phrase_result, bare_board=None, design_items=None):
    filled = {item["key"]: item["value"] for item in (design_items or []) if item["value"]}
    lines = []
    for label, (owner, question) in GAP_QUESTIONS.items():
        if owner != process:
            continue
        if label == "PCB layer count" and bare_board is not None:
            continue
        if filled.get(label):
            continue
        lines.append("[DESIGN-GAP] " + question + " Value: empty.")
    for item in phrase_result["matches"]:
        if item["status"] != "needs_human":
            continue
        if process != "Injection_Molding":
            continue
        if item["glossary_id"] == "SPI-FINISH" and filled.get("Surface grade"):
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
        f"Incoterms: {str(terms['incoterms']).replace('深圳', 'Shenzhen')}.",
        f"Quote validity: {terms['quote_validity_days']} days.",
        f"Lead-time tolerance: {terms['lead_time_tolerance_days']} days.",
        "Tooling paid by the buyer is owned by the buyer.",
        "Environmental: materials must meet RoHS 2.0 (2011/65/EU) and REACH, with a third-party report shipped with the goods.",
        "Disputes: if a supplier quality problem causes rework or return after delivery, the supplier bears the direct material loss and rework labor, and replaces good parts within 7 days.",
    ])


def clarification_body(product, batch_qty, questions, passed, rejected):
    lines = [
        "Engineering clarification",
        "This note is for the engineer. It is not an inquiry to a mold shop.",
        f"Project: {product}, first batch of {batch_qty} finished units.",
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
            lines.append(f"{supplier['supplier_id']} {english_supplier_name(supplier)}")
    else:
        lines.append("None.")
    lines.extend(["", "These mold shops stay out after the items are filled:"])
    stayed = [item for item in rejected if item["rule"] == "R1"]
    if stayed:
        for item in stayed:
            supplier = item["supplier"]
            lines.append(
                f"{supplier['supplier_id']} {english_supplier_name(supplier)} stays rejected. "
                f"Minimum order is {supplier.get('moq')}, above this batch."
            )
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"


SUPPLIER_NAME_EN = {
    "SMT-SC-001": "Shenzhen Quanqiuwei Technology Co., Ltd.",
    "SMT-SC-002": "Shenzhen 1943 Technology Co., Ltd.",
    "SMT-SC-003": "Shenzhen Gangquan Surface-Mount Technology Co., Ltd.",
    "SMT-SC-004": "Dongguan Jin'erte Electronics Co., Ltd.",
    "SMT-SC-005": "Shenzhen Baiqiancheng Electronics Co., Ltd.",
    "SMT-SC-006": "Shenzhen Huaqiu Zhilian Co., Ltd. (HQSMT)",
    "SMT-SC-007": "Dongguan Xinyi Electronics Co., Ltd.",
    "SMT-EC-001": "Hangzhou Jiepei Intelligent Technology Co., Ltd.",
    "SMT-EC-002": "Shenzhen JLC Technology Group Co., Ltd. (JLC SMT)",
    "SMT-EC-003": "Shanghai Youren Electronics Technology Co., Ltd.",
    "IM-SC-001": "Dongguan Yize Mould Co., Ltd.",
    "IM-SC-002": "Guangdong Yongchao Technology Manufacturing Co., Ltd.",
    "IM-SC-003": "Dongguan Amport Two-Shot Molding Technology Co., Ltd.",
    "IM-SC-004": "Dongguan Jiekai Industrial Co., Ltd.",
    "IM-SC-005": "Dongguan Minghong Precision Injection Co., Ltd.",
    "IM-SC-006": "Shenzhen Shidai Precision Plastic Mould Co., Ltd.",
    "IM-SC-007": "Youxin Precision Industrial (Shenzhen) Co., Ltd.",
    "IM-EC-001": "Ningbo Henghe Precision Industry Co., Ltd.",
    "IM-EC-002": "Suzhou Hongrenweier Electric Co., Ltd.",
    "IM-EC-003": "Hangzhou Jiepei Intelligent Technology Co., Ltd.",
    "CNC-SC-001": "Shenzhen WayKen Rapid Prototyping Technology Co., Ltd. (WayKen)",
    "CNC-SC-002": "Shenzhen Xin'an Precision Co., Ltd.",
    "CNC-SC-003": "Dongguan Dongming Hardware and Plastic Products Co., Ltd.",
    "CNC-SC-004": "Shenzhen Hantai Precision Machinery Co., Ltd.",
    "CNC-SC-005": "Dongguan Ruijin Precision Machinery Co., Ltd. (Rejin CNC)",
    "CNC-SC-006": "RapidDirect (Shenzhen online CNC)",
    "CNC-SC-007": "Shenzhen JLC Technology Group Co., Ltd. (JLC CNC)",
    "CNC-EC-001": "Suzhou Zhongweike Precision Plastic Technology Co., Ltd.",
    "CNC-EC-002": "Ningbo Homake Precision Components Co., Ltd. (HOMAKE)",
    "CNC-EC-003": "Kunshan Guozheng Precision Mould Co., Ltd.",
    "HW-SC-001": "Dongguan Yiheda Automation Co., Ltd.",
    "HW-SC-002": "Shenzhen Lifan Precision Hardware Co., Ltd.",
    "HW-SC-003": "Shenzhen Jingliwei Silicone Technology Co., Ltd.",
    "HW-SC-004": "Shenzhen Laimeisi Silicone Co., Ltd.",
    "HW-SC-005": "Dongguan Boli Electric Co., Ltd.",
    "HW-SC-006": "Dongguan Jingxing Eco Packaging Technology Co., Ltd.",
    "HW-SC-007": "Shenzhen JLC Technology Group Co., Ltd. (JLC cartons)",
    "HW-EC-001": "Jiashan Chaoyi Precision Hardware Co., Ltd.",
    "HW-EC-002": "Ningbo Haixin Fasteners Co., Ltd.",
    "HW-EC-003": "Suzhou Printing General Factory Co., Ltd.",
    "SERVO-SC-001": "Shenzhen Feetech Model Co., Ltd. (Feetech)",
    "SERVO-SC-002": "Shenzhen Hiwonder Technology Co., Ltd. (Hiwonder)",
    "SERVO-SC-003": "Shenzhen Waveshare Electronics Co., Ltd. (Waveshare)",
    "SERVO-MC-001": "Shenzhen EMAX Model Technology Co., Ltd. (EMAX)",
    "SERVO-MC-002": "Shenzhen Feetech Model Co., Ltd. (Feetech mini PWM servo)",
    "SERVO-MC-003": "Shenzhen Waveshare Electronics Co., Ltd. (Waveshare mini PWM servo)",
    "BATT-SC-001": "Shenzhen Grepow Battery Co., Ltd. (Grepow)",
    "BATT-SC-002": "Dongguan Large Electronics Co., Ltd. (LARGE)",
    "BATT-SC-003": "Shenzhen Guanlida Electronics Co., Ltd.",
    "COMP-EC-001": "Shenzhen Lichuang E-Commerce Co., Ltd. (LCSC)",
    "COMP-EC-002": "Shenzhen Huaqiu Zhilian Co., Ltd. (HQ Online)",
    "PCB-SC-001": "Shenzhen JLC Technology Group Co., Ltd. (JLC PCB)",
    "PCB-SC-002": "Shenzhen Huaqiu Zhilian Co., Ltd. (HQPCB)",
    "FPC-SC-001": "Shenzhen Chengxuan Circuit Technology Co., Ltd.",
    "FPC-SC-002": "Shenzhen Kaboer Technology Co., Ltd.",
    "CABLE-SC-001": "Shenzhen Hehong Industrial Co., Ltd. (Huizhou Hehong Cable)",
    "CABLE-SC-002": "Dongguan Luolian Electronics Technology Co., Ltd.",
}


def english_supplier_name(supplier):
    return SUPPLIER_NAME_EN.get(supplier.get("supplier_id"), supplier.get("name") or "")


def recipient_lines(recipients):
    if not recipients:
        return ["To: none"]
    return [
        f"To: {item['supplier']['supplier_id']} {english_supplier_name(item['supplier'])}"
        for item in recipients
    ]


UNIT_EN = {
    "个": "pcs",
    "件": "pcs",
    "颗": "pcs",
    "片": "pcs",
    "根": "pcs",
    "份": "set",
    "套": "set",
    "批": "lot",
    "卷": "roll",
}

COMPONENT_NAME_EN = {
    "ESP32-S3R8 主控芯片": "ESP32-S3R8 main controller",
    "Flash 存储芯片": "Flash memory",
    "3.3V LDO 稳压器": "3.3V LDO regulator",
    "5V 降压 DC-DC": "5V step-down DC-DC",
    "DC-DC 功率电感": "DC-DC power inductor",
    "锂电池充电管理 IC": "Li-ion charger IC",
    "电池保护 IC 组合": "Battery protection IC pair",
    "摄像头模组": "Camera module",
    "摄像头 FPC 连接器": "Camera FPC connector",
    "I2S 功放芯片": "I2S amplifier",
    "MEMS 硅麦": "MEMS microphone",
    "腔体扬声器": "Cavity speaker",
    "LCD 屏幕模组": "LCD module",
    "LCD FPC 连接器": "LCD FPC connector",
    "PWM 舵机驱动芯片": "PWM servo driver",
    "总线舵机驱动芯片": "Bus servo driver",
    "三态 UART 缓冲器": "Tri-state UART buffer",
    "2.4G 陶瓷贴片天线": "2.4 GHz ceramic antenna",
    "射频匹配网络 — 电容": "RF matching network, capacitors",
    "射频匹配网络 — 电感": "RF matching network, inductors",
    "40MHz 主控晶振": "40 MHz main crystal",
    "32.768kHz RTC 晶振": "32.768 kHz RTC crystal",
    "贴片电容 多值": "Multivalue chip capacitors",
    "贴片电阻 多值": "Multivalue chip resistors",
    "ESD 保护器件": "ESD protection device",
    "USB CC 配置电阻": "USB CC configuration resistor",
    "USB Type-C 母座": "USB Type-C receptacle",
    "锂电池连接器": "Battery connector",
    "舵机信号连接器": "Servo signal connector",
    "SWD 调试排针座": "SWD debug header",
    "主体上壳": "Top housing",
    "主体下壳": "Bottom housing",
    "屏幕前面板": "Front panel",
    "左耳组件": "Left ear assembly",
    "右耳组件": "Right ear assembly",
    "嘴巴组件": "Mouth assembly",
    "尾巴组件": "Tail assembly",
    "前腿组件（左）": "Front leg, left",
    "前腿组件（右）": "Front leg, right",
    "后腿组件（左）": "Rear leg, left",
    "后腿组件（右）": "Rear leg, right",
    "脚垫": "Gripper foot pad",
    "总线舵机 x4": "Bus servo x4",
    "微型 PWM 舵机 x4": "Mini PWM servo x4",
    "3.7V 1000mAh 锂聚合物电池": "3.7V 1000mAh Li-Po battery",
    "PCB 主板": "PCB mainboard",
    "SMT 贴片加工费": "SMT assembly fee",
    "产品彩盒": "Gift box",
    "吸塑内托": "Blister tray",
    "产品说明书": "User manual",
    "USB 充电线": "USB charge cable",
    "十字盘头螺丝 M2×4mm": "Pan-head screw M2x4 mm",
    "十字盘头螺丝 M2×6mm": "Pan-head screw M2x6 mm",
    "尼龙铜柱 M2×10mm+6mm": "Nylon standoff M2x10 mm + 6 mm",
    "硅胶散热垫 5x5x1mm": "Silicone thermal pad 5x5x1 mm",
    "FPC 排线 24Pin 0.5mm 15mm": "FPC cable 24-pin 0.5 mm 15 mm",
    "FPC 排线 8Pin 0.5mm 15mm": "FPC cable 8-pin 0.5 mm 15 mm",
    "舵机延长线 3Pin PH2.0 100mm": "Servo extension cable 3-pin PH2.0 100 mm",
    "电池绝缘胶带": "Battery insulation tape",
}


SPEC_EN = {
    "QFN56 双核 LX7 240MHz 内置 8MB PSRAM 512KB SRAM": "QFN56 dual-core LX7 240MHz, 8MB PSRAM and 512KB SRAM built in",
    "SOT-223 800mA 输出 低压差": "SOT-223, 800mA, low dropout",
    "SOT-23-5 3A 输出 1.5MHz 同步整流": "SOT-23-5, 3A, 1.5MHz synchronous rectifier",
    "2.2µH ±30% 饱和电流≥3.5A DCR≤50mΩ SMD 封装": "2.2µH ±30%, saturation current ≥3.5A, DCR ≤50mΩ, SMD",
    "SOP-8 带保护 1A 充电": "SOP-8, protected, 1A charge",
    "SOT-23-6 + TSSOP-8 过充过放": "SOT-23-6 + TSSOP-8, overcharge and overdischarge protection",
    "DVP 接口 24Pin FPC 0.5mm 座 200 万像素": "DVP, 24-pin FPC, 0.5mm, 2 megapixel",
    "24Pin 下接式 0.5mm 间距": "24-pin, bottom contact, 0.5mm pitch",
    "QFN-16 3W D 类 I2S 接口": "QFN-16, 3W Class-D, I2S",
    "LGA 封装 I2S 数字输出 全向拾音": "LGA, I2S digital output, omnidirectional",
    "15x11x3mm 1W 8Ω 带 FPC 连接": "15x11x3mm, 1W, 8Ω, FPC connection",
    "8Pin 下接式 0.5mm 间距": "8-pin, bottom contact, 0.5mm pitch",
    '1.83" IPS ST7789 170x320 SPI 8Pin FPC 带 PCB 底板': '1.83" IPS ST7789 170x320 SPI, 8-pin FPC, with a PCB backer',
    "TSSOP-28 I2C 16 路 PWM 可调频率": "TSSOP-28, I2C, 16-channel PWM, adjustable frequency",
    "TSSOP-16 半双工 UART 转总线协议": "TSSOP-16, half-duplex UART to bus protocol",
    "SOIC-14 四路三态缓冲": "SOIC-14, quad tri-state buffer",
    "3.2mm x 1.6mm 片式天线 2.4GHz WiFi/BLE": "3.2mm x 1.6mm chip antenna, 2.4GHz WiFi/BLE",
    "0402 高压高频 C0G 电容 2.2pF~10pF 组合": "0402 high-voltage high-frequency C0G capacitors, 2.2pF to 10pF set",
    "0402 高频绕线电感 1nH~5.6nH 组合": "0402 high-frequency wirewound inductors, 1nH to 5.6nH set",
    "3225 封装有源晶振 ±10ppm 3.3V": "3225 active crystal, ±10ppm, 3.3V",
    "2012 封装晶振 ±20ppm": "2012 crystal, ±20ppm",
    "0402/0603 X7R 10µF/22µF/100nF 等共 120 颗": "0402/0603 X7R 10µF/22µF/100nF and others, 120 pieces",
    "0402 厚膜 10K/4.7K/1K 等 ±1% 共 100 颗": "0402 thick film 10K/4.7K/1K and others, ±1%, 100 pieces",
    "SOT-23-6 双向 ESD 保护 15kV": "SOT-23-6 bidirectional ESD protection, 15kV",
    "0402 5.1kΩ ±1% 1/16W 厚膜": "0402 5.1kΩ ±1% 1/16W thick film",
    "16Pin 沉板式 SMT 贴装": "16-pin mid-mount SMT",
    "PH2.0-2P 卧式贴装式": "PH2.0 2-pin, right-angle SMT",
    "PH2.0-3P 卧式贴装式 x8": "PH2.0 3-pin, right-angle SMT, x8",
    "1.27mm 双排排针座 贴装式": "1.27mm dual-row SMT header",
    "ABS 或 PC+ABS 注塑 表面喷漆或 IMD": "ABS or PC-ABS injection molded, painted or IMD surface",
    "ABS 或 PC+ABS 注塑 含电池仓结构": "ABS or PC-ABS injection molded, with a battery compartment",
    "PMMA 亚克力 CNC 单件或量产开模 AR 镀膜": "PMMA acrylic, CNC for small lots or a production tool, AR coat",
    "TPU 软胶 + ABS 骨架 双色注塑 含舵机安装位": "TPU soft shot plus ABS frame, two-shot, with a servo mount",
    "ABS 注塑 含舵机摇臂": "ABS injection molded, with a servo horn",
    "TPU 软胶注塑 含舵机摇臂": "TPU injection molded, with a servo horn",
    "ABS 注塑 含总线舵机安装位": "ABS injection molded, with a bus-servo mount",
    "硅胶注塑 防滑耐磨": "Silicone injection molded, non-slip and wear resistant",
    "TTL 总线 360° 磁编码 4.5kg·cm 含安装支架": "TTL bus, 360°, magnetic encoder, 4.5kg·cm, with a bracket",
    "2g/3.7g 塑料齿 180° 含摇臂和螺丝": "2g/3.7g, plastic gear, 180°, with horn and screws",
    "带保护板 3.7V 1000mAh PH2.0 插头": "3.7V 1000mAh with a protection board and a PH2.0 plug",
    "按焊点数量计价 含回流焊及 AOI": "Priced by solder-joint count, including reflow and AOI",
    "瓦楞纸彩盒 覆亚膜 带产品图 200g 铜版纸内页": "Corrugated gift box, matte laminate, product art, 200g coated insert",
    "PVC 吸塑托 带隔腔 防静电": "PVC blister tray, compartments, antistatic",
    "105x148mm 双胶版纸 四色印刷 折页": "105x148mm offset paper, four-color print, folded",
    "Type-C to Type-A 1m 带磁环 白色": "Type-C to Type-A, 1m, ferrite bead, white",
    "镀镍十字盘头机牙螺丝 类 DIN 965": "Nickel-plated Phillips pan-head machine screw, DIN 965 type",
    "尼龙外螺纹 + 铜内孔柱 双通": "Nylon male thread and brass female insert, double-ended",
    "导热硅胶垫 5x5x1mm 1.5W/m·K": "Thermal silicone pad 5x5x1mm, 1.5W/m·K",
    "FPC 翻盖排线 24Pin 0.5mm 间距 长度 15mm": "FPC flip-lock cable, 24-pin, 0.5mm pitch, 15mm long",
    "FPC 翻盖排线 8Pin 0.5mm 间距 长度 15mm": "FPC flip-lock cable, 8-pin, 0.5mm pitch, 15mm long",
    "3Pin PH2.0 端子线 100mm UL1007 26AWG": "3-pin PH2.0 lead, 100mm, UL1007 26AWG",
    "耐电解液聚酯绝缘胶带 10mm 宽": "Electrolyte-resistant polyester tape, 10mm wide",
}

NOTE_EN = {
    '"R8" 表示内置 8MB PSRAM，无需外挂；唯一料号不可替换': "R8 means 8MB PSRAM is built in. No external PSRAM. This part number is not interchangeable.",
    "固件与表情素材存储；唯一料号": "Stores firmware and face assets. This part number is not interchangeable.",
    "主控及外设 3.3V 供电": "3.3V rail for the controller and peripherals.",
    "舵机及功放 5V 供电；需外置功率电感（第5行）": "5V rail for servos and the amplifier. Needs the power inductor on line 5.",
    "SY8089AAC 外置电感；推荐顺络 SWPA4020S2R2NT 或同规格通用件": "External inductor for the SY8089AAC. Sunlord SWPA4020S2R2NT or an equivalent.",
    "支持电池供电场景": "For battery-powered use.",
    "过充过放及短路保护；国产可用": "Overcharge, overdischarge, and short-circuit protection. A domestic equivalent is acceptable.",
    "带 DVP 接口；OV2640 已逐步被 OV3660 替代，Agent 需确认采购渠道可用性": "DVP interface. OV2640 is being replaced by OV3660. Confirm the part is still buyable.",
    "板载摄像头座；可用莫仕同规格或国产替代": "On-board camera socket. A Molex equivalent or a domestic equivalent is acceptable.",
    "3W D 类音频功放": "3W Class-D audio amplifier.",
    "数字输出；歌尔备选": "Digital output. Goertek is an alternate source.",
    "1511 方形腔体喇叭；赢海/福声等同规格可互换": "15x11 cavity speaker. Yinhai, Fusheng, or an equivalent may be used.",
    "4 线 SPI；1.83 寸对应 1.9 寸标准模组；可用 BOE/京东方同规格替代": "4-wire SPI. The 1.83 inch module matches a 1.9 inch standard module. A BOE equivalent is acceptable.",
    "板载屏幕座；莫仕同规格或国产替代": "On-board display socket. A Molex equivalent or a domestic equivalent is acceptable.",
    "驱动嘴巴/耳朵 4 个微型 PWM 舵机": "Drives the four mini PWM servos for the mouth and ears.",
    "驱动腿部 4 个总线舵机；独立 IC 非舵机内置": "Drives the four bus servos in the legs. This is a separate IC, not inside the servo.",
    "UART TX/RX 总线切换；NXP 或 TI 同型号": "Switches the UART TX/RX bus. The same NXP or TI part.",
    "或替换为 PCB 板载天线": "A PCB antenna may be used instead.",
    "ESP32-S3 射频匹配；具体容值参考硬件设计指南；Agent 按原理图选型": "ESP32-S3 RF match. Capacitance follows the hardware design guide and the schematic.",
    "ESP32-S3 射频匹配；具体感值参考硬件设计指南；Agent 按原理图选型": "ESP32-S3 RF match. Inductance follows the hardware design guide and the schematic.",
    "主控系统时钟；TDK 或 SiTime 同规格": "Controller clock. TDK, SiTime, or an equivalent.",
    "RTC 实时时钟；EPSON 或同规格": "RTC. Epson or an equivalent.",
    "滤波去耦共120颗；SMT 卷料损耗按2%计；Agent 按原理图 BOM 拆解为具体容值/精度/封装": "120 decoupling capacitors. SMT reel loss is 2%. Split the values from the schematic.",
    "上下拉及限流共100颗；SMT 卷料损耗按2%计；Agent 按原理图 BOM 拆解为具体阻值/精度/封装": "100 pull-up, pull-down, and limiter resistors. SMT reel loss is 2%. Split the values from the schematic.",
    "USB 及 IO 端口保护": "Protection for USB and IO ports.",
    "USB Type-C CC1/CC2 下拉电阻；国巨/厚声等同规格": "USB Type-C CC1/CC2 pulldown. Yageo, Uniroyal, or an equivalent.",
    "充电及调试接口；莫仕或国产同规格": "Charge and debug port. Molex or a domestic equivalent.",
    "锂电池包接口含插头；JST 或国产同规格": "Battery-pack connector, including the plug. JST or a domestic equivalent.",
    "4 路 PWM + 4 路总线舵机": "Four PWM channels and four bus servos.",
    "SWD 烧录调试（可选）": "SWD programming and debug. Optional.",
    "500 台批量开模；Agent 按 3D 图发外协": "Tooling for a 500-unit batch. Send the 3D model to the shop.",
    "500 台批量开模": "Tooling for a 500-unit batch.",
    "小批量 CNC；500 台改开模；需确认批量策略": "CNC for a small lot. A 500-unit batch switches to a tool. Confirm that choice.",
    "500 台批量双色注塑": "Two-shot molding for a 500-unit batch.",
    "500 台批量注塑": "Injection molding for a 500-unit batch.",
    "500 台批量注塑 共 4 件": "Injection molding for a 500-unit batch, 4 pieces per unit.",
    "腿部驱动（4条腿）；不含尾巴": "Leg drive, four legs. The tail is not included.",
    "嘴巴×1 + 尾巴×1 + 耳朵×2；Agent 选型匹配扭矩需求": "One for the mouth, one for the tail, two for the ears. The torque must match the mechanism.",
    "尺寸需配合电池仓；Agent 按电池仓空间选型": "The size must fit the battery compartment.",
    "制板参数已冻结。此行只报裸板单价。贴片加工费见第47行，不含器件货款。": "The board specification is frozen. This row is the bare-board unit price only. The assembly fee is line 47 and does not include parts.",
    "IPC-A-610 Class 2。此行只报加工费，不含器件货款。": "IPC-A-610 Class 2. This row is the assembly fee only and does not include parts.",
    "500 台批量印刷": "Print for a 500-unit batch.",
    "固定机身及配件位置": "Holds the body and the accessories.",
    "含快速入门指南": "Includes a quick-start guide.",
    "带 EMC 滤波磁环": "Includes an EMC ferrite bead.",
    "机身组装 约 30 颗/台": "About 30 pieces per unit for the body.",
    "电路板固定 约 10 颗/台": "About 10 pieces per unit for the board.",
    "PCB 板与外壳间支撑": "Supports the board off the enclosure.",
    "主控及功放 IC 散热；共4片": "Heats the controller and the amplifier. Four pads per unit.",
    "摄像头模组延长线": "Extension for the camera module.",
    "屏幕模组延长线": "Extension for the display module.",
    "总线舵机延长线": "Extension for the bus servos.",
    "电池包绝缘保护": "Insulation for the battery pack.",
}


def _mapped(table, value):
    text = "" if value is None else str(value).strip()
    return table.get(text, text)


def english_component_name(row):
    return _mapped(COMPONENT_NAME_EN, row.get("component_name"))


def english_unit(unit):
    return _mapped(UNIT_EN, unit)


MPN_EN = {
    "MLCC 多值": "MLCC multiple values",
    "Thin Film Resistor 多值": "Thin Film Resistor multiple values",
    "M2x4 盘头": "M2x4 pan head",
    "M2x6 盘头": "M2x6 pan head",
    "M2x10 尼龙铜柱": "M2x10 nylon-brass standoff",
}


def english_specification(row):
    return _mapped(SPEC_EN, row.get("specification"))


def english_mpn(row):
    return _mapped(MPN_EN, row.get("mpn"))


def english_note(row):
    return _mapped(NOTE_EN, row.get("notes"))


def purchase_lines(rows, title="Purchase lines"):
    lines = [title]
    for row in rows:
        lines.append(
            f"{row['line_no']}. {english_component_name(row)} | {english_mpn(row)} | "
            f"{row.get('demand_qty')} {english_unit(row.get('unit'))}"
        )
    return lines


def inquiry_letter(product, batch_qty, recipients, rows, confirmed):
    lines = recipient_lines(recipients)
    lines.extend([
        "",
        "Inquiry",
        f"Project: {product}",
        f"Quantity: {batch_qty} finished units",
        "",
    ])
    lines.extend(purchase_lines(rows))
    if confirmed:
        lines.extend(["", "Confirmed"])
        lines.extend(confirmed)
    lines.extend([
        "",
        "Please quote the bare-board unit price.",
        "Leave the unit price, lead time, and minimum order blank in 11_quote_response.xlsx for the factory to fill.",
        "",
    ])
    return "\n".join(lines) + "\n"


def smt_inquiry(product, batch_qty, recipients, rows, confirmed, supplied_parts=None):
    lines = recipient_lines(recipients)
    lines.extend([
        "",
        "Inquiry",
        f"Project: {product}",
        f"Quantity: {batch_qty} finished units",
        "",
    ])
    lines.extend(purchase_lines(rows))
    if supplied_parts:
        lines.extend(["", "Parts supplied by the buyer. Do not price these rows."])
        lines.extend(purchase_lines(supplied_parts, "Parts for placement"))
    if confirmed:
        lines.extend(["", "Confirmed"])
        lines.extend(confirmed)
    lines.extend([
        "",
        "Please quote the SMT assembly fee for this batch.",
        "The assembly fee does not include the cost of the parts.",
        "The buyer supplies the parts listed above.",
        "The same part list is on the BOM_Details sheet. Do not price those rows.",
        "Leave the processing fee, lead time, and minimum order blank in 11_quote_response.xlsx for the factory to fill.",
        "",
    ])
    return "\n".join(lines) + "\n"


def component_inquiry(product, batch_qty, recipients, rows, confirmed):
    lines = recipient_lines(recipients)
    lines.extend([
        "",
        "Inquiry",
        f"Project: {product}",
        f"Quantity: {batch_qty} finished units",
        "",
    ])
    lines.extend(purchase_lines(rows))
    if confirmed:
        lines.extend(["", "Confirmed"])
        lines.extend(confirmed)
    lines.extend([
        "",
        "Please quote the unit price of each part.",
        "Leave the unit price, lead time, and minimum order blank in 11_quote_response.xlsx for the distributor to fill.",
        "",
    ])
    return "\n".join(lines) + "\n"


def injection_inquiry(product, batch_qty, recipients, rows, design_items, confirmed):
    lines = recipient_lines(recipients)
    lines.extend([
        "",
        "Inquiry",
        f"Project: {product}",
        f"Quantity: {batch_qty} finished units",
        "",
    ])
    lines.extend(purchase_lines(rows))
    lines.append("")
    lines.append("Please quote the molded parts for this batch.")
    for item in design_items:
        if item["value"]:
            lines.append(f"{DESIGN_PARAM_LABELS[item['key']]}: {item['value']}")
    if confirmed:
        lines.extend(confirmed)
    lines.extend([
        "",
        "Enter the molded-part unit price and the tool cost in 11_quote_response.xlsx.",
        "Leave the unit price, lead time, and minimum order blank for the factory to fill.",
        "",
    ])
    return "\n".join(lines) + "\n"


def supplier_block(item):
    supplier = item["supplier"]
    rule = item["rule"] or "-"
    return "\n".join([
        f"ID: {supplier['supplier_id']}",
        f"Name: {english_supplier_name(supplier)}",
        f"Status: {item['status']} {rule}",
        f"Factory quote: {price_band(supplier)}",
        f"MOQ: {supplier.get('moq')}",
        f"Lead time: {lead_text(supplier)}",
        f"Certifications: {cert_text(supplier)}",
    ])


def cover_body(product, process, batch_qty, passed, held, rejected, questions, has_design_gaps=False, confirmed_board=None, confirmed_design=None):
    lines = []
    if has_design_gaps:
        lines.append("[DRAFT: design parameters unconfirmed — confirm before sending]")
        lines.append("")
    lines.extend([
        "RFQ summary",
        f"Project: {product}",
        f"Process: {process}",
        f"Quantity: {batch_qty} finished units",
    ])
    if confirmed_board:
        lines.extend([
            "",
            "Bare board",
            confirmed_board,
            "Ask for the bare-board unit price.",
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
        "lineage",
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        written = dict(row)
        written["component_name"] = english_component_name(row)
        written["specification"] = english_specification(row)
        written["mpn"] = english_mpn(row)
        written["notes"] = english_note(row)
        written["unit"] = english_unit(row.get("unit"))
        if (written.get("manufacturer") or "").strip() == "待定":
            written["manufacturer"] = "unspecified"
        writer.writerow(written)
    return buffer.getvalue()


def quality_body(process, ready):
    lines = ["Workmanship and quality"]
    if process == "PCB_Assembly":
        lines.append("Standard: IPC-A-610 Class 2.")
        lines.append("AOI is required for the assembled board.")
    elif process == "PCB_Fabrication":
        lines.append("This pack is the bare board.")
        lines.append("IPC-A-610 Class 2 and AOI apply to the SMT package, not to this bare board.")
    elif process == "Component_Distribution":
        lines.append("This pack is the purchased parts.")
        lines.append("IPC-A-610 Class 2 and AOI apply to the SMT package, not to this distributor quote.")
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
        ]
    elif process == "PCB_Fabrication" and bare_board is not None:
        lines = [
            "Bare board",
            board_text(bare_board),
            "Quote the bare-board unit price on this line.",
        ]
    elif process == "PCB_Assembly":
        lines = [
            "SMT assembly",
            "Quote the SMT assembly fee. That fee does not include the parts.",
            "The buyer supplies the parts.",
            "The part list is on BOM_Details and is not a price line.",
        ]
    elif process == "Component_Distribution":
        lines = [
            "Purchased parts",
            "Quote the unit price of each part on the Quote sheet.",
        ]
    else:
        lines = [
            "Design package checklist",
            "No extra design file is attached.",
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
        f"Chip: {chip or 'not stated'}",
    ]
    if process == "PCB_Assembly":
        lines.append("Program this chip on the assembled board.")
        lines.append("The firmware image is not in this package.")
    elif process == "Component_Distribution":
        lines.append("No firmware is programmed by the distributor.")
        lines.append("The chip is one of the parts on this list.")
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


def write_quote_workbook(path, rows, passed, held, rejected, digests, policy, pack_category, detail_rows=None):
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
            english_mpn(row),
            english_component_name(row),
            row.get("demand_qty"),
            quote_ask(row, pack_category),
            None,
            None,
            None,
            None,
            None,
            None,
        ])
    if detail_rows:
        details = book.create_sheet("BOM_Details", 1)
        details.append([
            "line_no",
            "mpn",
            "component_name",
            "specification",
            "manufacturer",
            "quantity_per_unit",
            "demand_qty",
            "unit",
            "lineage",
        ])
        for row in detail_rows:
            details.append([
                int(row["line_no"]),
                english_mpn(row),
                english_component_name(row),
                english_specification(row),
                "unspecified" if (row.get("manufacturer") or "").strip() == "待定" else (row.get("manufacturer") or ""),
                row.get("quantity_per_unit") or "",
                row.get("demand_qty"),
                english_unit(row.get("unit")),
                row.get("lineage") or "",
            ])
    reference = book.create_sheet("Reference")
    reference.append(["supplier_id", "name", "factory_quote"])
    for item in passed:
        supplier = item["supplier"]
        reference.append([supplier["supplier_id"], english_supplier_name(supplier), price_band(supplier)])
    hold = book.create_sheet("Hold")
    hold.append(["supplier_id", "name", "rule", "moq", "certifications"])
    for item in held:
        supplier = item["supplier"]
        hold.append([
            supplier["supplier_id"],
            english_supplier_name(supplier),
            item["rule"],
            supplier.get("moq"),
            cert_text(supplier),
        ])
    rejections = book.create_sheet("Rejections")
    rejections.append(["supplier_id", "name", "rule"])
    for item in rejected:
        rejections.append([item["supplier_id"], english_supplier_name(item["supplier"]), item["rule"]])
    manifest = book.create_sheet("Manifest")
    manifest.append(["filename", "sha256"])
    for name, digest in digests:
        manifest.append([name, digest])
    book.save(path)


def _apply_answers(rows, batch_qty, answers):
    parts = {str(key): value for key, value in (answers.get("parts") or {}).items()}
    expanded = []
    for row in rows:
        item = dict(row)
        line_no = str(row.get("line_no") or "").strip()
        if line_no in parts:
            value = parts[line_no]
            item["mpn"] = "" if value is None else str(value)
        demand = line_purchase_qty(item, batch_qty, answers)
        if demand is not None:
            item["demand_qty"] = demand
        if str(row.get("loss_buffer_pct") or "").strip() == "" and demand is not None:
            mark = "scrap=0% (not specified)"
            note = str(item.get("notes") or "").strip()
            item["notes"] = mark if note == "" else f"{note} | {mark}"
        expanded.append(item)
    return expanded


BOARD_CATEGORIES = {"PCB_Fabrication", "PCB_Assembly"}


def _confirmed_lines(answers, chip, category):
    if category not in BOARD_CATEGORIES:
        return []
    lines = []
    layer = answers.get("layer_count")
    if layer is not None and str(layer).strip() != "":
        lines.append(f"Layer count: {str(layer).strip()}")
    if chip:
        lines.append(f"Chip: {chip}")
    return lines


def _confirmed_phrases(answers, phrase_result, glossary, category):
    """A confirmed sentence is written only on the pack its glossary entry applies to."""
    by_id = {entry["id"]: entry for entry in glossary["entries"]}
    owner = {}
    for item in phrase_result["matches"]:
        entry = by_id.get(item["glossary_id"])
        if entry is None:
            continue
        owner[item["source_phrase"]] = entry["applies_to"]
    lines = []
    phrases = answers.get("phrases") or {}
    if not isinstance(phrases, dict):
        return lines
    for sentence, value in phrases.items():
        text = "" if value is None else str(value).strip()
        if text == "":
            continue
        applies = owner.get(sentence, "Injection_Molding")
        if applies != category:
            continue
        lines.append(text)
    return lines


def _chip_name(case_dir, answers):
    chosen = answers.get("chip")
    if chosen is not None and str(chosen).strip() != "":
        return str(chosen).strip()
    path = Path(case_dir) / "firmware.yaml"
    if not path.is_file():
        return None
    try:
        return read_chip(path)
    except ValueError:
        return None


def draft_rfq(case_dir, suppliers, out_dir):
    from supplychain.tools.parse_bom import parse_bom

    case_dir = Path(case_dir)
    out_dir = Path(out_dir)
    parsed = parse_bom(str(case_dir))
    if parsed["status"] != "pass":
        raise ValueError(parsed.get("ask") or "Ask the engineer before writing an inquiry.")
    root = case_dir.parents[1] if case_dir.parent.name == "cases" else case_dir.parents[0]
    if not (root / "policy.yaml").exists():
        root = case_dir.resolve().parents[1]
    policy = load_policy(root)
    glossary = load_glossary(root)
    requirements_text = read_requirements(case_dir / "requirements.pdf")
    from bom_ingestor import ingest_bom

    ingested = ingest_bom(case_dir)
    if ingested["status"] != "pass":
        raise ValueError(ingested.get("ask") or "The BOM file needs an answer before it can be read.")
    raw_rows = ingested["rows"]
    batch_qty = parsed["batch_qty"]
    answers = load_answers(case_dir)
    expanded = _apply_answers(raw_rows, batch_qty, answers)
    chip = _chip_name(case_dir, answers)
    phrase_result = normalize_phrases(colloquial_sentences(requirements_text), glossary["entries"])
    design_items = load_design_params(case_dir, glossary)
    product = case_dir.name.replace("_", " ")
    confirmed_for = lambda category: _confirmed_lines(answers, chip, category)
    written = {}
    for pack in packs_for_rows(expanded):
        category = pack["category"]
        folder_name = pack["folder"]
        process_rows = pack["rows"]
        judged = judge_category(suppliers, policy, batch_qty, category)
        passed, held, rejected = split_for_process(judged, category)
        ready = ready_entries(category, phrase_result, glossary)
        bare = process_rows[0] if category == "PCB_Fabrication" else None
        confirmed_board = board_text(bare) if bare is not None else None
        confirmed_design = [
            item for item in design_items if item["value"]
        ] if category == "Injection_Molding" else None
        package_dir = out_dir / folder_name
        package_dir.mkdir(parents=True, exist_ok=True)
        bodies = {
            FILENAMES[0]: cover_body(
                product, category, batch_qty, passed, held, rejected, [], False, confirmed_board, confirmed_design
            ),
            FILENAMES[2]: design_body(category, bare),
            FILENAMES[3]: quality_body(category, ready),
            FILENAMES[4]: test_body(category),
            FILENAMES[5]: firmware_body(category, chip),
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
        detail_rows = rows_for_kind(expanded, "components") if category == "PCB_Assembly" else None
        write_quote_workbook(
            package_dir / FILENAMES[10],
            process_rows,
            passed,
            held,
            rejected,
            digests,
            policy,
            category,
            detail_rows,
        )
        pack_confirmed = confirmed_for(category)
        pack_confirmed.extend(
            _confirmed_phrases(answers, phrase_result, glossary, category)
        )
        if bare is not None:
            pack_confirmed.insert(0, board_text(bare))
        if category == "PCB_Fabrication":
            letter = inquiry_letter(product, batch_qty, passed, process_rows, pack_confirmed)
        elif category == "PCB_Assembly":
            letter = smt_inquiry(
                product, batch_qty, passed, process_rows, pack_confirmed, detail_rows
            )
        elif category == "Component_Distribution":
            letter = component_inquiry(product, batch_qty, passed, process_rows, pack_confirmed)
        else:
            letter = injection_inquiry(
                product, batch_qty, passed, process_rows, design_items, pack_confirmed
            )
        letter_path = package_dir / INQUIRY_LETTER
        clarification_path = package_dir / CLARIFICATION
        if clarification_path.exists():
            clarification_path.unlink()
        write_text(letter_path, letter)
        written[folder_name] = {
            "process": category,
            "recipients": [item["supplier_id"] for item in passed],
            "hold": [item["supplier_id"] for item in held],
            "rejected": [item["supplier_id"] for item in rejected],
            "files": FILENAMES,
            "line_count": len(process_rows),
            "has_design_gaps": False,
        }
    return written


if __name__ == "__main__":
    from category_bridge import load_suppliers

    root = Path(__file__).resolve().parents[1]
    case_dir = root / "cases" / "esp32_desktop_robot"
    out_dir = root / "out" / "esp32_desktop_robot"
    result = draft_rfq(case_dir, load_suppliers(root), out_dir)
    for name, item in result.items():
        print(name, "lines", item["line_count"])
        print("  recipients", item["recipients"])
        print("  hold", item["hold"])
        print("  rejected", item["rejected"])
