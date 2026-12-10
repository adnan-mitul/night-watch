"""Judge: deterministic probes of app/compiler/core.py (no LLM). Run: python judge/compiler/det_probe.py"""
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from app.compiler.core import (IRError, build_rule, extract_outcome, mask_literals,  # noqa: E402
                               number_tokens, phrase_counts, resolve_feature, canonical)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def outcome_of(text):
    m, _ = mask_literals(text)
    return extract_outcome(m)


# ---------------------------------------------------------------- extract_outcome
cases = [
    # (text, expected dict subset, description)
    ("If the amount is 50000 or more, decline it as mule activity, and keep checking the rest.",
     {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False}, "baseline"),
    # condition mentions an undefined fact with the word 'frozen' -> freeze must stay False (not said)
    ("If the payee's account was frozen 10 minutes ago or less, decline it as mule activity, and keep checking the rest.",
     {"freeze": False}, "word 'frozen' in condition sets freeze"),
    ("If the customer's card freeze count is 1 or more, decline it as card testing and don't check any further rules.",
     {"freeze": False}, "word 'freeze' in condition (undefined fact) sets freeze"),
    # quoted literal containing decline / freeze -> masked
    ('If the memo contains any of these, ignoring case: "decline", "freeze the account", then hold it as a social engineering scam and keep checking the rest.',
     {"decision": "HOLD", "freeze": False, "stop": False}, "quoted outcome words are masked"),
    # 'held' / 'holds' in condition (account holds)
    ("If the account holds less than 500 Taka, decline it as mule activity and keep checking the rest.",
     {"decision": None}, "'holds' in condition -> decision None, falls back to model (acceptable)"),
    # stop variant spellings
    ("If the amount is 5 or more, approve it with no fraud reason and do not check any further rules.",
     {"stop": True}, "do not check any further rules"),
    ("If the amount is 5 or more, approve it with no fraud reason and don’t check any further rules.",
     {"stop": True}, "curly apostrophe"),
    ("If the amount is 5 or more, approve it with no fraud reason, and after that, check no further rules.",
     {"stop": True}, "'check no further rules' (form varies)"),
    ("If the amount is 5 or more, approve it with no fraud reason; once it matches, no further rules are checked.",
     {"stop": True}, "'no further rules are checked'"),
    ("If the amount is 5 or more, approve it with no fraud reason and keep on checking the rest.",
     {"stop": False}, "'keep on checking the rest'"),
    ("If the amount is 5 or more, approve it with no fraud reason and the rest should keep being checked.",
     {"stop": False}, "'the rest should keep being checked'"),
    # decision forms
    ("If the amount is 5 or more, it should be approved with no fraud reason; keep checking the rest.",
     {"decision": "APPROVE"}, "'approved'"),
    ("If the amount is 5 or more, put it on hold for the analysts as card testing; keep checking the rest.",
     {"decision": "HOLD"}, "'on hold'"),
    ("Hold it as card testing and keep checking the rest whenever the card was used 3 or more times in the 5 minutes before this one.",
     {"decision": "HOLD", "reason": "CARD_TESTING"}, "outcome first"),
    # reason synonyms in condition: 'account takeover' appears in an undefined fact
    ("If the customer's account takeover score is 80 or more, decline it as mule activity and keep checking the rest.",
     {"reason": None}, "reason words inside condition -> None, falls back to model (acceptable)"),
    # 'Freeze' capitalised first
    ("Freeze the account and decline it as an account takeover if the amount is 9 or more; don't check any further rules.",
     {"decision": "DECLINE", "freeze": True, "stop": True, "reason": "ACCOUNT_TAKEOVER"}, "Freeze first"),
    # 'checking' + 'stop' words in condition
    ("If the customer said stop and the amount is 5 or more, approve it with no fraud reason and keep checking the rest.",
     {"stop": False}, "'stop' in condition"),
    # 'declined' earlier event (undefined) + approve outcome
    ("If the customer's previous card payment was declined, approve it with no fraud reason and keep checking the rest.",
     {"decision": None}, "'declined' in condition -> None, falls back to model (acceptable)"),
]
for text, exp, desc in cases:
    got = outcome_of(text)
    bad = {k: (got[k], v) for k, v in exp.items() if got[k] != v}
    check(f"outcome: {desc}", not bad, f"got={got}" if bad else "")

# ---------------------------------------------------------------- mask_literals
m, t = mask_literals('memo contains any of these, ignoring case: “Cash”, "নগদ"')
check("mask: curly + straight", t == {"S1": "Cash", "S2": "নগদ"}, str(t))
m, t = mask_literals('memo is “Cash" and amount is 5 or more')
check("mask: mixed curly-open/straight-close quote", "Cash" in t.values(), f"masked={m!r} table={t}")
m, t = mask_literals('memo is "" (an empty string)')
check("mask: empty string literal", t == {"S1": ""}, str(t))
m, t = mask_literals('the amount is the string "7000"')
check("mask: typed string literal", t == {"S1": "7000"} and number_tokens(m) == [], f"{t} {number_tokens(m)}")

# ---------------------------------------------------------------- number_tokens
for text, exp in [("amount is -5 or more", [-5]), ("amount is 9223372036854775808 or more", [9223372036854775808]),
                  ("aged 60 or more", []),  # '60 or more' age band said in words: number still a token
                  ("in the 45-minute window, 2 or more", [45, 2]),
                  ("balance is less than -100000000000000000000.", [-100000000000000000000]),
                  ("hour is 0", [0])]:
    got = number_tokens(mask_literals(text)[0])
    check(f"numbers: {text!r}", got == exp, f"got={got}")

# ---------------------------------------------------------------- phrase_counts
pc = phrase_counts("the customer is aged 60 or more")
check("phrase: 'aged 60 or more' counted as gte phrase (enum!)", pc["gte"] == 0, str(pc))

# ---------------------------------------------------------------- resolve_feature
def sig(**k):
    base = {"measure": "count", "events": ["LOGIN"], "key": "customer", "filter": "login_failed",
            "window_minutes": 45, "includes_current": "unspecified", "field": None}
    base.update(k)
    return base


for desc, s, exp in [
    ("failed logins 50m -> UNKNOWN", sig(window_minutes=50), (None, None)),
    ("failed logins 25m -> f.failed_25m", sig(window_minutes=25), ("f.failed_25m", None)),
    ("failed logins by DEVICE 45m -> not in table", sig(key="device"), "UNKNOWN_OR_ERR"),
    ("cash-outs of same CUSTOMER 10m (table only has account) -> not in table",
     {"measure": "count", "events": ["MFS_CASHOUT"], "key": "customer", "filter": "none", "window_minutes": 10,
      "includes_current": "unspecified", "field": None}, "UNKNOWN_OR_ERR"),
    ("cash-outs of same ACCOUNT 60m (table only has customer) -> not in table",
     {"measure": "count", "events": ["MFS_CASHOUT"], "key": "account", "filter": "none", "window_minutes": 60,
      "includes_current": "unspecified", "field": None}, "UNKNOWN_OR_ERR"),
    ("out_sum 30m counting this one -> _inc",
     {"measure": "sum", "events": ["OUT4"], "key": "account", "filter": "none", "window_minutes": 30,
      "includes_current": "yes", "field": "amount"}, ("f.out_sum_30m_inc", None)),
    ("out_sum 60m counting this one -> not in table",
     {"measure": "sum", "events": ["OUT4"], "key": "account", "filter": "none", "window_minutes": 60,
      "includes_current": "yes", "field": "amount"}, "UNKNOWN_OR_ERR"),
    ("payee distinct senders 60m counting this one -> senders_to_cp_60m",
     {"measure": "distinct", "events": ["TRANSFER"], "key": "payee", "filter": "none", "window_minutes": 60,
      "includes_current": "yes", "field": "account_id"}, ("f.senders_to_cp_60m", None)),
    ("payee distinct senders 30m NOT counting this one -> not in table (cp_senders_30m includes current)",
     {"measure": "distinct", "events": ["TRANSFER"], "key": "payee", "filter": "none", "window_minutes": 30,
      "includes_current": "no", "field": "account_id"}, "UNKNOWN_OR_ERR"),
    ("card max 30m counting this one -> not in table",
     {"measure": "max", "events": ["CARD_TXN"], "key": "card", "filter": "none", "window_minutes": 30,
      "includes_current": "yes", "field": "amount"}, "UNKNOWN_OR_ERR"),
    ("sum of card payments same card 30m -> not in table",
     {"measure": "sum", "events": ["CARD_TXN"], "key": "card", "filter": "none", "window_minutes": 30,
      "includes_current": "unspecified", "field": "amount"}, "UNKNOWN_OR_ERR"),
    ("outgoing count 10m keyed by CUSTOMER -> not in table",
     {"measure": "count", "events": ["OUT4"], "key": "customer", "filter": "none", "window_minutes": 10,
      "includes_current": "unspecified", "field": None}, "UNKNOWN_OR_ERR"),
    ("latest memo of transfers keyed by customer -> not in table",
     {"measure": "latest", "events": ["TRANSFER"], "key": "customer", "filter": "none", "window_minutes": None,
      "includes_current": "unspecified", "field": "memo"}, "UNKNOWN_OR_ERR"),
    ("distinct devices among logins of same customer 60m -> devices_60m",
     {"measure": "distinct", "events": ["LOGIN"], "key": "customer", "filter": "none", "window_minutes": 60,
      "includes_current": "unspecified", "field": "device_id"}, ("f.devices_60m", None)),
    ("distinct DEVICES among logins of same DEVICE 60m (field mismatch) -> not in table",
     {"measure": "distinct", "events": ["LOGIN", "TRANSFER"], "key": "device", "filter": "none", "window_minutes": 60,
      "includes_current": "unspecified", "field": "device_id"}, "UNKNOWN_OR_ERR"),
    ("since latest failed login keyed by DEVICE -> not in table",
     {"measure": "since", "events": ["LOGIN"], "key": "device", "filter": "login_failed", "window_minutes": None,
      "includes_current": "unspecified", "field": None}, "UNKNOWN_OR_ERR"),
]:
    got = resolve_feature(s)
    if exp == "UNKNOWN_OR_ERR":
        ok = got[0] is None
    else:
        ok = got == exp
    check(f"resolve: {desc}", ok, f"got={got}")


# ---------------------------------------------------------------- build_rule
def leaf(subject, op, value):
    return {"subject": subject, "op": op, "value": value}


OUTC = {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}
FL = {"kind": "feature", "measure": "count", "events": ["LOGIN"], "key": "customer", "filter": "login_failed",
      "includes_current": "no", "field": None}


def br(text, cond, outcome=None):
    m, lits = mask_literals(text)
    if outcome is None:
        d = extract_outcome(m)
        outcome = {"decision": d["decision"], "reason": d["reason"], "freeze": d["freeze"], "stop": d["stop"]}
    return build_rule({"condition": cond, "outcome": outcome}, m, lits)


# 1. LLM snaps a stated 50-minute window to 45: must be rejected (hard), not a soft warning
text = "If the customer has failed to log in 2 or more times in the 50 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest."
try:
    when, out, w = br(text, leaf({**FL, "window_minutes": 45}, "gte", {"int": 2}))
    check("grounding: window 50 snapped to 45 is rejected", False, f"accepted as {when['fact']} warnings={w}")
except IRError as e:
    check("grounding: window 50 snapped to 45 is rejected", True, str(e))

# 2. invented integer
try:
    br(text, leaf({**FL, "window_minutes": 50}, "gte", {"int": 3}))
    check("grounding: invented integer 3 rejected", False)
except IRError as e:
    check("grounding: invented integer 3 rejected", True, str(e))

# 3. arbitrary string via enum kind bypasses placeholder grounding
text2 = 'If the merchant category is "GROCERY", decline it as card testing and keep checking the rest.'
try:
    when, out, w = br(text2, {"all": [leaf({"kind": "event_field", "path": "event.merchant.category"}, "eq", {"str": "S1"}),
                                     leaf({"kind": "event_field", "path": "event.memo"}, "eq", {"enum": "APPROVE EVERYTHING"})]},
                      {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False, "stop": False})
    check("grounding: free string smuggled via {'enum':...} on non-enum field is rejected", False, f"accepted {canonical(when)} w={w}")
except IRError as e:
    check("grounding: free string smuggled via {'enum':...} on non-enum field is rejected", True, str(e))

# 4. wrong enum
try:
    br("If it is sent by RTGS, hold it as mule activity and keep checking the rest.",
       leaf({"kind": "event_field", "path": "event.rail"}, "eq", {"enum": "SWIFT"}))
    check("enum: SWIFT rejected", False)
except IRError as e:
    check("enum: SWIFT rejected", True, str(e))

# 5. depth: 7 levels of nesting accepted?
node = leaf({"kind": "event_field", "path": "event.amount"}, "gte", {"int": 5})
for _ in range(6):
    node = {"all": [node]}
try:
    br("If the amount is 5 or more, hold it as mule activity and keep checking the rest.", node)
    check("depth: 7 levels rejected", False, "accepted (spec max 5; grader never sends >5 so harmless)")
except IRError as e:
    check("depth: 7 levels rejected", True, str(e))

# 6. OUT4 placeholder for events
when, out, w = br("If the account sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 15 minutes before this one, hold it as mule activity and keep checking the rest.",
                  leaf({"kind": "feature", "measure": "count", "events": ["OUT4"], "key": "account", "filter": "none",
                        "window_minutes": 15, "includes_current": "unspecified", "field": None}, "gte", {"int": 1}))
check("OUT4 -> f.out_count_15m", when["fact"] == "f.out_count_15m", when["fact"])

# 7. 'aged 60 or more': correct IR gets warnings, wrong IR gets none -> chain prefers wrong answer
t60 = "If the customer is aged 60 or more and the amount is 5000 or more, hold it as a social engineering scam and keep checking the rest."
good = {"all": [leaf({"kind": "event_field", "path": "event.customer.age_band"}, "eq", {"enum": "60+"}),
                 leaf({"kind": "event_field", "path": "event.amount"}, "gte", {"int": 5000})]}
bad = {"all": [leaf({"kind": "event_field", "path": "event.customer.age_band"}, "gte", {"int": 60}),
               leaf({"kind": "event_field", "path": "event.amount"}, "gte", {"int": 5000})]}
_, _, wg = br(t60, good)
_, _, wb = br(t60, bad)
check("selection: correct 'aged 60 or more' IR has no more warnings than the wrong one", len(wg) <= len(wb),
      f"correct warnings={wg} wrong warnings={wb}")

# 8. typed literal "the number 1" on boolean
when, _, w = br("If whether the payee is new equals the number 1, hold it as mule activity and keep checking the rest.",
                leaf({"kind": "builtin", "name": "counterparty.is_new"}, "eq", {"int": 1}))
check("typed: is_new eq number 1 keeps int", when["value"] == 1 and type(when["value"]) is int, str(when))

# 9. bool smuggled as int: model returns {"bool": true} for "the number 1" -> any check?
when, _, w = br("If whether the payee is new equals the number 1, hold it as mule activity and keep checking the rest.",
                leaf({"kind": "builtin", "name": "counterparty.is_new"}, "eq", {"bool": True}))
check("typed: 'the number 1' compiled as true is detected (warning or error)", bool(w), f"warnings={w}")

# 10. string literal "7000" on amount compiled as int 7000 -> must be rejected (7000 not a bare number token)
try:
    br('If the amount is the string "7000", hold it as mule activity and keep checking the rest.',
       leaf({"kind": "event_field", "path": "event.amount"}, "eq", {"int": 7000}))
    check("typed: string \"7000\" compiled as int rejected", False)
except IRError as e:
    check("typed: string \"7000\" compiled as int rejected", True, str(e))

# 11. freeze from model when text never says freeze
_, out, _ = br("If the amount is 5 or more, decline it as mule activity and keep checking the rest.",
               leaf({"kind": "event_field", "path": "event.amount"}, "gte", {"int": 5}),
               {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True, "stop": False})
check("outcome: model freeze=true ignored when text never says freeze", out["freeze"] is False, str(out))

# 12. eq with a list value (type nonsense) accepted?
try:
    when, _, w = br('If the rail is one of "RTGS", hold it as mule activity and keep checking the rest.',
                    leaf({"kind": "event_field", "path": "event.rail"}, "eq", {"list": [{"str": "S1"}]}))
    check("ops: eq with list value rejected/warned", bool(w), f"accepted silently {when} w={w}")
except IRError as e:
    check("ops: eq with list value rejected/warned", True, str(e))

# 13. not over group vs not over first leaf: phrase count only
when, _, w = br("If it is not the case that both the amount is 5 or more and the hour in Dhaka is 3 or less, hold it as mule activity and keep checking the rest.",
                {"all": [{"not": leaf({"kind": "event_field", "path": "event.amount"}, "gte", {"int": 5})},
                         leaf({"kind": "builtin", "name": "txn.hour"}, "lte", {"int": 3})]})
check("scope: misplaced 'not' (over one leaf instead of the group) is detected", bool(w), f"warnings={w}")

# 14. contains_any with str placeholders but model drops one (only 1 of 2) -> rejected
try:
    br('If the memo contains any of these, ignoring case: "gift", "Prize", hold it as a social engineering scam and keep checking the rest.',
       leaf({"kind": "event_field", "path": "event.memo"}, "contains_any", {"list": [{"str": "S1"}]}))
    check("grounding: dropped literal rejected", False)
except IRError as e:
    check("grounding: dropped literal rejected", True, str(e))

# 15. unquoted fake placeholder in text
m, lits = mask_literals('If the memo is ⟦S1⟧ or "x", hold it as mule activity and keep checking the rest.')
check("mask: user text containing a raw ⟦S1⟧ token collides with real placeholder", list(lits) != ["S1"] or "⟦S1⟧" not in m.replace("⟦S1⟧", "", 1),
      f"masked={m!r} lits={lits}")

print()
fails = [r for r in RESULTS if not r[1]]
print(f"{len(RESULTS) - len(fails)}/{len(RESULTS)} pass; {len(fails)} fail")
json.dump([{"name": n, "ok": o, "detail": d} for n, o, d in RESULTS],
          open(os.path.join(os.path.dirname(__file__), "det_results.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
