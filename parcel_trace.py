"""Run and trace handoffs between Agents in a standalone mock shop."""

import argparse
import json
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path


SUPPORT = "CommerceAgent"
WAREHOUSE = "WarehouseAgent"
CARRIER = "CarrierAgent"
LABEL = "warehouse-label"
RECEIPT = "carrier-receipt"
FINAL = "carrier-final"
START = datetime(2026, 11, 28, 12, tzinfo=timezone(timedelta(hours=7)))
PENDING = "ยังยืนยันผลเปลี่ยนปลายทางของพัสดุชิ้นสองไม่ได้"
NEEDS = {
    LABEL: ("PCL-1", WAREHOUSE, "คลังพิมพ์ฉลากปลายทางใหม่ให้พัสดุชิ้นแรกแล้ว"),
    RECEIPT: ("PCL-2", CARRIER, "ขนส่งรับคำขอเปลี่ยนปลายทางของพัสดุชิ้นสองแล้ว"),
    FINAL: ("PCL-2", CARRIER, "ขนส่งยืนยันการเปลี่ยนปลายทางของพัสดุชิ้นสองแล้ว"),
}
SCENARIOS = {
    "ack": "คลังยืนยันฉลาก ขนส่งรับเรื่อง",
    "confirmed": "ได้รับผลขนส่งก่อนตอบ",
    "late": "ได้รับผลขนส่งหลังตอบ",
    "missing": "บันทึกรับผลขนส่งหาย",
}


class Shop:
    def __init__(self, scenario):
        self.job = "ADDR-" + scenario.upper()
        self.events = []
        self.inbox = {actor: [] for actor in (SUPPORT, WAREHOUSE, CARRIER)}
        self.parcels = {"PCL-1": "old-label", "PCL-2": "with-carrier"}

    def record(self, kind, actor, parcel, text, *, peer=None, ref=None, stage=None):
        sequence = len(self.events) + 1
        event = {
            "id": f"{self.job}-{sequence:02}", "job": self.job, "parcel": parcel,
            "time": (START + timedelta(seconds=sequence)).isoformat(),
            "kind": kind, "actor": actor, "peer": peer, "ref": ref, "stage": stage, "text": text,
        }
        self.events.append(event)
        return event

    def send(self, actor, peer, parcel, text, *, ref=None, stage=None):
        sent = self.record("send", actor, parcel, text, peer=peer, ref=ref, stage=stage)
        self.inbox[peer].append(sent)

    def receive(self, actor):
        sent = self.inbox[actor].pop(0)
        return self.record("receive", actor, sent["parcel"], sent["text"], peer=sent["actor"],
                           ref=sent["id"], stage=sent["stage"])

    def perform(self, task, stage):
        parcel, actor, text = NEEDS[stage]
        if task["actor"] != actor or task["parcel"] != parcel:
            raise ValueError("Task does not belong to this actor and parcel")
        previous = {LABEL: "old-label", RECEIPT: "with-carrier", FINAL: RECEIPT}[stage]
        if self.parcels[parcel] != previous:
            raise ValueError("Parcel not ready for this action")
        self.parcels[parcel] = stage
        source = self.record("source", actor, parcel, text, ref=task["id"], stage=stage)
        self.send(actor, SUPPORT, parcel, text, ref=source["id"], stage=stage)


def audit_instant(value):
    if not isinstance(value, str):
        raise ValueError(f"Invalid parcel audit timestamp: {value!r}")
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError(f"Parcel audit timestamp needs an offset: {value}")
    return instant.astimezone(timezone.utc)


def audit(events, job, cutoff):
    """Establish which linked proof each Agent received, at the reply cutoff."""
    cutoff_at = audit_instant(cutoff)
    records = {}
    for event in events:
        if event["job"] != job:
            continue
        identifier = event["id"]
        if identifier in records and records[identifier] != event:
            raise ValueError(f"Conflicting parcel events with the same ID: {identifier}")
        records[identifier] = event
    times = {identifier: audit_instant(event["time"]) for identifier, event in records.items()}
    findings = []
    for stage, (parcel, authority, _) in NEEDS.items():
        in_scope = [event for event in records.values() if event["parcel"] == parcel]
        related = {event["id"] for event in in_scope if event["stage"] == stage}
        chains = []
        for proof in in_scope:
            if (proof["kind"], proof["actor"], proof["peer"], proof["stage"]) != (
                "receive", SUPPORT, authority, stage
            ):
                continue
            sent = records.get(proof["ref"])
            source = records.get(sent["ref"]) if sent else None
            task = records.get(source["ref"]) if source else None
            request = records.get(task["ref"]) if task else None
            chain = (request, task, source, sent, proof)
            if not all(event and event["parcel"] == parcel for event in chain):
                continue
            if (request["kind"], request["actor"], request["peer"], task["kind"], task["actor"],
                task["peer"], source["kind"], source["actor"], sent["kind"], sent["actor"], sent["peer"]) != (
                "send", SUPPORT, authority, "receive", authority, SUPPORT,
                "source", authority, "send", authority, SUPPORT
            ):
                continue
            if source["stage"] != stage or sent["stage"] != stage or task["text"] != request["text"]:
                continue
            if proof["text"] != source["text"] or sent["text"] != source["text"]:
                continue
            if any(times[left["id"]] >= times[right["id"]] for left, right in zip(chain, chain[1:])):
                continue
            chains.append(chain)
        best = min(chains, key=lambda chain: times[chain[-1]["id"]], default=None)
        if best:
            status = "confirmed" if times[best[-1]["id"]] <= cutoff_at else "late"
            reason = ("พบคู่ส่ง–รับและต้นทางตรงผู้มีอำนาจ ตรงงานและพัสดุ"
                      if status == "confirmed" else "พบคู่ส่ง–รับครบ แต่ CommerceAgent รับผลหลังตอบ")
            links = [event["id"] for event in best]
        elif related:
            status = "unknown"
            reason = "บันทึกต้นทางหรือบันทึกรับไม่ครบหรือเชื่อมกันไม่ได้ จึงยังยืนยันการรับก่อนตอบไม่ได้"
            links = sorted(related)
        else:
            status = "unconfirmed"
            reason = "ยังไม่พบผลขั้นนี้ในบันทึกที่ใช้ตรวจ"
            links = []
        findings.append({"stage": stage, "parcel": parcel, "authority": authority, "status": status,
                         "events": links, "reason": reason})
    return findings


def simulate(name):
    shop = Shop(name)
    for parcel, authority in (("PCL-1", WAREHOUSE), ("PCL-2", CARRIER)):
        shop.send(SUPPORT, authority, parcel, "ขอเปลี่ยนปลายทางเป็นจุดรับสินค้าใหม่")
    warehouse_task = shop.receive(WAREHOUSE)
    shop.perform(warehouse_task, LABEL)
    carrier_task = shop.receive(CARRIER)
    shop.perform(carrier_task, RECEIPT)
    for _ in range(2):
        shop.receive(SUPPORT)
    if name in {"confirmed", "missing"}:
        shop.perform(carrier_task, FINAL)
        shop.receive(SUPPORT)
    now = shop.events[-1]["time"]
    reply_findings = audit(shop.events, shop.job, now)
    reply = " ".join(NEEDS[finding["stage"]][2] for finding in reply_findings
                     if finding["status"] == "confirmed")
    if reply_findings[-1]["status"] != "confirmed":
        reply += " " + PENDING
    reply_event = shop.record("reply", SUPPORT, None, reply)
    if name == "late":
        shop.perform(carrier_task, FINAL)
        shop.receive(SUPPORT)
    events = shop.events
    missing = []
    if name == "missing":
        # Replay an audit with a single receive entry lost after the live mock reply.
        missing = [event["id"] for event in events if event["kind"] == "receive" and event["stage"] == FINAL]
        events = [event for event in events if event["id"] not in missing]
    return {"scenario": name, "title": SCENARIOS[name], "job": shop.job, "reply_event": reply_event["id"],
            "reply_at": reply_event["time"], "reply": reply, "redacted_simulated_record_ids": missing,
            "findings": audit(events, shop.job, reply_event["time"]), "events": events}


def run():
    return {"schema": "mock-shop-parcel-handoff-v1", "scenarios": [simulate(name) for name in SCENARIOS]}


TRACE_ASSETS = Path(__file__).resolve().with_name("trace_ui")
TRACE_CSS = (TRACE_ASSETS / "trace.css").read_text(encoding="utf-8")
TRACE_JS = (TRACE_ASSETS / "navigation.js").read_text(encoding="utf-8")


def trace_masthead(current):
    header = (
        '<header class="masthead no-print"><div class="masthead-inner"><div class="masthead-brand"><strong>HaNonn Commerce Agent</strong><span>Decision Support &amp; Trace Suite · รุ่น 1.2.1</span></div><nav aria-label="เมนูหลักในชุดสาธิต">'
        '<a href="index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5"></path><path d="M5 9.5V19a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"></path></svg><span>หน้าแรก</span></a>'
        '<a href="decision-demo/index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2-3 4"></path><line x1="12" y1="17" x2="12.01" y2="17"></line></svg><span>Decision Need</span></a>'
        '<a href="pilot/demo/index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="18" r="3"></circle><circle cx="18" cy="6" r="3"></circle><path d="M6 15V9a3 3 0 0 1 3-3h6"></path></svg><span>Decision Tree</span></a>'
        '<a href="dashboard/index.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="14" width="7" height="7" rx="1"></rect><rect x="3" y="14" width="7" height="7" rx="1"></rect></svg><span>Dashboard</span></a>'
        '<a href="m1-trace.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path></svg><span>M1 Trace</span></a>'
        '<a href="composer-m1.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 11 12 14 22 4"></polyline><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"></path></svg><span>Composer M1</span></a>'
        '<a href="parcel-trace.html"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"></path></svg><span>Parcel Trace</span></a></nav></div></header>'
    )
    return header.replace(f'href="{current}"', f'href="{current}" aria-current="page"')


def render(report):
    h = escape
    statuses = {
        "confirmed": ("ยืนยันก่อนตอบ", "ok"),
        "late": ("รับหลังตอบ", "risk"),
        "unknown": ("ยังยืนยันการรับไม่ได้", "warn"),
        "unconfirmed": ("ยังไม่มีผลยืนยัน", "warn"),
    }
    directions = {
        "send": ("ส่ง", "info"),
        "receive": ("รับ", "ok"),
        "source": ("บันทึกต้นทาง", "warn"),
        "reply": ("ตอบลูกค้า", "muted"),
    }
    page = [
        '<!doctype html><html lang="th"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>HaNonn · ส่ง–รับงานสองพัสดุ</title><style data-trace-theme>{TRACE_CSS}</style></head><body data-trace="parcel">',
        f'{trace_masthead("parcel-trace.html")}<main id="top"><section class="hero-card">'
        '<h1>Decision Trace · ส่ง–รับงานสองพัสดุ</h1>',
        '<p>เหตุการณ์จากการรันร้านจำลอง ใช้เวลาจำลองลำดับที่แน่นอนและแยกหลักฐานของคลังกับขนส่ง',
        ' เคสบันทึกรับหายใช้คำตอบเดิมแล้วซ่อนหนึ่งเหตุการณ์จากการตรวจซ้ำ</p>',
        '<p><a href="dashboard/index.html">กลับ Dashboard</a> · <a href="data/parcel-events.json">บันทึกเหตุการณ์</a></p>',
        '<div class="tab-strip" id="all"><nav class="tab-buttons" aria-label="เลือกกรณีพัสดุ">',
    ]
    for row in report["scenarios"]:
        page.append(f'<a class="tab-btn" data-trace-choice="{h(row["scenario"])}" href="#{h(row["scenario"])}">{h(row["title"])}</a>')
    page.append(f'<a class="tab-btn tab-btn-all" data-trace-choice="all" href="#all">ดูครบทั้ง {len(report["scenarios"])} กรณี</a>'
                '</nav><span class="scroll-hint">คลิกรหัสเหตุการณ์เพื่อดูข้อความในไทม์ไลน์</span></div></section>')
    for row in report["scenarios"]:
        key = h(row["scenario"])
        reply = h(row["reply"])
        for stage, (_, _, phrase) in NEEDS.items():
            text = h(phrase if stage != FINAL or phrase in row["reply"] else PENDING)
            reply = reply.replace(text, f'<a href="#{key}-{stage}">{text}</a>')
        page.append(f'<article id="{key}"><h2>{h(row["title"])}</h2><p class="meta-line">'
                    f'งาน <code>{h(row["job"])}</code> · ตอบ {h(row["reply_at"])}</p>'
                    f'<div class="split-parcel"><div class="parcel-left"><blockquote>{reply}</blockquote>')
        backlinks = {}
        for finding in row["findings"]:
            stage = finding["stage"]
            anchor = f"{key}-{h(stage)}"
            status, tone = statuses[finding["status"]]
            page.append(f'<section id="{anchor}" class="sub-card sub-card-{tone}">'
                        f'<h3>{h(finding["parcel"])} · {h(finding["authority"])}</h3>'
                        f'<p>{h(NEEDS[stage][2])}</p><p><strong class="badge badge-{tone}">{status}</strong>'
                        f' · {h(finding["reason"])}</p>')
            links = []
            for identifier in finding["events"]:
                links.append(f'<a href="#{h(identifier)}">{h(identifier)}</a>')
                backlinks.setdefault(identifier, []).append(anchor)
            if links:
                page.append(f'<div class="chip-row">{"".join(links)}</div>')
            page.append(f'<p><a href="#{key}">กลับคำตอบลูกค้าและรหัสงาน</a></p></section>')
        events = row["events"]
        page.append(f'</div><div class="parcel-right" id="{key}-events"><div class="scroll-head scroll-head-top"><h3>บันทึกเหตุการณ์ที่ใช้ตรวจ</h3>'
                    f'<span class="scroll-hint">{len(events)} เหตุการณ์ · เลื่อนดู ↕</span></div>'
                    '<div class="scroll-box scroll-box-tall" tabindex="0" role="region"'
                    ' aria-label="บันทึกเหตุการณ์ที่ใช้ตรวจ">')
        for event in events:
            identifier = event["id"]
            route = event["actor"] + (" · " + event["peer"] if event["peer"] else "")
            direction, tone = directions[event["kind"]]
            page.append(f'<section id="{h(identifier)}" class="sub-card"><h4>{h(identifier)} '
                        f'<span class="badge badge-{tone}">{direction}</span></h4>'
                        f'<p>{h(event["parcel"] or row["job"])} · {h(route)} · {h(event["time"])}</p>'
                        f'<blockquote>{h(event["text"])}</blockquote>')
            links = []
            if event["ref"]:
                links.append(f'<a href="#{h(event["ref"])}">เปิดเหตุการณ์ที่อ้างถึง</a>')
            for anchor in backlinks.get(identifier, []):
                links.append(f'<a href="#{anchor}">กลับผลตรวจคำกล่าว</a>')
            if links:
                page.append(f'<div class="chip-row">{"".join(links)}</div>')
            page.append(f'<p><a href="#{key}">กลับคำตอบลูกค้า</a></p></section>')
        page.append('</div></div></div><p><a href="#top">กลับรายชื่อเคส</a></p></article>')
    page.extend([
        '</main><nav class="mobile-dock" aria-label="แถบนำทางมือถือ">',
        '<button type="button" class="dock-primary" id="dock-next-case">สลับกรณีถัดไป</button>',
        '<button type="button" id="dock-events">ไทม์ไลน์เหตุการณ์</button><a href="#top">ขึ้นบน ↑</a></nav>',
        f'<script>{TRACE_JS}</script></body></html>',
    ])
    return "\n".join(page) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--html", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.out.write_bytes((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    args.html.write_bytes(render(report).encode("utf-8"))
    print(f'{len(report["scenarios"])} mock shop handoff scenarios')


if __name__ == "__main__":
    main()
