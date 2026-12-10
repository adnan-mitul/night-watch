"""Rule evaluation semantics (RL §1.2-1.5) and facts output (PS §8.2)."""
import pytest

from nw import Night, R, T, leaf, run

NFD_E = "é"          # e + combining acute
NFC_E = "é"           # é
BN_NFC = "য়"    # য় as NFC (U+09DF is a composition exclusion)
BN_PRE = "য়"          # precomposed য়


async def match(when, ev_kind="transfer", **kw):
    """Return matched_rules for one event against a single rule R-T."""
    n = Night([R("R-T", when, "DECLINE", "MULE_ACTIVITY")], probe=False)
    await n.begin()
    ev = getattr(n, ev_kind)(T("22:10"), **kw)
    b = await n.ok(ev)
    return b["matched_rules"] == ["R-T"]


CASES = [
    # (name, when, event kwargs, expected)
    ("bool_eq_int_1", leaf("counterparty.is_new", "eq", 1), {}, False),
    ("bool_neq_int_1", leaf("counterparty.is_new", "neq", 1), {}, False),
    ("not_bool_eq_int_1", {"not": leaf("counterparty.is_new", "eq", 1)}, {}, True),
    ("bool_eq_true", leaf("counterparty.is_new", "eq", True), {}, True),
    ("bool_eq_false_known", leaf("counterparty.is_new", "eq", False), {"first_seen": "2026-01-01"}, True),
    ("bool_gte_0", leaf("counterparty.is_new", "gte", 0), {}, False),
    ("bool_in_int", leaf("counterparty.is_new", "in", [1, 0]), {}, False),
    ("bool_not_in_int", leaf("counterparty.is_new", "not_in", [1, 0]), {}, True),
    ("int_eq_bool", leaf("f.out_count_10m", "eq", False), {}, False),
    ("int_eq_0", leaf("f.out_count_10m", "eq", 0), {}, True),
    ("int_in_str", leaf("event.amount", "in", ["1000"]), {}, False),
    ("int_not_in_str", leaf("event.amount", "not_in", ["1000"]), {}, True),
    ("int_in", leaf("event.amount", "in", [5, 1000]), {}, True),
    ("str_eq_case", leaf("event.geo", "eq", "dhaka"), {}, False),
    ("str_eq_trim", leaf("event.geo", "eq", "Dhaka "), {}, False),
    ("str_eq", leaf("event.geo", "eq", "Dhaka"), {}, True),
    ("str_neq", leaf("event.geo", "neq", "Khulna"), {}, True),
    ("str_neq_int", leaf("event.geo", "neq", 5), {}, False),
    ("str_gt", leaf("event.geo", "gt", 1), {}, False),
    ("int_gt_str_value", leaf("event.amount", "gt", "5"), {}, False),
    ("gt_strict", leaf("event.amount", "gt", 1000), {}, False),
    ("gte_eq", leaf("event.amount", "gte", 1000), {}, True),
    ("lt_strict", leaf("event.amount", "lt", 1000), {}, False),
    ("lte_eq", leaf("event.amount", "lte", 1000), {}, True),
    ("negative_value", leaf("event.amount", "gt", -5), {}, True),
    ("huge_value_gt", leaf("event.amount", "lt", 2 ** 80), {}, True),
    ("huge_value_eq", leaf("event.amount", "eq", 2 ** 64 + 1), {"amount": 2 ** 64 + 1}, None),  # needs funds; see below
    ("in_empty", leaf("event.amount", "in", []), {}, False),
    ("not_in_empty", leaf("event.amount", "not_in", []), {}, True),
    ("not_in_empty_missing", leaf("event.memo", "not_in", []), {}, False),
    ("neq_missing", leaf("event.memo", "neq", "x"), {}, False),
    ("not_neq_missing", {"not": leaf("event.memo", "neq", "x")}, {}, True),
    ("is_missing_absent", leaf("event.memo", "is_missing"), {}, True),
    ("is_missing_null", leaf("event.memo", "is_missing"), {"memo": None}, True),
    ("is_missing_empty_string", leaf("event.memo", "is_missing"), {"memo": ""}, False),
    ("eq_empty_string", leaf("event.memo", "eq", ""), {"memo": ""}, True),
    ("first_seen_null_missing", leaf("event.counterparty.first_seen", "is_missing"), {}, True),
    ("first_seen_present", leaf("event.counterparty.first_seen", "eq", "2026-01-01"), {"first_seen": "2026-01-01"}, True),
    ("unknown_keyword_missing", leaf("risk.score", "is_missing"), {}, True),
    ("unknown_feature_window", leaf("f.out_count_5m", "is_missing"), {}, True),
    ("unknown_feature_gte", leaf("f.out_count_5m", "gte", 0), {}, False),
    ("event_seq_not_a_keyword", leaf("event.seq", "is_missing"), {}, True),
    ("event_received_at_not_a_keyword", leaf("event.received_at", "is_missing"), {}, True),
    ("event_customer_object", leaf("event.customer", "is_missing"), {}, True),
    ("merchant_on_transfer", leaf("event.merchant.category", "is_missing"), {}, True),
    ("merchant_neq_on_transfer", leaf("event.merchant.category", "neq", "GROCERY"), {}, False),
    ("event_type", leaf("event.type", "eq", "TRANSFER"), {}, True),
    ("event_customer_nested", leaf("event.customer.avg_monthly_out", "eq", 30000), {}, True),
    ("contains_case", leaf("event.memo", "contains_any", ["INVEST"]), {"memo": "my Invest bonus"}, True),
    ("contains_empty_list", leaf("event.memo", "contains_any", []), {"memo": "abc"}, False),
    ("contains_empty_elem", leaf("event.memo", "contains_any", [""]), {"memo": "abc"}, True),
    ("contains_empty_elem_on_empty", leaf("event.memo", "contains_any", [""]), {"memo": ""}, True),
    ("contains_on_missing", leaf("event.memo", "contains_any", [""]), {}, False),
    ("contains_on_int", leaf("event.amount", "contains_any", ["1"]), {}, False),
    ("contains_nfc", leaf("event.memo", "contains_any", ["caf" + NFD_E]), {"memo": "Caf" + NFC_E + " bill"}, True),
    ("contains_nfc_rev", leaf("event.memo", "contains_any", ["CAF" + NFC_E.upper()]), {"memo": "caf" + NFD_E}, True),
    ("contains_bangla_nfc", leaf("event.memo", "contains_any", [BN_PRE]), {"memo": "টাকা " + BN_NFC}, True),
    ("contains_bangla", leaf("event.memo", "contains_any", ["টাকা"]), {"memo": "আমার টাকা দাও"}, True),
    ("contains_no", leaf("event.memo", "contains_any", ["gift", "prize"]), {"memo": "rent"}, False),
    ("empty_all", {"all": []}, {}, True),
    ("empty_any", {"any": []}, {}, False),
    ("not_empty_any", {"not": {"any": []}}, {}, True),
    ("not_empty_all", {"not": {"all": []}}, {}, False),
    ("nested", {"all": [{"any": [leaf("event.amount", "gt", 5000), leaf("event.rail", "eq", "NPSB")]},
                        {"not": leaf("event.memo", "is_missing")}]}, {"memo": "x"}, True),
    ("deep_not_not", {"not": {"not": {"not": {"not": leaf("event.rail", "eq", "NPSB")}}}}, {}, True),
    ("eq_null_value", leaf("event.geo", "eq", None), {}, False),
]


@pytest.mark.parametrize("name,when,kw,exp", [c for c in CASES if c[3] is not None], ids=[c[0] for c in CASES if c[3] is not None])
def test_leaf_semantics(name, when, kw, exp):
    assert run(match(when, **kw)) is exp


def test_huge_int_equality():
    async def go():
        n = Night([R("R-T", leaf("event.amount", "eq", 2 ** 64 + 1), "DECLINE", "MULE_ACTIVITY")],
                  accounts={"A-1": 2 ** 65}, probe=False)
        await n.begin()
        a = await n.ok(n.transfer(T("22:10"), amount=2 ** 64 + 1))
        b = await n.ok(n.transfer(T("22:11"), amount=2 ** 64))
        return a["matched_rules"], b["matched_rules"], b["balance_after"]
    assert run(go()) == (["R-T"], [], 2 ** 65 - 2 ** 64)


def test_priority_order_and_codepoint_ties():
    # All match, none stop: evaluation order = (priority, id codepoint). Array order is irrelevant.
    async def go():
        rules = [R("R-b", {"all": []}, "APPROVE", "NONE", priority=5),
                 R("R-a", {"all": []}, "APPROVE", "NONE", priority=5),
                 R("R-B", {"all": []}, "APPROVE", "NONE", priority=5),
                 R("R-9", {"all": []}, "APPROVE", "NONE", priority=5),
                 R("R-10", {"all": []}, "APPROVE", "NONE", priority=5),
                 R("Z-first", {"all": []}, "APPROVE", "NONE", priority=-3),
                 R("A-last", {"all": []}, "APPROVE", "NONE", priority=2 ** 40),
                 R("r-é", {"all": []}, "APPROVE", "NONE", priority=5),
                 R("r-z", {"all": []}, "APPROVE", "NONE", priority=5)]
        n = Night(rules, probe=False)
        await n.begin()
        return (await n.ok(n.transfer(T("22:10"))))["matched_rules"]
    assert run(go()) == ["Z-first", "R-10", "R-9", "R-B", "R-a", "R-b", "r-z", "r-é", "A-last"]


def test_stop_semantics():
    async def go():
        rules = [R("R-1", leaf("event.amount", "gt", 10 ** 9), "DECLINE", "MULE_ACTIVITY", stop=True, priority=1),
                 R("R-2", {"all": []}, "HOLD", "CARD_TESTING", stop=True, priority=2),
                 R("R-3", {"all": []}, "DECLINE", "MULE_ACTIVITY", freeze=True, priority=3)]
        n = Night(rules, probe=False)
        await n.begin()
        b = await n.ok(n.transfer(T("22:10"), amount=100))
        return b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"]
    assert run(go()) == ("HOLD", ["CARD_TESTING"], ["R-2"], [], 99900)


def test_disabled_rule_skipped_and_facts_not_echoed():
    async def go():
        rules = [R("R-OFF", leaf("f.out_count_10m", "gte", 0), "DECLINE", "MULE_ACTIVITY", freeze=True,
                   stop=True, enabled=False, priority=1),
                 R("R-ON", leaf("f.mins_since_sim_swap", "is_missing"), "APPROVE", "NONE", priority=2)]
        n = Night(rules, probe=False)
        await n.begin()
        b = await n.ok(n.transfer(T("22:10"), amount=100))
        return b["decision"], b["matched_rules"], b["actions"], b["facts"]
    assert run(go()) == ("APPROVE", ["R-ON"], [], {"f.mins_since_sim_swap": None})


def test_facts_keys_exact():
    # Facts = every built-in/feature an ENABLED rule reads, including rules after a matched stop rule
    # and inside not/any; never event.*; missing -> null.
    async def go():
        rules = [R("R-1", {"all": []}, "APPROVE", "NONE", stop=True, priority=1),
                 R("R-2", {"not": {"any": [leaf("f.tr_max_60m", "gt", 1), leaf("event.amount", "gt", 1),
                                           leaf("txn.hour", "eq", 22)]}}, "DECLINE", "MULE_ACTIVITY", priority=2),
                 R("R-3", {"all": [leaf("event.memo", "is_missing"), leaf("counterparty.first_seen_days", "gte", 0),
                                   leaf("f.out_count_99m", "gte", 0)]}, "HOLD", "NONE", priority=3,
                   enabled=True)]
        n = Night(rules, probe=False)
        await n.begin()
        b = await n.ok(n.transfer(T("22:10"), amount=100))
        return b["matched_rules"], b["facts"]
    m, facts = run(go())
    assert m == ["R-1"]
    facts.pop("f.out_count_99m", None)  # not in the table: not graded
    assert facts == {"f.tr_max_60m": None, "txn.hour": 22, "counterparty.first_seen_days": None}


def test_facts_on_frozen_or_insufficient_not_required_but_rules_not_run():
    async def go():
        n = Night([R("R-1", {"all": []}, "HOLD", "NONE")], accounts={"A-1": 10}, cap=0, probe=False)
        await n.begin()
        b = await n.ok(n.transfer(T("22:10"), amount=100))
        return b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"]
    assert run(go()) == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 10)


def test_rules_update_replaces_ruleset_and_features_see_old_history():
    async def go():
        n = Night([R("R-OLD", {"all": []}, "DECLINE", "MULE_ACTIVITY")], probe=False)
        await n.begin()
        a = await n.ok(n.mfs(T("22:01"), amount=10))                    # declined by R-OLD, still history
        await n.ok(n.rules_update(T("22:02"), [R("R-NEW", leaf("f.cashouts_10m", "gte", 1), "HOLD", "MULE_ACTIVITY")],
                                  probe=False))
        b = await n.ok(n.mfs(T("22:03"), amount=10))
        return a["matched_rules"], b["matched_rules"], b["decision"], b["facts"]
    assert run(go()) == (["R-OLD"], ["R-NEW"], "HOLD", {"f.cashouts_10m": 1})


def test_rule_on_money_in_never_runs():
    async def go():
        n = Night([R("R-1", {"all": []}, "DECLINE", "MULE_ACTIVITY", freeze=True)], probe=False)
        await n.begin()
        b = await n.ok(n.salary(T("22:10"), amount=5))
        return b["decision"], b["matched_rules"], b["actions"]
    assert run(go()) == ("APPROVE", [], [])
