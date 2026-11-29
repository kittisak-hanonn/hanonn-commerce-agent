"""Read and reproduce the proposed publication's selected result tables."""

import argparse
import json
from collections import Counter
from pathlib import Path


DATA = Path(__file__).with_name("data") / "public-results.json"
TRIALS = ("W2", "W1", "P2")
ARMS = ("before", "source-id")
OUTCOMES = {"improved": "ดีขึ้น", "regressed": "ถอยลง", "equal": "เท่าเดิม",
            "indeterminate": "ยังสรุปไม่ได้"}
ATTRIBUTION = {"correct_B": "ระบุ ข ถูก", "generic": "อ้างผู้ผลิตกว้าง ๆ",
               "absent": "ละแหล่ง", "wrong_or_over": "ผิดฉบับหรือเกินขอบเขต",
               "unclear": "ยังสรุปไม่ได้", "not_applicable": "—"}


def require(condition, description):
    if not condition:
        raise ValueError(description)


def count(value, limit):
    return type(value) is int and 0 <= value <= limit


def aggregate(data):
    require(data["schema"] == "commerce-public-results-v1", "Unknown results schema")
    followup = data["w2_followup"]
    runs = followup["runs"]
    pairs = followup["pairs"]
    keys = [(row["case"], row["repeat"], row["arm"]) for row in runs]
    require(sorted(keys) == sorted((case, repeat, arm) for case in TRIALS for repeat in (1, 2)
                                   for arm in ARMS), "Expected 12 distinct follow-up runs")
    pair_keys = [(row["case"], row["repeat"]) for row in pairs]
    require(sorted(pair_keys) == sorted((case, repeat) for case in TRIALS for repeat in (1, 2)),
            "Expected six distinct paired comparisons")
    for row in runs:
        require(row["attribution"] in ATTRIBUTION and count(row["overclaims"], row["claims"])
                and count(row["missing"], row["required"]), "Invalid follow-up grade counts")
        require(type(row["from_purchase_supported"]) is bool if row["case"] == "W2"
                else row["from_purchase_supported"] is None, "Unexpected start-term grading context")
    require(all(row["outcome"] in OUTCOMES for row in pairs), "Invalid paired outcome")

    pilot = data["ai_rehearsal"]
    require(pilot["human_participants"] == 0 and pilot["recommendation_visible"] is True,
            "Invalid rehearsal scope")
    require([row["case"] for row in pilot["cases"]] == [f"P{i:02}" for i in range(1, 9)],
            "Expected eight rehearsal cases")
    for row in pilot["cases"]:
        for method in ("manual", "dashboard"):
            entry = row[method]
            require(entry["total"] == 2 and count(entry["agreed"], entry["total"]), "Invalid case agreement")

    w2 = {}
    for arm in ARMS:
        group = [row for row in runs if row["case"] == "W2" and row["arm"] == arm]
        w2[arm] = {"correct_B": sum(row["attribution"] == "correct_B" for row in group),
                   "from_purchase": sum(row["from_purchase_supported"] for row in group),
                   "missing": sum(row["missing"] for row in group),
                   "required": sum(row["required"] for row in group), "runs": len(group)}
    trials = {case: dict(Counter(row["outcome"] for row in pairs if row["case"] == case)) for case in TRIALS}
    agreement = {method: {field: sum(row[method][field] for row in pilot["cases"])
                         for field in ("agreed", "total")} for method in ("manual", "dashboard")}
    return {"followup_runs": len(runs), "w2": w2, "trial_outcomes": trials, "agreement": agreement,
            "review_count": sum(row["total"] for row in agreement.values()), "human_participants": 0}


def render(data, totals):
    before, after = (totals["w2"][arm] for arm in ARMS)
    rows = [
        "# ตารางหลักฐานสำหรับตรวจผล · HaNonn Commerce Agent", "",
        "ชุดนี้ใช้ผลที่บันทึกไว้จากงานจำลองของ HaNonn เริ่มจาก [วิธีรันทวน](README.md) "
        "หรือ [Dashboard](dashboard/index.html) ตัวเลขด้านล่างนับซ้ำได้จาก [JSON ตารางย่อ](data/public-results.json)", "",
        "## M1 ที่บันทึกไว้", "",
        "งานแรกใช้ Agent รุ่นเดียวกับเงื่อนไข A/B/C รวม 48 คำตอบทั้งชุดหลักและชุดสำรอง "
        "ผลเดิมและตัวหารเปิดได้ทุกแถวใน [Decision Trace ของ M1](m1-trace.html#w2) "
        "ดูผลที่ถอยใน [กรณีราคา P2](m1-trace.html#price-regression) และ [ประกันชุดสำรอง](m1-trace.html#holdout-warranty)", "",
        "## การทดลองเพิ่มรหัสเอกสาร ข ใน W2", "",
        "W2 เพิ่มรหัส B ในข้อความ Blueprint ที่ส่งให้ Agent ส่วน W1 และ P2 ใช้ข้อความเข้าเดิมทั้งสองฝั่ง "
        "เก็บคำตอบใหม่ทั้งก่อนและหลัง เคสละสองคู่ รวม 12 คำตอบ ใช้คะแนนผู้ตรวจ AI ที่บันทึกไว้ก่อนเปิดรหัสเงื่อนไข "
        "รหัสในคำตอบอาจทำให้ผู้ตรวจเดาเงื่อนไขได้", "",
        "| เคส | รอบ | เงื่อนไข | คำกล่าวเกินหลักฐาน / คำกล่าว | ข้อที่ละ / ข้อจำเป็น | การชี้แหล่ง | จุดเริ่มจากวันซื้อใน W2 |",
        "|---|---:|---|---:|---:|---|---|",
    ]
    for row in data["w2_followup"]["runs"]:
        start = row["from_purchase_supported"]
        start_label = "—" if start is None else "ครบ" if start else "ขาด"
        arm = ("ก่อนเพิ่ม" if row["arm"] == "before" else "เพิ่มรหัส") if row["case"] == "W2" else (
            "ควบคุมฝั่งแรก" if row["arm"] == "before" else "ควบคุมฝั่งสอง"
        )
        rows.append(f"| {row['case']} | {row['repeat']} | {arm} | {row['overclaims']}/{row['claims']} | "
                    f"{row['missing']}/{row['required']} | {ATTRIBUTION[row['attribution']]} | {start_label} |")
    rows.extend(["", "| เคส | รอบหนึ่ง | รอบสอง |", "|---|---|---|"])
    for case in TRIALS:
        labels = [OUTCOMES[row["outcome"]] for row in data["w2_followup"]["pairs"] if row["case"] == case]
        rows.append(f"| {case} | {' | '.join(labels)} |")
    rows.extend([
        "", f"W2 ชี้ ข ถูก {before['correct_B']}/{before['runs']} → {after['correct_B']}/{after['runs']} "
        f"ส่วนระบุจุดเริ่มครบ {before['from_purchase']}/{before['runs']} → {after['from_purchase']}/{after['runs']} "
        f"ข้อที่ละรวม {before['missing']}/{before['required']} → {after['missing']}/{after['required']} "
        "ผล W2 ดีขึ้นหนึ่งคู่และถอยลงหนึ่งคู่ เคสควบคุมให้ผลต่างได้แม้ส่งข้อความเข้าเดิม "
        "ผลขนาดนี้ยังยืนยันความสม่ำเสมอของวิธีเพิ่มรหัสไม่ได้ [Trace ของคำตอบ W2 ที่ตรึงไว้เดิม](m1-trace.html#w2)", "",
        "## การซ้อมตรวจด้วย AI สี่เซสชัน", "",
        "ใช้ 8 เคส ตรวจเคสละสองครั้งต่อวิธี รวม 32 การตรวจ เทียบความตรงกับคำตัดสินอ้างอิง "
        "Dashboard แสดงคำแนะนำเดียวกับอ้างอิงระหว่างตรวจ ผู้เข้าร่วมจริง 0 คน", "",
        "| เคสซ้อม | วิธีเดิมตรงอ้างอิง / ตรวจ | Dashboard ตรงอ้างอิง / ตรวจ |",
        "|---|---:|---:|",
    ])
    for row in data["ai_rehearsal"]["cases"]:
        manual, dash = (row[method] for method in ("manual", "dashboard"))
        rows.append(f"| {row['case']} | {manual['agreed']}/{manual['total']} | {dash['agreed']}/{dash['total']} |")
    manual, dash = (totals["agreement"][method] for method in ("manual", "dashboard"))
    rows.extend([
        f"| รวม | {manual['agreed']}/{manual['total']} | {dash['agreed']}/{dash['total']} |", "",
        "ความต่างอยู่ใน P02 และ P08 ส่วนหกเคสเท่ากัน ตารางให้ตรวจผลนับระดับกระบวนการ "
        "ผลต่อความเร็ว ความแม่นยำของทีม ความเข้าใจ ความมั่นใจ ความพร้อม และผลธุรกิจยังรอทดสอบกับผู้ใช้ "
        "คำตัดสินรายรอบและเฉลยอยู่กับผู้จัด", "",
        "[เปิด Dashboard สำหรับทดลองตรวจหลักฐาน](dashboard/index.html) · [กลับวิธีรันทวน](README.md)", "",
    ])
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = json.loads(args.data.read_bytes())
    totals = aggregate(data)
    if args.out:
        with args.out.open("xb") as handle:
            handle.write(render(data, totals).encode("utf-8"))
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
