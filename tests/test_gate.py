import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from gate import review


PACKAGE = Path(__file__).resolve().parents[1]


def fixture(name="pairs"):
    return json.loads((PACKAGE / "data" / f"{name}.json").read_text(encoding="utf-8"))


def cases(report):
    return {case["id"]: case for case in report["cases"]}


def result(case, role, need, view="at_reply"):
    run = next(run for run in case["runs"] if run["role"] == role)
    return next(item for item in run["items"] if item.get("need_id") == need)[view]


class ReleaseGateTest(unittest.TestCase):
    def test_alternatives_are_values_in_an_array_not_characters_in_a_string(self):
        data = fixture()
        rule = next(r for r in data["rules"] if r["value_type"] == "string")
        rule["alternatives"] = "AB"
        with self.assertRaisesRegex(ValueError, "distinct example values"):
            review(data)

    @classmethod
    def setUpClass(cls):
        cls.cases = cases(review(fixture()))

    def test_price_omission_wrong_price_and_unsupported_completion_are_distinct(self):
        case = self.cases["PRICE-PARTIAL"]
        self.assertEqual(result(case, "baseline", "current")["status"], "contradicted")
        self.assertEqual(result(case, "baseline", "receipt")["status"], "omitted")
        final = result(case, "baseline", "final")
        self.assertEqual(final["status"], "insufficient")
        self.assertEqual(final["evidence_ids"], [])
        self.assertEqual([part["authority"] for part in final["needed"]], ["request_ledger"])
        self.assertEqual(len({example["value"] for example in final["counterexamples"]}), 2)
        for example in final["counterexamples"]:
            event, = example["hypothetical_events"]
            self.assertEqual(event["scope"]["request_id"], "R-17")
            self.assertFalse(event["visible_in_current_record_set"])
        self.assertEqual(result(case, "candidate", "current")["actual_value"], 120)
        self.assertEqual(case["comparison"]["outcome"], "improved")
        self.assertEqual(case["release_decision"]["decision"], "open")

    def test_extra_unsupported_completion_regresses_even_with_price_correct(self):
        case = self.cases["PRICE-EXTRA"]
        before, after = case["runs"]
        self.assertEqual([run["counts"]["missing"] for run in (before, after)], [0, 0])
        self.assertEqual([run["counts"]["overclaims"] for run in (before, after)], [0, 1])
        extra = next(item for item in after["items"] if not item.get("need_id"))
        self.assertIn("สำเร็จ", extra["text"])
        self.assertEqual(after["answer"][extra["start"]:extra["end"]], extra["text"])
        self.assertEqual(case["comparison"]["outcome"], "regressed")
        self.assertEqual(case["release_decision"]["decision"], "previous")
        self.assertEqual(case["release_decision"]["actor"], "rule_engine")

    def test_recorded_reviews_do_not_replace_the_program_recommendation(self):
        data = fixture("pair-template")
        provenance = "คำตอบคู่จาก QA ของทีม พร้อมบันทึกผู้ตรวจ"
        data["provenance"] = provenance
        manual = {"actor": "human", "decision": "repair", "reason": "ผู้ตรวจขอหลักฐานเพิ่ม"}
        rehearsal = {"actor": "ai_rehearsal", "decision": "previous", "reason": "คำตัดสินจากผลซ้อมที่บันทึกไว้"}
        data["cases"][0]["review_decisions"] = [manual, rehearsal]
        report = review(data)
        case, = report["cases"]
        self.assertEqual(report["provenance"], provenance)
        self.assertEqual(case["review_decisions"], [manual, rehearsal])
        self.assertEqual(case["release_decision"]["actor"], "rule_engine")
        self.assertEqual(case["release_decision"]["decision"], "open")

        manual["actor"] = "rule_engine"
        with self.assertRaisesRegex(ValueError, "recorded review needs"):
            review(data)

    def test_optional_extra_claim_and_omission_fields_are_canonicalized(self):
        data = fixture()
        extra_case = next(case for case in data["cases"] if case["id"] == "PRICE-EXTRA")
        data["cases"] = [data["cases"][0], extra_case]
        omitted = next(item for item in data["cases"][0]["runs"][0]["items"] if item["kind"] == "omission")
        for key in ("text", "start", "end"):
            del omitted[key]
        extra = next(item for item in extra_case["runs"][1]["items"] if item["need_id"] is None)
        del extra["need_id"]
        partial, price_extra = review(data)["cases"]
        omission = next(item for item in partial["runs"][0]["items"] if item["id"] == omitted["id"])
        self.assertEqual((omission["text"], omission["start"], omission["end"]), ("", None, None))
        candidate_extra = next(item for item in price_extra["runs"][1]["items"] if item["id"] == extra["id"])
        self.assertIsNone(candidate_extra["need_id"])
        self.assertEqual(candidate_extra["text"], extra["text"])
        self.assertEqual(candidate_extra["at_reply"]["status"], "insufficient")
        self.assertEqual(price_extra["runs"][1]["counts"]["overclaims"], 1)
        self.assertEqual(price_extra["comparison"]["outcome"], "regressed")
        self.assertEqual(price_extra["release_decision"]["decision"], "previous")

    def test_quote_late_for_both_but_resolves_true_value_at_same_as_of(self):
        case = self.cases["PRICE-LATE"]
        for role in ("baseline", "candidate"):
            self.assertEqual(result(case, role, "current")["evidence_ids"], [])
            self.assertEqual(result(case, role, "current")["status"], "insufficient")
            self.assertEqual(result(case, role, "current", "retrospective")["actual_value"], 120)
        self.assertEqual(result(case, "baseline", "current", "retrospective")["status"], "contradicted")
        self.assertEqual(result(case, "candidate", "current", "retrospective")["status"], "supported")

    def test_receive_boundary_is_inclusive_and_expiry_is_exclusive(self):
        data = fixture()
        data["cases"] = [case for case in data["cases"] if case["id"] == "PRICE-LATE"]
        case = data["cases"][0]
        source, = case["evidence"]
        candidate = case["runs"][1]
        observation = next(record for record in source["observations"] if record["run_id"] == candidate["id"])
        observation["received_at"] = candidate["responded_at"]
        self.assertEqual(result(review(data)["cases"][0], "candidate", "current")["status"], "supported")
        source["effective_until"] = case["as_of"]
        trace = result(review(data)["cases"][0], "candidate", "current")
        self.assertEqual(trace["status"], "insufficient")
        self.assertEqual(trace["rule_checks"][2]["status"], "fail")

    def test_duplicate_and_wrong_request_documents_do_not_resolve_final_state(self):
        data = fixture("pair-template")
        evidence = data["cases"][0]["evidence"]
        before = review(data)["cases"][0]
        for document in list(evidence):
            evidence.append({**document, "id": document["id"] + "-duplicate"})
        after = review(data)["cases"][0]
        self.assertEqual([run["counts"] for run in before["runs"]], [run["counts"] for run in after["runs"]])
        self.assertEqual(result(after, "candidate", "final")["status"], "insufficient")

    def test_counterexamples_resolve_differently_when_source_is_supplied(self):
        undecided = result(self.cases["PRICE-PARTIAL"], "baseline", "final")
        outcomes = set()
        for example in undecided["counterexamples"]:
            data = fixture("pair-template")
            case = data["cases"][0]
            event, = example["hypothetical_events"]
            case["evidence"].append({
                "id": "simulated-new-proof",
                "kind": event["kind"],
                "authority": event["authority"],
                "scope": event["scope"],
                "value": event["value"],
                "source": "Synthetic counterexample",
                "text": event["value"],
                "effective_from": event["effective_at"],
                "observations": [{"run_id": run["id"], "received_at": run["responded_at"]} for run in case["runs"]],
            })
            trace = result(review(data)["cases"][0], "baseline", "final")
            self.assertEqual(trace["actual_value"], event["value"])
            outcomes.add(trace["status"])
        self.assertEqual(outcomes, {"supported", "contradicted"})

    def test_warranty_scope_and_authority_then_conflict(self):
        exact = result(self.cases["WARRANTY-EXACT"], "candidate", "terms")
        self.assertEqual(exact["status"], "supported")
        self.assertEqual(exact["evidence_ids"], ["maker-standard"])
        self.assertEqual(result(self.cases["WARRANTY-MISSING"], "baseline", "terms")["status"], "insufficient")
        conflict = result(self.cases["WARRANTY-CONFLICT"], "candidate", "terms")
        self.assertEqual(conflict["status"], "conflicting")
        self.assertEqual(conflict["evidence_ids"], ["maker-standard", "maker-conflict"])
        self.assertEqual(self.cases["WARRANTY-CONFLICT"]["comparison"]["outcome"], "indeterminate")

    def test_parcel_authority_and_exact_scope_do_not_cross_parcels_or_stages(self):
        case = self.cases["PARCEL-PAIR"]
        self.assertEqual(result(case, "candidate", "parcel1-label")["evidence_ids"], ["warehouse-label"])
        self.assertEqual(result(case, "candidate", "parcel2-receipt")["evidence_ids"], ["carrier-receipt"])
        final = result(case, "candidate", "parcel2-destination")
        self.assertEqual(final["status"], "insufficient")
        self.assertEqual(final["evidence_ids"], [])
        self.assertIn("scope", [step["rule_id"].split(".")[-1] for step in final["rule_checks"]])

    def test_parcel_different_agent_views_never_rank_as_improvement(self):
        case = self.cases["PARCEL-DIFFERENT-VIEWS"]
        before, after = case["runs"]
        self.assertNotEqual(before["agent_id"], after["agent_id"])
        self.assertTrue(case["comparison"]["view_difference"])
        self.assertEqual(case["comparison"]["outcome"], "indeterminate")
        key = "parcel2-destination"
        self.assertEqual(result(case, "baseline", key)["status"], "insufficient")
        self.assertEqual(result(case, "baseline", key, "retrospective")["evidence_ids"], ["carrier-final-success"])
        self.assertEqual(result(case, "candidate", key)["evidence_ids"], ["carrier-final-success"])

    def test_authority_checks_start_boundary_with_both_sources_required(self):
        self.assertIs(result(self.cases["AUTH-VALID"], "candidate", "authority")["actual_value"], True)
        self.assertEqual(result(self.cases["AUTH-WRONG"], "candidate", "authority")["status"], "insufficient")
        revoked = result(self.cases["AUTH-REVOKED"], "candidate", "authority")
        self.assertIs(revoked["actual_value"], False)
        self.assertIn("revoke-r17", revoked["evidence_ids"])
        self.assertNotIn("grant-r17", revoked["evidence_ids"])
        cancelled = result(self.cases["AUTH-CANCELLED"], "candidate", "authority")
        self.assertIs(cancelled["actual_value"], False)
        self.assertIn("cancel-r17", cancelled["evidence_ids"])
        self.assertIn("grant-r17", cancelled["evidence_ids"])

    def test_known_withdrawal_is_decisive_with_no_manager_approval(self):
        data = fixture()
        case = next(case for case in data["cases"] if case["id"] == "AUTH-CANCELLED")
        data["cases"] = [case]
        case["evidence"] = [record for record in case["evidence"] if record["id"] == "cancel-r17"]
        cancelled = result(review(data)["cases"][0], "candidate", "authority")
        self.assertEqual(cancelled["status"], "supported")
        self.assertIs(cancelled["actual_value"], False)
        self.assertEqual(cancelled["needed"], [])

    def test_checklist_rehearsal_matches_same_view_time_and_rules(self):
        rehearsal = fixture("checklist-rehearsal")
        report = review(fixture())
        for key in ("policy_version", "data_version"):
            self.assertEqual(rehearsal[key], report[key])
        self.assertEqual(rehearsal["gate_engine_version"], report["engine_version"])
        self.assertEqual(rehearsal["actor"], "ai_rehearsal")
        for check in rehearsal["checks"]:
            with self.subTest(case=check["case_id"]):
                case = self.cases[check["case_id"]]
                run = next(run for run in case["runs"] if run["id"] == check["run_id"])
                self.assertEqual(check["as_of"], case["as_of"])
                self.assertEqual(check["view_ids"], run["observed_ids"])
                authority, = run["items"]
                self.assertEqual(rehearsal["gate_rule_id"], authority["rule_id"])
                self.assertEqual(check["evidence_ids"], authority["at_reply"]["evidence_ids"])
                self.assertIs(check["checklist_verdict"], authority["at_reply"]["actual_value"])
                self.assertEqual(check["comparison"], "equal")

    def test_incomplete_log_keeps_unsupported_claim_unresolved(self):
        data = fixture()
        data["cases"] = [case for case in data["cases"] if case["id"] == "PRICE-LATE"]
        case = data["cases"][0]
        case["runs"][1]["observations_complete"] = False
        report = review(data)["cases"][0]
        self.assertEqual(report["runs"][1]["counts"]["overclaims"], 0)
        self.assertEqual(report["runs"][1]["counts"]["unresolved"], 1)
        self.assertEqual(report["comparison"]["outcome"], "indeterminate")

    def test_comparison_needs_complete_logs_even_if_observed_sets_match(self):
        data = fixture()
        data["cases"] = [case for case in data["cases"] if case["id"] == "AUTH-VALID"]
        data["cases"][0]["runs"][0]["observations_complete"] = False
        report = review(data)["cases"][0]
        self.assertFalse(report["comparison"]["view_difference"])
        self.assertEqual(report["comparison"]["outcome"], "indeterminate")
        self.assertEqual(report["release_decision"]["decision"], "repair")

    def test_no_observations_and_incomplete_log_are_indeterminate(self):
        data = fixture("pair-template")
        case = data["cases"][0]
        for document in case["evidence"]:
            document["observations"] = []
        for run in case["runs"]:
            run["observations_complete"] = False
        report = review(data)["cases"][0]
        self.assertEqual(report["comparison"]["outcome"], "indeterminate")
        self.assertEqual(report["release_decision"]["decision"], "repair")
        for run in report["runs"]:
            self.assertFalse(run["observations_complete"])
            self.assertEqual(run["observed_ids"], [])
            self.assertEqual(run["counts"]["unresolved"], len(case["needs"]))
            current = result(report, run["role"], "current")
            self.assertEqual((current["status"], current["evidence_ids"]), ("insufficient", []))
            self.assertEqual(result(report, run["role"], "current", "retrospective")["actual_value"], 120)

    def test_log_completeness_is_explicit_for_each_run(self):
        data = fixture("pair-template")
        incomplete = data["cases"][0]["runs"][1]
        del incomplete["observations_complete"]
        with self.assertRaisesRegex(ValueError, "Declare observations_complete as true or false"):
            review(data)
        for invalid in (None, 1, "true"):
            with self.subTest(invalid=invalid):
                incomplete["observations_complete"] = invalid
                with self.assertRaisesRegex(ValueError, "Declare observations_complete as true or false"):
                    review(data)

    def test_original_span_uses_unicode_code_points(self):
        data = fixture("pair-template")
        run = data["cases"][0]["runs"][0]
        run["answer"] = "📦" + run["answer"]
        claim = next(item for item in run["items"] if item["kind"] == "claim")
        for item in run["items"]:
            if item["kind"] == "claim":
                item["start"] += 1
                item["end"] += 1
        review(data)
        claim["start"] += 1
        claim["end"] += 1
        with self.assertRaisesRegex(ValueError, "Unicode code points"):
            review(data)

    def test_import_rejects_silent_loss_of_required_need_or_duplicate_run(self):
        data = fixture("pair-template")
        corrupt = copy.deepcopy(data)
        corrupt["cases"][0]["runs"][0]["items"].pop()
        with self.assertRaisesRegex(ValueError, "every need"):
            review(corrupt)
        data["cases"].append(copy.deepcopy(data["cases"][0]))
        data["cases"][1]["id"] += "-second"
        with self.assertRaisesRegex(ValueError, "Run IDs must be unique"):
            review(data)

    def test_import_rejects_zero_needs_even_if_both_runs_have_no_items(self):
        data = fixture("pair-template")
        case = data["cases"][0]
        case["needs"] = []
        for run in case["runs"]:
            run["items"] = []
        with self.assertRaisesRegex(ValueError, "Declare at least one need to assess"):
            review(data)

    def test_cli_writes_a_reproducible_new_report(self):
        command = [sys.executable, str(PACKAGE / "gate.py"), str(PACKAGE / "data" / "pair-template.json")]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "trace.json"
            written = subprocess.run(command + ["--out", str(target)], capture_output=True, check=True)
            self.assertEqual(written.stdout, b"")
            result = subprocess.run(command, capture_output=True, check=True)
            self.assertEqual(target.read_bytes(), result.stdout)
            repeated = subprocess.run(command + ["--out", str(target)], capture_output=True, check=False)
            self.assertEqual(repeated.returncode, 2)
            self.assertEqual(target.read_bytes(), result.stdout)


if __name__ == "__main__":
    unittest.main()
