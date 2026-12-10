"""Judge: sequencing & delivery. Expected values derived from the official spec (sections cited).

Run:  python -m pytest -q -s judge/sequencing/test_judge_seq.py
Every test prints a LAT line with latencies so the report can quote them.
"""
import asyncio
import copy
import json
import random

import pytest

from jhelpers import (ACK, DECL_ALL, DECL_HUGE, HOLD_BIG, Client, Compiler, Night, SlowCompiler, graded, run)

STALE = (409, {"error": "STALE_SEQ"})
MISMATCH = (409, {"error": "PAYLOAD_MISMATCH"})


def lat(name, *vals):
    print(f"\nLAT {name}: " + ", ".join(f"{v:.3f}s" for v in vals))


def sb(r):
    return r[0], r[1]


async def boot(accounts, rules, compiler=None, **kw):
    comp = compiler or Compiler(llm=None)
    n = Night(kw.pop("sid", "J-1"), accounts, rules, comp, **kw)
    c = Client(comp)
    st, b, dt = await c.post(n.start)
    assert (st, b) == (200, ACK), (st, b)
    return n, c


# ---------------------------------------------------------------- gap timeout (PS §6.2, §8.4 STALE_SEQ)
def test_gap_single_missing_then_late_copy():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        assert sb(await c.post(n.login(2, "A-1"))) == (200, ACK)
        st, b, dt = await c.post(n.transfer(4, "A-1", 2000))          # seq 3 dropped
        lat("gap single: seq4 waits for missing 3", dt)
        assert st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 98000, b
        assert 1.3 <= dt <= 2.2, dt                                    # gap_timeout_ms = 1500
        await asyncio.sleep(4.0)                                       # late copy >= 4 s after give-up
        r = await c.post(n.transfer(3, "A-1", 1000))
        assert sb(r) == STALE, r
        st, b, _ = await c.post(n.transfer(5, "A-1", 1000))
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 97000), b  # given-up seq had no effect
        assert sb(await c.post(n.end(6))) == (200, ACK)
    run(go())


def test_gap_multiple_consecutive_missing():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        st, b, dt = await c.post(n.transfer(6, "A-1", 2000))          # 2..5 all missing
        lat("gap 4 consecutive missing", dt)
        assert (st, b["decision"], b["balance_after"]) == (200, "APPROVE", 98000), b
        assert dt <= 2.2, f"waited {dt:.2f}s: gap timeout should not multiply per missing seq"
        for s in (2, 3, 4, 5):
            r = await c.post(n.transfer(s, "A-1", 1))
            assert sb(r) == STALE, (s, r)
    run(go())


def test_gap_interleaved_holes():
    """3 and 5 missing; 4 and 6 arrive together. Both answered after one gap wait, in seq order."""
    async def go():
        n, c = await boot({"A-1": 10000}, [])
        r4, r6 = await asyncio.gather(c.post(n.transfer(4, "A-1", 6000)),
                                      c.post(n.transfer(6, "A-1", 6000), delay=0.05))
        lat("interleaved holes 4,6", r4[2], r6[2])
        assert (r4[1]["decision"], r4[1]["balance_after"]) == ("APPROVE", 4000), r4
        assert (r6[1]["decision"], r6[1]["reason_codes"], r6[1]["balance_after"]) == \
            ("DECLINE", ["INSUFFICIENT_FUNDS"], 4000), r6
        assert max(r4[2], r6[2]) <= 2.3
    run(go())


def test_gap_second_arrival_late_in_window():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        r4, r5 = await asyncio.gather(c.post(n.login(4, "A-1")), c.post(n.login(5, "A-1"), delay=1.2))
        lat("gap: 4 at t0, 5 at t0+1.2", r4[2], r5[2])
        assert sb(r4) == (200, ACK) and sb(r5) == (200, ACK)
        assert r5[2] <= 0.8, "5 should be released when 3's gap times out (t0+1.5)"
    run(go())


def test_dropped_session_end_predecessor():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        st, b, dt = await c.post(n.end(3))                             # seq 2 dropped
        lat("SESSION_END behind gap", dt)
        assert (st, b) == (200, ACK)
        assert sb(await c.post(n.transfer(2, "A-1", 5))) == STALE
    run(go())


# ---------------------------------------------------------------- out-of-order waves (PS §6, stagger <=100 ms)
def test_ooo_wave_reverse_balance_order():
    async def go():
        n, c = await boot({"A-1": 10000}, [])
        assert sb(await c.post(n.login(2, "A-1"))) == (200, ACK)
        evs = {3: n.transfer(3, "A-1", 6000), 4: n.transfer(4, "A-1", 6000), 5: n.credit(5, "A-1", 5000),
               6: n.transfer(6, "A-1", 6000)}
        order = [6, 5, 4, 3]
        res = await asyncio.gather(*(c.post(evs[s], delay=0.1 * k) for k, s in enumerate(order)))
        got = {s: r for s, r in zip(order, res)}
        lat("ooo wave [6,5,4,3]", *(got[s][2] for s in (3, 4, 5, 6)))
        exp = {3: ("APPROVE", ["NONE"], 4000), 4: ("DECLINE", ["INSUFFICIENT_FUNDS"], 4000),
               5: ("APPROVE", ["NONE"], 9000), 6: ("APPROVE", ["NONE"], 3000)}
        for s, e in exp.items():
            b = got[s][1]
            assert (b["decision"], b["reason_codes"], b["balance_after"]) == e, (s, b)
        assert max(r[2] for r in res) < 1.0
    run(go())


def test_ooo_verdict_before_its_hold():
    """Wave [3,2]: verdict FRAUD on seq 2 arrives first; in night order seq 2 (HOLD) then the verdict."""
    async def go():
        n, c = await boot({"A-1": 100000}, [HOLD_BIG])
        r3, r2 = await asyncio.gather(c.post(n.verdict(3, 2, "FRAUD")), c.post(n.transfer(2, "A-1", 20000), delay=0.1))
        assert sb(r3) == (200, ACK)
        assert (r2[1]["decision"], r2[1]["balance_after"]) == ("HOLD", 80000), r2
        st, b, _ = await c.post(n.transfer(4, "A-1", 1))
        assert b["balance_after"] == 99999, b                           # hold released (PS §10.4)
    run(go())


# ---------------------------------------------------------------- duplicates (PS §6, §8.4 PAYLOAD_MISMATCH)
def test_duplicate_after_rules_update_identical():
    async def go():
        n, c = await boot({"A-1": 100000}, [HOLD_BIG])
        e2 = n.transfer(2, "A-1", 20000)
        st, b2, _ = await c.post(e2)
        assert (b2["decision"], b2["balance_after"]) == ("HOLD", 80000), b2
        raw_first = (await c.raw(json.dumps(e2)))[3]                    # dup immediately
        assert sb(await c.post(n.rules_update(3, "R-2", []))) == (200, ACK)
        st, b4, _ = await c.post(n.transfer(4, "A-1", 20000))
        assert (b4["decision"], b4["balance_after"]) == ("APPROVE", 60000), b4
        d = copy.deepcopy(e2)
        d["received_at"] = "2026-12-11T03:00:00+06:00"
        d["x_unknown"] = {"a": 1}
        d = dict(reversed(list(d.items())))
        st, raw, dt, rb = await c.raw(json.dumps(d))
        assert st == 200 and graded(raw) == graded(b2), raw
        assert rb == raw_first
        bad = copy.deepcopy(e2)
        bad["amount"] = 20001
        assert sb(await c.post(bad)) == MISMATCH
        bad2 = copy.deepcopy(e2)
        bad2["counterparty"]["name"] = "Other"
        assert sb(await c.post(bad2)) == MISMATCH
        st, b5, _ = await c.post(n.transfer(5, "A-1", 1))
        assert b5["balance_after"] == 59999, b5                         # no double debit from dups
    run(go())


def test_duplicate_of_rules_update_and_end_after_end():
    async def go():
        n, c = await boot({"A-1": 100000}, [HOLD_BIG])
        ru = n.rules_update(2, "R-2", [])
        assert sb(await c.post(ru)) == (200, ACK)
        assert sb(await c.post(n.end(3))) == (200, ACK)
        assert sb(await c.post(ru)) == (200, ACK)
        ru_bad = copy.deepcopy(ru)
        ru_bad["rules"]["version"] = "R-9"
        assert sb(await c.post(ru_bad)) == MISMATCH
        assert sb(await c.post(n.end(3))) == (200, ACK)
        assert sb(await c.post(n.start)) == (200, ACK)
    run(go())


def test_inflight_duplicate_and_mismatch():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        assert sb(await c.post(n.login(2, "A-1"))) == (200, ACK)
        e4 = n.transfer(4, "A-1", 5000)
        bad4 = copy.deepcopy(e4)
        bad4["amount"] = 5001
        r = await asyncio.gather(c.post(e4), c.post(e4, delay=0.2), c.post(bad4, delay=0.3),
                                 c.post(n.transfer(3, "A-1", 1000), delay=0.5))
        lat("in-flight: orig4, dup4, mismatch4, seq3", *(x[2] for x in r))
        assert sb(r[2]) == MISMATCH and r[2][2] < 0.3, r[2]
        assert (r[3][1]["decision"], r[3][1]["balance_after"]) == ("APPROVE", 99000), r[3]
        assert (r[0][1]["decision"], r[0][1]["balance_after"]) == ("APPROVE", 94000), r[0]
        assert r[0][:2] == r[1][:2]
        st, b, _ = await c.post(n.transfer(5, "A-1", 1))
        assert b["balance_after"] == 93999
    run(go())


def test_inflight_duplicate_gap_never_filled():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        e4 = n.transfer(4, "A-1", 5000)
        r = await asyncio.gather(c.post(e4), c.post(e4, delay=0.4), c.post(e4, delay=1.0))
        lat("in-flight dup x3 behind never-filled gap", *(x[2] for x in r))
        assert all(x[:2] == r[0][:2] for x in r) and r[0][1]["balance_after"] == 95000, r
    run(go())


# ---------------------------------------------------------------- invalid (400) then corrected copy (PS §8.4)
def test_invalid_then_corrected_copy():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        bad3 = n.transfer(3, "A-1", 1000)
        del bad3["amount"]
        unk3 = n.transfer(3, "A-1", 1000)
        unk3["account_id"] = "A-404"
        unk3["customer"]["id"] = "C-404"
        good3 = n.transfer(3, "A-1", 1000)
        r = await asyncio.gather(c.post(n.login(2, "A-1")), c.post(bad3, delay=0.05),
                                 c.post(n.transfer(4, "A-1", 2000), delay=0.1), c.post(unk3, delay=0.15),
                                 c.post(good3, delay=0.4))
        lat("invalid 3, then 4 buffered, corrected 3 at +0.4", *(x[2] for x in r))
        assert sb(r[1]) == (400, {"error": "MISSING_FIELD"}), r[1]
        assert sb(r[3]) == (400, {"error": "UNKNOWN_ACCOUNT"}), r[3]
        assert (r[4][0], r[4][1]["decision"], r[4][1]["balance_after"]) == (200, "APPROVE", 99000), r[4]
        assert (r[2][1]["decision"], r[2][1]["balance_after"]) == ("APPROVE", 97000), r[2]
        assert r[2][2] < 1.0, "seq 4 must be released by corrected 3, not by gap timeout"
    run(go())


def test_invalid_does_not_occupy_seq_for_mismatch():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        bad = n.transfer(2, "A-1", 1000)
        bad["rail"] = "SWIFT"
        assert sb(await c.post(bad)) == (400, {"error": "INVALID_FIELD"})
        st, b, _ = await c.post(n.transfer(2, "A-1", 3000))           # different payload, valid
        assert (st, b["balance_after"]) == (200, 97000), b
    run(go())


# ---------------------------------------------------------------- SESSION_START, unknown session, after end
def test_session_start_dup_and_mismatch():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        st, b, _ = await c.post(n.transfer(2, "A-1", 5000))
        assert b["balance_after"] == 95000
        d = copy.deepcopy(n.start)
        d["received_at"] = "2026-12-10T22:00:05+06:00"
        assert sb(await c.post(d)) == (200, ACK)
        m = copy.deepcopy(n.start)
        m["config"]["accounts"][0]["balance"] = 1
        assert sb(await c.post(m)) == MISMATCH
        st, b, _ = await c.post(n.transfer(3, "A-1", 1000))
        assert b["balance_after"] == 94000, "dup SESSION_START must not reset state"
    run(go())


def test_session_start_concurrent_same_sid():
    async def go():
        comp = Compiler(llm=None)
        n = Night("J-CON", {"A-1": 100000}, [], comp)
        c = Client(comp)
        m = copy.deepcopy(n.start)
        m["config"]["accounts"][0]["balance"] = 5
        r = await asyncio.gather(c.post(n.start), c.post(m), c.post(n.start))
        codes = sorted(x[0] for x in r)
        assert codes in ([200, 200, 409],), r
    run(go())


def test_unknown_session():
    async def go():
        comp = Compiler(llm=None)
        n = Night("J-U", {"A-1": 100000}, [], comp)
        c = Client(comp)
        assert sb(await c.post(n.login(2, "A-1"))) == (400, {"error": "UNKNOWN_SESSION"})
        bad = copy.deepcopy(n.start)
        del bad["config"]["gap_timeout_ms"]
        assert sb(await c.post(bad)) == (400, {"error": "MISSING_FIELD"})
        assert sb(await c.post(n.transfer(2, "A-1", 5))) == (400, {"error": "UNKNOWN_SESSION"})
        assert sb(await c.post(n.start)) == (200, ACK)
        st, b, _ = await c.post(n.transfer(2, "A-1", 5))
        assert b["balance_after"] == 99995
    run(go())


def test_event_after_session_end():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        st, b2, _ = await c.post(n.transfer(2, "A-1", 5))
        assert sb(await c.post(n.end(3))) == (200, ACK)
        r = await c.post(n.transfer(4, "A-1", 5))
        print("\nAFTER-END new seq 4 ->", r[:2])
        assert sb(r) == STALE                                          # closest code: night moved past
        assert sb(await c.post(n.transfer(2, "A-1", 5))) == (200, b2)
    run(go())


def test_login_seq1_payload_mismatch():
    """A seq already held (1) arriving with a different payload -> PS §8.4 409 PAYLOAD_MISMATCH?"""
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        r = await c.post(n.ev(1, "LOGIN", customer={"id": "C-1", **{k: v for k, v in n.transfer(2, "A-1", 1)["customer"].items() if k != "id"}},
                              device_id="D", geo="G", success=True))
        print("\nLOGIN with seq 1 ->", r[:2])
        assert sb(r) == MISMATCH
    run(go())


# ---------------------------------------------------------------- rush hour (PS §6.2 ~30, §10.1)
def test_rush_30_same_account():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        seqs = list(range(2, 32))
        evs = {s: n.transfer(s, "A-1", 5000) for s in seqs}
        order = seqs[:]
        random.Random(7).shuffle(order)
        res = await asyncio.gather(*(c.post(evs[s]) for s in order))
        got = dict(zip(order, res))
        lat("rush 30 same account (max)", max(r[2] for r in res))
        for s in seqs:
            b = got[s][1]
            if s <= 21:
                exp = ("APPROVE", ["NONE"], 100000 - 5000 * (s - 1))
            else:
                exp = ("DECLINE", ["INSUFFICIENT_FUNDS"], 0)
            assert (b["decision"], b["reason_codes"], b["balance_after"]) == exp, (s, b)
    run(go())


def test_rush_internal_conservation_with_holds():
    async def go():
        accts = {"A-1": 50000, "A-2": 50000, "A-3": 50000}
        n, c = await boot(accts, [HOLD_BIG], cap=3)
        bal = dict(accts)
        seqs = list(range(2, 32))
        evs, exp = {}, {}
        cap = 0
        rng = random.Random(11)
        for s in seqs:
            src, dst = rng.sample(sorted(accts), 2)
            amt = rng.choice([3000, 7000, 12000, 15000])
            evs[s] = n.transfer(s, src, amt, payee=dst, rail="INTERNAL", first_seen="2026-01-01")
            # reference model (PS §10.1-10.3): all in one hour 22:xx/23:xx buckets
            if bal[src] < amt:
                exp[s] = ("DECLINE", bal[src])
                continue
            hour = n.ts(s)[:13]
            if amt >= 10000:
                used = sum(1 for k, v in exp.items() if v[0] == "HOLD" and n.ts(k)[:13] == hour)
                if used < 3:
                    bal[src] -= amt
                    exp[s] = ("HOLD", bal[src])
                    continue
            bal[src] -= amt
            bal[dst] += amt
            exp[s] = ("APPROVE", bal[src])
        order = seqs[:]
        rng.shuffle(order)
        res = await asyncio.gather(*(c.post(evs[s]) for s in order))
        got = dict(zip(order, res))
        for s in seqs:
            b = got[s][1]
            assert (b["decision"], b["balance_after"]) == exp[s], (s, b, exp[s])
    run(go())


# ---------------------------------------------------------------- isolation (PS §6, §7.2)
def test_parallel_sessions_same_account_ids():
    async def go():
        comp = Compiler(llm=None)
        c = Client(comp)
        nights = []
        for k in range(8):
            rules = [DECL_HUGE] if k == 0 else []
            n = Night(f"J-ISO-{k}", {"A-1": 100000 if k == 0 else 10000 * (k + 1), "A-2": 500}, rules, comp)
            nights.append(n)
        r = await asyncio.gather(*(c.post(n.start) for n in nights))
        assert all(sb(x) == (200, ACK) for x in r)

        async def night_run(k, n):
            evs = [n.transfer(2, "A-1", 70000 if k == 0 else 1000), n.transfer(3, "A-1", 1000),
                   n.credit(4, "A-2", 7 * k + 7), n.transfer(5, "A-1", 2000, payee="A-2", rail="INTERNAL",
                                                          first_seen="2026-01-01")]
            out = await asyncio.gather(*(c.post(e, delay=random.random() * 0.1) for e in reversed(evs)))
            return list(reversed(out))
        allres = await asyncio.gather(*(night_run(k, n) for k, n in enumerate(nights)))
        for k, out in enumerate(allres):
            start = 10000 * (k + 1)
            b2, b3, b4, b5 = (o[1] for o in out)
            if k == 0:
                assert (b2["decision"], b2["actions"]) == ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}]), b2
                assert (b3["decision"], b3["reason_codes"]) == ("DECLINE", ["ACCOUNT_FROZEN"]), b3
                assert b4["balance_after"] == 507
            else:
                assert (b2["decision"], b2["balance_after"]) == ("APPROVE", start - 1000), (k, b2)
                assert (b3["decision"], b3["balance_after"]) == ("APPROVE", start - 2000), (k, b3)
                assert b4["balance_after"] == 500 + 7 * k + 7, (k, b4)
                assert (b5["decision"], b5["balance_after"]) == ("APPROVE", start - 4000), (k, b5)
    run(go())


def test_confirmed_fraud_isolated():
    async def go():
        comp = Compiler(llm=None)
        cf = ("R-CF", "judge: decline transfers to payees the analysts confirmed as fraudsters",
              {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}, "DECLINE", "MULE_ACTIVITY",
              False, False)
        c = Client(comp)
        a = Night("J-CF-A", {"A-1": 100000}, [cf], comp)
        b = Night("J-CF-B", {"A-1": 100000}, [cf], comp)
        await c.post(a.start)
        await c.post(b.start)
        await c.post(a.transfer(2, "A-1", 100, payee="X-66"))
        await c.post(a.verdict(3, 2, "FRAUD"))
        st, ra, _ = await c.post(a.transfer(4, "A-1", 100, payee="X-66"))
        st, rb, _ = await c.post(b.transfer(2, "A-1", 100, payee="X-66"))
        assert ra["decision"] == "DECLINE" and rb["decision"] == "APPROVE", (ra, rb)
    run(go())


# ---------------------------------------------------------------- rules still compiling (RL §1, §1.8; PS §12)
def test_rules_update_ooo_slow_compile():
    async def go():
        comp = SlowCompiler({HOLD_BIG[1]: 2.5})
        n, c = await boot({"A-1": 100000}, [], compiler=comp)
        ru = n.rules_update(3, "R-2", [HOLD_BIG])
        r = await asyncio.gather(c.post(n.transfer(4, "A-1", 20000)), c.post(ru, delay=0.1),
                                 c.post(n.login(5, "A-1"), delay=0.15), c.post(n.login(2, "A-1"), delay=0.2))
        lat("slow compile 2.5s: money4, RU3, login5, login2", *(x[2] for x in r))
        assert sb(r[1]) == (200, ACK)
        b = r[0][1]
        assert (b["decision"], b["matched_rules"], b["balance_after"]) == ("HOLD", ["R-HOLD"], 80000), b
        assert max(x[2] for x in r) < 7.5
    run(go())


def test_rules_update_compile_exceeds_deadline_then_later_events():
    """Compile takes 9 s. Event right after cannot wait (8 s limit). But an event 12 s later is still
    governed by the RULES_UPDATE (RL §1: 'the ruleset in force is ... the latest RULES_UPDATE before it')."""
    async def go():
        comp = SlowCompiler({HOLD_BIG[1]: 9.0})
        n, c = await boot({"A-1": 100000}, [], compiler=comp)
        st, b, dt3 = await c.post(n.rules_update(2, "R-2", [HOLD_BIG]))
        st, b4, dt4 = await c.post(n.transfer(3, "A-1", 20000))
        lat("compile 9s: RU ack, first money", dt3, dt4)
        assert dt4 < 8.0
        print("\nfirst money during compile ->", graded(b4))
        await asyncio.sleep(6.0)                                        # compile finished by now
        st, b5, dt5 = await c.post(n.transfer(4, "A-1", 20000))
        print("money 12 s after RULES_UPDATE ->", graded(b5))
        assert b5["decision"] == "HOLD" and b5["matched_rules"] == ["R-HOLD"], b5
    run(go())


def test_session_start_compile_exceeds_deadline_then_later_events():
    async def go():
        comp = SlowCompiler({DECL_ALL[1]: 9.0})
        n = Night("J-SS", {"A-1": 100000}, [DECL_ALL], comp)
        c = Client(comp)
        st, b, dt = await c.post(n.start)
        lat("SESSION_START ack with 9s compile", dt)
        assert (st, b) == (200, ACK)
        st, b2, dt2 = await c.post(n.transfer(2, "A-1", 100))
        lat("first money during SESSION_START compile", dt2)
        assert dt2 < 8.0
        await asyncio.sleep(3.0)
        st, b3, _ = await c.post(n.transfer(3, "A-1", 100))
        print("\nmoney after SESSION_START compile finished ->", graded(b3))
        assert b3["decision"] == "DECLINE" and b3["matched_rules"] == ["R-ALL"], b3
    run(go())


def test_rules_update_dropped_then_late():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        ru = n.rules_update(2, "R-2", [HOLD_BIG])
        st, b, dt = await c.post(n.transfer(3, "A-1", 20000))
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 80000), b
        assert sb(await c.post(ru)) == STALE
        st, b, dt = await c.post(n.transfer(4, "A-1", 20000))
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 60000), b
    run(go())


def test_8s_limit_gap_plus_compile_chain():
    """3 dropped, 4 = slow RULES_UPDATE (5 s), 5 money, 6..20 logins: everything < 8 s."""
    async def go():
        comp = SlowCompiler({HOLD_BIG[1]: 5.0})
        n, c = await boot({"A-1": 100000}, [], compiler=comp)
        evs = [n.rules_update(4, "R-2", [HOLD_BIG]), n.transfer(5, "A-1", 20000)] + \
              [n.login(s, "A-1") for s in range(6, 21)]
        order = list(reversed(evs))
        res = await asyncio.gather(*(c.post(e, delay=0.005 * k) for k, e in enumerate(order)))
        lat("gap+compile chain (max)", max(r[2] for r in res))
        for e, r in zip(order, res):
            assert r[0] == 200 and r[2] < 7.6, (e["seq"], r)
        b5 = res[order.index(evs[1])][1]
        assert b5["decision"] == "HOLD", b5
    run(go())


# ---------------------------------------------------------------- bodies & methods (PS §5, §8.4)
MALFORMED_CASES = [
    ("empty", b""), ("array", b"[]"), ("null", b"null"), ("string", b'"x"'), ("number", b"5"),
    ("trunc", b'{"session_id":"J'), ("nan", b'{"seq":NaN}'), ("garbage-tail", b'{"a":1} x'),
    ("latin1", '{"session_id":"\xe9"}'.encode("latin-1")), ("lone-surrogate-bytes", b'{"a":"\xed\xa0\x80"}'),
    ("deep-array", b"[" * 100000 + b"]" * 100000),
]


@pytest.mark.parametrize("name,body", MALFORMED_CASES, ids=[c[0] for c in MALFORMED_CASES])
def test_malformed(name, body):
    async def go():
        c = Client(Compiler(llm=None))
        st, b, dt, _ = await c.raw(body)
        lat(f"malformed {name}", dt)
        assert (st, b) == (400, {"error": "MALFORMED_JSON"}), (name, st, b)
    run(go())


def test_valid_json_odd_but_legal():
    """Legal JSON objects the service should not call MALFORMED: BOM-less unicode escapes, deep unknown field."""
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        e = n.login(2, "A-1")
        e["x_deep"] = json.loads("[" * 900 + "]" * 900)
        st, b, dt, _ = await c.raw(json.dumps(e))
        print("\ndeep(900) unknown field ->", st, b)
        e3 = n.login(3, "A-1")
        txt = json.dumps(e3)[:-1] + ',"x_deep2":' + "[" * 5000 + "]" * 5000 + "}"
        st3, b3, dt3, _ = await c.raw(txt.encode())
        print("deep(5000) unknown field ->", st3, b3)
        e4 = n.login(4, "A-1")
        st4, b4, _, _ = await c.raw(json.dumps(e4, ensure_ascii=False).encode("utf-8"),
                                    headers={"content-type": "text/plain"})
        assert (st, b) == (200, ACK)
        assert (st4, b4) == (200, ACK)
        assert (st3, b3) == (200, ACK), "valid JSON object with deep unknown field (PS §7.2: ignore)"
    run(go())


def test_bom_and_dup_keys():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        st, b, _, _ = await c.raw(b"\xef\xbb\xbf" + json.dumps(n.login(2, "A-1")).encode())
        print("\nUTF-8 BOM ->", st, b)
        txt = json.dumps(n.login(3, "A-1"))[:-1] + ',"geo":"Khulna"}'
        st2, b2, _, _ = await c.raw(txt.encode())
        print("duplicate key ->", st2, b2)
    run(go())


def test_huge_body():
    async def go():
        n, c = await boot({"A-1": 100000}, [])
        e = n.login(2, "A-1")
        e["x_pad"] = "a" * (3 * 1024 * 1024)
        st, b, dt, _ = await c.raw(json.dumps(e))
        lat("3MB body", dt)
        print("\n3MB valid body ->", st, b)
        assert st in (200, 400) and dt < 2
    run(go())


def test_methods_and_health():
    async def go():
        c = Client(Compiler(llm=None))
        st, b, _, _ = await c.raw(None, method="GET", path="/health")
        assert (st, b) == (200, {"status": "ok"})
        for m, p in (("GET", "/decide"), ("PUT", "/decide"), ("POST", "/health"), ("POST", "/nope")):
            st, b, _, raw = await c.raw(b"{}", method=m, path=p)
            print(f"\n{m} {p} -> {st} {raw[:60]!r}")
    run(go())


# ---------------------------------------------------------------- official Night 0 with 100 ms stagger (PS §14)
def test_official_night0_wave_100ms_and_dups():
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tests"))
    from conftest import gold_compiler
    off = json.load(open(r"F:/Ruet HAckathon/Problem Statement/Night_Watch_Night_0.json", encoding="utf-8"))

    async def go():
        c = Client(gold_compiler())
        by = {d["event"]["seq"]: d for d in off["deliveries"]}
        done = set()
        for d in off["deliveries"]:
            s = d["event"]["seq"]
            if s in done:
                continue
            if d["wave"] == "ooo":
                order = off["waves"][d["block"]]["order"]
                res = await asyncio.gather(*(c.post(by[q]["event"], delay=0.1 * k) for k, q in enumerate(order)))
                lat("official N0 ooo wave", *(r[2] for r in res))
                for q, r in zip(order, res):
                    assert r[0] == by[q]["status"] and graded(r[1]) == graded(by[q]["body"]), (q, r)
                done.update(order)
            else:
                r = await c.post(d["event"])
                assert r[0] == d["status"] and graded(r[1]) == graded(d["body"]), (s, r)
                done.add(s)
        for d in reversed(off["deliveries"]):
            r = await c.post(d["event"])
            assert r[0] == d["status"] and graded(r[1]) == graded(d["body"]), ("dup", d["event"]["seq"], r)
    run(go())


def test_rules_arrive_late_in_gap_window_latency():
    """Money 4 arrives first; slow RULES_UPDATE 3 (20 s compile) arrives 1.4 s later (inside gap window).
    Measures worst-case wait of a money event: must still be < 8 s with margin for network RTT."""
    async def go():
        comp = SlowCompiler({HOLD_BIG[1]: 20.0})
        n, c = await boot({"A-1": 100000}, [], compiler=comp)
        assert sb(await c.post(n.login(2, "A-1"))) == (200, ACK)
        r = await asyncio.gather(c.post(n.transfer(4, "A-1", 20000)), c.post(n.login(5, "A-1"), delay=0.01),
                                 c.post(n.rules_update(3, "R-2", [HOLD_BIG]), delay=1.4))
        lat("money4 / login5 / RU3@+1.4 (20s compile)", *(x[2] for x in r))
        print("\nmoney 4 ->", r[0][0], graded(r[0][1]))
        assert all(x[0] == 200 for x in r) and max(x[2] for x in r) < 8.0
    run(go())


def test_worst_case_hold_back_chain_latency():
    """E (seq 5, login) at t0; 3,4 missing. RU3 (slow compile) at t0+1.45, money 4 at t0+1.49.
    The login is held until the money event gives up waiting for rules: how close to 8 s does it get?"""
    async def go():
        comp = SlowCompiler({HOLD_BIG[1]: 30.0})
        n, c = await boot({"A-1": 100000}, [], compiler=comp)
        assert sb(await c.post(n.login(2, "A-1"))) == (200, ACK)
        r = await asyncio.gather(c.post(n.login(5, "A-1")), c.post(n.rules_update(3, "R-2", [HOLD_BIG]), delay=1.30),
                                 c.post(n.transfer(4, "A-1", 20000), delay=1.40))
        lat("worst chain: login5@0, RU3@1.30, money4@1.40", *(x[2] for x in r))
        print("\nlogin5 ->", r[0][:2], "RU3 ->", r[1][:2], "money4 ->", r[2][:2])
        assert r[0][0] == 200 and r[0][2] < 7.6
    run(go())
