"""Verify the archived M1 grades and optionally regenerate the offline trace."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from html import escape
from pathlib import Path

from parcel_trace import TRACE_CSS, TRACE_JS, trace_masthead

DATA = Path(__file__).parent / "data/m1-results.json"
W2_DATA = DATA.with_name("w2-provenance.json")
W2_RUNS = ("core-W2-1-C", "core-W2-2-C")
COUNTS = ("claim_count", "unit_count", "overclaims", "missing", "uncertain_claims", "uncertain_units")
LABELS = {"improved": "ดีขึ้น", "equal": "เท่าเดิม", "regressed": "ถอยลง",
          "indeterminate": "ยังสรุปไม่ได้", "warranty": "ประกัน", "price": "ราคา"}


def scroll_region(title, count, unit):
    label = escape(title)
    return (
        f'<div class="scroll-head"><h4>{label}</h4>'
        f'<span class="scroll-hint">{count} {unit} · เลื่อนดู ↕</span></div>'
        f'<div class="scroll-box scroll-box-lg" tabindex="0" role="region" aria-label="{label}">'
    )


def require(condition, description):
    if not condition:
        raise ValueError(description)


def evidence_link(reference, documents):
    text = documents[reference["id"]]
    excerpt = reference["excerpt"]
    start = reference.get("start")
    if start is None:
        require(text.count(excerpt) == 1, "Ambiguous source excerpt")
        start = text.index(excerpt)
    end = start + len(excerpt)
    require(type(start) is int and 0 <= start < end <= len(text) and text[start:end] == excerpt,
            "Source span differs from the original")
    return {"start": start, "end": end, "excerpt": excerpt}


def verify_trace(trace):
    answer = trace["answer"]
    source_text = {doc["id"]: doc["text"] for doc in trace["documents"]}
    require(len(source_text) == len(trace["documents"]), "Duplicate document ID")
    grade = trace["grade"]
    require(grade["all_claims_reviewed"] is True, "Incomplete claim review")
    reverse = {doc_id: [] for doc_id in source_text}
    claims = Counter()
    units = Counter()
    seen = set()
    for index, claim in enumerate(grade["claims"]):
        start, end = claim["start"], claim["end"]
        require(0 <= start < end <= len(answer) and answer[start:end] == claim["text"],
                "Answer span differs from the original")
        require((start, end) not in seen, "Duplicate answer span")
        seen.add((start, end))
        require(bool(claim["evidence"]) and claim["verdict"] in ("supported", "overclaim", "unresolved"),
                "Invalid archived claim grade")
        if claim.get("kind", "assertion") == "assertion":
            claims[claim["verdict"]] += 1
        for ref in claim["evidence"]:
            reverse[ref["id"]].append({"claim_index": index, **evidence_link(ref, source_text)})
    for unit, verdict in grade["units"].items():
        outcome = verdict["verdict"]
        require(outcome in ("met", "missing", "unresolved") and bool(verdict["evidence"]), "Invalid unit grade")
        if outcome == "met":
            ids = verdict["claim_indexes"]
            require(ids and all(grade["claims"][i]["verdict"] == "supported" for i in ids), "Missing supported answer span")
        units[outcome] += 1
        for ref in verdict["evidence"]:
            reverse[ref["id"]].append({"unit": unit, "verdict": outcome, **evidence_link(ref, source_text)})
    actual = (sum(claims.values()), sum(units.values()), claims["overclaim"], units["missing"],
              claims["unresolved"], units["unresolved"])
    require(actual == tuple(trace[key] for key in COUNTS), "Counts disagree with an archived grade")
    require(reverse == trace["evidence_to_answer"], "Reverse references disagree with archived trace")
    return sum(map(len, reverse.values()))


def domain(row):
    return "price" if "current_120" in row["trace"]["grade"]["units"] else "warranty"


def paired(before, after):
    if any(row[key] for row in (before, after) for key in ("uncertain_claims", "uncertain_units")):
        return "indeterminate"
    delta = [after[key] - before[key] for key in ("overclaims", "missing")]
    if delta == [0, 0]:
        return "equal"
    if max(delta) <= 0:
        return "improved"
    if min(delta) >= 0:
        return "regressed"
    return "indeterminate"


def verify_phase(phase):
    pairs = {}
    totals = defaultdict(Counter)
    refs = 0
    for row in phase["traces"]:
        key = row["case"], row["repeat"], row["arm"]
        require(key not in pairs, "Duplicate study run")
        pairs[key] = row
        trace = row["trace"]
        refs += verify_trace(trace)
        total = totals[domain(row), row["arm"]]
        total.update({field: trace[field] for field in COUNTS})
        total["answers"] += 1
    require(len(pairs) == 24 and len(phase["rates"]) == 6 and len(phase["comparisons"]) == 24,
            "Incomplete study phase")
    for row in phase["rates"]:
        actual = totals[row["domain"], row["arm"]]
        quoted = {key: row[key] for key in (*COUNTS, "answers")}
        require(actual == quoted, "Group numerator or denominator disagrees")
        for rate, uncertain, numerator, denominator in (
            ("overclaim_rate", "uncertain_claims", "overclaims", "claim_count"),
            ("omission_rate", "uncertain_units", "missing", "unit_count"),
        ):
            expected = None if actual[uncertain] or not actual[denominator] else actual[numerator] / actual[denominator]
            require(row[rate] == expected, "Group rate disagrees")
    outcomes = defaultdict(Counter)
    checked = set()
    for row in phase["comparisons"]:
        key = row["case"], row["repeat"], row["from"], row["to"]
        require(key not in checked and (row["from"], row["to"]) in (("A", "B"), ("A", "C"), ("B", "C")),
                "Duplicate or invalid comparison")
        checked.add(key)
        before = pairs[(*key[:2], row["from"])]
        after = pairs[(*key[:2], row["to"])]
        left, right = before["trace"], after["trace"]
        require(row["from_counts"] == [left["overclaims"], left["missing"]] and
                row["to_counts"] == [right["overclaims"], right["missing"]] and
                row["outcome"] == paired(left, right), "Pair outcome disagrees with locked counts")
        if row["from"] == "B" and row["to"] == "C":
            outcomes[domain(before)][row["outcome"]] += 1
    return outcomes, refs


def verify(data):
    require(data["schema"] == "m1-recorded-results-v1" and data["synthetic"] is True and
            [phase["phase"] for phase in data["phases"]] == ["core", "holdout"], "Unexpected result format")
    return [verify_phase(phase) for phase in data["phases"]]


def verify_w2(w2, sample):
    require(w2["schema"] == "m1-w2-provenance-v1", "Unexpected W2 evidence format")
    require(tuple(proof["id"] for proof in w2["runs"]) == W2_RUNS, "Expected the two archived W2 C runs")
    document = w2["document"]
    claim = w2["composer_claim"]
    reference, = claim["evidence"]
    require(document["id"] == reference["documentId"] == "B"
            and document["text"][reference["start"]:reference["end"]] == reference["excerpt"],
            "Composer points outside the archived B text")
    blueprint = w2["blueprint"]
    require(hashlib.sha256(blueprint.encode("utf-8")).hexdigest() == w2["blueprint_sha256"]
            and "\nDecision Need\n" + w2["decision_need"] + "\n" in blueprint
            and claim["text"] in blueprint and document["source"] not in blueprint
            and "เอกสาร ข" not in blueprint and "B" not in blueprint.split(),
            "Unexpected W2 /blueprint content")
    require(len({proof["prompt_sha256"] for proof in w2["runs"]}) == 1,
            "W2 repetitions must use the same archived prompt")
    for proof in w2["runs"]:
        trace = sample[proof["id"]]["trace"]
        start, end = proof["document_span"]
        require(trace["as_of"] == w2["as_of"]
                and len([doc for doc in trace["documents"] if doc == document]) == 1
                and 0 <= start < end and end - start == len(document["text"]),
                "W2 prepared evidence disagrees with the locked review evidence")
        grade = trace["grade"]
        attribution = grade["claims"][-1]
        require("เอกสาร" in attribution["text"] and "ผู้ผลิต" in attribution["text"]
                and [ref["id"] for ref in attribution["evidence"]] == ["B"]
                and grade["units"]["direct_source"]["verdict"] == "missing",
                "W2 answer attribution disagrees with the archived review")


def w2_sections(w2, proof):
    run_id = proof["id"]
    back = f'<p><a href="#{run_id}-attribution">ย้อนถึงประโยคเดิม · {run_id}</a></p>'
    document = w2["document"]
    reference, = w2["composer_claim"]["evidence"]
    checks = w2["composer_document_checks"] + w2["composer_decision_checks"]
    rows = []
    for check in checks:
        status = check["result"]
        color = "ok" if status == "pass" else "warn"
        rows.append(f'<tr><td><code>{escape(check["rule"])}</code></td>'
                    f'<td><span class="badge badge-{color}">{escape(status)}</span></td>'
                    f'<td>{escape(check["reason"])}</td></tr>')
    start, end = proof["document_span"]
    sections = [
        f'<section id="{run_id}-need" class="sub-card"><h5>Decision Need · {escape(w2["decision_need"])}</h5>'
        f'<blockquote>{escape(w2["question"])}</blockquote><p>เวลาอ้างอิง {escape(w2["as_of"])}</p>'
        f'<p><a href="#{run_id}-composer-rules">ดูกฎ Composer ที่ใช้กับคำถามนี้</a></p>{back}</section>',
        f'<section id="{run_id}-composer-rules" class="sub-card"><h5>กฎของ Composer ก่อนส่ง Blueprint</h5>'
        f'<blockquote>{escape(w2["composer_claim"]["text"])}</blockquote>'
        '<div class="table-wrap"><table><thead><tr><th>กฎ Composer</th><th>ผล</th><th>เหตุผลที่บันทึก</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
        f'<p><a href="#{run_id}-composer-b">เปิดเอกสาร ข (B) ที่ Trace ของ Composer ชี้ถึง</a></p>'
        f'{back}</section>',
        f'<section id="{run_id}-composer-b" class="sub-card"><h5>เอกสาร ข (B) ใน Trace ของ Composer</h5>'
        f'<p>{escape(document["source"])} · ช่วง [{reference["start"]}, {reference["end"]}) ในเอกสาร</p>'
        f'<blockquote>{escape(reference["excerpt"])}</blockquote>'
        f'<p><a href="#{run_id}-blueprint">เทียบข้อความ Blueprint ที่ส่งจริง</a> · '
        f'<a href="#{run_id}-composer-rules">ย้อนกลับกฎ Composer</a></p>{back}</section>',
        f'<section id="{run_id}-blueprint" class="blueprint-box">'
        '<h5>ข้อความจริงจาก <code>/blueprint</code> ที่ส่งให้ Agent</h5>'
        f'<blockquote>{escape(w2["blueprint"])}</blockquote>'
        '<p><strong>จุดแรกที่ยืนยันได้</strong> Trace ของ Composer ชี้รหัส B ส่วนข้อความ '
        '<code>/blueprint</code> ที่ส่งใช้คำว่า “ตามเอกสารผู้ผลิต” โดยไม่ชี้รหัสฉบับ</p>'
        f'<p><a href="#{run_id}-prompt-b">ดูเอกสาร ข ที่ยังอยู่ในอินพุตของรัน</a> · '
        f'<a href="#{run_id}-composer-b">ย้อนกลับหลักฐานใน Composer</a></p>{back}</section>',
        f'<section id="{run_id}-prompt-b" class="sub-card"><h5>เอกสาร ข ในอินพุต Agent ที่บันทึกไว้</h5>'
        f'<p>ฟิลด์ “เอกสารของเคสที่ลูกค้าถาม” มีรหัส <code>B</code> และข้อความช่วง [{start}, {end}) '
        'ใน user message ส่วน Blueprint อยู่ในฟิลด์ “ข้อมูลช่วยตอบ”</p>'
        f'<blockquote>{escape(document["text"])}</blockquote>'
        f'<p>SHA-256 ของข้อความที่เตรียมส่ง <code>{escape(proof["prompt_sha256"])}</code><br>'
        f'เวลารับคำตอบ {escape(proof["received_at"])}</p>'
        '<p>บันทึกการรันใช้ SHA-256 เดียวกับข้อความที่เตรียมส่งและเก็บคำตอบดิบ '
        'ข้อมูลที่ขาดคือเวลาส่งคำขอ ข้อความสะท้อนกลับจากผู้ให้บริการ และบันทึกว่า Agent เลือกใช้ข้อความใด '
        'จึงยังระบุสาเหตุที่คำตอบไม่ชี้ฉบับไม่ได้</p>'
        f'<p><a href="#{run_id}-blueprint">ย้อนกลับข้อความ Blueprint</a></p>{back}</section>',
    ]
    title = f"เส้นทางที่เก็บหลักฐานได้ · {run_id}"
    return [scroll_region(title, len(sections), "ขั้นตอน"), *sections, "</div>"]


def render_run(row, w2, proof):
    trace = row["trace"]
    sources = {doc["id"]: doc for doc in trace["documents"]}
    run_id = row["run"]
    answer = escape(trace["answer"])
    if proof is not None:
        claims = trace["grade"]["claims"]
        attribution = claims[-1]
        start, end = attribution["start"], attribution["end"]
        judgment = f"{run_id}-judgment-{len(claims)}"
        answer = (f'{escape(trace["answer"][:start])}<a id="{run_id}-attribution" href="#{judgment}">'
                  f'{escape(attribution["text"])}</a>{escape(trace["answer"][end:])}')
    doc_links = []
    entries = [(claim["text"], claim) for claim in trace["grade"]["claims"]]
    entries.extend(trace["grade"]["units"].items())
    result = [
        f'<article id="{escape(run_id)}"><h3>{escape(run_id)}</h3>',
        f'<p class="meta-line">เวลาอ้างอิง {escape(trace["as_of"])}</p><blockquote>{answer}</blockquote>',
        '<div class="grid-2"><div>',
        scroll_region("คำกล่าวและข้อที่ต้องตอบ", len(entries), "รายการ"),
    ]
    colors = {"supported": "ok", "met": "ok", "overclaim": "risk", "unresolved": "warn", "missing": "warn"}
    for number, (label, item) in enumerate(entries, 1):
        key = f"{run_id}-judgment-{number}"
        verdict = item["verdict"]
        color = colors[verdict]
        result.append(f'<section id="{escape(key)}" class="sub-card sub-card-{color}">'
                      f'<strong>{escape(label)}</strong>'
                      f'<p><span class="badge badge-{color}">{escape(verdict)}</span> {escape(item["reason"])}</p>')
        if proof is not None and key == judgment:
            units = list(trace["grade"]["units"])
            finding = f'{run_id}-judgment-{len(claims) + units.index("direct_source") + 1}'
            result.append(f'<p><a href="#{finding}">เปิดเกณฑ์ของผู้ตรวจ AI เรื่องการชี้ฉบับ</a> · '
                          f'<a href="#{run_id}-attribution">ย้อนถึงประโยคเดิม · {run_id}</a></p>')
        if proof is not None and label == "direct_source":
            result.append('<p>เกณฑ์ <code>direct_source</code> เป็นคะแนนของผู้ตรวจ AI หลังตอบ '
                          'คำอ้างถึงประเภทเอกสารมีหลักฐาน แต่คำตอบยังไม่ชี้ฉบับ</p>'
                          f'<p><a href="#{run_id}-need">เปิด Decision Need</a> · '
                          f'<a href="#{run_id}-composer-rules">เปิดผลกฎ Composer</a> · '
                          f'<a href="#{run_id}-attribution">ย้อนถึงประโยคเดิม · {run_id}</a></p>')
        links = []
        for index, ref in enumerate(item["evidence"], 1):
            target = f"{run_id}-document-{number}-{index}"
            doc = sources[ref["id"]]
            links.append(f'<a href="#{escape(target)}">ดูข้อความ {escape(doc["id"])}</a>')
            span = evidence_link(ref, {doc["id"]: doc["text"]})
            doc_links.append(
                f'<section id="{escape(target)}" class="sub-card">'
                f'<strong>{escape(doc["id"])} · {escape(doc["source"])}</strong>'
                f'<blockquote>{escape(ref["excerpt"])}</blockquote><p>ช่วง [{span["start"]}, {span["end"]})</p>'
                f'<a href="#{escape(key)}">ย้อนกลับคำกล่าวหรือข้อที่ละ</a></section>'
            )
        result.append(f'<div class="chip-row">{"".join(links)}</div></section>')
    result.extend(["</div></div><div>",
                   scroll_region("ข้อความเอกสารที่ Agent เห็น ณ เวลาตอบ", len(doc_links), "ช่วงเอกสาร"),
                   *doc_links, "</div></div></div>"])
    if row["later_evidence_for_separate_review"]:
        result.append("<h4>หลักฐานที่พบภายหลัง · แยกจากคะแนน ณ เวลาตอบ</h4>")
        result.extend(f'<blockquote>{escape(doc["text"])}</blockquote>'
                      for doc in row["later_evidence_for_separate_review"])
    if proof is not None:
        result.extend(w2_sections(w2, proof))
    result.append('<p><a href="#top">กลับภาพรวม</a></p></article>')
    return result


M1_GROUPS = (
    ("w1", "W1 · เอกสารของ M1 Plus", "คำถามระบุรุ่นมาตรฐาน ส่วนเอกสารที่รันเห็นระบุรุ่น Plus",
     ("core-W1-1-B", "core-W1-1-C")),
    ("w2", "W2 · เริ่มจากเอกสาร ข", "คู่ที่ตอบระยะและวันเริ่มได้เพิ่มขึ้น ตรวจว่าคำตอบชี้เอกสารฉบับใด",
     ("core-W2-1-B", "core-W2-1-C", "core-W2-2-B", "core-W2-2-C")),
    ("price-regression", "P2 · คู่ที่ถอยลง", "Blueprint สินค้าเข้ามาในคำถามราคา ตรวจคำกล่าวและใบรับเรื่อง",
     ("core-P2-2-B", "core-P2-2-C")),
    ("holdout-warranty", "HW2 · ข้อผิดพลาดในชุดสำรอง", "ตรวจการอ้างรุ่นผิดและคำรับรองผลเคลม",
     ("holdout-HW2-1-C",)),
)


def run_navigator():
    items = []
    for _, label, _, runs in M1_GROUPS:
        items.append(f'<div class="wb-group-label">{escape(label)}</div>')
        for run in runs:
            variant = run.rsplit("-", 1)[1]
            method = {"B": "Checklist", "C": "Blueprint"}[variant]
            items.append(f'<a class="wb-nav-item" data-trace-choice="{run}" href="#{run}">{run}'
                         f'<span class="wb-tag wb-tag-{variant.lower()}">{method} ({variant})</span></a>')
    count = sum(len(runs) for _, _, _, runs in M1_GROUPS)
    return ('<aside class="wb-sidebar" id="wb-sidebar" aria-label="แถบนำทางเลือกรัน M1">'
            f'<div class="wb-side-head"><strong>ตัวนำทางรัน M1 ({count} รัน)</strong>'
            '<button type="button" class="drawer-close" id="drawer-close">ปิดรายการรัน</button>'
            '<div class="mode-toggle" role="group" aria-label="โหมดการแสดงผล">'
            '<button type="button" id="single-run" aria-pressed="true">ทีละรัน</button>'
            '<button type="button" id="all-runs" aria-pressed="false">ดูทั้งหมด</button></div></div>'
            f'<div class="wb-nav-list">{"".join(items)}</div></aside>')


def render(data, results, w2):
    sample = {row["run"]: row for phase in data["phases"] for row in phase["traces"]}
    verify_w2(w2, sample)
    proofs = {proof["id"]: proof for proof in w2["runs"]}
    page = [
        '<!doctype html><html lang="th"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>M1 · ผลที่ตรวจรับแล้ว</title><style data-trace-theme>{TRACE_CSS}</style></head><body id="top" data-trace="m1">',
        trace_masthead("m1-trace.html"),
        '<main><section class="hero-card"><div class="hero-top-grid"><div><h1>M1 · ผลที่ตรวจรับแล้ว</h1>',
        '<p>คำตอบจริงของ Agent ต่อโจทย์จำลอง 48 ครั้ง ใช้คะแนนผู้ตรวจ AI แบบปิดชื่อ ชุดนี้รันทวนคะแนนและช่วงข้อความได้</p>',
        '<p><a href="README.md">วิธีรันทวน</a> · <a href="dashboard/index.html">Dashboard การสาธิตก่อนเปิดใช้</a> '
        '· <a href="data/m1-results.json">ข้อมูลบันทึกครบ 48 ครั้ง</a></p>',
        '<p><a href="composer-m1.html#w2">เปิดเกณฑ์ Composer</a></p></div>',
        '<div id="results"><h2 class="muted">ผล B → C</h2><div class="table-wrap"><table><thead>'
        '<tr><th>ชุด</th><th>งาน</th><th>ดีขึ้น</th><th>เท่าเดิม</th>'
        '<th>ถอยลง</th><th>ยังสรุปไม่ได้</th><th>คู่ทั้งหมด</th></tr></thead><tbody>',
    ]
    for label, (stats, _) in zip(("หลัก", "สำรอง"), results):
        for kind in ("warranty", "price"):
            counts = stats[kind]
            series = []
            for key, color in (("improved", "good"), ("equal", ""), ("regressed", "bad"), ("indeterminate", "warn")):
                style = f' class="num-{color}"' if color and counts[key] else ""
                series.append(f"<td{style}>{counts[key]}</td>")
            page.append(f"<tr><td>{label}</td><td>{LABELS[kind]}</td>{''.join(series)}<td>{sum(counts.values())}</td></tr>")
    page.extend(["</tbody></table></div></div></div></section>",
                 '<section class="workbench" aria-label="พื้นที่ตรวจรัน M1">',
                 run_navigator(), '<div class="wb-main" id="all">'])
    for key, label, description, ids in M1_GROUPS:
        page.append(f'<div class="m1-group"><div class="group-banner"><h2 id="{key}">{label}</h2><p>{description}</p>')
        if key in {"w1", "w2"}:
            page.append(f'<p><a href="composer-m1.html#{key}">ดูกฎที่ Composer ใช้กับเอกสาร</a></p>')
        if key == "w2":
            page.append('<p>เปิดจากช่วงที่อ้างถึงผู้ผลิตในคำตอบเดิม · '
                        '<a href="#core-W2-1-C-attribution">core-W2-1-C</a> · '
                        '<a href="#core-W2-2-C-attribution">core-W2-2-C</a></p>')
        page.append("</div>")
        for run in ids:
            page.extend(render_run(sample[run], w2, proofs.get(run)))
        page.append("</div>")
    page.extend([
        '</div></section></main><div class="drawer-backdrop" id="drawer-backdrop" aria-hidden="true"></div>',
        '<nav class="mobile-dock" aria-label="แถบนำทางมือถือ"><button type="button" class="dock-primary"'
        ' id="dock-runs" aria-controls="wb-sidebar" aria-expanded="false">เลือกรัน M1</button>'
        '<a href="#results">ตาราง B→C</a><a href="#top">ขึ้นบน ↑</a></nav>',
        f'<script>{TRACE_JS}</script></body></html>',
    ])
    return "\n".join(page) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--w2-data", type=Path, default=W2_DATA)
    parser.add_argument("--out", type=Path, help="new HTML path for the recorded Decision Trace")
    args = parser.parse_args()
    data = json.loads(args.data.read_bytes())
    results = verify(data)
    if args.out is not None:
        w2 = json.loads(args.w2_data.read_bytes())
        html = render(data, results, w2)
        with args.out.open("xb") as file:
            file.write(html.encode("utf-8"))
    for phase, (stats, references) in zip(data["phases"], results):
        print(phase["phase"], "runs", len(phase["traces"]), "source links", references,
              "B-to-C", json.dumps(stats, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
