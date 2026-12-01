"""Evaluate a human or external agent proposal against curator-supplied source annotations."""
from datetime import datetime


def _object(obj, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError("Expected a JSON object")
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"Missing fields {sorted(missing)}; unexpected fields {sorted(extra)}")


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected nonempty text")
    return value


def _array(obj, label, allow_empty=False):
    if not isinstance(obj, list) or (not allow_empty and not obj):
        raise ValueError(f"{label} must be a list" + ("" if allow_empty else " with at least one item"))
    return obj


def _instant(raw):
    try:
        parsed = datetime.fromisoformat(_text(raw).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid ISO 8601 timestamp: {raw!r}") from exc
    if parsed.utcoffset() is None:
        raise ValueError("Timestamp must include a UTC offset")
    return parsed


def _unique(result, key, value):
    if key in result:
        raise ValueError(f"Duplicate identifier or field: {key}")
    result[key] = value


def _policy(case):
    policies = {}
    for row in _array(case["policies"], "policies"):
        _object(row, ("id", "label", "field", "source_types", "review_question"))
        for k in ("id", "label", "field", "review_question"):
            _text(row[k])
        for k in _array(row["source_types"], "source_types"):
            _text(k)
        _unique(policies, row["id"], row)
    return policies


def planning_input(case):
    """Return the question and allowed decision labels; excludes documents, answers and sample proposal."""
    policies = _policy(case)
    return {"question": _text(case["question"]), "choices": [
        {"id": row["id"], "label": row["label"]} for row in policies.values()
    ]}


def evaluate_with_agent(case, *, name, propose):
    """Call a user's planner(question_and_choices) -> [{id, phrase}, ...] and check its proposal."""
    selections = propose(planning_input(case))
    return evaluate(case, {"by": "agent", "name": name, "needs": selections})


def _document(raw):
    _object(raw, ("id", "source", "kind", "scope", "visibility", "effective_from", "received_at", "text", "claims"),
            ("effective_until",))
    for key in ("id", "source", "kind", "scope", "text"):
        _text(raw[key])
    if raw["visibility"] not in ("customer", "internal"):
        raise ValueError("visibility must be customer or internal")
    begin = _instant(raw["effective_from"])
    received = _instant(raw["received_at"])
    end = _instant(raw["effective_until"]) if raw.get("effective_until") is not None else None
    if end is not None and end <= begin:
        raise ValueError("effective_until must follow effective_from")
    claims = {}
    source = raw["text"]
    for item in _array(raw["claims"], "claims", allow_empty=True):
        _object(item, ("field", "quote"))
        field, quote = _text(item["field"]), _text(item["quote"])
        start = source.find(quote)
        if start < 0 or source.find(quote, start + 1) >= 0:
            raise ValueError(f"{raw['id']}: each annotated quote must occur exactly once in the source")
        stop = start + len(quote)
        before, after = source[:start], source[stop:]
        separators = ",./٫٬"
        left_fragment = (before[-1:].isdecimal() or before.endswith(("+", "-", "−")) or
                         (len(before) >= 2 and before[-1] in separators and before[-2].isdecimal()))
        right_fragment = (after[:1].isdecimal() or
                          (len(after) >= 2 and after[0] in separators and after[1].isdecimal()))
        if (quote[0].isdecimal() and left_fragment) or (quote[-1].isdecimal() and right_fragment):
            raise ValueError(f"{raw['id']}: quoted number cuts through a digit sequence")
        _unique(claims, field, {"quote": source[start:stop], "start": start, "end": stop})
    return {"raw": raw, "begin": begin, "end": end, "received": received, "claims": claims}


def _reason(doc, policy, scope, as_of, visible_at):
    raw = doc["raw"]
    if doc["received"] > visible_at:
        return "late_receipt"
    if raw["visibility"] != "customer":
        return "internal"
    if raw["scope"] != scope:
        return "other_scope"
    if doc["begin"] > as_of:
        return "future_effect"
    if doc["end"] is not None and as_of >= doc["end"]:
        return "expired"
    if raw["kind"] not in policy["source_types"]:
        return "other_source_type"
    if policy["field"] not in doc["claims"]:
        return "other_fact"
    return "eligible"


def _assess(docs, policy, scope, as_of, visible_at):
    reasons, sources, values = {}, [], set()
    for doc in docs:
        key = doc["raw"]["id"]
        why = _reason(doc, policy, scope, as_of, visible_at)
        reasons[key] = why
        if why == "eligible":
            claim = doc["claims"][policy["field"]]
            sources.append({"document": key, **claim})
            values.add(claim["quote"])
    status = {0: "missing", 1: "supported"}.get(len(values), "conflict")
    return {"status": status, "value": next(iter(values)) if status == "supported" else None,
            "sources": sources, "document_checks": reasons}


def evaluate(case, proposal=None):
    """Return a staff trace. An explicit proposal replaces the embedded example. No external calls."""
    _object(case, ("case_id", "scope", "question", "as_of", "review_at", "policies", "documents"),
            ("proposal", "required_needs", "data_origin"))
    for key in ("case_id", "scope", "question"):
        _text(case[key])
    as_of, review_at = _instant(case["as_of"]), _instant(case["review_at"])
    if review_at < as_of:
        raise ValueError("review_at cannot precede as_of")
    policies = _policy(case)
    origin = case.get("data_origin", "unspecified")
    if origin not in ("unspecified", "synthetic", "operational"):
        raise ValueError("Unknown data_origin")
    required = {}
    for item in _array(case.get("required_needs", []), "required_needs", allow_empty=True):
        _object(item, ("id", "phrase"))
        key, phrase = _text(item["id"]), _text(item["phrase"])
        if key not in policies or phrase not in case["question"]:
            raise ValueError("Required checks must refer to a defined policy and an original customer phrase")
        _unique(required, key, phrase)
    docs = {}
    for raw in _array(case["documents"], "documents", allow_empty=True):
        doc = _document(raw)
        _unique(docs, raw["id"], doc)
    # A later QA snapshot can explain a late arrival without giving it to the customer.
    visible = [d for d in docs.values() if d["received"] <= review_at]
    planned = case.get("proposal") if proposal is None else proposal
    _object(planned, ("by", "name", "needs"))
    if planned["by"] not in ("human", "agent"):
        raise ValueError("by must be human or agent")
    _text(planned["name"])
    needs = []
    seen = set()
    for item in _array(planned["needs"], "needs", allow_empty=True):
        _object(item, ("id", "phrase"))
        key, phrase = item["id"], _text(item["phrase"])
        if phrase not in case["question"]:
            raise ValueError("The proposed phrase must be copied from the customer question")
        if key is not None and (not isinstance(key, str) or key not in policies):
            raise ValueError("Unknown decision id; use null for a decision outside the supplied policies")
        if (key, phrase) in seen or (key is not None and any(k == key for k, _ in seen)):
            raise ValueError("Duplicate proposed decision")
        seen.add((key, phrase))
        if key is None:
            needs.append(_unmapped(phrase))
            continue
        policy = policies[key]
        needs.append({"id": key, "phrase": phrase, "label": policy["label"], "review_question": policy["review_question"],
                      "at_answer": _assess(visible, policy, case["scope"], as_of, as_of),
                      "retrospective": _assess(visible, policy, case["scope"], as_of, review_at)})
    for key, phrase in required.items():
        if any(ident == key for ident, _ in seen):
            continue
        policy = policies[key]
        needs.append({"id": key, "phrase": phrase, "label": policy["label"], "review_question": policy["review_question"],
                      "at_answer": {"status": "omitted", "value": None, "sources": [], "document_checks": {}},
                      "retrospective": _assess(visible, policy, case["scope"], as_of, review_at)})
    if not needs:
        needs.append(_unmapped(case["question"]))
    return {"case_id": case["case_id"], "scope": case["scope"], "question": case["question"], "as_of": case["as_of"],
            "data_origin": origin, "required_needs": list(required),
            "review_at": case["review_at"], "proposed_by": {"by": planned["by"], "name": planned["name"]},
            "needs": needs, "documents": [doc["raw"] for doc in visible]}


def _unmapped(phrase):
    result = {"status": "unmapped", "value": None, "sources": [], "document_checks": {}}
    return {"id": None, "label": "ประเด็นที่ยังระบุไม่ได้", "phrase": phrase,
            "review_question": "ลูกค้าต้องการตัดสินใจเรื่องใด และหลักฐานประเภทใดตอบเรื่องนั้นได้?",
            "at_answer": result.copy(), "retrospective": result.copy()}
