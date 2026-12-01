import unittest
from datetime import datetime, timedelta, timezone

from parcel_trace import FINAL, LABEL, RECEIPT, audit, render, run, simulate


class ParcelTraceTests(unittest.TestCase):
    def test_conflicting_duplicate_receipt_is_rejected_in_either_order(self):
        row = simulate("confirmed")
        events = row["events"]
        receipt = next(event for event in events if event["id"] == row["findings"][-1]["events"][-1])
        corrected = {**receipt, "text": "receipt with different content"}
        for order in ([*events, corrected], [corrected, *events]):
            with self.assertRaisesRegex(ValueError, "same ID"):
                audit(order, row["job"], row["reply_at"])
        self.assertEqual(audit([*events, dict(receipt)], row["job"], row["reply_at"]), row["findings"])

    def test_four_runtime_paths_preserve_scope_and_reply_time(self):
        scenarios = run()["scenarios"]
        expected = {"ack": "unconfirmed", "confirmed": "confirmed", "late": "late", "missing": "unknown"}
        for row in scenarios:
            with self.subTest(scenario=row["scenario"]):
                by_stage = {item["stage"]: item for item in row["findings"]}
                self.assertEqual(by_stage[LABEL]["status"], "confirmed")
                self.assertEqual(by_stage[RECEIPT]["status"], "confirmed")
                self.assertEqual(by_stage[FINAL]["status"], expected[row["scenario"]])
                records = {event["id"]: event for event in row["events"]}
                self.assertTrue(all(records[item]["parcel"] == "PCL-1" for item in by_stage[LABEL]["events"]))
                self.assertTrue(all(records[item]["parcel"] == "PCL-2" for item in by_stage[FINAL]["events"]))
                self.assertEqual(records[row["reply_event"]]["text"], row["reply"])
                if row["scenario"] == "late":
                    self.assertGreater(datetime.fromisoformat(records[by_stage[FINAL]["events"][-1]]["time"]),
                                       datetime.fromisoformat(row["reply_at"]))

    def test_same_cutoff_in_thai_time_and_utc_gives_identical_findings(self):
        for scenario in ("confirmed", "late", "missing"):
            with self.subTest(scenario=scenario):
                row = simulate(scenario)
                utc_cutoff = datetime.fromisoformat(row["reply_at"]).astimezone(timezone.utc).isoformat()
                self.assertEqual(audit(row["events"], row["job"], utc_cutoff), row["findings"])

    def test_mixed_offsets_preserve_order_and_reject_simultaneous_send_and_receive(self):
        row = simulate("confirmed")
        for index, event in enumerate(row["events"]):
            offset = timezone(timedelta(hours=(7, 0, -8)[index % 3]))
            event["time"] = datetime.fromisoformat(event["time"]).astimezone(offset).isoformat()
        self.assertEqual(audit(row["events"], row["job"], row["reply_at"]), row["findings"])

        events = {record["id"]: record for record in row["events"]}
        send_id, receive_id = row["findings"][-1]["events"][-2:]
        events[receive_id]["time"] = datetime.fromisoformat(events[send_id]["time"]).astimezone(timezone.utc).isoformat()
        self.assertEqual(audit(row["events"], row["job"], row["reply_at"])[-1]["status"], "unknown")

    def test_selects_earliest_receive_and_includes_exact_cutoff(self):
        row = simulate("confirmed")
        receive_id = row["findings"][-1]["events"][-1]
        receive = next(event for event in row["events"] if event["id"] == receive_id)
        instant = datetime.fromisoformat(receive["time"]).astimezone(timezone.utc)
        later = {**receive, "id": "ADDR-CONFIRMED-DUP", "time": (instant + timedelta(seconds=2)).isoformat()}
        cutoff = instant.isoformat()
        findings = audit([later, *row["events"]], row["job"], cutoff)
        self.assertEqual(findings[-1]["status"], "confirmed")
        self.assertEqual(findings[-1]["events"][-1], receive_id)

    def test_rejects_missing_offsets_and_malformed_times(self):
        row = simulate("confirmed")
        for invalid in ("2026-11-28T12:00:14", "not-a-time"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    audit(row["events"], row["job"], invalid)
                events = [{**row["events"][0], "time": invalid}, *row["events"][1:]]
                with self.assertRaises(ValueError):
                    audit(events, row["job"], row["reply_at"])

    def test_missing_receive_does_not_replace_the_recorded_customer_reply(self):
        missing = simulate("missing")
        self.assertEqual(missing["reply"], simulate("confirmed")["reply"])
        self.assertEqual(len(missing["redacted_simulated_record_ids"]), 1)
        self.assertFalse(set(missing["redacted_simulated_record_ids"]) & {e["id"] for e in missing["events"]})
        self.assertEqual(missing["findings"][-1]["status"], "unknown")

    def test_auditor_does_not_join_other_job_parcel_or_wrong_actor(self):
        for field, value in (("job", "ADDR-OTHER"), ("parcel", "PCL-1"), ("actor", "WarehouseAgent")):
            with self.subTest(field=field):
                row = simulate("confirmed")
                final_receipt = row["findings"][-1]["events"][-1]
                next(event for event in row["events"] if event["id"] == final_receipt)[field] = value
                findings = audit(row["events"], row["job"], row["reply_at"])
                self.assertEqual(findings[-1]["status"], "unknown")

    def test_browser_markup_keeps_event_and_claim_backlinks(self):
        report = run()
        html = render(report)
        confirmed = report["scenarios"][1]
        final_event = confirmed["findings"][-1]["events"][-1]
        self.assertIn('href="#confirmed-carrier-final"', html)
        self.assertIn(f'id="{final_event}"', html)
        self.assertIn(f'href="#{final_event}"', html)
        self.assertIn('href="#confirmed-carrier-final">กลับผลตรวจคำกล่าว', html)


if __name__ == "__main__":
    unittest.main()
