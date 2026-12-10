"""Bank mechanics (PS §10.1-10.5)."""
from nw import ACK, Night, R, T, leaf, run

AMT_GTE = lambda n: leaf("event.amount", "gte", n)  # noqa: E731
ALWAYS = {"all": []}


def key(b):
    return (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"])


def test_credit_into_frozen_account_and_frozen_decline():
    async def go():
        n = Night([R("R-F", AMT_GTE(5000), "DECLINE", "MULE_ACTIVITY", freeze=True, stop=True)])
        await n.begin()
        b1 = await n.ok(n.transfer(T("22:10"), amount=6000))
        b2 = await n.ok(n.salary(T("22:11"), amount=500))
        b3 = await n.ok(n.remit(T("22:12"), amount=700))
        b4 = await n.ok(n.card(T("22:13"), amount=10))          # frozen: step 2, before funds/rules
        b5 = await n.ok(n.transfer(T("22:14"), amount=10 ** 9))   # frozen beats insufficient funds
        return key(b1), key(b2), key(b3), key(b4), key(b5), "facts" in b4 and b4["facts"] not in ({}, None)
    r = run(go())
    assert r[0] == ("DECLINE", ["MULE_ACTIVITY"], ["R-F"], [{"type": "FREEZE", "account_id": "A-1"}], 100000)
    assert r[1] == ("APPROVE", ["NONE"], [], [], 100500)
    assert r[2] == ("APPROVE", ["NONE"], [], [], 101200)
    assert r[3] == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 101200)
    assert r[4] == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 101200)


def test_funds_boundary_equal_amount_passes():
    async def go():
        n = Night(accounts={"A-1": 5000})
        await n.begin()
        b1 = await n.ok(n.transfer(T("22:10"), amount=5001))
        b2 = await n.ok(n.transfer(T("22:11"), amount=5000))
        b3 = await n.ok(n.transfer(T("22:12"), amount=1))
        return key(b1), key(b2), key(b3)
    r = run(go())
    assert r[0] == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 5000)
    assert r[1] == ("APPROVE", ["NONE"], [], [], 0)
    assert r[2] == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 0)


def test_hold_reserves_and_lowers_available_and_account_balance_fact():
    async def go():
        n = Night([R("R-H", AMT_GTE(3000), "HOLD", "SOCIAL_ENGINEERING_SCAM")], accounts={"A-1": 10000})
        await n.begin()
        b1 = await n.ok(n.transfer(T("22:10"), amount=6000))
        b2 = await n.ok(n.transfer(T("22:11"), amount=5000))  # available 4000 < 5000
        b3 = await n.ok(n.card(T("22:12"), amount=1000))
        return key(b1), key(b2), key(b3), b1["facts"]["account.balance"], b3["facts"]["account.balance"]
    r = run(go())
    assert r[0] == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-H"], [], 4000)
    assert r[1] == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 4000)
    assert r[2] == ("APPROVE", ["NONE"], [], [], 3000)
    assert r[3:] == (10000, 4000)


def test_capacity_per_dhaka_hour_and_midnight_bucket():
    async def go():
        n = Night([R("R-H", AMT_GTE(1), "HOLD", "CARD_TESTING")], cap=1)
        await n.begin()
        out = []
        for ts in (T("22:59:59"), T("23:00:00"), T("23:30"), T("23:59:59"), T("00:00:00", 11), T("00:00:01", 11)):
            out.append(key(await n.ok(n.card(ts, amount=100))))
        return out
    r = run(go())
    assert r[0] == ("HOLD", ["CARD_TESTING"], ["R-H"], [], 99900)
    assert r[1] == ("HOLD", ["CARD_TESTING"], ["R-H"], [], 99800)
    assert r[2] == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 99700)
    assert r[3] == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 99600)
    assert r[4] == ("HOLD", ["CARD_TESTING"], ["R-H"], [], 99500)
    assert r[5] == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 99400)


def test_capacity_zero_and_not_returned_by_verdict():
    async def go():
        n0 = Night([R("R-H", ALWAYS, "HOLD", "NONE")], cap=0)
        await n0.begin()
        z = key(await n0.ok(n0.transfer(T("22:10"), amount=100)))
        n = Night([R("R-H", ALWAYS, "HOLD", "NONE")], cap=1)
        await n.begin()
        a = key(await n.ok(n.transfer(T("22:10"), amount=100)))       # seq 2 HOLD
        await n.ok(n.verdict(T("22:11"), 2, "FRAUD"))                   # releases, capacity NOT returned
        b = key(await n.ok(n.transfer(T("22:12"), amount=100)))
        return z, a, b
    z, a, b = run(go())
    assert z == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 99900)
    assert a == ("HOLD", ["NONE"], ["R-H"], [], 99900)
    assert b == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 99900)


def test_default_hold_and_default_decline():
    async def go():
        n = Night([], default=("HOLD", "DORMANT_REACTIVATION"), cap=1)
        await n.begin()
        a = await n.ok(n.mfs(T("22:10"), amount=100))
        b = await n.ok(n.mfs(T("22:11"), amount=100))
        m = Night([R("R-X", AMT_GTE(10 ** 9), "DECLINE", "MULE_ACTIVITY", freeze=True)],
                  default=("DECLINE", "SOCIAL_ENGINEERING_SCAM"))
        await m.begin()
        c = await m.ok(m.bill(T("22:10"), amount=100))
        d = await m.ok(m.bill(T("22:11"), amount=100))
        return key(a), key(b), key(c), key(d)
    a, b, c, d = run(go())
    assert a == ("HOLD", ["DORMANT_REACTIVATION"], [], [], 99900)
    assert b == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], [], [], 99800)
    assert c == ("DECLINE", ["SOCIAL_ENGINEERING_SCAM"], [], [], 100000)
    assert d == ("DECLINE", ["SOCIAL_ENGINEERING_SCAM"], [], [], 100000)  # no freeze from default


def test_freeze_from_non_deciding_decline_rule():
    # PS §10.2 step 6: final DECLINE and ANY matched DECLINE rule has freeze -> FREEZE.
    async def go():
        n = Night([R("R-1", ALWAYS, "DECLINE", "MULE_ACTIVITY", freeze=False, priority=10),
                   R("R-2", ALWAYS, "DECLINE", "MULE_ACTIVITY", freeze=True, priority=20)])
        await n.begin()
        a = await n.ok(n.transfer(T("22:10"), amount=100))
        b = await n.ok(n.salary(T("22:11"), amount=100))
        c = await n.ok(n.transfer(T("22:12"), amount=100))
        return key(a), key(b), key(c)
    a, b, c = run(go())
    # reason_codes with two matched rules is an aggregation choice (see test_extra); not asserted here
    assert (a[0], a[2], a[3], a[4]) == ("DECLINE", ["R-1", "R-2"], [{"type": "FREEZE", "account_id": "A-1"}], 100000)
    assert b[4] == 100100
    assert c == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 100100)


def test_freeze_rule_after_stop_is_not_evaluated():
    async def go():
        n = Night([R("R-1", ALWAYS, "DECLINE", "MULE_ACTIVITY", stop=True, priority=10),
                   R("R-2", ALWAYS, "DECLINE", "MULE_ACTIVITY", freeze=True, priority=20)])
        await n.begin()
        a = await n.ok(n.transfer(T("22:10"), amount=100))
        b = await n.ok(n.transfer(T("22:11"), amount=100))
        return key(a), key(b)
    a, b = run(go())
    assert a == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"], [], 100000)
    assert b == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"], [], 100000)


def test_internal_approve_credits_receiver_immediately_even_if_frozen():
    async def go():
        n = Night([R("R-F", leaf("event.amount", "eq", 777), "DECLINE", "MULE_ACTIVITY", freeze=True)],
                  accounts={"A-1": 10000, "A-2": 1000})
        await n.begin()
        await n.ok(n.transfer(T("22:05"), acc="A-2", amount=777))       # freezes A-2
        a = await n.ok(n.transfer(T("22:10"), acc="A-1", payee="A-2", rail="INTERNAL", amount=3000))
        b = await n.ok(n.salary(T("22:11"), acc="A-2", amount=1))
        return key(a), b["balance_after"]
    a, b = run(go())
    assert a == ("APPROVE", ["NONE"], [], [], 7000)
    assert b == 4001


def test_internal_hold_legit_credits_receiver_fraud_releases():
    async def go():
        n = Night([R("R-H", AMT_GTE(1000), "HOLD", "MULE_ACTIVITY")], accounts={"A-1": 10000, "A-2": 0, "A-3": 0})
        await n.begin()
        h1 = await n.ok(n.transfer(T("22:10"), acc="A-1", payee="A-2", rail="INTERNAL", amount=2000))  # seq 2
        h2 = await n.ok(n.transfer(T("22:11"), acc="A-1", payee="A-3", rail="INTERNAL", amount=3000))  # seq 3
        p0 = await n.ok(n.salary(T("22:12"), acc="A-2", amount=1))
        await n.ok(n.verdict(T("22:13"), 2, "LEGIT"))
        await n.ok(n.verdict(T("22:14"), 3, "FRAUD"))
        p1 = await n.ok(n.salary(T("22:15"), acc="A-2", amount=1))
        p2 = await n.ok(n.salary(T("22:16"), acc="A-3", amount=1))
        p3 = await n.ok(n.salary(T("22:17"), acc="A-1", amount=1))
        return h1["balance_after"], h2["balance_after"], p0["balance_after"], p1["balance_after"], \
            p2["balance_after"], p3["balance_after"]
    assert run(go()) == (8000, 5000, 1, 2002, 1, 8001)


def test_verdict_edge_cases_no_money_effect():
    async def go():
        n = Night([R("R-H", AMT_GTE(1000), "HOLD", "MULE_ACTIVITY")], accounts={"A-1": 10000})
        await n.begin()
        await n.ok(n.verdict(T("22:01"), 4, "FRAUD"))                  # seq 2: future (seq 4)
        await n.ok(n.transfer(T("22:02"), amount=500))                 # seq 3: APPROVE, not a HOLD
        await n.ok(n.transfer(T("22:03"), amount=2000))                # seq 4: HOLD -> 7500
        await n.ok(n.verdict(T("22:04"), 3, "FRAUD"))                  # seq 5: not a HOLD
        await n.ok(n.verdict(T("22:05"), 1, "LEGIT"))                  # seq 6: SESSION_START
        await n.ok(n.login(T("22:06")))                                # seq 7
        await n.ok(n.verdict(T("22:07"), 7, "FRAUD"))                  # seq 8: non-money
        await n.ok(n.verdict(T("22:08"), 9, "FRAUD"))                  # seq 9: itself
        await n.ok(n.verdict(T("22:09"), 9999, "FRAUD"))               # seq 10: beyond the night
        a = await n.ok(n.salary(T("22:10"), amount=0 + 1))             # seq 11
        await n.ok(n.verdict(T("22:11"), 4, "FRAUD"))                  # seq 12: releases 2000
        b = await n.ok(n.salary(T("22:12"), amount=1))
        await n.ok(n.verdict(T("22:13"), 4, "FRAUD"))                  # already resolved
        await n.ok(n.verdict(T("22:14"), 4, "LEGIT"))                  # already resolved
        c = await n.ok(n.salary(T("22:15"), amount=1))
        return a["balance_after"], b["balance_after"], c["balance_after"]
    assert run(go()) == (7501, 9502, 9503)


def test_legit_then_fraud_does_not_release():
    async def go():
        n = Night([R("R-H", ALWAYS, "HOLD", "MULE_ACTIVITY")], accounts={"A-1": 10000})
        await n.begin()
        await n.ok(n.transfer(T("22:02"), amount=2000))                # seq 2
        await n.ok(n.verdict(T("22:03"), 2, "LEGIT"))
        await n.ok(n.verdict(T("22:04"), 2, "FRAUD"))
        a = await n.ok(n.salary(T("22:05"), amount=1))
        return a["balance_after"]
    assert run(go()) == 8001


def test_verdict_on_capacity_exceeded_event_has_no_effect():
    async def go():
        n = Night([R("R-H", ALWAYS, "HOLD", "MULE_ACTIVITY")], accounts={"A-1": 10000}, cap=0)
        await n.begin()
        await n.ok(n.transfer(T("22:02"), amount=2000))                # APPROVE (cap)
        await n.ok(n.verdict(T("22:03"), 2, "FRAUD"))
        a = await n.ok(n.salary(T("22:05"), amount=1))
        return a["balance_after"]
    assert run(go()) == 8001


def test_confirmed_fraud_from_any_transfer_decision():
    probe = leaf("counterparty.confirmed_fraud", "eq", True)
    async def go():
        n = Night([R("R-CF", probe, "DECLINE", "MULE_ACTIVITY")], accounts={"A-1": 100, "A-2": 100000, "A-3": 100000})
        await n.begin()
        a = await n.ok(n.transfer(T("22:01"), acc="A-1", payee="X-BAD", amount=5000))  # seq 2 insufficient
        c0 = await n.ok(n.transfer(T("22:02"), acc="A-2", payee="X-BAD", amount=10))   # seq 3 before verdict
        await n.ok(n.verdict(T("22:03"), 2, "FRAUD"))                                    # seq 4
        c1 = await n.ok(n.transfer(T("22:04"), acc="A-3", payee="X-BAD", amount=10))
        c2 = await n.ok(n.transfer(T("22:05"), acc="A-3", payee="X-OK", amount=10))
        await n.ok(n.verdict(T("22:06"), 6, "LEGIT"))                                    # LEGIT: nothing
        c3 = await n.ok(n.transfer(T("22:07"), acc="A-3", payee="X-OK", amount=10))
        cc = await n.ok(n.card(T("22:08"), acc="A-3", amount=10))
        await n.ok(n.verdict(T("22:09"), 9, "FRAUD"))                                   # FRAUD on CARD_TXN
        c4 = await n.ok(n.transfer(T("22:10"), acc="A-3", payee="X-OK", amount=10))
        return (a["reason_codes"], c0["facts"]["counterparty.confirmed_fraud"], key(c1),
                c1["facts"]["counterparty.confirmed_fraud"], c2["facts"]["counterparty.confirmed_fraud"],
                c3["facts"]["counterparty.confirmed_fraud"], cc["facts"]["counterparty.confirmed_fraud"],
                c4["facts"]["counterparty.confirmed_fraud"])
    r = run(go())
    assert r[0] == ["INSUFFICIENT_FUNDS"]
    assert r[1] is False
    assert r[2] == ("DECLINE", ["MULE_ACTIVITY"], ["R-CF"], [], 100000)
    assert r[3:] == (True, False, False, None, False)


def test_matched_rule_with_no_fraud_reason():
    async def go():
        n = Night([R("R-N", ALWAYS, "DECLINE", "NONE")])
        await n.begin()
        return key(await n.ok(n.transfer(T("22:10"), amount=10)))
    assert run(go()) == ("DECLINE", ["NONE"], ["R-N"], [], 100000)


def test_money_in_response_shape():
    async def go():
        n = Night([R("R-D", ALWAYS, "DECLINE", "MULE_ACTIVITY", freeze=True)])
        await n.begin()
        return await n.ok(n.salary(T("22:10"), amount=10))
    b = run(go())
    assert key(b) == ("APPROVE", ["NONE"], [], [], 100010)
    assert b.get("facts") in (None, {})
    assert isinstance(b.get("explanation"), str)


def test_events_after_session_end_noop_and_ack_shape():
    async def go():
        n = Night()
        await n.begin()
        b = await n.send(n.end(T("22:10")))
        return b
    assert run(go()) == (200, ACK)
