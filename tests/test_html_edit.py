import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import html_edit as kit


class EditKitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = kit.baseline(kit.ROOT)

    def original(self):
        return {**self.base, kit.STAMP: kit.stamp(self.base)}

    def test_published_site_passes_unchanged_as_folder_or_wrapped_zip(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            path = root / "site.zip"
            kit.pack(self.base, path)
            with ZipFile(path) as z:
                self.assertNotIn("html_edit.py", z.namelist())
                z.extractall(root / "site")
            self.assertEqual(kit.validate(self.base, kit.incoming(root/"site")), ({}, []))
            with ZipFile(path, "w") as z:
                for name, data in self.original().items():
                    z.writestr("returned/" + name, data)
            self.assertEqual(kit.validate(self.base, kit.incoming(path)), ({}, []))

    def test_owner_changes_stage_in_separate_folder_and_keep_dashboard_csp(self):
        files = self.original()
        files["index.html"] = files["index.html"].replace(b"</main>", "<p>ติดต่อทีมบริการ</p></main>".encode())
        files["dashboard/style.css"] += b"\nbody { letter-spacing: .001em; }\n"
        changed, warnings = kit.validate(self.base, files)
        self.assertEqual(set(changed), {"index.html","dashboard/style.css","dashboard/index.html"})
        self.assertEqual(warnings, ["index.html"])
        expected = kit.style_digest(changed["dashboard/style.css"].decode())
        self.assertIn(expected, changed["dashboard/index.html"].decode())
        with tempfile.TemporaryDirectory() as work:
            dest = Path(work) / "changes"
            kit.stage(changed, dest)
            self.assertEqual((dest / "index.html").read_bytes(), files["index.html"])
            with self.assertRaisesRegex(ValueError, "new staging directory"):
                kit.stage(changed, dest)

    def test_trace_theme_is_portable_and_edits_remain_consistent(self):
        files = self.original()
        style = "trace_ui/trace.css"
        first = self.base[style]
        updated = first + b"\n.trace-stage { margin-bottom: 1em; }\n"
        files[style] = updated
        changed, warnings = kit.validate(self.base, files)
        self.assertEqual(set(changed), {style, "m1-trace.html", "parcel-trace.html"})
        self.assertEqual(warnings, [])
        for name in ("m1-trace.html", "parcel-trace.html"):
            self.assertIn(b"<style data-trace-theme>" + updated + b"</style>", changed[name])
        files["m1-trace.html"] = files["m1-trace.html"].replace(first, first + b"\na { padding: 0; }")
        with self.assertRaisesRegex(ValueError, "Conflicting edits"):
            kit.validate(self.base, files)

    def test_stale_base_broken_navigation_and_modified_evidence_are_rejected(self):
        for name, updated, reason in (
            (kit.STAMP, b"old", "release checkout"),
            ("index.html", self.base["index.html"].replace(b"m1-trace.html#w2", b"m1-trace.html#missing-episode"), "missing anchor"),
            ("data/m1-results.json", b"{}", "Reference data"),
            ("examples/customer/Q7-v2.html", self.base["examples/customer/Q7-v2.html"].replace(b'id="claim-price"', b'id="renamed"'), "original evidence anchors"),
        ):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, reason):
                    kit.validate(self.base, {**self.original(),name:updated})
