import json
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from decision_review.store import build


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "decision_review" / "example.json"


class ReportLinks(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.targets = set()
        self.links = []
        self.styles = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.targets.add(attrs["id"])
        self.links.extend(attrs[key] for key in ("href", "src") if key in attrs)
        self.styles += tag == "style"


class PortableReports(unittest.TestCase):
    def test_demo_rebuild_matches_published_reports_and_trace(self):
        with TemporaryDirectory() as directory:
            build(json.loads(EXAMPLE.read_bytes()), directory)
            for filename in ("customer.html", "review.html", "trace.json"):
                with self.subTest(filename=filename):
                    self.assertEqual((Path(directory) / filename).read_bytes(),
                                     (ROOT / "decision-demo" / "output" / filename).read_bytes())

    def test_single_file_links_and_audience_for_another_case(self):
        case = json.loads(EXAMPLE.read_bytes())
        case.update(case_id="EXTERNAL-52", data_origin="operational")
        approval = next(d for d in case["documents"] if d["id"] == "DECISION")
        approval["source"] = "ทะเบียนตรวจ 52"
        with TemporaryDirectory() as directory:
            build(case, directory)
            for filename in ("customer.html", "review.html"):
                with self.subTest(filename=filename):
                    html = (Path(directory) / filename).read_text("utf-8")
                    page = ReportLinks(html)
                    self.assertEqual(page.styles, 1)
                    self.assertTrue(page.links)
                    for target in page.links:
                        self.assertTrue(target.startswith("#"), target)
                        self.assertIn(target[1:], page.targets)
                    self.assertIn("EXTERNAL-52", html)
                    self.assertIn("ข้อมูลจากการทำงาน", html)
                    self.assertEqual("ทะเบียนตรวจ 52" in html, filename == "review.html")
                    self.assertEqual("อนุมัติราคา 145 บาทต่อใบ" in html, filename == "review.html")
