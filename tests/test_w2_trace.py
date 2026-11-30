import json
import re
import unittest
from html import escape

from replay_m1 import DATA, W2_DATA, W2_RUNS, render, verify


class W2TraceTests(unittest.TestCase):
    def setUp(self):
        self.study = json.loads(DATA.read_bytes())
        self.w2 = json.loads(W2_DATA.read_bytes())
        self.results = verify(self.study)

    def test_each_original_attribution_has_its_own_complete_return_path(self):
        page = render(self.study, self.results, self.w2)
        sections = dict(re.findall(r'<section id="([^"]+)"[^>]*>(.*?)</section>', page, re.DOTALL))
        for run in W2_RUNS:
            with self.subTest(run=run):
                selected = next(row["trace"] for row in self.study["phases"][0]["traces"] if row["run"] == run)
                claim = selected["grade"]["claims"][-1]
                self.assertIn(f'<a id="{run}-attribution" href="#{run}-judgment-3">{escape(claim["text"])}</a>', page)
                stages = ("judgment-3", "judgment-6", "need", "composer-rules", "composer-b", "blueprint", "prompt-b")
                for stage, following in zip(stages, stages[1:] + ("attribution",)):
                    section = sections[f"{run}-{stage}"]
                    self.assertIn(f'href="#{run}-{following}"', section)
                    self.assertIn(f'href="#{run}-attribution"', section)
                self.assertIn("direct_source", sections[f"{run}-judgment-6"])
                self.assertIn("missing", sections[f"{run}-judgment-6"])
                self.assertIn("exact_identity", sections[f"{run}-composer-rules"])
                self.assertIn(escape(self.w2["blueprint"]), sections[f"{run}-blueprint"])
                self.assertIn(escape(self.w2["document"]["text"]), sections[f"{run}-prompt-b"])

    def test_changed_blueprint_or_source_no_longer_matches_frozen_evidence(self):
        self.w2["blueprint"] += " เอกสาร ข"
        with self.assertRaisesRegex(ValueError, "Unexpected W2 /blueprint content"):
            render(self.study, self.results, self.w2)
        self.w2 = json.loads(W2_DATA.read_bytes())
        self.w2["document"]["source"] = "เอกสารของคนละแหล่ง"
        with self.assertRaisesRegex(ValueError, "W2 prepared evidence disagrees"):
            render(self.study, self.results, self.w2)
