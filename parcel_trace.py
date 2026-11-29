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
    records = {event["id"]: event for event in events if event["job"] == job}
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


def render(report):
    h = escape
    statuses = {"confirmed": "ยืนยันก่อนตอบ", "late": "รับหลังตอบ",
                "unknown": "ยังยืนยันการรับไม่ได้", "unconfirmed": "ยังไม่มีผลยืนยัน"}
    page = [
        '<!doctype html><html lang="th"><meta charset="utf-8"><meta name="viewport" content="width=device-width">',
        '<title>HaNonn · ส่ง–รับงานสองพัสดุ</title><style>',
        'body{max-width:82ch;margin:2rem auto;padding:0 1rem;color:#16343a;background:#f7faf9;font:1rem/1.65 system-ui}',
        'section,article{padding:1rem;margin:1rem 0;background:white;border:1px solid #b8d0ca}',
        'a{color:#145b69}:target{outline:.2rem solid #185e69}code{overflow-wrap:anywhere}</style>',
        '<main id="top"><h1>Decision Trace · ส่ง–รับงานสองพัสดุ</h1>',
        '<p>เหตุการณ์จากการรันร้านจำลอง ใช้เวลาจำลองลำดับที่แน่นอนและแยกหลักฐานของคลังกับขนส่ง',
        ' เคสบันทึกรับหายใช้คำตอบเดิมแล้วซ่อนหนึ่งเหตุการณ์จากการตรวจซ้ำ</p>',
        '<p><a href="dashboard/index.html">กลับ Dashboard</a> · <a href="data/parcel-events.json">บันทึกเหตุการณ์</a></p>',
    ]
    for row in report["scenarios"]:
        key = row["scenario"]
        page.append(f'<p><a href="#{key}">{h(row["title"])}</a></p>')
    for row in report["scenarios"]:
        key = row["scenario"]
        reply = h(row["reply"])
        for stage, (_, _, phrase) in NEEDS.items():
            text = h(phrase if stage != FINAL or phrase in row["reply"] else PENDING)
            reply = reply.replace(text, f'<a href="#{key}-{stage}">{text}</a>')
        page.append(f'<article id="{key}"><h2>{h(row["title"])}</h2><p>งาน <code>{h(row["job"])}</code>'
                    f' · ตอบ {h(row["reply_at"])}</p><blockquote>{reply}</blockquote>')
        backlinks = {}
        for finding in row["findings"]:
            anchor = key + "-" + finding["stage"]
            page.append(f'<section id="{anchor}"><h3>{h(finding["parcel"])} · {h(finding["authority"])}</h3>'
                        f'<p>{h(NEEDS[finding["stage"]][2])}</p><p><strong>{statuses[finding["status"]]}</strong>'
                        f' · {h(finding["reason"])}</p>')
            for identifier in finding["events"]:
                page.append(f'<a href="#{identifier}">{identifier}</a>')
                backlinks.setdefault(identifier, []).append(anchor)
            page.append(f'<p><a href="#{key}">กลับคำตอบลูกค้าและรหัสงาน</a></p></section>')
        page.append("<h3>บันทึกเหตุการณ์ที่ใช้ตรวจ</h3>")
        for event in row["events"]:
            identifier = event["id"]
            route = event["actor"] + (" · " + event["peer"] if event["peer"] else "")
            directions = {"send": "ส่ง", "receive": "รับ", "source": "บันทึกต้นทาง", "reply": "ตอบลูกค้า"}
            page.append(f'<section id="{identifier}"><h4>{identifier} · {directions[event["kind"]]}</h4>'
                        f'<p>{h(event["parcel"] or row["job"])} · {h(route)} · {h(event["time"])}</p>'
                        f'<blockquote>{h(event["text"])}</blockquote>')
            if event["ref"]:
                page.append(f'<a href="#{event["ref"]}">เปิดเหตุการณ์ที่อ้างถึง</a>')
            for anchor in backlinks.get(identifier, []):
                page.append(f'<a href="#{anchor}">กลับผลตรวจคำกล่าว</a>')
            page.append(f'<p><a href="#{key}">กลับคำตอบลูกค้า</a></p></section>')
        page.append('<p><a href="#top">กลับรายชื่อเคส</a></p></article>')
    return "\n".join(page + ["</main></html>"]) + "\n"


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
