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


TRACE_CSS = """/* ==========================================================================
   HaNonn Commerce Agent Trace Pages — Theme & Layout Tokens (v3)
   ปรับสี ฟอนต์ ระยะห่าง และความสูงกล่องเลื่อนได้ที่กลุ่มตัวแปร :root ด้านล่าง
   ========================================================================== */
:root {
  color-scheme: light;
  --navy: #172641;
  --terracotta: #993300;
  --terracotta-soft: #fdf3eb;
  --slate-blue: #3b6b94;
  --slate-blue-soft: #edf4fa;
  --emerald: #1b6a4f;
  --emerald-soft: #e8f6ef;
  --crimson: #b42318;
  --crimson-soft: #fef2f2;
  --amber: #94560f;
  --amber-soft: #fef6e4;
  --bg: #f5f7fa;
  --paper: #ffffff;
  --surface: #f8fafd;
  --ink: #172641;
  --body: #334155;
  --muted: #5f7285;
  --line: #dde5ef;
  --line-strong: #c3d2e1;
  --link: #1c4e80;
  --font-sans: "Noto Sans Thai", "IBM Plex Sans Thai", "Leelawadee UI", "Sarabun", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  --font-size-base: 15.5px;
  --line-height-base: 1.68;
  --page-max-width: 1120px;
  --radius: 12px;
  --radius-sm: 8px;
  --shadow: 0 2px 12px rgba(23, 38, 65, 0.05);
  --scroll-box-height: 310px;
  --scroll-box-sm-height: 210px;
  --scroll-box-lg-height: 350px;
  --quote-box-height: 155px;
  font: var(--font-size-base)/var(--line-height-base) var(--font-sans);
  color: var(--body);
  background: var(--bg);
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--body); -webkit-font-smoothing: antialiased; }

/* Unified Sticky Masthead */
.masthead {
  position: sticky;
  top: 0;
  z-index: 50;
  background: linear-gradient(135deg, var(--navy) 0%, #21375c 100%);
  color: #ffffff;
  border-bottom: 3px solid var(--terracotta);
  box-shadow: 0 4px 18px rgba(15, 27, 48, 0.14);
}
.masthead-inner, main {
  width: min(var(--page-max-width), calc(100% - 2.25rem));
  margin: 0 auto;
}
.masthead-inner {
  padding: 0.78rem 0;
  display: flex;
  flex-wrap: wrap;
  gap: 0.55rem 1.25rem;
  align-items: center;
  justify-content: space-between;
}
.masthead-brand { display: flex; flex-direction: column; gap: 1px; }
.masthead-brand strong { font-size: 1.04rem; color: #ffffff; }
.masthead-brand span { font-size: 0.75rem; color: #cdd9ea; letter-spacing: 0.03em; }
.masthead nav { display: flex; flex-wrap: wrap; gap: 0.42rem; }
.masthead a {
  color: #e8f0fa;
  text-decoration: none;
  font-size: 0.84rem;
  font-weight: 600;
  padding: 0.36rem 0.78rem;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.09);
  border: 1px solid rgba(255, 255, 255, 0.16);
  transition: background 0.15s ease;
}
.masthead a:hover { background: rgba(255, 255, 255, 0.2); color: #ffffff; }
.masthead a[aria-current="page"] { background: #ffffff; color: var(--navy); border-color: #ffffff; }

main { padding: 1.65rem 0 4.5rem; }

h1, h2, h3, h4, h5 { color: var(--ink); line-height: 1.38; overflow-wrap: anywhere; }
h1 { margin: 0 0 0.45rem; font-size: clamp(1.5rem, 3.2vw, 2.1rem); letter-spacing: -0.012em; }
h2 {
  margin: 2rem 0 0.75rem;
  padding-left: 0.75rem;
  border-left: 4px solid var(--terracotta);
  font-size: 1.22rem;
}
h3 { margin: 0 0 0.45rem; font-size: 1.05rem; }
h4, h5 { margin: 0.35rem 0 0.35rem; font-size: 0.93rem; }
p { margin: 0.35rem 0 0.65rem; }
a { color: var(--link); text-underline-offset: 0.2em; font-weight: 600; }
a:hover { color: var(--terracotta); }
a:focus-visible, .scroll-box:focus-visible { outline: 2.5px solid var(--terracotta); outline-offset: 2px; }
[id] { scroll-margin-top: 4.75rem; }
:target {
  border-color: var(--terracotta) !important;
  outline: 2.5px solid var(--terracotta);
  outline-offset: 2px;
  box-shadow: 0 0 0 5px rgba(153, 51, 0, 0.13);
}
code {
  font-family: var(--font-mono);
  font-size: 0.84em;
  background: #eef2f7;
  color: var(--navy);
  padding: 0.1rem 0.38rem;
  border-radius: 5px;
  overflow-wrap: anywhere;
}
.muted { color: var(--muted); font-size: 0.86rem; }

/* Hero & Jump Nav */
.hero-card {
  background: var(--paper);
  border: 1px solid var(--line);
  border-top: 4px solid var(--navy);
  border-radius: var(--radius);
  padding: 1.25rem 1.4rem;
  box-shadow: var(--shadow);
  margin-bottom: 1.2rem;
}
.jump-nav {
  display: flex;
  flex-wrap: wrap;
  gap: 0.48rem;
  margin-top: 0.8rem;
  padding-top: 0.75rem;
  border-top: 1px dashed var(--line-strong);
}
.jump-nav a {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.34rem 0.76rem;
  border-radius: 99px;
  background: #f2f6fb;
  border: 1px solid #cddae8;
  color: var(--navy);
  text-decoration: none;
  font-size: 0.84rem;
  font-weight: 600;
}
.jump-nav a:hover {
  background: var(--terracotta-soft);
  border-color: var(--terracotta);
  color: var(--terracotta);
}

/* Cards & Articles */
.card, article, .case-group {
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 1.15rem 1.3rem;
  margin: 1.1rem 0;
  box-shadow: var(--shadow);
}
article { border-top: 4px solid var(--navy); }
.case-group { border-top: 4px solid var(--slate-blue); }
.case-group > h2 { margin-top: 0; border-left: 0; padding-left: 0; }

.sub-card {
  background: #ffffff;
  border: 1px solid var(--line);
  border-left: 3.5px solid var(--slate-blue);
  border-radius: var(--radius-sm);
  padding: 0.78rem 0.92rem;
  margin: 0 0 0.62rem;
  font-size: 0.88rem;
  line-height: 1.56;
}
.sub-card:last-child { margin-bottom: 0; }
.sub-card-ok { border-left-color: var(--emerald); background: #fbfefc; }
.sub-card-risk { border-left-color: var(--crimson); background: #fffcfc; }
.sub-card-warn { border-left-color: var(--amber); background: #fffdf7; }

/* Compact Scrollable Boxes */
.scroll-box {
  max-height: var(--scroll-box-height);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: #9cb3c9 #eef3f8;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
  padding: 0.7rem 0.82rem;
}
.scroll-box-sm { max-height: var(--scroll-box-sm-height); }
.scroll-box-lg { max-height: var(--scroll-box-lg-height); }
.scroll-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.45rem;
  margin: 0.9rem 0 0.42rem;
}
.scroll-head h3, .scroll-head h4, .scroll-head h5 { margin: 0; }
.scroll-hint {
  font-size: 0.73rem;
  font-weight: 600;
  color: var(--muted);
  background: #edf2f8;
  padding: 0.12rem 0.55rem;
  border-radius: 99px;
  white-space: nowrap;
}

/* Grids */
.grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.95rem;
  align-items: start;
}
.grid-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.85rem;
  align-items: stretch;
}
.grid-2 > *, .grid-3 > * { min-width: 0; }

/* Blockquotes */
blockquote {
  margin: 0.45rem 0 0.7rem;
  padding: 0.65rem 0.85rem;
  background: #eef4fa;
  border-left: 3.5px solid var(--slate-blue);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  color: var(--navy);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: var(--quote-box-height);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  font-size: 0.91rem;
}
blockquote a {
  background: #fff1e2;
  padding: 0.08rem 0.36rem;
  border-radius: 4px;
  color: var(--terracotta);
  text-decoration: underline;
}

/* Tables */
.table-wrap { overflow-x: auto; }
table {
  width: 100%;
  border-collapse: collapse;
  background: var(--paper);
  font-size: 0.87rem;
}
thead th {
  background: #edf2f8;
  color: var(--navy);
  font-weight: 700;
  font-size: 0.81rem;
  padding: 0.58rem 0.68rem;
  border-bottom: 2px solid var(--line-strong);
  text-align: left;
  vertical-align: top;
}
td {
  padding: 0.56rem 0.68rem;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
  overflow-wrap: anywhere;
}
tbody tr:last-child td { border-bottom: 0; }

/* Badges & Chips */
.badge {
  display: inline-flex;
  align-items: center;
  border-radius: 99px;
  padding: 0.13rem 0.58rem;
  font-size: 0.77rem;
  font-weight: 700;
  background: #e9eff5;
  color: var(--navy);
  margin-right: 0.35rem;
  vertical-align: middle;
}
.badge-ok { background: var(--emerald-soft); color: var(--emerald); }
.badge-risk { background: var(--crimson-soft); color: var(--crimson); }
.badge-warn { background: var(--amber-soft); color: var(--amber); }
.badge-info { background: var(--slate-blue-soft); color: #1c4e80; }
.badge-muted { background: #eef2f7; color: #5f7285; }

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin: 0.45rem 0 0.25rem;
}
.chip-row a {
  display: inline-block;
  font-size: 0.78rem;
  padding: 0.16rem 0.54rem;
  border-radius: 6px;
  background: #f1f5f9;
  border: 1px solid #d5e0eb;
  color: var(--navy);
  text-decoration: none;
}
.chip-row a:hover {
  background: var(--terracotta-soft);
  border-color: var(--terracotta);
  color: var(--terracotta);
}
.meta-line { font-size: 0.83rem; color: var(--muted); margin: 0.15rem 0 0.55rem; }
.blueprint-box {
  background: #fffaf5;
  border: 1px solid #eadfd9;
  border-left: 4px solid var(--terracotta);
  border-radius: var(--radius-sm);
  padding: 0.9rem 1.05rem;
  margin: 0.78rem 0;
}
.num-good { font-weight: 800; color: var(--emerald); }
.num-bad { font-weight: 800; color: var(--crimson); }
.num-warn { font-weight: 800; color: var(--amber); }

@media (max-width: 1050px) {
  .masthead { position: static; }
}

@media (max-width: 860px) {
  blockquote { max-height: none; }
  .grid-2, .grid-3 { grid-template-columns: 1fr; }
  main, .masthead-inner { width: calc(100% - 1.25rem); }
  .card, article, .case-group { padding: 1rem; }
}
"""


def trace_masthead(current):
    destinations = (
        ("dashboard/index.html", "Dashboard ตรวจก่อนเปิดใช้"),
        ("m1-trace.html", "ผลทดลอง M1 Trace"),
        ("composer-m1.html", "เกณฑ์ Composer M1"),
        ("parcel-trace.html", "ส่ง–รับงานสองพัสดุ"),
        ("README.md", "วิธีรัน / README"),
    )
    navigation = []
    for path, label in destinations:
        active = ' aria-current="page"' if path == current else ""
        navigation.append(f'<a href="{path}"{active}>{label}</a>')
    return (
        '<header class="masthead"><div class="masthead-inner"><div class="masthead-brand">'
        '<strong>HaNonn Commerce Agent</strong><span>Decision Support &amp; Trace Suite</span></div>'
        '<nav aria-label="เอกสารและเครื่องมือในชุด">' + "".join(navigation) + '</nav></div></header>'
    )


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
        f'<title>HaNonn · ส่ง–รับงานสองพัสดุ</title><style>{TRACE_CSS}</style></head><body>',
        f'{trace_masthead("parcel-trace.html")}<main id="top"><section class="hero-card">'
        '<h1>Decision Trace · ส่ง–รับงานสองพัสดุ</h1>',
        '<p>เหตุการณ์จากการรันร้านจำลอง ใช้เวลาจำลองลำดับที่แน่นอนและแยกหลักฐานของคลังกับขนส่ง',
        ' เคสบันทึกรับหายใช้คำตอบเดิมแล้วซ่อนหนึ่งเหตุการณ์จากการตรวจซ้ำ</p>',
        '<p><a href="dashboard/index.html">กลับ Dashboard</a> · <a href="data/parcel-events.json">บันทึกเหตุการณ์</a></p>',
        '<nav class="jump-nav" aria-label="เลือกกรณีพัสดุ">',
    ]
    for row in report["scenarios"]:
        page.append(f'<a href="#{h(row["scenario"])}">{h(row["title"])}</a>')
    page.append("</nav></section>")
    for row in report["scenarios"]:
        key = h(row["scenario"])
        reply = h(row["reply"])
        for stage, (_, _, phrase) in NEEDS.items():
            text = h(phrase if stage != FINAL or phrase in row["reply"] else PENDING)
            reply = reply.replace(text, f'<a href="#{key}-{stage}">{text}</a>')
        page.append(f'<article id="{key}"><h2>{h(row["title"])}</h2><p class="meta-line">'
                    f'งาน <code>{h(row["job"])}</code> · ตอบ {h(row["reply_at"])}</p>'
                    f'<blockquote>{reply}</blockquote><div class="grid-3">')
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
        page.append('</div><div class="scroll-head"><h3>บันทึกเหตุการณ์ที่ใช้ตรวจ</h3>'
                    f'<span class="scroll-hint">{len(events)} เหตุการณ์ · เลื่อนดู ↕</span></div>'
                    '<div class="scroll-box scroll-box-lg" tabindex="0" role="region"'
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
        page.append('</div><p><a href="#top">กลับรายชื่อเคส</a></p></article>')
    return "\n".join(page + ["</main></body></html>"]) + "\n"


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
