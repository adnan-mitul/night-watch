"""Adversarial extras: robustness, ignored fields, given-up verdicts, and documented ambiguities."""
import asyncio
import json

import pytest

from nw import ACK, Night, R, T, leaf, run


def test_lone_surrogate_in_memo_must_not_500():
    # "\ud800" is syntactically valid JSON (RFC 8259 §7 grammar). Free-text memo (PS §7.4).
    # Acceptable: 200 (treated as text) or 400 MALFORMED_JSON. Never 500 (PS §5.1: any other status fails).
    async def go():
        n = Night()
        await n.begin()
        raw = json.dumps(n.transfer(T("22:10"), memo="PLACEHOLDER")).replace("PLACEHOLDER", "\\ud800")
        return await n.post_raw(raw)
    st, b = run(go())
    assert st in (200, 400), (st, b)


def test_lone_surrogate_in_geo_of_login_must_not_500():
    async def go():
        n = Night()
        await n.begin()
        raw = json.dumps(n.login(T("22:10"), geo="PLACEHOLDER")).replace("PLACEHOLDER", "\\udfff")
        return await n.post_raw(raw)
    st, b = run(go())
    assert st in (200, 400), (st, b)


def test_unlisted_fields_on_other_types_are_ignored():
    # PS §7.2: fields not listed may appear on any event; ignore them.
    async def go():
        n = Night()
        await n.begin()
        out = []
        out.append(await n.send(n.login(T("22:01"), amount=-5, account_id="A-404", rail="WIRE")))
        out.append(await n.send(n.sim_swap(T("22:02"), account_id="A-404", amount="x")))
        out.append(await n.send(n.card(T("22:03"), memo=12345, rail="nope", geo=7)))
        out.append(await n.send(n.verdict(T("22:04"), 2, customer="C-1")))
        out.append(await n.send(n.end(T("22:05"), amount=0, customer=None)))
        return [(st, b["decision"]) for st, b in out]
    assert run(go()) == [(200, "ACK"), (200, "ACK"), (200, "APPROVE"), (200, "ACK"), (200, "ACK")]


def test_verdict_on_given_up_seq_has_no_effect():
    async def go():
        n = Night([R("R-H", {"all": []}, "HOLD", "MULE_ACTIVITY")], accounts={"A-1": 10000})
        await n.begin()
        lost = n.transfer(T("22:01"), amount=2000)                 # seq 2: never delivered in time
        v = n.verdict(T("22:02"), 2, "FRAUD")                       # seq 3
        st, b = await n.send(v)                                     # waits gap_timeout 1.5 s, gives up seq 2
        late = await n.send(lost)
        s2 = await n.ok(n.salary(T("22:03"), amount=1))
        return (st, b), late, s2["balance_after"]
    vb, late, bal = run(go())
    assert vb == (200, ACK)
    assert late == (409, {"error": "STALE_SEQ"})
    assert bal == 10001


def test_session_start_seq_must_be_1():
    async def go():
        n = Night()
        ev = dict(n.start_ev)
        ev["seq"] = 2
        return await n.post_raw(ev)
    assert run(go()) == (400, {"error": "INVALID_FIELD"})


# ------------------------------------------------------------------ ambiguities: these RECORD behaviour
def test_AMBIG_multi_match_aggregation():
    async def go():
        n = Night([R("R-1", {"all": []}, "APPROVE", "NONE", priority=1),
                   R("R-2", {"all": []}, "HOLD", "SOCIAL_ENGINEERING_SCAM", priority=2),
                   R("R-3", {"all": []}, "DECLINE", "MULE_ACTIVITY", priority=3),
                   R("R-4", {"all": []}, "DECLINE", "MULE_ACTIVITY", priority=4)], probe=False)
        await n.begin()
        b = await n.ok(n.transfer(T("22:10"), amount=10))
        m = Night([R("R-1", {"all": []}, "APPROVE", "NONE", priority=1),
                   R("R-2", {"all": []}, "HOLD", "CARD_TESTING", priority=2)], probe=False)
        await m.begin()
        c = await m.ok(m.transfer(T("22:10"), amount=10))
        return (b["decision"], b["reason_codes"], b["matched_rules"]), (c["decision"], c["reason_codes"])
    r = run(go())
    print("multi-match:", r)
    assert r[0][2] == ["R-1", "R-2", "R-3", "R-4"]


def test_AMBIG_seq1_non_session_start_on_live_session():
    async def go():
        n = Night()
        await n.begin()
        ev = n.transfer(T("22:10"), seq=1)
        return await n.post_raw(ev)
    r = run(go())
    print("seq 1 TRANSFER on existing session:", r)
    assert r[0] in (400, 409)


def test_AMBIG_type_not_a_string():
    async def go():
        n = Night()
        await n.begin()
        ev = n.transfer(T("22:10"), consume=False)
        ev["type"] = 7
        return await n.post_raw(ev)
    r = run(go())
    print("type=7:", r)
    assert r[1]["error"] in ("UNKNOWN_TYPE", "INVALID_FIELD")


def test_AMBIG_duplicate_keys_bom_float_amount():
    async def go():
        n = Night()
        await n.begin()
        ev = n.transfer(T("22:10"), consume=False)
        raw = json.dumps(ev)
        dup = raw[:-1] + ', "amount": 1000}'
        r1 = await n.post_raw(dup)
        r2 = await n.post_raw(b"\xef\xbb\xbf" + raw.encode())
        r3 = await n.post_raw(raw.replace('"amount": 1000', '"amount": 1000.0'))
        ev2 = n.transfer(T("22:10"), consume=False, customer={"id": "C-2", "segment": "GENERAL", "age_band": "18-25",
                                                                "account_age_days": 1, "last_active_days": 1,
                                                                "avg_monthly_out": 0, "home_geo": "X"})
        r4 = await n.post_raw(ev2)
        ev3 = n.transfer(T("22:10"), consume=False)
        ev3["received_at"] = T("22:09")
        r5 = await n.post_raw(ev3)
        ev4 = n.transfer(T("22:10"), consume=False, payee="A-1", rail="INTERNAL")
        r6 = await n.post_raw(ev4)
        return r1, r2, r3, r4, r5, r6
    r = run(go())
    print("dup keys / BOM / 1000.0 / customer-account mismatch / received_at<ts / INTERNAL to self:", r)
