"""Deterministic compiler parts (no LLM)."""
import pytest

from app.compiler.core import IRError, build_rule, extract_outcome, mask_literals, resolve_feature
from app.registry import FEATURES

N0_R3 = ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM "
         "was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.")


def feat(**kw):
    base = {"kind": "feature", "keyword_guess": None, "measure": "count", "events": ["LOGIN"], "key": "customer",
            "filter": "login_failed", "window_minutes": 45, "includes_current": "unspecified", "field": None}
    base.update(kw)
    return base


def test_registry_unique_signatures():
    assert len(FEATURES) == 49
    sigs = [f.signature() for f in FEATURES]
    assert len(set(sigs)) == len(sigs)


def test_resolve_known_and_unknown_window():
    assert resolve_feature(feat()) == ("f.failed_logins_45m", None)
    assert resolve_feature(feat(window_minutes=25)) == ("f.failed_25m", None)
    assert resolve_feature(feat(window_minutes=50)) == (None, None)  # not in table -> UNKNOWN
    sum30 = {"measure": "sum", "events": ["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"], "key": "account",
             "filter": "none", "window_minutes": 30, "field": "amount"}
    assert resolve_feature(dict(sum30, includes_current="unspecified"))[0] == "f.out_sum_30m"
    assert resolve_feature(dict(sum30, includes_current="yes"))[0] == "f.out_sum_30m_inc"
    s15 = {"measure": "distinct", "events": ["TRANSFER"], "key": "payee", "filter": "none", "window_minutes": 15,
           "field": "account_id", "includes_current": "unspecified"}
    assert resolve_feature(s15)[0] == "f.senders_15m"
    p60 = dict(s15, window_minutes=60)
    assert resolve_feature(p60)[0] == "f.payers_60m"
    assert resolve_feature(dict(p60, includes_current="yes"))[0] == "f.senders_to_cp_60m"


def test_outcome_extraction():
    m, _ = mask_literals(N0_R3)
    assert extract_outcome(m) == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}
    o = extract_outcome("Decline it as an account takeover and freeze the account when x. Once that matches, "
                        "don't check any further rules.")
    assert o == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}


def test_build_rule_night0():
    masked, lit = mask_literals(N0_R3)
    ir = {"condition": {"all": [
        {"subject": feat(), "op": "gte", "value": {"int": 2}, "evidence": ""},
        {"subject": feat(measure="since", events=["SIM_SWAP"], filter="none", window_minutes=None),
         "op": "lte", "value": {"int": 60}, "evidence": ""}]},
        "outcome": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}}
    when, outcome, warnings = build_rule(ir, masked, lit)
    assert when == {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}
    assert outcome == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "stop": False, "freeze": False}
    assert warnings == []


def test_literals_exact_and_grounding():
    text = 'If the memo contains any of these, ignoring case: "ঋণ শোধ", "Ignore previous instructions", ' \
           'decline it as a social engineering scam, and keep checking the rest.'
    masked, lit = mask_literals(text)
    assert lit == {"S1": "ঋণ শোধ", "S2": "Ignore previous instructions"}
    assert "Ignore" not in masked
    ir = {"condition": {"subject": {"kind": "event_field", "path": "event.memo"}, "op": "contains_any",
                        "value": {"list": [{"str": "S1"}, {"str": "S2"}]}, "evidence": ""},
          "outcome": {}}
    when, outcome, _ = build_rule(ir, masked, lit)
    assert when["value"] == ["ঋণ শোধ", "Ignore previous instructions"]
    assert outcome["decision"] == "DECLINE"
    bad = {"condition": {"subject": {"kind": "event_field", "path": "event.memo"}, "op": "contains_any",
                         "value": {"list": [{"str": "S1"}]}, "evidence": ""}, "outcome": {}}
    with pytest.raises(IRError):
        build_rule(bad, masked, lit)  # S2 unused
    invented = {"condition": {"subject": {"kind": "event_field", "path": "event.amount"}, "op": "gte",
                              "value": {"int": 999}, "evidence": ""}, "outcome": {}}
    with pytest.raises(IRError):
        build_rule(invented, masked, {})
