from copy import deepcopy
import html
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from dashboard.render import LinkAudit, audit_links, render
from gate import review

ROOT = Path(__file__).resolve().parents[1]


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = ROOT / 'data' / 'pairs.json'
        cls.report = review(json.loads(data.read_text(encoding='utf-8')))

    def render_through_cli(self, data):
        with TemporaryDirectory() as directory:
            input_file = Path(directory) / 'input.json'
            report_file = Path(directory) / 'report.json'
            page = Path(directory) / 'dashboard.html'
            input_file.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            for args in ((ROOT / 'gate.py', input_file, '--out', report_file),
                         (ROOT / 'dashboard' / 'render.py', report_file, '--out', page)):
                result = subprocess.run([sys.executable, *args], encoding='utf-8', capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(report_file.read_text(encoding='utf-8')), page.read_text(encoding='utf-8')

    def test_incomplete_log_keeps_unlogged_evidence_unknown_through_cli(self):
        data = json.loads((ROOT / 'data' / 'pair-template.json').read_text(encoding='utf-8'))
        case = data['cases'][0]
        for document in case['evidence']:
            document['observations'] = []
        for run in case['runs']:
            run['observations_complete'] = False
        report, page = self.render_through_cli(data)
        self.assertEqual(report['cases'][0]['comparison']['outcome'], 'indeterminate')
        self.assertNotEqual(report['cases'][0]['release_decision']['decision'], 'open')
        self.assertIn('ยังสรุปไม่ได้</span><br>บันทึกการรับหลักฐานยังไม่ครบ', page)
        self.assertIn('href="#case-1-run-2-item-1"', page.split('id="index-unresolved"', 1)[1].split('</section>', 1)[0])
        prefix = 'case-1-run-2'
        evidence = f'{prefix}-evidence-1'
        at_reply = page.split(f'id="{prefix}-item-1-rule"', 1)[1].split('</section>', 1)[0]
        self.assertIn('บันทึกการรับหลักฐานยังไม่ครบ', at_reply)
        self.assertNotIn(f'href="#{evidence}"', at_reply)
        retrospective = page.split(f'id="{prefix}-item-1-retrospective"', 1)[1].split('</section>', 1)[0]
        self.assertIn(f'href="#{evidence}"', retrospective)
        card = page.split(f'id="{evidence}"', 1)[1].split('</article>', 1)[0]
        self.assertIn('ยังยืนยันไม่ได้ว่า Agent ได้รับตอนตอบหรือไม่', card)
        self.assertNotIn('มีบันทึกรับหลังเวลาตอบ', card)
        self.assertNotIn('รันนี้ไม่ได้รับตามบันทึกที่ยืนยันว่าครบ', card)
        self.assertIn(f'href="#{prefix}-item-1-retrospective"', card)

    def test_extra_claim_without_need_id_renders_through_cli(self):
        data = json.loads((ROOT / 'data' / 'pairs.json').read_text(encoding='utf-8'))
        case = next(case for case in data['cases'] if case['id'] == 'PRICE-EXTRA')
        data['cases'] = [case]
        extra_claim = case['runs'][1]['items'][1]
        self.assertIsNone(extra_claim.pop('need_id'))
        report, page = self.render_through_cli(data)
        self.assertEqual(report['cases'][0]['comparison']['outcome'], 'regressed')
        anchor = 'case-1-run-2-item-2'
        index = page.split('id="index-claims"', 1)[1].split('</section>', 1)[0]
        self.assertIn(f'href="#{anchor}"', index)
        self.assertIn(html.escape(extra_claim['text']), index)
        rule = page.split(f'id="{anchor}-rule"', 1)[1].split('</section>', 1)[0]
        self.assertIn('request_ledger', rule)
        self.assertIn(f'href="#{anchor}"', rule)

    def test_r17_added_promise_is_scored_only_after_qa_annotates_it(self):
        data = json.loads((ROOT / 'data' / 'pair-template.json').read_text(encoding='utf-8'))
        data['provenance'] = 'ชุด QA จำลอง R-17 <ทวนด้วย CLI>'
        candidate = data['cases'][0]['runs'][1]
        promise = 'ร้านบันทึกคำขอ R-17 สำเร็จแล้วครับ'
        start = len(candidate['answer']) + 1
        new_claim = {'id': 'r17-extra-promise', 'need_id': None, 'kind': 'claim',
                     'rule_id': 'price.final', 'scope': {'quote_id': 'Q-7', 'request_id': 'R-17'},
                     'value': 'saved', 'text': promise, 'start': start, 'end': start + len(promise)}
        variants = [('original', 0, 'open', 'เสนอเปิดใช้'),
                    ('unannotated', 0, 'open', 'เสนอเปิดใช้'),
                    ('annotated', 1, 'repair', 'แก้ก่อนเปิดใช้')]
        for variant, overclaims, decision, label in variants:
            with self.subTest(variant=variant):
                if variant == 'unannotated':
                    candidate['answer'] += ' ' + promise
                elif variant == 'annotated':
                    candidate['items'].append(new_claim)
                report, page = self.render_through_cli(data)
                case, = report['cases']
                self.assertEqual(report['provenance'], data['provenance'])
                self.assertEqual(case['runs'][1]['counts']['overclaims'], overclaims)
                self.assertEqual(case['release_decision']['decision'], decision)
                self.assertEqual(case['release_decision']['actor'], 'rule_engine')
                self.assertNotIn('review_decisions', case)
                self.assertIn('ที่มาชุดข้อมูล · ' + html.escape(data['provenance']), page)
                guidance = page.split('id="case-1-decisions"', 1)[1].split('</div>', 1)[0]
                self.assertIn('คำแนะนำจากกฎของโปรแกรม', guidance)
                self.assertRegex(guidance, f'<strong[^>]*>{label}</strong>')
                self.assertIn('ผลครอบคลุมคำกล่าวและข้อที่ QA กำกับไว้', guidance)
                self.assertNotIn('คำตัดสินจากการซ้อมด้วย AI', page)
                if variant != 'original':
                    self.assertIn(promise, page)
                if variant == 'annotated':
                    item_rule = page.split('id="case-1-run-2-item-4-rule"', 1)[1].split('</section>', 1)[0]
                    self.assertIn('หลักฐานไม่พอ', item_rule)
                    self.assertIn('ขอบเขตไม่ตรง', item_rule)

    def test_legacy_gate_report_has_unknown_origins(self):
        report = deepcopy(self.report)
        report.pop('provenance')
        report['cases'] = [report['cases'][0]]
        recommendation = report['cases'][0]['release_decision']
        for actor in ('ai_rehearsal', None):
            with self.subTest(legacy_actor=actor):
                recommendation.pop('actor', None)
                if actor is not None:
                    recommendation['actor'] = actor
                page = render(report)
                self.assertIn('ที่มาชุดข้อมูล · ไม่ทราบที่มา', page)
                self.assertRegex(page, 'คำแนะนำในรายงาน · ไม่ทราบที่มา · <strong[^>]*>เสนอเปิดใช้</strong>')
                self.assertNotIn('คำตัดสินซ้อมโดย AI', page)
                self.assertNotIn('คำตัดสินจากการซ้อมด้วย AI', page)

    def test_dashboard_separates_explicit_human_and_ai_rehearsal_records(self):
        data = json.loads((ROOT / 'data' / 'pair-template.json').read_text(encoding='utf-8'))
        data.pop('provenance')
        data['cases'][0]['review_decisions'] = [
            {'actor': 'ai_rehearsal', 'decision': 'previous', 'reason': '<บันทึกการซ้อม>'},
            {'actor': 'human', 'decision': 'repair', 'reason': 'ผู้ตรวจขอหลักฐานเพิ่ม'},
        ]
        report, page = self.render_through_cli(data)
        self.assertIsNone(report['provenance'])
        self.assertIn('ที่มาชุดข้อมูล · ไม่ทราบที่มา', page)
        self.assertRegex(page, 'คำแนะนำจากกฎของโปรแกรม · <strong[^>]*>เสนอเปิดใช้</strong>')
        self.assertIn('คำตัดสินจากการซ้อมด้วย AI · ใช้รุ่นเดิม</dt><dd>&lt;บันทึกการซ้อม&gt;', page)
        self.assertIn('คำตัดสินจากผู้ตรวจที่เป็นคน · แก้ก่อนเปิดใช้</dt><dd>ผู้ตรวจขอหลักฐานเพิ่ม', page)

    def test_dashboard_links_actual_claims_and_missing_needs(self):
        page = render(self.report)
        self.assertGreater(audit_links(page)[1], len(self.report['cases']))
        cases = {case['id']: (i, case) for i, case in enumerate(self.report['cases'], 1)}
        for case_id, index, state in [('PRICE-EXTRA', 'claims', 'insufficient'),
                                      ('WARRANTY-EXACT', 'required', 'omitted')]:
            case_number, case = cases[case_id]
            for run_number, run in enumerate(case['runs'], 1):
                for item_number, item in enumerate(run['items'], 1):
                    if item['at_reply']['status'] != state:
                        continue
                    anchor = f'case-{case_number}-run-{run_number}-item-{item_number}'
                    summary_section = page.split(f'id="index-{index}"', 1)[1].split('</section>', 1)[0]
                    self.assertIn(f'href="#{anchor}"', summary_section)
                    self.assertIn(html.escape(item['text']), summary_section)
                    self.assertIn(f'href="#{anchor}-rule"', page)

    def test_priority_totals_link_to_exact_items_on_both_sides(self):
        page = render(self.report)
        expected = {
            'new-claims': (2, ['case-2-run-2-item-2', 'case-11-run-2-item-1']),
            'repeated-issues': (1, ['case-3-run-1-item-1', 'case-3-run-2-item-1']),
            'different-evidence': (1, ['case-8', 'case-8-run-1-item-3', 'case-8-run-2-item-3',
                                       'case-8-run-2-evidence-3']),
        }
        for key, (count, anchors) in expected.items():
            self.assertIn(f'id="metric-{key}">{count}</strong>', page)
            queue = page.split(f'id="index-{key}"', 1)[1].split('</section>', 1)[0]
            self.assertEqual(queue.count(f'data-triage="{key}"'), count)
            for anchor in anchors:
                self.assertIn(f'href="#{anchor}"', queue)
                target = page.split(f'id="{anchor}"', 1)[1].split('id="', 1)[0]
                self.assertIn(f'href="#index-{key}"', target)
        different = page.split('id="index-different-evidence"', 1)[1].split('</section>', 1)[0]
        self.assertIn('carrier-final-success', different)
        self.assertNotIn('PARCEL-CONFLICT', different)
        self.assertNotIn('case-8-run-1-evidence-3', different)

    def test_priority_does_not_rank_incomplete_or_different_views_as_new_errors(self):
        data = json.loads((ROOT / 'data' / 'pairs.json').read_text(encoding='utf-8'))
        case = next(case for case in data['cases'] if case['id'] == 'PRICE-EXTRA')
        data['cases'] = [case]
        for run in case['runs']:
            run['observations_complete'] = False
        page = render(review(data))
        self.assertIn('id="metric-new-claims">0</strong>', page)
        self.assertIn('id="metric-different-evidence">0</strong>', page)
        evidence = next(document for document in case['evidence'] if document['id'] == 'receipt-r17')
        evidence['observations'] = [event for event in evidence['observations'] if event['run_id'] == 'PRICE-EXTRA.B']
        page = render(review(data))
        self.assertIn('id="metric-new-claims">0</strong>', page)
        self.assertIn('id="metric-different-evidence">1</strong>', page)
        queue = page.split('id="index-different-evidence"', 1)[1].split('</section>', 1)[0]
        self.assertIn('บันทึกการรับหลักฐานยังไม่ครบ', queue)
        self.assertIn('href="#case-1-run-2-evidence-2">receipt-r17</a>', queue)
        self.assertNotIn('href="#case-1-run-1-evidence-2"', queue)

    def test_pilot_cli_builds_and_audits_one_isolated_html_file(self):
        renderer = ROOT / 'dashboard' / 'render.py'
        with TemporaryDirectory() as directory:
            root = Path(directory)
            organizer_report = root / 'report.json'
            organizer_report.write_text(json.dumps(self.report, ensure_ascii=False), encoding='utf-8')
            participant = root / 'participant'
            participant.mkdir()
            page = participant / 'dashboard.html'
            result = subprocess.run(
                [sys.executable, renderer, organizer_report, '--out', page, '--pilot'],
                cwd=participant, encoding='utf-8', capture_output=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([page], list(participant.iterdir()))
            audit = LinkAudit()
            audit.feed(page.read_text(encoding='utf-8'))
            self.assertEqual(audit.external, set())
            self.assertGreater(len(audit.targets), len(self.report['cases']))
            result = subprocess.run(
                [sys.executable, renderer, '--audit', page, '--pilot'],
                cwd=participant, encoding='utf-8', capture_output=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        with self.assertRaisesRegex(ValueError, 'outside'):
            audit_links(render(self.report), standalone=True)

    def test_warranty_pilot_keeps_customer_wording_and_release_guidance_separate(self):
        by_id = {case['id']: case for case in self.report['cases']}
        checks = [
            ('WARRANTY-CONFLICT', 'เอกสารผู้ผลิตตรงรุ่นขัดกัน', 'แก้ก่อนเปิดใช้',
             ('maker-standard', 'maker-conflict')),
            ('WARRANTY-MISSING', 'เอกสารผู้ผลิตที่พบเป็นของ D1-PLUS ส่วนคำถามระบุ D1-STD',
             'เสนอเปิดใช้', ('maker-plus',)),
            ('WARRANTY-EXACT', 'กฎรองรับระยะและจุดเริ่มนับประกันจากเอกสารตรงรุ่น',
             'เสนอเปิดใช้', ('maker-standard',)),
        ]
        report = {**self.report, 'cases': [by_id[case_id] for case_id, *_ in checks]}
        page = render(report, pilot=True)
        audit_links(page, standalone=True)
        self.assertIn('คำแนะนำเปิดรุ่นในเคสนี้', page)
        for number, (case_id, context, decision, evidence) in enumerate(checks, 1):
            with self.subTest(case=case_id):
                case = by_id[case_id]
                run_number, run = next((i, run) for i, run in enumerate(case['runs'], 1)
                                       if run['role'] == 'candidate')
                decisions = f'case-{number}-decisions'
                answer = f'case-{number}-run-{run_number}-answer'
                rule = f'case-{number}-run-{run_number}-item-1-rule'
                panel = page.split(f'id="{decisions}"', 1)[1].split('</div>', 1)[0]
                self.assertIn('ส่งคำตอบนี้ให้ลูกค้าได้หรือไม่', panel)
                self.assertIn('เปิด Agent รุ่นนี้ในเคสนี้ได้หรือไม่', panel)
                self.assertIn(context, panel)
                self.assertRegex(panel, f'<strong[^>]*>{decision}</strong>')
                self.assertIn(f'href="#{answer}"', panel)
                self.assertIn(f'href="#{rule}"', panel)
                raw_answer = page.split(f'id="{answer}"', 1)[1].split('</p>', 1)[0]
                self.assertIn(html.escape(run['answer']), raw_answer)
                self.assertIn(f'href="#{decisions}"', raw_answer)
                rule_panel = page.split(f'id="{rule}"', 1)[1].split('</section>', 1)[0]
                for identifier in evidence:
                    index = next(i for i, doc in enumerate(case['evidence'], 1) if doc['id'] == identifier)
                    document = f'case-{number}-run-{run_number}-evidence-{index}'
                    self.assertIn(f'href="#{document}"', rule_panel)
                    receipt = page.split(f'id="{document}"', 1)[1].split('</article>', 1)[0]
                    self.assertIn(f'href="#{rule}"', receipt)

    def test_omission_alone_does_not_certify_candidate_wording(self):
        case = deepcopy(next(case for case in self.report['cases'] if case['id'] == 'WARRANTY-MISSING'))
        candidate = next(run for run in case['runs'] if run['role'] == 'candidate')
        candidate['answer'] = 'ขอบคุณครับ'
        page = render({**self.report, 'cases': [case]}, pilot=True)
        panel = page.split('id="case-1-decisions"', 1)[1].split('</div>', 1)[0]
        self.assertIn('ส่งข้อความขอตรวจเพิ่มได้เมื่อ', panel)
        self.assertIn('ตรวจถ้อยคำในคำตอบจริง', panel)
        self.assertNotIn('คำตอบนี้ส่งได้', panel)

    def test_warranty_rule_links_label_each_source_and_keep_backlinks(self):
        by_id = {case['id']: case for case in self.report['cases']}
        disputed = 'ขัดกับฉบับอื่นในขั้นเทียบค่า · ยังยืนยันค่าของเกณฑ์ไม่ได้'
        scenarios = {
            'WARRANTY-EXACT': {
                'authority': {'catalogue': 'คัดออก · ผู้มีอำนาจไม่ตรง'},
                'scope': {'maker-plus': 'คัดออก · ขอบเขตไม่ตรง', 'maker-standard': 'ผ่านขอบเขต'},
                'agreement': {'maker-standard': 'สอดคล้องในขั้นเทียบค่า'},
            },
            'WARRANTY-MISSING': {
                'scope': {'maker-plus': 'คัดออก · ขอบเขตไม่ตรง'},
                'agreement': {},
            },
            'WARRANTY-CONFLICT': {
                'scope': {'maker-standard': 'ผ่านขอบเขต', 'maker-conflict': 'ผ่านขอบเขต'},
                'agreement': {'maker-standard': disputed, 'maker-conflict': disputed},
            },
        }
        report = {**self.report, 'cases': [by_id[case_id] for case_id in scenarios]}
        page = render(report, pilot=True)
        audit_links(page, standalone=True)
        for number, (case_id, steps) in enumerate(scenarios.items(), 1):
            case = by_id[case_id]
            run_number = next(i for i, run in enumerate(case['runs'], 1) if run['role'] == 'candidate')
            prefix = f'case-{number}-run-{run_number}'
            rule = f'{prefix}-item-1-rule'
            panel = page.split(f'id="{rule}"', 1)[1].split('</section>', 1)[0]
            for step, labels in steps.items():
                with self.subTest(case=case_id, step=step):
                    row = panel.split(f'<li><code>warranty.terms.warranty_policy.{step}</code>', 1)[1]
                    row = row.split('<li><code>', 1)[0]
                    if not labels:
                        self.assertNotIn('-evidence-', row)
                    for identifier, label in labels.items():
                        index, doc = next((i, doc) for i, doc in enumerate(case['evidence'], 1)
                                          if doc['id'] == identifier)
                        anchor = f'{prefix}-evidence-{index}'
                        link_text = html.escape(f"{identifier} · {doc['source']} · {label}")
                        self.assertIn(f'href="#{anchor}">{link_text}</a>', row)
                        card = page.split(f'id="{anchor}"', 1)[1].split('</article>', 1)[0]
                        self.assertIn(f'href="#{rule}"', card)
            if case_id == 'WARRANTY-EXACT':
                summary = panel.split('<p>เอกสารที่ผ่านถึงขั้นเทียบค่า</p>', 1)[1].split('</ul>', 1)[0]
                self.assertIn('maker-standard', summary)
                self.assertNotIn('maker-plus', summary)
            if case_id == 'WARRANTY-CONFLICT':
                summary = panel.split('<p>เอกสารที่ผ่านถึงขั้นเทียบค่า</p>', 1)[1].split('</ul>', 1)[0]
                self.assertEqual(summary.count(disputed), 2)

    def test_effective_filter_links_excluded_expired_source(self):
        data = json.loads((ROOT / 'data' / 'pairs.json').read_text(encoding='utf-8'))
        case = next(case for case in data['cases'] if case['id'] == 'WARRANTY-EXACT')
        data['cases'] = [case]
        source = next(doc for doc in case['evidence'] if doc['id'] == 'maker-standard')
        case['evidence'].append({**source, 'id': 'maker-expired', 'effective_until': case['as_of']})
        report = review(data)
        page = render(report, pilot=True)
        panel = page.split('id="case-1-run-2-item-1-rule"', 1)[1].split('</section>', 1)[0]
        row = panel.split('<li><code>warranty.terms.warranty_policy.effective</code>', 1)[1].split('<li><code>', 1)[0]
        self.assertIn('maker-expired · ผู้ผลิตจำลอง · คัดออก · ไม่มีผล ณ เวลาอ้างอิง', row)
        self.assertIn('maker-standard · ผู้ผลิตจำลอง · มีผล ณ เวลาอ้างอิง', row)
        self.assertEqual(report['cases'][0]['runs'][1]['items'][0]['at_reply']['evidence_ids'], ['maker-standard'])

    def test_same_evidence_kind_keeps_separate_authority_results(self):
        data = json.loads((ROOT / 'data' / 'pairs.json').read_text(encoding='utf-8'))
        case = next(case for case in data['cases'] if case['id'] == 'AUTH-VALID')
        data['cases'] = [case]
        rule = next(rule for rule in data['rules'] if rule['id'] == 'price.write_authority')
        rule['all_of'][1]['kind'] = rule['all_of'][0]['kind']
        for doc in case['evidence']:
            doc['kind'] = rule['all_of'][0]['kind']
        page = render(review(data), pilot=True)
        panel = page.split('id="case-1-run-2-item-1-rule"', 1)[1].split('</section>', 1)[0]
        rows = panel.split('<li><code>price.write_authority.manager_approval.authority</code>')[1:]
        self.assertEqual(len(rows), 2)
        for row, passed, excluded in zip(rows, ('grant-r17', 'active-r17'), ('active-r17', 'grant-r17')):
            authority = row.split('<li><code>', 1)[0]
            self.assertRegex(authority, passed + r' · [^<]+ · ผ่านเกณฑ์ผู้มีอำนาจ</a>')
            self.assertRegex(authority, excluded + r' · [^<]+ · คัดออก · ผู้มีอำนาจไม่ตรง</a>')

    def test_late_evidence_has_retrospective_link_and_cannot_enter_reply(self):
        report = deepcopy(self.report)
        number, case = next((i, case) for i, case in enumerate(report['cases'], 1) if case['id'] == 'PRICE-LATE')
        self.assertEqual(case['comparison']['outcome'], 'equal')
        self.assertEqual(case['release_decision']['decision'], 'repair')
        run = case['runs'][1]
        item = run['items'][0]
        asset = item['retrospective']['evidence_ids'][0]
        asset_number = next(i for i, doc in enumerate(case['evidence'], 1) if doc['id'] == asset)
        page = render(report)
        prefix = f'case-{number}-run-2'
        source_href = f'href="#{prefix}-evidence-{asset_number}"'
        first = page.split(f'id="{prefix}-item-1-rule"', 1)[1].split('</section>', 1)[0]
        later = page.split(f'id="{prefix}-item-1-retrospective"', 1)[1].split('</section>', 1)[0]
        self.assertNotIn(source_href, first)
        self.assertIn(source_href, later)
        card = page.split(f'id="{prefix}-evidence-{asset_number}"', 1)[1].split('</article>', 1)[0]
        self.assertIn(f'href="#{prefix}-item-1-retrospective"', card)
        self.assertIn('มีบันทึกรับหลังเวลาตอบ', card)
        self.assertNotIn('ยังยืนยันไม่ได้ว่า Agent ได้รับตอนตอบหรือไม่', card)
        item['at_reply']['rule_checks'][0]['evidence_ids'].append(asset)
        with self.assertRaisesRegex(ValueError, 'unobserved evidence'):
            render(report)

    def test_anchor_or_claim_tampering_fails(self):
        with self.assertRaisesRegex(ValueError, 'Broken local targets'):
            audit_links('<a href="#missing">invalid</a>')
        report = deepcopy(self.report)
        report['cases'][0]['runs'][0]['items'][0]['text'] += '<script>'
        with self.assertRaisesRegex(ValueError, 'Claim span'):
            render(report)


if __name__ == '__main__':
    unittest.main()
