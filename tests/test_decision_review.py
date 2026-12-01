import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from decision_review import evaluate, evaluate_with_agent, planning_input
from decision_review.store import build, review, tickets


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "decision_review" / "example.json"


def example():
    return json.loads(EXAMPLE.read_bytes())


class SourceChecks(unittest.TestCase):
    def test_partial_status_and_two_clocks(self):
        trace = evaluate(example())
        price, approval = trace["needs"]
        self.assertEqual(price["at_answer"]["value"], "180 บาทต่อใบ")
        self.assertEqual(approval["at_answer"]["status"], "missing")
        self.assertEqual(approval["at_answer"]["document_checks"]["REQUEST"], "other_source_type")
        self.assertEqual(approval["at_answer"]["document_checks"]["DECISION"], "late_receipt")
        self.assertEqual(approval["retrospective"]["value"], "อนุมัติราคา 145 บาทต่อใบ")
        self.assertEqual(price["at_answer"]["document_checks"]["NEXT"], "future_effect")
        ref, = price["at_answer"]["sources"]
        self.assertEqual(trace["documents"][0]["text"][ref["start"]:ref["end"]], ref["quote"])

    def test_offsets_and_exclusive_end(self):
        case = example()
        case["as_of"] = "2026-10-08T02:30:00Z"
        case["documents"][0]["effective_until"] = "2026-10-08T02:30:00+00:00"
        full = evaluate(case)
        self.assertEqual(full["needs"][0]["at_answer"]["status"], "missing")
        self.assertEqual(full["needs"][0]["at_answer"]["document_checks"]["QUOTE-A"], "expired")
        case["documents"][0]["effective_until"] = "2026-10-08T02:30:01Z"
        self.assertEqual(evaluate(case)["needs"][0]["at_answer"]["status"], "supported")

    def test_later_unavailable_internal_wrong_scope_and_conflicts(self):
        case = example()
        base = case["documents"][0]
        for title, change in [
            ("OTHER", {"scope": "different"}), ("SECRET", {"visibility": "internal"}),
            ("NOT-YET", {"received_at": "2026-10-09T01:00:00Z"}), ("COPY", {}),
        ]:
            case["documents"].append({**base, "id": title, **change})
        first = evaluate(case)["needs"][0]["at_answer"]
        self.assertEqual(first["status"], "supported")
        self.assertEqual(first["document_checks"]["OTHER"], "other_scope")
        self.assertEqual(first["document_checks"]["SECRET"], "internal")
        self.assertNotIn("NOT-YET", first["document_checks"])
        other = copy.deepcopy(base)
        other.update(id="CLASH", text="จำนวน 192 บาทต่อใบ", claims=[{"field": "unit_price", "quote": "192 บาทต่อใบ"}])
        case["documents"].append(other)
        again = evaluate(case)["needs"][0]["at_answer"]
        self.assertEqual(again["status"], "conflict")
        self.assertIsNone(again["value"])
        self.assertEqual({d["document"] for d in again["sources"]}, {"QUOTE-A", "COPY", "CLASH"})

    def test_external_planner_gets_only_question_and_choices(self):
        case = example()
        entry = planning_input(case)
        self.assertEqual(set(entry), {"question", "choices"})
        self.assertTrue(all(set(d) == {"id", "label"} for d in entry["choices"]))
        seen = []
        def planner(payload):
            seen.append(payload)
            return [{"id": "approval", "phrase": "ที่ขอ 145 บาทอนุมัติหรือยัง"}]
        original = evaluate_with_agent(case, name="test external provider", propose=planner)
        self.assertEqual(seen, [entry])
        self.assertEqual(original["proposed_by"]["by"], "agent")
        self.assertEqual(original["needs"][0]["at_answer"]["status"], "missing")
        self.assertEqual(len(original["needs"]), 2)
        self.assertEqual(original["needs"][1]["at_answer"]["status"], "omitted")

    def test_rejects_proposed_answer_doc_time_and_unknown_decision(self):
        case = example()
        old = case["proposal"]["needs"][0]
        for defn in ({**old, "value": "145"}, {**old, "source_ids": ["DECISION"]},
                     {**old, "as_of": case["review_at"]}, {**old, "phrase": "ข้อความที่ไม่มี"},
                     {**old, "id": "invented"}):
            with self.subTest(defn=defn), self.assertRaises(ValueError):
                evaluate(case, {"by": "agent", "name": "test", "needs": [defn]})

    def test_missing_or_unmapped_is_not_a_successful_empty_review(self):
        case = example()
        case.pop("required_needs")
        for items in ([], [{"id": None, "phrase": "ที่ขอ 145 บาท"}]):
            case["proposal"]["needs"] = items
            row, = evaluate(case)["needs"]
            self.assertEqual(row["at_answer"]["status"], "unmapped")
            with TemporaryDirectory() as folder:
                self.assertEqual(len(build(case, folder)), 1)

    def test_rejects_invented_truncated_repeated_or_empty_quote(self):
        for snippet in ("145", "80 บาทต่อใบ", "ใบ", ""):
            case = example()
            case["documents"][0]["claims"][0]["quote"] = snippet
            with self.subTest(quote=snippet), self.assertRaises(ValueError):
                evaluate(case)
        for original, snippet in (("รวม 1,180 บาท", "180 บาท"), ("จำนวน 180.75 บาท", "180"),
                                  ("ยอด −180 บาท", "180 บาท")):
            case = example()
            doc = case["documents"][0]
            doc.update(text=original, claims=[{"field": "unit_price", "quote": snippet}])
            with self.subTest(original=original), self.assertRaisesRegex(ValueError, "digit sequence"):
                evaluate(case)

    def test_validates_times_identity_and_duplicate_proposals(self):
        for issue in ("no timezone", "inverted review", "duplicate doc", "duplicate need", "invalid interval"):
            case = example()
            if issue == "no timezone": case["as_of"] = "2026-10-08T09:30:00"
            if issue == "inverted review": case["review_at"] = "2026-10-01T00:00:00Z"
            if issue == "duplicate doc": case["documents"].append(case["documents"][0])
            if issue == "duplicate need": case["proposal"]["needs"] *= 2
            if issue == "invalid interval": case["documents"][0]["effective_until"] = case["documents"][0]["effective_from"]
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                evaluate(case)


class LocalWorkflow(unittest.TestCase):
    def test_redirected_cli_json_remains_utf8_for_a_thai_agent_on_windows(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "decision_review", "planning-input", str(EXAMPLE)],
            cwd=ROOT, env={**os.environ, "PYTHONIOENCODING": "cp874"},
            capture_output=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout.decode("utf-8"))["question"], example()["question"])

    def test_existing_store_and_unrelated_output_are_preserved(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            page = root / "customer.html"
            page.write_text("original", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "Unrelated files"):
                build(example(), root)
            self.assertEqual(page.read_text("utf8"), "original")
            db = sqlite3.connect(root / "review.sqlite3")
            db.execute("CREATE TABLE retained (value TEXT)")
            db.commit()
            db.close()
            with self.assertRaisesRegex(ValueError, "another application"):
                build(example(), root)
            with self.assertRaisesRegex(ValueError, "Unrecognized review database"):
                tickets(root)
            db = sqlite3.connect(root / "review.sqlite3")
            try:
                self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [("retained",)])
            finally:
                db.close()

    def test_replay_local_review_and_part_recipient_privacy(self):
        case = example()
        case["documents"].append({**case["documents"][0], "id": "STAFF-ONLY", "text": "secret-only", "claims": [], "visibility": "internal"})
        with TemporaryDirectory() as folder:
            dest = Path(folder)
            result = build(case, dest)
            self.assertEqual(result, build(case, dest))
            task, = tickets(dest)
            before = (dest / "customer.html").read_text("utf8")
            self.assertNotIn("DECISION", before)
            self.assertNotIn("STAFF-ONLY", before)
            self.assertNotIn("secret-only", before)
            self.assertNotIn("อนุมัติราคา 145 บาทต่อใบ", before)
            self.assertIn("180 บาทต่อใบ", before)
            self.assertIn(task["ticket"], before)
            for _ in range(2):
                review(dest, task["ticket"], "awaiting_evidence", "ผู้ตรวจทดสอบ", "ขอทะเบียนต้นทาง")
            staff = (dest / "review.html").read_text("utf8")
            self.assertIn("DECISION", staff)
            self.assertIn("อนุมัติราคา 145 บาทต่อใบ", staff)
            self.assertIn("ขอทะเบียนต้นทาง", staff)
            self.assertEqual((dest / "customer.html").read_text("utf8"), before)
            db = sqlite3.connect(dest / "review.sqlite3")
            try: self.assertEqual(db.execute("SELECT COUNT(*) FROM changes").fetchone()[0], 1)
            finally: db.close()
            review(dest, task["ticket"], "closed_unconfirmed", "ผู้ตรวจทดสอบ", "ยังไม่มีฉบับส่งลูกค้า")
            with self.assertRaises(ValueError):
                review(dest, task["ticket"], "awaiting_evidence", "ผู้ตรวจใหม่", "เปลี่ยนผล")
            case["as_of"] = case["review_at"]
            with self.assertRaises(ValueError):
                build(case, dest)
            self.assertEqual((dest / "customer.html").read_text("utf8"), before)
            next_folder = dest / "later"
            self.assertEqual(build(case, next_folder), {})
            self.assertIn("อนุมัติราคา 145 บาทต่อใบ", (next_folder / "customer.html").read_text("utf8"))

    def test_cli_accepts_external_bom_json_and_works_outside_checkout(self):
        with TemporaryDirectory() as folder:
            cwd = Path(folder)
            selected = {"by": "agent", "name": "smoke", "needs": [{"id": "quote", "phrase": "ใบละเท่าไร"}]}
            (cwd / "proposal.json").write_text(json.dumps(selected, ensure_ascii=False), encoding="utf-8-sig")
            env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf8"}
            def cli(*args):
                return subprocess.run([sys.executable, "-B", "-m", "decision_review", *args], cwd=cwd,
                                      env=env, capture_output=True, text=True, encoding="utf8")
            self.assertEqual(cli("planning-input", EXAMPLE).returncode, 0)
            ran = cli("build", EXAMPLE, "--proposal", "proposal.json", "--out", "first")
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertEqual(json.loads(ran.stdout)["ticket_count"], 1)
            pending, = json.loads(cli("tickets", "first").stdout)
            self.assertEqual(pending["state"], "open")
            self.assertEqual(pending["review_question"], example()["policies"][1]["review_question"])
            self.assertIn("ยังไม่ได้ตรวจประเด็นที่ทีมกำกับไว้", (cwd / "first" / "customer.html").read_text("utf8"))
            only_price = example()
            only_price["question"] = "กระเป๋าผ้าดิบใบละเท่าไร"
            only_price["required_needs"] = [{"id": "quote", "phrase": "ใบละเท่าไร"}]
            (cwd / "price.json").write_text(json.dumps(only_price), encoding="utf8")
            single = cli("build", "price.json", "--proposal", "proposal.json", "--out", "single")
            self.assertEqual(single.returncode, 0, single.stderr)
            self.assertEqual(json.loads(single.stdout)["ticket_count"], 0)
            wrong = cli("build", EXAMPLE, "--out", "first")
            self.assertEqual(wrong.returncode, 2)
            self.assertIn("new directory", wrong.stderr)
            (cwd / "proposal.json").write_text('{"by":"agent","name":"one","name":"two","needs":[]}', encoding="utf8")
            duplicate = cli("build", EXAMPLE, "--proposal", "proposal.json", "--out", "duplicate")
            self.assertEqual(duplicate.returncode, 2)
            self.assertIn("Duplicate JSON key", duplicate.stderr)
            self.assertFalse((cwd / "duplicate").exists())

    def test_html_escapes_untrusted_source_and_links_both_ways(self):
        case = example()
        case["documents"][0]["text"] += " <tag> \"quoted\""
        with TemporaryDirectory() as folder:
            build(case, folder)
            page = (Path(folder) / "customer.html").read_text("utf8")
            self.assertNotIn("<tag>", page)
            self.assertIn("&lt;tag&gt;", page)
            self.assertIn("href='#source-1'", page)
            self.assertIn("<mark>180 บาทต่อใบ</mark>", page)
            self.assertIn("href='#need-1'", page)
            self.assertIn("เฉพาะประเด็นที่เสนอ", page)
            self.assertNotIn("review.html", page)
