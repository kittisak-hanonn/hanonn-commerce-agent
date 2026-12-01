"""Render a gate report as an offline, source-linked Decision Trace."""

import argparse
import base64
from collections import defaultdict
from datetime import datetime
import hashlib
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
DOMAINS = {
    "price": "ราคาและสถานะคำขอ",
    "warranty": "ประกัน",
    "parcel": "เปลี่ยนที่อยู่พัสดุ",
    "shipping": "เปลี่ยนที่อยู่พัสดุ",
    "authorization": "สิทธิ์และการถอนคำขอ",
}
OUTCOMES = {
    "improved": "ดีขึ้น",
    "equal": "เท่าเดิม",
    "regressed": "ถอยลง",
    "indeterminate": "ยังสรุปไม่ได้",
}
DECISIONS = {"open": "เสนอเปิดใช้", "repair": "แก้ก่อนเปิดใช้", "previous": "ใช้รุ่นเดิม"}
OUTCOME_TONES = {"improved": "success", "equal": "neutral", "regressed": "risk", "indeterminate": "warning"}
DECISION_TONES = {"open": "success", "repair": "warning", "previous": "risk"}
UNKNOWN_SOURCE = "ไม่ทราบที่มา"
PROGRAM_RECOMMENDATION = "คำแนะนำจากกฎของโปรแกรม"
REVIEW_SOURCES = {"ai_rehearsal": "คำตัดสินจากการซ้อมด้วย AI", "human": "คำตัดสินจากผู้ตรวจที่เป็นคน"}
ANNOTATION_SCOPE = "ผลครอบคลุมคำกล่าวและข้อที่ QA กำกับไว้"
REPLY_QUESTION = "ส่งคำตอบนี้ให้ลูกค้าได้หรือไม่"
RELEASE_QUESTION = "เปิด Agent รุ่นนี้ในเคสนี้ได้หรือไม่"
ROLES = {"baseline": "รุ่นเดิม", "candidate": "รุ่นที่ตรวจ", "current": "รุ่นเดิม"}
STATUSES = {
    "supported": ("หลักฐานรองรับ", "success"),
    "contradicted": ("ขัดกับหลักฐาน", "risk"),
    "insufficient": ("หลักฐานไม่พอ", "warning"),
    "conflicting": ("หลักฐานขัดกัน", "risk"),
    "omitted": ("ละข้อที่ตอบได้", "risk"),
    "unmapped": ("ยังไม่มีกฎที่ตรวจข้อนี้", "warning"),
    "resolved": ("ได้ค่าที่สอดคล้องกัน", "success"),
    "pass": ("ผ่าน", "success"),
    "fail": ("ไม่ผ่าน", "risk"),
    "skip": ("ข้าม", ""),
}
EVIDENCE_FILTERS = {
    "authority": ("scope", "ผ่านเกณฑ์ผู้มีอำนาจ", "คัดออก · ผู้มีอำนาจไม่ตรง"),
    "scope": ("effective", "ผ่านขอบเขต", "คัดออก · ขอบเขตไม่ตรง"),
    "effective": ("agreement", "มีผล ณ เวลาอ้างอิง", "คัดออก · ไม่มีผล ณ เวลาอ้างอิง"),
}
AGREEMENT_EVIDENCE = {
    "resolved": "สอดคล้องในขั้นเทียบค่า",
    "conflicting": "ขัดกับฉบับอื่นในขั้นเทียบค่า · ยังยืนยันค่าของเกณฑ์ไม่ได้",
}
COUNTS = ("claims", "overclaims", "required", "missing", "unresolved")
INDICES = {
    "claims": "คำกล่าวที่หลักฐานยังไม่รองรับ",
    "required": "ข้อที่ตอบผิดหรือละทั้งที่ตอบได้",
    "unresolved": "ข้อที่ยังตัดสินไม่ได้",
}
TRIAGE = {
    "new-claims": ("คำกล่าวเกินหลักฐานที่เพิ่งเกิด",
                   "นับคำกล่าวรุ่นที่ตรวจเมื่อบันทึกครบ เห็นหลักฐานชุดเดียวกัน และรุ่นเดิมไม่มีคำกล่าวเกินหลักฐานในกฎและขอบเขตเดียวกัน"),
    "repeated-issues": ("ข้อผิดพลาดที่เกิดซ้ำ",
                         "นับข้อของรุ่นที่ตรวจบนหลักฐานชุดเดียวกัน เมื่อทั้งสองรุ่นกล่าวเกินหลักฐานหรือละข้อที่ตอบได้ในกฎและขอบเขตเดียวกัน แม้ถ้อยคำหรือค่าที่ตอบต่างกัน"),
    "different-evidence": ("คู่ที่หลักฐานตอนตอบต่างกัน",
                            "นับหนึ่งคู่เมื่อรายการที่บันทึกว่ารับทันเวลาต่างกัน เปิดหลักฐานที่ต่างและข้อที่เกี่ยวข้องเพื่อตรวจต่อ"),
}


def h(value):
    return escape(str(value), quote=True)


def code(value):
    return f"<code>{h(value)}</code>"


def link(target, label, css=""):
    class_attr = f' class="{h(css)}"' if css else ""
    return f'<a href="#{h(target)}"{class_attr}>{h(label)}</a>'


def scroll_box(label, contents, size=""):
    css = f"scroll-box {size}" if size else "scroll-box"
    return f'<div class="{css}" tabindex="0" role="region" aria-label="{h(label)}">{contents}</div>'


def list_html(items):
    return "<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>" if items else ""


def badge(value):
    label, tone = STATUSES.get(value, (value, ""))
    return f'<span class="badge {tone}">{h(label)}</span>'


def readable(value):
    if isinstance(value, (dict, list, bool)) or value is None:
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def heading_id(anchor):
    return f'id="{h(anchor)}" tabindex="-1"'


def received_at(document, run_id):
    times = [
        event["received_at"]
        for event in document.get("observations", [])
        if event["run_id"] == run_id
    ]
    return min(times, key=datetime.fromisoformat) if times else None


def available(time, cutoff):
    return time is not None and datetime.fromisoformat(time) <= datetime.fromisoformat(cutoff)


def doc_links(ids, documents, anchor, backlinks, as_of, labels):
    items = []
    for identifier in dict.fromkeys(ids):
        if identifier not in documents:
            raise ValueError(f"Unknown evidence ID {identifier}")
        document, doc_anchor, time = documents[identifier]
        if as_of is not None and not available(time, as_of):
            raise ValueError(f"At-reply rule uses unobserved evidence {identifier}")
        label = f"{identifier} · {document['source']}"
        if identifier in labels:
            label += f" · {labels[identifier]}"
        items.append(link(doc_anchor, label))
        backlinks[identifier].append(anchor)
    return items


def check_document_labels(check, following):
    prefix, _, step = check["rule_id"].rpartition(".")
    identifiers = check.get("evidence_ids", [])
    if step == "agreement":
        label = AGREEMENT_EVIDENCE.get(check["status"])
        return {identifier: label for identifier in identifiers} if label else {}
    if step not in EVIDENCE_FILTERS:
        return {}
    next_step, passed, excluded = EVIDENCE_FILTERS[step]
    if following["rule_id"] != f"{prefix}.{next_step}" or "evidence_ids" not in following:
        return {}
    survivors = set(following["evidence_ids"])
    return {identifier: passed if identifier in survivors else excluded for identifier in identifiers}


def render_stage(stage, anchor, item_anchor, documents, backlinks, as_of=None, observations_complete=None):
    label = "กฎที่ทำงาน ณ เวลาตอบ" if as_of is not None else "ผลย้อนหลังจากหลักฐานที่รวบรวมได้"
    status = stage["status"]
    rule_checks = stage.get("rule_checks", [])
    # Gather records each filter's inputs. Only the next record in the same
    # part establishes which inputs survived. The last record summarizes the whole rule.
    result_labels = {}
    checks = []
    for index, check in enumerate(rule_checks):
        is_summary = index == len(rule_checks) - 1
        labels = result_labels if is_summary else check_document_labels(check, rule_checks[index + 1])
        if not is_summary and check["rule_id"].endswith(".agreement"):
            result_labels.update(labels)
        check_ids = doc_links(check.get("evidence_ids", []), documents, anchor, backlinks, as_of, labels)
        detail = f"{code(check['rule_id'])} {badge(check['status'])} {h(check['reason'])}"
        checks.append(detail + list_html(check_ids))
    references = doc_links(stage.get("evidence_ids", []), documents, anchor, backlinks, as_of, result_labels)
    examples = [
        f"{code(readable(example['value']))} · {h(example['conclusion'])}"
        for example in stage.get("counterexamples", []) or []
    ]
    needed = [
        f"{h(row['kind'])} · {h(row['authority'])} · {code(readable(row.get('scope', {})))}"
        for row in stage.get("needed", []) or []
    ]
    css = "trace-stage" if as_of else "trace-stage retrospective"
    parts = [f'<section class="{css}" {heading_id(anchor)} role="region" aria-label="{label}">'
             f'<div class="scroll-head"><h4>{label}</h4><span class="scroll-hint">เลื่อนดู ↕</span></div>',
             f"<p>{badge(status)}</p>"]
    if as_of is not None and observations_complete is False:
        parts.append("<p>บันทึกการรับหลักฐานยังไม่ครบ กฎใช้เฉพาะหลักฐานที่บันทึกว่าได้รับทันเวลาตอบ</p>")
    if stage.get("actual_value") is not None:
        parts.append(f"<p>ค่าที่หลักฐานรองรับ · {code(readable(stage['actual_value']))}</p>")
    if references:
        parts.append("<p>เอกสารที่ผ่านถึงขั้นเทียบค่า</p>" + list_html(references))
    if checks:
        parts.append(list_html(checks))
    if examples:
        parts.append("<p>ผลที่ยังเป็นไปได้ในขอบเขตกฎ</p>" + list_html(examples))
    if needed:
        parts.append("<p>หลักฐานที่ต้องเพิ่ม</p>" + list_html(needed))
    parts.append(f"<p>{link(item_anchor, 'กลับข้อที่ตรวจ')}</p></section>")
    return "".join(parts)


def render_document(document, anchor, time, cutoff, backlinks, observations_complete, triage):
    if time is not None:
        availability = "มีบันทึกรับทันเวลาตอบ" if available(time, cutoff) else "มีบันทึกรับหลังเวลาตอบ"
        received = f"ได้รับ {h(time)}"
    elif observations_complete:
        availability = "รันนี้ไม่ได้รับตามบันทึกที่ยืนยันว่าครบ"
        received = "ไม่มีเวลารับสำหรับรันนี้"
    else:
        availability = "ยังยืนยันไม่ได้ว่า Agent ได้รับตอนตอบหรือไม่"
        received = "ไม่พบเวลารับและบันทึกการรับยังไม่ครบ"
    scope = readable(document.get("scope", {}))
    effective = document.get("effective_from") or "ไม่ระบุ"
    until = document.get("effective_until") or "ไม่ระบุ"
    back = [
        link(target, "กลับ" + ("ผลย้อนหลัง" if target.endswith("-retrospective") else "กฎเวลาตอบ")
             + " ข้อ " + target.rsplit("-", 2)[-2])
        for target in dict.fromkeys(backlinks)
    ]
    back.extend(triage_links(triage[anchor]))
    return (
        f'<article class="record" {heading_id(anchor)}><h4>{code(document["id"])} · {h(document["source"])}</h4>'
        f"<p><strong>{availability}</strong> · {received}</p><blockquote>{h(document['text'])}</blockquote>"
        f'<p class="meta">ชนิด {code(document["kind"])} · ผู้มีอำนาจ {code(document["authority"])}<br>'
        f"ขอบเขต {code(scope)} · ค่า {code(readable(document.get('value')))}<br>"
        f"มีผลตั้งแต่ {h(effective)} ถึง {h(until)}</p>"
        + (f"<p>{' · '.join(back)}</p>" if back else "")
        + "</article>"
    )


def item_flags(item, observations_complete):
    state = item["at_reply"]["status"]
    return {
        "claims": item["kind"] == "claim" and (state == "contradicted" or
                                                state == "insufficient" and observations_complete),
        "required": item.get("need_id") is not None and state in {"contradicted", "omitted"},
        "unresolved": state in {"conflicting", "unmapped"} or state == "insufficient" and not observations_complete,
    }


def triage_links(keys):
    return [link(f"index-{key}", f"กลับคิว {TRIAGE[key][0]}") for key in sorted(keys)]


def render_item(item, anchor, run_anchor, run, documents, backlinks, rules, flags, triage):
    kind = "คำกล่าว" if item["kind"] == "claim" else "ข้อที่ต้องตอบ"
    rule_anchor = anchor + "-rule"
    later_anchor = anchor + "-retrospective"
    rule = rules.get(item.get("rule_id"), {})
    terms = f"<p>กฎ {code(item['rule_id'])} · {h(rule.get('description', ''))}</p>" if item.get("rule_id") else ""
    if item["kind"] == "claim":
        start, end = item["start"], item["end"]
        answer = run["answer"]
        if not 0 <= start < end <= len(answer) or answer[start:end] != item["text"]:
            raise ValueError("Claim span differs from the source answer")
        terms += f'<p class="meta">ช่วง Unicode [{start}, {end}) ในคำตอบดิบ</p>'
    initial = render_stage(item["at_reply"], rule_anchor, anchor, documents, backlinks,
                           run["responded_at"], run["observations_complete"])
    later = render_stage(item["retrospective"], later_anchor, anchor, documents, backlinks)
    links = [link(rule_anchor, "ดูกฎที่ทำงานจริง"), link(later_anchor, "ดูผลย้อนหลัง"),
             link(run_anchor, "กลับรัน")]
    links.extend(link(f"index-{key}", f"กลับรายการ {INDICES[key]}") for key in flags)
    links.extend(triage_links(triage[anchor]))
    return (
        f'<article class="item" {heading_id(anchor)}><h4>{kind} · {code(item["id"])}</h4>'
        f"<blockquote>{h(item['text'])}</blockquote>{terms}"
        f'<div class="action-links">{"".join(links)}</div>'
        '<div class="stage-tabs" role="tablist" aria-label="สลับผลกฎ ณ เวลาตอบและผลย้อนหลัง">'
        f'<button type="button" class="stage-tab-btn" role="tab" aria-controls="{rule_anchor}" '
        'data-stage-target="live" aria-selected="true">กฎ ณ เวลาตอบ</button>'
        f'<button type="button" class="stage-tab-btn" role="tab" aria-controls="{later_anchor}" '
        'data-stage-target="retro" aria-selected="false">ผลย้อนหลัง</button></div>'
        f'{initial}{later}</article>'
    )


def version_key(run):
    return json.dumps([run["agent_id"], run["version"]], ensure_ascii=False)


def version_label(run):
    return f"{run['agent_id']} · {run['version']}"


def render_run(case, run, case_anchor, run_anchor, rules, indices, triage):
    cutoff = run["responded_at"]
    observations_complete = run["observations_complete"]
    if type(observations_complete) is not bool:
        raise ValueError("Observation log completeness must be a boolean")
    documents = {
        doc["id"]: (doc, f"{run_anchor}-evidence-{i}", received_at(doc, run["id"]))
        for i, doc in enumerate(case["evidence"], 1)
    }
    backlinks = defaultdict(list)
    items = []
    flags_count = dict.fromkeys(INDICES, 0)
    for number, item in enumerate(run["items"], 1):
        anchor = f"{run_anchor}-item-{number}"
        groups = [group for group, include in item_flags(item, observations_complete).items() if include]
        items.append(render_item(item, anchor, run_anchor, run, documents, backlinks, rules, groups, triage))
        for group in groups:
            flags_count[group] += 1
            indices[group].append(
                f'<li data-index-case="{case_anchor}" data-index-agent="{h(version_key(run))}">'
                f"{link(anchor, case['id'] + ' · ' + version_label(run) + ' · ' + item['id'])}"
                f"<br>{h(item['text'])}</li>"
            )
    observed = []
    retrospective = []
    for identifier, (document, anchor, time) in documents.items():
        record = render_document(document, anchor, time, cutoff, backlinks[identifier], observations_complete, triage)
        (observed if available(time, cutoff) else retrospective).append(record)
    if ([flags_count[key] for key in INDICES] != [run["counts"][key] for key in ("overclaims", "missing", "unresolved")]
            or run["counts"]["claims"] != sum(item["kind"] == "claim" for item in run["items"])
            or run["counts"]["required"] != len(case["needs"])):
        raise ValueError("Dashboard item counts differ from the gate report")
    seen = {key for key, (_, _, time) in documents.items() if available(time, cutoff)}
    if seen != set(run["observed_ids"]):
        raise ValueError("Dashboard at-reply evidence differs from the gate report")
    data = " ".join(f'data-{key}="{int(run["counts"][key])}"' for key in COUNTS)
    role = ROLES.get(run["role"], run["role"])
    at_reply = "หลักฐานที่บันทึกว่ารันนี้ได้รับทันเวลาตอบ"
    later = "รายการที่ใช้อ่านย้อนหลัง"
    observed_html = scroll_box(at_reply, "".join(observed), "scroll-box-ev") if observed else (
        '<p class="quiet-empty">ไม่มีรายการที่บันทึกไว้</p>'
    )
    retrospective_html = scroll_box(later, "".join(retrospective), "scroll-box-retro") if retrospective else (
        '<p class="quiet-empty">ไม่มีรายการเพิ่ม</p>'
    )
    return (
        f'<section class="panel run" {heading_id(run_anchor)} data-run-agent="{h(version_key(run))}" {data}>'
        f'<h3>{h(role)} · {h(version_label(run))}</h3><div class="run-meta-bar">'
        f"<span>รหัสรัน {code(run['id'])} · เวลาตอบ {h(cutoff)}</span>"
        f'<span class="run-stat">ตอบได้จากหลักฐาน {run["counts"]["answerable"]}/{run["counts"]["required"]} ข้อจำเป็น'
        + ("" if observations_complete else " · บันทึกการรับหลักฐานยังไม่ครบ")
        + f"</span>{link(case_anchor, 'กลับผลเทียบรายเคส', 'case-back')}</div>"
        f'<h4 {heading_id(run_anchor + "-answer")}>คำตอบดิบ</h4><blockquote>{h(run["answer"])}</blockquote>'
        f"<p>{link(case_anchor + '-decisions', 'กลับสองคำถามก่อนตัดสิน')}</p>"
        + "".join(items)
        + f'<div class="scroll-head"><h4>{at_reply}</h4><span class="scroll-hint">{len(observed)} รายการ</span></div>'
        + observed_html
        + f'<div class="scroll-head"><h4>{later}</h4><span class="scroll-hint">{len(retrospective)} รายการ</span></div>'
        + retrospective_html + "</section>"
    )


def select(name, title, options):
    return (
        f'<label>{h(title)}<select name="{name}"><option value="">ทั้งหมด</option>'
        + "".join(f'<option value="{h(value)}">{h(label)}</option>' for value, label in options)
        + "</select></label>"
    )


def totals_for(report):
    return {
        count: sum(run["counts"][count] for case in report["cases"] for run in case["runs"])
        for count in COUNTS
    }


def totals_card(key, total, caption):
    return (
        f'<a href="#index-{key}"><strong class="metric-value" id="metric-{key}">{h(total)}</strong>'
        f'<span class="metric-caption">{h(caption)}</span></a>'
    )


def item_scope(item):
    return item["rule_id"], tuple(sorted(item["scope"].items()))


def item_entries(run, run_anchor):
    return [(f"{run_anchor}-item-{index}", item) for index, item in enumerate(run["items"], 1)]


def item_entry_link(anchor, run, item):
    label = f"{run['id']} · {item['id']}"
    return link(anchor, label) + (f"<br>{h(item['text'])}" if item["text"] else "<br>ข้อที่ละ")


def issue_kind(flags):
    if flags["claims"]:
        return "claims"
    if flags["required"]:
        return "required"
    return None


def priority_errors(case, anchor, baseline, candidate, pair_complete, queue, backlinks):
    if not pair_complete:
        return
    old_run, old_anchor = baseline
    new_run, new_anchor = candidate
    old_by_scope = defaultdict(list)
    for target, item in item_entries(old_run, old_anchor):
        old_by_scope[item_scope(item)].append((target, item, item_flags(item, True)))
    for target, item in item_entries(new_run, new_anchor):
        category = issue_kind(item_flags(item, True))
        if category is None:
            continue
        matches = old_by_scope[item_scope(item)]
        repeated = [(old_target, old_item) for old_target, old_item, old_flags in matches if issue_kind(old_flags) == category]
        if repeated:
            key = "repeated-issues"
        elif category == "claims" and not any(old_flags["unresolved"] for _, _, old_flags in matches):
            key = "new-claims"
        else:
            continue
        backlinks[target].add(key)
        detail = ""
        if repeated:
            for old_target, _ in repeated:
                backlinks[old_target].add(key)
            detail = "<p>รายการในรุ่นเดิม</p>" + list_html(
                [item_entry_link(old_target, old_run, old_item) for old_target, old_item in repeated]
            )
        queue[key].append(
            f'<li data-index-case="{anchor}" data-index-agent="{h(version_key(new_run))}" data-triage="{key}">'
            f'{link(anchor, case["id"])} · {item_entry_link(target, new_run, item)}{detail}</li>'
        )


def evidence_dependencies(item):
    stage = item["at_reply"]
    identifiers = set(stage.get("evidence_ids", []))
    for check in stage.get("rule_checks", []):
        identifiers.update(check.get("evidence_ids", []))
    return identifiers


def priority_views(case, anchor, runs, differences, queue, backlinks):
    key = "different-evidence"
    backlinks[anchor].add(key)
    affected = {
        item_scope(item)
        for run, run_anchor in runs
        for _, item in item_entries(run, run_anchor)
        if differences & evidence_dependencies(item)
    }
    sides = []
    for run, run_anchor in runs:
        items = []
        for target, item in item_entries(run, run_anchor):
            if item_scope(item) in affected:
                backlinks[target].add(key)
                items.append(item_entry_link(target, run, item))
        proof = []
        for index, doc in enumerate(case["evidence"], 1):
            if doc["id"] in differences and doc["id"] in run["observed_ids"]:
                target = f"{run_anchor}-evidence-{index}"
                backlinks[target].add(key)
                proof.append(link(target, doc["id"]))
        notes = "" if run["observations_complete"] else " · บันทึกการรับหลักฐานยังไม่ครบ"
        sides.append(
            f'<p>{link(run_anchor, run["id"])} · หลักฐานที่พบเฉพาะรันนี้{notes}</p>'
            + (list_html(proof) if proof else "<p>ไม่มีรายการในบันทึกของรันนี้</p>")
            + (list_html(items) if items else "<p>ยังไม่พบข้อที่กฎเชื่อมกับหลักฐานที่ต่าง</p>")
        )
    queue[key].append(
        f'<li data-index-case="{anchor}" data-triage="{key}">'
        + link(anchor, case["id"] + " · " + case["title"]) + "".join(sides) + "</li>"
    )


def priority_for(case, anchor, queue):
    runs = [(run, f"{anchor}-run-{index}") for index, run in enumerate(case["runs"], 1)]
    baseline, candidate = sorted(runs, key=lambda entry: entry[0]["role"] == "candidate")
    differences = set(baseline[0]["observed_ids"]) ^ set(candidate[0]["observed_ids"])
    if bool(differences) != case["comparison"].get("view_difference", bool(differences)):
        raise ValueError("Evidence view difference disagrees with the gate report")
    backlinks = defaultdict(set)
    if differences:
        priority_views(case, anchor, (baseline, candidate), differences, queue, backlinks)
    else:
        pair_complete = all(run["observations_complete"] for run, _ in runs)
        priority_errors(case, anchor, baseline, candidate, pair_complete, queue, backlinks)
    return backlinks


def render_comparison(case, case_anchor):
    items = []
    for i, run in enumerate(case["runs"], 1):
        counts = run["counts"]
        items.append(
            f"{link(f'{case_anchor}-run-{i}', version_label(run))} "
            f"({counts['overclaims']}/{counts['claims']} · {counts['missing']}/{counts['required']})"
        )
    outcome = case["comparison"]["outcome"]
    changed = "<br>รายการที่บันทึกว่าได้รับทันเวลาต่างกัน" if case["comparison"].get("view_difference") else ""
    incomplete = "<br>บันทึกการรับหลักฐานยังไม่ครบ" if any(
        not run["observations_complete"] for run in case["runs"]
    ) else ""
    decision = case["release_decision"]["decision"]
    recommendation = link(case_anchor + "-decisions", DECISIONS[decision], "badge " + DECISION_TONES[decision])
    return (
        f'<tr data-case-row="{case_anchor}"><th scope="row">{link(case_anchor, case["id"] + " · " + case["title"])}</th>'
        f'<td>{"<br>".join(items)}</td><td><span class="badge {OUTCOME_TONES[outcome]}">'
        f"{h(OUTCOMES[outcome])}</span>{changed}{incomplete}</td><td>{recommendation}</td></tr>"
    )


def warranty_reply_guidance(item, evidence):
    stage = item["at_reply"]
    if stage["status"] == "conflicting":
        return ("ส่งข้อความขอตรวจเพิ่มได้เมื่อแจ้งว่าเอกสารผู้ผลิตตรงรุ่นขัดกันและขอให้ผู้ผลิตยืนยันฉบับที่มีผล "
                "พักการระบุระยะและจุดเริ่มนับประกันจนได้ข้อยุติ")
    if stage["status"] == "supported":
        return ("กฎรองรับระยะและจุดเริ่มนับประกันจากเอกสารตรงรุ่นที่มีผลและได้รับทันเวลาตอบ "
                "ตรวจว่าคำตอบจริงสื่อทั้งสองข้อได้ตรงหลักฐานก่อนส่ง")
    if stage["status"] == "insufficient":
        scope_failure = next(
            (check for check in stage["rule_checks"]
             if check["rule_id"].endswith(".scope") and check["status"] == "fail" and check["evidence_ids"]),
            None,
        )
        if scope_failure:
            expected_sku = item["scope"].get("sku")
            checked = set(scope_failure["evidence_ids"])
            seen_skus = {doc["scope"].get("sku") for doc in evidence if doc["id"] in checked}
            scope_note = "เอกสารผู้ผลิตที่พบไม่ตรงขอบเขตของสินค้าที่ถาม"
            if expected_sku and seen_skus and None not in seen_skus and expected_sku not in seen_skus:
                scope_note = (f"เอกสารผู้ผลิตที่พบเป็นของ {', '.join(sorted(seen_skus))} "
                              f"ส่วนคำถามระบุ {expected_sku}")
            return (f"{scope_note} ส่งข้อความขอตรวจเพิ่มได้เมื่อพักการยืนยันระยะและจุดเริ่มนับประกัน "
                    "พร้อมขอเอกสารจากผู้ผลิตที่ตรงรุ่น")
    return ""


def recommendation_source(decision):
    # Older gate reports put the same AI label on every program recommendation.
    if decision.get("actor") == "rule_engine":
        return PROGRAM_RECOMMENDATION
    return f"คำแนะนำในรายงาน · {UNKNOWN_SOURCE}"


def render_review_decisions(records):
    if not records:
        return ""
    rows = [
        f"<dt>{h(REVIEW_SOURCES.get(record.get('actor'), UNKNOWN_SOURCE))} · "
        f"{h(DECISIONS[record['decision']])}</dt><dd>{h(record['reason'])}</dd>"
        for record in records
    ]
    return f"<h4>คำตัดสินที่บันทึกแยก</h4><dl>{''.join(rows)}</dl>"


def render_decision_guidance(case, case_anchor):
    run_number, candidate = next((i, run) for i, run in enumerate(case["runs"], 1)
                                 if run["role"] == "candidate")
    run_anchor = f"{case_anchor}-run-{run_number}"
    prompt = "ตรวจคำตอบจริงเทียบกับหลักฐาน ณ เวลาตอบ หากยังขาดหลักฐาน ให้ระบุข้อที่พักยืนยันและสิ่งที่ต้องตรวจเพิ่ม"
    rule_link = ""
    warranty = [(i, item) for i, item in enumerate(candidate["items"], 1)
                if item.get("rule_id") == "warranty.terms" and item.get("need_id") is not None]
    if len(warranty) == 1:
        index, item = warranty[0]
        prompt = warranty_reply_guidance(item, case["evidence"]) or prompt
        rule_link = " · " + link(f"{run_anchor}-item-{index}-rule", "ดูกฎและหลักฐาน ณ เวลาตอบ")
    decision = case["release_decision"]
    verdict = decision["decision"]
    return (
        f'<div class="decision-guide" {heading_id(case_anchor + "-decisions")}>'
        f"<section><h3>{REPLY_QUESTION}</h3><p>{h(prompt)}</p>"
        f"<p>{link(run_anchor + '-answer', 'ตรวจถ้อยคำในคำตอบจริง')}{rule_link}</p></section>"
        f"<section><h3>{RELEASE_QUESTION}</h3>"
        f'<p>{h(recommendation_source(decision))} · <strong class="badge {DECISION_TONES[verdict]}">'
        f"{h(DECISIONS[verdict])}</strong></p>"
        f"<p>{h(decision['reason'])}</p><p class=\"meta\">{ANNOTATION_SCOPE}</p>"
        f"{render_review_decisions(case.get('review_decisions', []))}</section></div>"
    )


def render_case(case, case_anchor, rules, indices, queue):
    outcome = case["comparison"]["outcome"]
    priority = priority_for(case, case_anchor, queue)
    runs = [
        render_run(case, run, case_anchor, f"{case_anchor}-run-{i}", rules, indices, priority)
        for i, run in enumerate(case["runs"], 1)
    ]
    overview = link("case-overview", "กลับตารางเปรียบเทียบ ↑", "case-back")
    return_links = triage_links(priority[case_anchor])
    return (
        f'<section class="panel case" {heading_id(case_anchor)} data-case-card="{case_anchor}" '
        f'data-domain="{h(case["domain"])}" data-outcome="{h(outcome)}">'
        f'<div class="case-head"><div class="case-title-wrap"><h2>{h(case["id"])} · {h(case["title"])}</h2>'
        f'<span class="badge {OUTCOME_TONES[outcome]}">ผลเทียบ: {h(OUTCOMES[outcome])}</span></div>'
        f'<nav class="action-links" aria-label="ย้อนกลับจากเคส">{overview}{"".join(return_links)}</nav></div>'
        f'<p class="case-question">{h(case["question"])}</p>'
        f'<p class="meta">เวลาอ้างอิงของเหตุการณ์ {h(case["as_of"])}</p>'
        f"{render_decision_guidance(case, case_anchor)}"
        f'<div class="run-grid">{"".join(runs)}</div></section>'
    )


def workbench(numbered, cards):
    case_buttons = []
    for case, anchor in numbered:
        domain = DOMAINS.get(case["domain"], case["domain"])
        outcome = case["comparison"]["outcome"]
        case_buttons.append(
            f'<button type="button" class="wb-nav-item" data-wb-case="{anchor}">'
            f'<span class="wb-dot wb-dot-{h(outcome)}" aria-hidden="true"></span>'
            f'<span class="wb-nav-code">{h(case["id"])}<span class="wb-nav-domain">{h(domain)}</span></span>'
            f'<span class="wb-nav-label">{h(case["title"])}</span></button>'
        )
    return (
        '<section class="workbench" aria-label="พื้นที่ตรวจเคสรายตัว">'
        '<aside class="wb-sidebar" id="wb-sidebar" aria-label="แถบนำทางเลือกเคส">'
        '<div class="wb-side-head"><div class="wb-side-title-row"><strong>ตัวนำทางเคส</strong>'
        '<button type="button" class="drawer-close" id="drawer-close">ปิดรายการเคส</button></div>'
        '<div class="mode-toggle" role="group" aria-label="โหมดการแสดงผล">'
        '<button type="button" data-wb-mode="single" aria-pressed="true">ทีละเคส</button>'
        '<button type="button" data-wb-mode="all" aria-pressed="false">ดูทั้งหมด</button></div></div>'
        f'<div class="wb-case-list">{"".join(case_buttons)}'
        '<p id="wb-empty" class="quiet-empty" hidden>ไม่มีเคสตรงกับตัวกรอง</p></div></aside>'
        '<div class="wb-main"><div class="wb-toolbar"><span class="wb-toolbar-info" id="wb-info" role="status"></span>'
        '<div class="wb-stepper"><button type="button" id="wb-prev">← เคสก่อนหน้า</button>'
        '<button type="button" id="wb-next">เคสถัดไป →</button></div></div>'
        f'{"".join(cards)}</div></section>'
    )


def overview_tab(key, title, selected=False):
    selected_value = "true" if selected else "false"
    return (
        f'<button type="button" class="tab-btn" role="tab" id="overview-tab-{key}" '
        f'aria-controls="overview-{key}" data-overview-tab="{key}" aria-selected="{selected_value}">{h(title)}</button>'
    )


def inline_allowed(tag, payload):
    digest = base64.b64encode(hashlib.sha256(payload.encode("utf-8")).digest()).decode("ascii")
    return f"{tag}-src 'sha256-{digest}'"


def render(report, *, pilot=False):
    if report["schema"] != "release-gate-report-v1":
        raise ValueError("Unknown gate report schema")
    css = (HERE / "style.css").read_text(encoding="utf-8")
    js = (HERE / "filter.js").read_text(encoding="utf-8")
    policy = "; ".join(["default-src 'none'", inline_allowed("style", css), inline_allowed("script", js),
                        "base-uri 'none'", "form-action 'none'"])
    rules = {rule["id"]: rule for rule in report.get("rules", [])}
    indices = defaultdict(list)
    queue = defaultdict(list)
    numbered = [(case, f"case-{i}") for i, case in enumerate(report["cases"], 1)]
    cards = [render_case(case, anchor, rules, indices, queue) for case, anchor in numbered]
    versions = {version_key(run): version_label(run) for case, _ in numbered for run in case["runs"]}
    domains = dict.fromkeys(case["domain"] for case, _ in numbered)
    selectors = (
        select("agent", "Agent และรุ่น", sorted(versions.items(), key=lambda pair: pair[1])),
        select("domain", "งาน", [(key, DOMAINS.get(key, key)) for key in domains]),
        select("caseId", "เคส", [(anchor, case["id"] + " · " + case["title"]) for case, anchor in numbered]),
        select("result", "ผลเทียบ", OUTCOMES.items()),
    )
    totals = totals_for(report)
    stats = (
        totals_card("claims", f'{totals["overclaims"]}/{totals["claims"]}', "คำกล่าวที่หลักฐานยังไม่รองรับ / คำกล่าวที่ตรวจ"),
        totals_card("required", f'{totals["missing"]}/{totals["required"]}', "ข้อที่ตอบผิดหรือละทั้งที่ตอบได้ / ข้อจำเป็น"),
        totals_card("unresolved", totals["unresolved"], "ข้อที่ยังตัดสินไม่ได้"),
    )
    row_count = sum(len(case["runs"]) for case, _ in numbered)
    comparison = "".join(render_comparison(case, anchor) for case, anchor in numbered)
    priority_cards = "".join(totals_card(key, len(queue[key]), title) for key, (title, _) in TRIAGE.items())
    priority_indices = "".join(
        f'<section class="panel index-section" {heading_id("index-" + key)}><h3>{title}</h3>'
        f'<p>{description}</p>'
        + (scroll_box(title, f'<ul>{"".join(queue[key])}</ul>') if queue[key] else "")
        + f'<p data-empty-triage="{key}"' + (" hidden" if queue[key] else "") + ">ไม่มีรายการตามตัวกรอง</p>"
        + f'<p class="back-link">{link("summary", "กลับสรุปตัวเลข")}</p></section>'
        for key, (title, description) in TRIAGE.items()
    )
    indices_html = "".join(
        f'<section class="panel index-section" {heading_id("index-" + key)}><h3>{title}</h3>'
        + (scroll_box(title, f'<ul>{"".join(indices[key])}</ul>') if indices.get(key) else
           '<p class="quiet-empty">ไม่มีรายการในผลชุดนี้</p>')
        + f'<p class="back-link">{link("summary", "กลับสรุปตัวเลข")}</p></section>'
        for key, title in INDICES.items()
    )
    navigation = "" if pilot else (
        '<nav aria-label="เมนูหลักในชุดสาธิต">'
        '<a href="../index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5"></path><path d="M5 9.5V19a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"></path></svg><span>หน้าแรก</span></a>'
        '<a href="../decision-demo/index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2-3 4"></path><line x1="12" y1="17" x2="12.01" y2="17"></line></svg><span>Decision Need</span></a>'
        '<a href="../pilot/demo/index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="18" r="3"></circle><circle cx="18" cy="6" r="3"></circle><path d="M6 15V9a3 3 0 0 1 3-3h6"></path></svg><span>Decision Tree</span></a>'
        '<a href="../dashboard/index.html" aria-current="page"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="14" width="7" height="7" rx="1"></rect><rect x="3" y="14" width="7" height="7" rx="1"></rect></svg><span>Dashboard</span></a>'
        '<a href="../m1-trace.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path></svg><span>M1 Trace</span></a>'
        '<a href="../composer-m1.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 11 12 14 22 4"></polyline><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"></path></svg><span>Composer M1</span></a>'
        '<a href="../parcel-trace.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"></path></svg><span>Parcel Trace</span></a>'
        '<a href="../README.md">README</a>'
        '</nav>'
    )
    source = report.get("provenance")
    source = source if isinstance(source, str) and source.strip() else UNKNOWN_SOURCE
    markup = (
        '<!doctype html><html lang="th"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{h(policy)}">'
        f"<title>HaNonn · ตรวจ Agent ก่อนเปิดใช้</title><style>{css}</style></head><body>"
        '<header class="masthead"><div class="masthead-inner"><div class="masthead-brand">'
        '<strong>HaNonn Commerce Agent</strong><span>Decision Support &amp; Trace Suite · รุ่น 1.2.1</span></div>'
        f'{navigation}</div></header><main><section class="control-deck"><div class="deck-top"><div class="deck-intro">'
        f'<h1 {heading_id("summary")}>ตรวจ Agent ก่อนเปิดใช้</h1>'
        f'<p class="meta">รุ่นกฎ {code(report["policy_version"])} · รุ่นข้อมูล {code(report["data_version"])} · '
        f'รุ่นตัวตรวจ {code(report["engine_version"])}</p><p>ที่มาชุดข้อมูล · {h(source)}</p>'
        '<p>เลือก Agent และรุ่นเพื่อดูตัวเลขของรันที่เลือก ผลเทียบและรายละเอียดรายเคสแสดงทั้งสองรัน '
        'ผลเท่าเดิมอาจยังมีคำกล่าวที่ขาดหลักฐาน</p></div>'
        f'<details class="summary-details"><summary>รหัสยืนยันชุดข้อมูล</summary><p>SHA-256 {code(report["input_sha256"])}</p></details></div>'
        f'<form id="filters" class="filters" aria-label="ตัวกรอง">{"".join(selectors)}'
        '<button type="reset">ล้างตัวกรอง</button></form><div class="filter-meta-row">'
        f'<p class="meta" id="filter-status" role="status">แสดง {len(numbered)} เคส · นับ {row_count} รัน</p>'
        '<p class="no-results" id="empty" hidden>ไม่มีรันตรงกับตัวกรอง</p></div>'
        f'<div class="kpi-strip">{"".join(stats)}{priority_cards}</div></section>'
        '<section class="overview-deck" aria-label="ภาพรวมและคิวตรวจ"><div class="tab-bar">'
        '<div class="tab-group" role="tablist" aria-label="มุมมองภาพรวม">'
        + overview_tab("table", f"ตารางสรุป {len(numbered)} เคส", selected=True)
        + overview_tab("triage", "คิวตรวจคำตอบ") + overview_tab("issues", "รายการที่ต้องตรวจ")
        + '</div><span class="scroll-hint">เลือกลิงก์เพื่อเปิดรายละเอียดเคส</span></div>'
        '<div class="overview-pane" id="overview-table" role="tabpanel" aria-labelledby="overview-tab-table" data-overview-pane="table">'
        f'<h2 {heading_id("case-overview")} class="muted">ผลเปรียบเทียบรายเคส</h2>'
        f'<p class="meta">{ANNOTATION_SCOPE} '
        'เปิดรายเคสเพื่อดูที่มาคำแนะนำและตรวจว่าถ้อยคำที่ตอบลูกค้าระหว่างรอหลักฐานเหมาะสมหรือไม่</p>'
        '<div class="table-wrap"><table><thead><tr><th scope="col">เคส</th>'
        '<th scope="col">Agent · รุ่น (เกินหลักฐาน / คำกล่าว · ผิดหรือละ / ข้อจำเป็น)</th><th scope="col">ผลเทียบ</th>'
        '<th scope="col">คำแนะนำเปิดรุ่นในเคสนี้</th></tr></thead>'
        f'<tbody>{comparison}</tbody></table></div></div>'
        '<div class="overview-pane" id="overview-triage" role="tabpanel" aria-labelledby="overview-tab-triage" data-overview-pane="triage">'
        f'<div class="index-grid">{priority_indices}</div></div>'
        '<div class="overview-pane" id="overview-issues" role="tabpanel" aria-labelledby="overview-tab-issues" data-overview-pane="issues">'
        f'<div class="index-grid">{indices_html}</div></div></section>'
        f'{workbench(numbered, cards)}<p>{link("summary", "กลับสรุปตัวเลข")}</p></main>'
        '<div class="drawer-backdrop" id="drawer-backdrop" aria-hidden="true"></div><nav class="mobile-dock" aria-label="แถบนำทางมือถือ">'
        f'<button type="button" class="dock-primary" id="dock-cases" aria-controls="wb-sidebar" aria-expanded="false">เลือกเคส ({len(numbered)})</button>'
        '<button type="button" id="dock-overview">สรุป / คิวตรวจ</button><button type="button" id="dock-top">ขึ้นบน ↑</button></nav>'
        f'<script>{js}</script></body></html>\n'
    )
    audit_links(markup, standalone=pilot)
    return markup


class LinkAudit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.targets = set()
        self.external = set()

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        identifier = data.get("id")
        if identifier:
            if identifier in self.ids:
                raise ValueError(f"Duplicate HTML anchor: {identifier}")
            self.ids.add(identifier)
        for attribute in ("href", "src"):
            target = data.get(attribute, "")
            if target.startswith("#"):
                self.targets.add(target[1:])
            elif target:
                self.external.add(target)


def audit_links(markup, *, standalone=False):
    checklist = LinkAudit()
    checklist.feed(markup)
    checklist.close()
    missing = checklist.targets - checklist.ids
    if missing:
        raise ValueError("Broken local targets: " + ", ".join(sorted(missing)))
    if standalone and checklist.external:
        raise ValueError("Pilot HTML links outside its own page: " + ", ".join(sorted(checklist.external)))
    return len(checklist.ids), len(checklist.targets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--audit", type=Path, help="Verify internal anchors in a generated HTML file")
    parser.add_argument("--pilot", action="store_true", help="Create or audit a self-contained participant page")
    args = parser.parse_args()
    if args.audit and not (args.report or args.out):
        anchors, targets = audit_links(args.audit.read_text(encoding="utf-8"), standalone=args.pilot)
    elif args.report and args.out and not args.audit:
        markup = render(json.loads(args.report.read_text(encoding="utf-8-sig")), pilot=args.pilot)
        args.out.write_bytes(markup.encode("utf-8"))
        anchors, targets = audit_links(markup, standalone=args.pilot)
    else:
        parser.error("Provide REPORT --out FILE or --audit FILE")
    print(f"Dashboard verified: {anchors} anchors, {targets} linked targets")


if __name__ == "__main__":
    main()
