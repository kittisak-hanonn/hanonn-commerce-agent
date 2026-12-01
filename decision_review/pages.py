"""Render offline customer and staff views from the same evaluated decision."""
from html import escape


LABEL = {"supported": "หลักฐานตรงกัน", "missing": "ยังขาดหลักฐาน", "conflict": "หลักฐานขัดกัน",
         "unmapped": "ยังระบุประเด็นไม่ได้", "omitted": "ยังไม่ได้ตรวจประเด็นที่ทีมกำกับไว้"}
WHY = {"late_receipt": "ยังไม่ได้รับในเวลานี้", "internal": "เอกสารภายใน",
       "other_scope": "คนละรายการ", "future_effect": "ยังไม่ถึงเวลาที่มีผล", "expired": "สิ้นสุดช่วงที่มีผลแล้ว",
       "other_source_type": "แหล่งนี้ไม่มีหน้าที่ยืนยันประเด็นนี้", "other_fact": "ไม่มีข้อความกำกับสำหรับข้อที่ถาม",
       "eligible": "ใช้ตรวจข้อนี้"}


def _e(value):
    return escape(str(value), quote=True)


def _page(title, body):
    return f"""<!doctype html><html lang="th"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{font:1rem/1.65 system-ui,sans-serif;color:#193a40;background:#fbfcfa;max-width:54rem;margin:auto;padding:1.3rem}}section,article{{border-top:1px solid #bdcec8;padding:.7rem 0}}a{{color:#005956}}a:focus-visible,:target{{outline:3px solid #a65200;outline-offset:3px}}h1,h2,h3{{line-height:1.35}}blockquote{{margin:.4rem 0;padding-left:1rem;border-left:3px solid #8ca99c}}code{{overflow-wrap:anywhere}}</style>
<main><h1>{title}</h1>{''.join(body)}</main></html>"""


def _highlight(text, intervals):
    # Different decision annotations can overlap within the same original sentence.
    chunks, cursor = [], 0
    for start, end in sorted(set(intervals)):
        if end <= cursor:
            continue
        chunks.append(_e(text[cursor:max(cursor, start)]))
        chunks.append("<mark>" + _e(text[max(cursor, start):end]) + "</mark>")
        cursor = end
    chunks.append(_e(text[cursor:]))
    return "".join(chunks)


def render(trace, tickets, *, staff=False):
    """Customer view never traverses retrospective facts or exposes internal task notes."""
    body = [f"<p>เรื่อง {_e(trace['case_id'])} · ข้อมูลตอนตอบ {_e(trace['as_of'])}</p>",
            f"<blockquote>{_e(trace['question'])}</blockquote>",
            "<p>ผลครอบคลุมเฉพาะประเด็นที่เสนอหรือที่ทีมกำกับไว้ด้านล่าง คำถามเดียวอาจมีประเด็นอื่นที่ยังไม่ได้ตรวจ</p>"]
    origins = {"synthetic": "ที่มาของข้อมูล · ตัวอย่างร้านจำลอง เลขงานในหน้านี้ใช้กับคิวทดสอบในเครื่อง",
               "unspecified": "ที่มาของข้อมูล · ไม่ได้ระบุ",
               "operational": "ที่มาของข้อมูล · ผู้จัดชุดระบุว่าเป็นข้อมูลจากการทำงาน"}
    body.insert(0, "<p>" + origins[trace["data_origin"]] + "</p>")
    docs = {doc["id"]: doc for doc in trace["documents"]}
    # Anchor numbers are local and do not disclose the count of hidden documents.
    visible = list(docs) if staff else list(dict.fromkeys(
        ref["document"] for need in trace["needs"] for ref in need["at_answer"]["sources"]))
    anchors = {key: f"source-{i}" for i, key in enumerate(visible, 1)}
    backs = {key: [] for key in visible}
    spans = {key: [] for key in visible}
    if staff:
        by = trace["proposed_by"]
        origin = "ทีมระบุ" if by["by"] == "human" else "ระบบภายนอกเสนอ"
        body.append(f"<p>ผู้เสนอประเด็น · {origin} · {_e(by['name'])} ระบบตรวจตามประเด็นที่เสนอและช่วงข้อความที่ทีมกำกับ</p>")
        body.append(f"<p>ทวนย้อนหลังด้วยเอกสารที่ได้รับถึง {_e(trace['review_at'])} โดยยังใช้เวลามีผล ณ เวลาตอบเดิม</p>")
    for i, need in enumerate(trace["needs"], 1):
        result = need["at_answer"]
        body.append(f"<section id='need-{i}' tabindex='-1'><h2>{_e(need['label'])}</h2><p>คำของลูกค้า “{_e(need['phrase'])}”</p>")
        body.append(f"<p>{LABEL[result['status']]}</p>")
        if result["value"] is not None:
            body.append(f"<p><strong>{_e(result['value'])}</strong></p>")
        elif result["status"] == "conflict":
            body.append("<p>เอกสารที่มีผลให้ข้อมูลต่างกัน ต้องตรวจว่าเอกสารฉบับใดใช้กับรายการนี้</p>")
        elif result["status"] == "omitted":
            body.append("<p>ประเด็นนี้ไม่มีในข้อเสนอเริ่มต้น ทีมต้องตรวจให้ครบก่อนใช้ข้อสรุปนี้</p>")
        else:
            body.append("<p>ยังยืนยันข้อนี้ไม่ได้จากหลักฐานที่มีตอนถาม</p>")
        for ref in result["sources"]:
            key = ref["document"]
            body.append(f"<a href='#{anchors[key]}'>{_e(docs[key]['source'])} · {_e(ref['quote'])}</a> ")
            backs[key].append(i)
            spans[key].append((ref["start"], ref["end"]))
        if i in tickets:
            ticket = tickets[i]
            body.append(f"<p>เลขงานตรวจในเครื่อง {_e(ticket['ticket'])}</p>")
            if staff:
                body.append(f"<p>{_e(ticket['state_label'])} · {_e(need['review_question'])}</p>")
                if ticket["note"]:
                    body.append(f"<p>บันทึกของ {_e(ticket['reviewer'])} · {_e(ticket['note'])}</p>")
        if staff:
            after = need["retrospective"]
            value = f" · {_e(after['value'])}" if after["value"] is not None else ""
            body.append(f"<h3>สิ่งที่พิสูจน์ได้ย้อนหลัง</h3><p>{LABEL[after['status']]}{value}</p>")
            for ref in after["sources"]:
                spans[ref["document"]].append((ref["start"], ref["end"]))
                if result["status"] == "omitted":
                    key = ref["document"]
                    body.append(f"<a href='#{anchors[key]}'>{_e(key)} · {_e(ref['quote'])}</a> ")
                    backs[key].append(i)
            for key, reason in result["document_checks"].items():
                body.append(f"<p><a href='#{anchors[key]}'>{_e(key)}</a> · ตอนตอบ {WHY[reason]} · เมื่อทวน {WHY[after['document_checks'][key]]}</p>")
                if i not in backs[key]:
                    backs[key].append(i)
        body.append("</section>")
    if visible:
        body.append("<h2>เอกสารต้นทาง</h2>")
    for key in visible:
        doc = docs[key]
        body.append(f"<article id='{anchors[key]}' tabindex='-1'><h3>{_e(doc['source'])}</h3>"
                    f"<p>{_e(key)} · มีผล {_e(doc['effective_from'])} · ได้รับ {_e(doc['received_at'])}</p>")
        if doc.get("effective_until"):
            body.append(f"<p>สิ้นสุดช่วงที่มีผล {_e(doc['effective_until'])}</p>")
        body.append(f"<blockquote>{_highlight(doc['text'], spans[key])}</blockquote>")
        for n in backs[key]:
            body.append(f"<a href='#need-{n}'>กลับข้อ {_e(trace['needs'][n-1]['label'])}</a> ")
        body.append("</article>")
    return _page("บันทึกตรวจของทีม" if staff else "คำตอบตามหลักฐานในเวลาที่ถาม", body)
