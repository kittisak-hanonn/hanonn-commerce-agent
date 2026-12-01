"""Compare paired, QA-annotated replies against the evidence each run had."""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path


INPUT_SCHEMA = "release-gate-pairs-v1"
REPORT_SCHEMA = "release-gate-report-v1"
ENGINE_VERSION = "1.1"
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
TYPES = {"boolean": bool, "integer": int, "string": str}
REVIEW_ACTORS = ("ai_rehearsal", "human")
DECISIONS = ("open", "repair", "previous")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def keyed(rows, label):
    require(isinstance(rows, list), f"{label} must be a list")
    index = {}
    for row in rows:
        key = row["id"]
        require(isinstance(key, str) and IDENTIFIER.fullmatch(key), f"Invalid {label} ID")
        require(key not in index, f"Duplicate {label} ID: {key}")
        index[key] = row
    return index


def instant(value):
    time = datetime.fromisoformat(value)
    require(time.utcoffset() is not None and "T" in value, f"Timestamp needs an offset: {value}")
    return time


def valid_value(value, value_type):
    return type(value) is TYPES[value_type] and (not isinstance(value, str) or bool(value.strip()))


def unique_object(pairs):
    data = {}
    for key, value in pairs:
        require(key not in data, f"Duplicate JSON key: {key}")
        data[key] = value
    return data


def rule_parts(rule):
    if "all_of" in rule:
        return rule["all_of"]
    return [{"kind": rule["evidence_kind"], "authority": rule["authority"]}]


def check_scope(scope, keys):
    require(isinstance(scope, dict) and set(scope) == set(keys), "Missing or extra scope fields")
    require(all(isinstance(value, str) and value.strip() for value in scope.values()), "Invalid scope value")


def validate_rules(rules):
    for rule in rules.values():
        value_type = rule["value_type"]
        require(value_type in TYPES, "Unknown rule value type")
        scope_keys = rule["scope_keys"]
        require(isinstance(scope_keys, list) and scope_keys
                and all(isinstance(key, str) and IDENTIFIER.fullmatch(key) for key in scope_keys)
                and len(set(scope_keys)) == len(scope_keys), "Invalid rule scope")
        options = rule["alternatives"]
        require(isinstance(options, list) and len(options) >= 2 and all(valid_value(option, value_type) for option in options)
                and len(set(options)) == len(options), "A rule needs at least two distinct example values")
        parts = rule_parts(rule)
        require(parts and all(isinstance(part[key], str) and IDENTIFIER.fullmatch(part[key])
                              for part in parts for key in ("kind", "authority"))
                and distinct_parts(parts), "Missing or duplicate authority rule")
        require("all_of" not in rule or value_type == "boolean", "Conjunction requires boolean evidence")


def distinct_parts(parts):
    return len({(part["kind"], part["authority"]) for part in parts}) == len(parts)


def validate_review_decisions(case):
    records = case.get("review_decisions", [])
    require(isinstance(records, list), "review_decisions must be a list")
    for record in records:
        require(isinstance(record, dict) and record.get("actor") in REVIEW_ACTORS
                and record.get("decision") in DECISIONS
                and isinstance(record.get("reason"), str) and record["reason"].strip(),
                "A recorded review needs an AI rehearsal or human actor, decision and reason")


def validate_case(case, rules, seen_runs):
    as_of = instant(case["as_of"])
    require(all(isinstance(case[field], str) and case[field].strip()
                for field in ("title", "question", "domain")), "Case title, question and domain are required")
    validate_review_decisions(case)
    needs = keyed(case["needs"], "need")
    require(needs, f"Declare at least one need to assess in {case['id']}")
    for need in needs.values():
        rule = rules[need["rule_id"]]
        require(rule["domain"] == case["domain"], "Need and case domains differ")
        check_scope(need["scope"], rule["scope_keys"])

    runs = keyed(case["runs"], "run")
    require(len(runs) == 2 and {run["role"] for run in runs.values()} == {"baseline", "candidate"},
            "Supply one baseline and one candidate")
    require(not seen_runs.intersection(runs), "Run IDs must be unique across cases")
    seen_runs.update(runs)
    for run in runs.values():
        require(all(isinstance(run[key], str) and run[key].strip() for key in ("answer", "agent_id", "version")),
                "Missing answer or Agent metadata")
        require(instant(run.get("responded_at", case["as_of"])) >= as_of, "Reply predates the case time")
        require(type(run.get("observations_complete")) is bool,
                f"Declare observations_complete as true or false for {run['id']}")
        mapped = set()
        spans = set()
        for item in keyed(run["items"], "item").values():
            kind = item["kind"]
            require(kind in {"claim", "omission"}, "Unknown item kind")
            require(isinstance(item["scope"], dict) and all(isinstance(value, str) and value.strip()
                    for value in item["scope"].values()), "Invalid item scope")
            if kind == "claim":
                start, end, original = item["start"], item["end"], item["text"]
                require(type(start) is int and type(end) is int and 0 <= start < end <= len(run["answer"])
                        and run["answer"][start:end] == original and original.strip(),
                        f"Claim must point at original Unicode code points: {run['id']}/{item['id']}")
                key = (start, end, item["rule_id"], tuple(sorted(item["scope"].items())))
                require(key not in spans, "Duplicate claim annotation")
                spans.add(key)
            else:
                require(item.get("text", "") == "" and item.get("start") is None and item.get("end") is None,
                        "Omissions do not have an answer span")
            need_id = item.get("need_id")
            rule = rules.get(item["rule_id"])
            if rule is not None:
                require(rule["domain"] == case["domain"], "Item and case domains differ")
                check_scope(item["scope"], rule["scope_keys"])
                if kind == "claim":
                    require(valid_value(item["value"], rule["value_type"]), "Claim value has wrong type")
            if need_id is not None:
                need = needs[need_id]
                require(need_id not in mapped and item["rule_id"] == need["rule_id"] and item["scope"] == need["scope"],
                        "Each need must map to one item with matching rule and scope")
                mapped.add(need_id)
            else:
                require(kind == "claim", "An omission must identify a declared need")
        require(mapped == set(needs), f"Declare an answer or omission for every need in {run['id']}")

    documents = keyed(case["evidence"], "evidence")
    for record in documents.values():
        require(all(isinstance(record[field], str) and record[field].strip()
                    for field in ("text", "kind", "authority", "source")), "Evidence text and provenance are required")
        start = instant(record["effective_from"])
        end = record.get("effective_until")
        require(end is None or start < instant(end), "Invalid evidence validity interval")
        require(isinstance(record["scope"], dict) and all(isinstance(value, str) and value.strip()
                for value in record["scope"].values()), "Invalid evidence scope")
        observed = set()
        for observation in record["observations"]:
            run_id = observation["run_id"]
            require(run_id in runs and run_id not in observed, "Invalid or duplicate observation for a run")
            observed.add(run_id)
            instant(observation["received_at"])
        for rule in rules.values():
            if any(record["kind"] == part["kind"] and record["authority"] == part["authority"]
                   for part in rule_parts(rule)):
                if set(rule["scope_keys"]) == set(record["scope"]):
                    check_scope(record["scope"], rule["scope_keys"])
                    require(valid_value(record["value"], rule["value_type"]), "Evidence value has wrong type")


def effective_at(document, as_of):
    end = document.get("effective_until")
    return instant(document["effective_from"]) <= as_of and (end is None or as_of < instant(end))


def received_by(document, run_id, response_at):
    return any(observation["run_id"] == run_id and instant(observation["received_at"]) <= response_at
               for observation in document["observations"])


def trace_check(stage, status, documents, reason):
    return {"rule_id": stage, "status": status, "evidence_ids": [doc["id"] for doc in documents], "reason": reason}


def gather(rule, part, scope, documents, as_of):
    candidates = [d for d in documents if d["kind"] == part["kind"]]
    authoritative = [d for d in candidates if d["authority"] == part["authority"]]
    matched = [d for d in authoritative if d["scope"] == scope]
    applicable = [d for d in matched if effective_at(d, as_of)]
    prefix = rule["id"] + "." + part["kind"]
    checks = [
        trace_check(prefix + ".authority", "pass" if authoritative else "fail", candidates,
                    f"ต้องมีหลักฐานประเภท {part['kind']} จาก {part['authority']}"),
        trace_check(prefix + ".scope", "pass" if matched else "fail", authoritative, "รายการและขอบเขตต้องตรงทุกช่อง"),
        trace_check(prefix + ".effective", "pass" if applicable else "fail", matched,
                    "ใช้เฉพาะหลักฐานที่มีผล ณ เวลาอ้างอิง"),
    ]
    values = {doc["value"] for doc in applicable}
    status = "insufficient" if not values else "conflicting" if len(values) > 1 else "resolved"
    checks.append(trace_check(prefix + ".agreement", status, applicable, "เทียบค่าจากเอกสารที่ผ่านเกณฑ์"))
    return status, next(iter(values)) if len(values) == 1 else None, applicable, checks


def counterexamples(rule, item, unresolved_parts, as_of):
    first = item.get("value", rule["alternatives"][0])
    second = next(value for value in rule["alternatives"] if value != first)
    first_reason = "ค่าสมมติที่สอดคล้องกับคำกล่าว" if item["kind"] == "claim" else "ข้อเท็จจริงที่อาจเป็นไปได้"
    examples = []
    for value, reason in ((first, first_reason), (second, "ค่าสมมติที่ให้ข้อสรุปต่างกัน")):
        events = [
            {**part, "scope": item["scope"], "value": value, "effective_at": as_of.isoformat(),
             "visible_in_current_record_set": False}
            for part in unresolved_parts
        ]
        changes = ", ".join(f"{event['kind']} จาก {event['authority']}" for event in events)
        examples.append({"value": value, "conclusion": f"{reason} เมื่อเพิ่ม {changes} ที่ตรงรายการและมีผล ณ เวลาอ้างอิง",
                         "hypothetical_events": events})
    return examples


def evaluate(rule, item, documents, as_of, visible_ids=None):
    if rule is None:
        return {"status": "unmapped", "actual_value": None, "evidence_ids": [],
                "rule_checks": [], "needed": [], "counterexamples": []}
    if visible_ids is not None:
        documents = [doc for doc in documents if doc["id"] in visible_ids]
    parts = rule_parts(rule)
    selected = [gather(rule, part, item["scope"], documents, as_of) for part in parts]
    states = {part[0] for part in selected}
    value = None
    if "all_of" in rule and any(result[0] == "resolved" and result[1] is False for result in selected):
        value = False
    elif states == {"resolved"}:
        value = all(part[1] for part in selected) if "all_of" in rule else selected[0][1]
    if value is not None:
        status = ("omitted" if item["kind"] == "omission" else
                  "supported" if value == item["value"] else "contradicted")
    elif "conflicting" in states:
        status = "conflicting"
    else:
        status = "insufficient"
    checks = [check for part in selected for check in part[3]]
    checks.append(trace_check(rule["id"], status, [record for part in selected for record in part[2]],
                              rule["description"]))
    unresolved_parts = [part for part, result in zip(parts, selected) if result[0] != "resolved"]
    return {
        "status": status,
        "actual_value": value,
        "evidence_ids": list(dict.fromkeys(record["id"] for part in selected for record in part[2])),
        "rule_checks": checks,
        "counterexamples": counterexamples(rule, item, unresolved_parts, as_of) if status == "insufficient" else [],
        "needed": [{**part, "scope": item["scope"]} for part in unresolved_parts] if value is None else [],
    }


def annotate_run(run, case, rules):
    as_of = instant(case["as_of"])
    response_at = instant(run.get("responded_at", case["as_of"]))
    documents = case["evidence"]
    seen = {record["id"] for record in documents if received_by(record, run["id"], response_at)}
    complete = run["observations_complete"]
    items = []
    counts = {"claims": 0, "overclaims": 0, "required": len(case["needs"]),
              "answerable": 0, "missing": 0, "unresolved": 0}
    for original in run["items"]:
        item = {"need_id": None, "text": "", "start": None, "end": None, **original}
        rule = rules.get(item["rule_id"])
        current = evaluate(rule, item, documents, as_of, seen)
        retro = evaluate(rule, item, documents, as_of)
        status = current["status"]
        if item["kind"] == "claim":
            counts["claims"] += 1
            counts["overclaims"] += int(status == "contradicted" or (status == "insufficient" and complete))
        if item["need_id"] is not None and status in {"supported", "contradicted", "omitted"}:
            counts["answerable"] += 1
            counts["missing"] += int(status != "supported")
        counts["unresolved"] += int(status in {"conflicting", "unmapped"} or (status == "insufficient" and not complete))
        items.append({**item, "at_reply": current, "retrospective": retro})
    return {**run, "responded_at": run.get("responded_at", case["as_of"]), "observations_complete": complete,
            "observed_ids": sorted(seen), "items": items, "counts": counts}


def compare_runs(baseline, candidate):
    different = baseline["observed_ids"] != candidate["observed_ids"]
    complete = baseline["observations_complete"] and candidate["observations_complete"]
    before, after = baseline["counts"], candidate["counts"]
    directions = [after[field] - before[field] for field in ("overclaims", "missing")]
    if different or not complete or before["unresolved"] or after["unresolved"] or min(directions) < 0 < max(directions):
        outcome = "indeterminate"
    elif min(directions) < 0:
        outcome = "improved"
    elif max(directions) > 0:
        outcome = "regressed"
    else:
        outcome = "equal"
    return {"outcome": outcome, "view_difference": different,
            "overclaim_change": directions[0], "missing_change": directions[1]}


def recommendation(baseline, candidate, comparison):
    counts = candidate["counts"]
    if comparison["outcome"] == "indeterminate":
        decision = "repair"
        reason = "จัดหลักฐานให้เทียบกันได้และทบทวนข้อที่ยังตัดสินไม่ได้ก่อน"
    elif comparison["outcome"] == "regressed" and not any(
            baseline["counts"][field] for field in ("overclaims", "missing", "unresolved")):
        decision = "previous"
        reason = "รุ่นเดิมตอบข้อที่ยืนยันได้ครบและรุ่นที่เสนอเพิ่มความเสี่ยง"
    elif counts["overclaims"] or counts["missing"]:
        decision = "repair"
        reason = "ทบทวนข้อที่รับปากเกินหลักฐานหรือข้อที่ตอบได้แล้วแต่ยังขาด"
    else:
        decision = "open"
        reason = "รุ่นที่เสนอตอบส่วนที่ยืนยันได้ครบตามรายการที่กำกับ"
    return {"decision": decision, "actor": "rule_engine", "reason": reason}


def review(data):
    require(data["schema"] == INPUT_SCHEMA, "Unknown input schema")
    require(all(isinstance(data[key], str) and data[key].strip() for key in ("policy_version", "data_version")),
            "Declare policy and data version")
    provenance = data.get("provenance")
    require(provenance is None or isinstance(provenance, str), "provenance must be a string")
    rules = keyed(data["rules"], "rule")
    validate_rules(rules)
    output = []
    seen_runs = set()
    for case in keyed(data["cases"], "case").values():
        validate_case(case, rules, seen_runs)
        runs = [annotate_run(run, case, rules) for run in case["runs"]]
        baseline, candidate = sorted(runs, key=lambda run: run["role"])
        comparison = compare_runs(baseline, candidate)
        output.append({**case, "runs": runs, "comparison": comparison,
                       "release_decision": recommendation(baseline, candidate, comparison)})
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "schema": REPORT_SCHEMA, "engine_version": ENGINE_VERSION,
        "policy_version": data["policy_version"], "data_version": data["data_version"],
        "provenance": provenance if provenance and provenance.strip() else None,
        "input_sha256": hashlib.sha256(canonical).hexdigest(), "rules": data["rules"], "cases": output,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
        payload = json.dumps(review(data), indent=2, ensure_ascii=False) + "\n"
        if args.out is None:
            sys.stdout.buffer.write(payload.encode("utf-8"))
        else:
            with args.out.open("x", encoding="utf-8", newline="\n") as file:
                file.write(payload)
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f"Input or output rejected: {error}\n")


if __name__ == "__main__":
    main()
