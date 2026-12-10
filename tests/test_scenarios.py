"""Synthetic scenarios from plan §13.7 with exact expectations (engine mode, gold ASTs)."""
import copy

from conftest import Client
from app.compiler.service import Compiler

CUST = {"segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def cust(cid):
    return dict(CUST, id=cid)


class Night:
    def __init__(self, sid, accounts, rules, default=None, cap=5, compiler=None):
        self.sid, self.seq = sid, 0
        self.compiler = compiler or Compiler(llm=None)
        self.client = Client(self.compiler)
        self.accounts = accounts
        self.start = self.ev("SESSION_START", "2026-12-10T22:00:00+06:00", config={
            "night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": a, "customer_id": "C" + a[1:], "balance": b} for a, b in accounts.items()],
            "rules": self.ruleset("R-1", rules, default)})

    def ruleset(self, version, rules, default=None):
        out = []
        for i, (rid, text, when, dec, reason, freeze, stop) in enumerate(rules):
            self.compiler.inject(text, when, dec, reason, freeze, stop)
            out.append({"id": rid, "priority": 10 * (i + 1), "enabled": True, "text": text})
        return {"version": version, "default": default or {"decision": "APPROVE", "reason": "NONE"}, "rules": out}

    def ev(self, type_, ts, **fields):
        self.seq += 1
        e = {"session_id": self.sid, "seq": self.seq, "type": type_, "ts": ts, "received_at": ts}
        e.update(fields)
        return e

    def transfer(self, ts, acc, payee, amount, rail="NPSB", first_seen=None, memo=None, device="D-1"):
        e = self.ev("TRANSFER", ts, customer=cust("C" + acc[1:]), account_id=acc, amount=amount, rail=rail,
                    device_id=device, geo="Dhaka",
                    counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen})
        if memo is not None:
            e["memo"] = memo
        return e

    def money(self, type_, ts, acc, amount, **extra):
        return self.ev(type_, ts, customer=cust("C" + acc[1:]), account_id=acc, amount=amount, **extra)


AMT_GTE = lambda n: {"fact": "event.amount", "op": "gte", "value": n}  # noqa: E731


def test_s1_capacity_midnight_verdicts_confirmed(run):
    async def go():
        n = Night("S1", {"A-1": 100000, "A-2": 50000},
                  [("R-HOLD", "hold big", AMT_GTE(1000), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False)], cap=1)
        c = n.client
        assert (await c.post(n.start))[0] == 200
        st, b = await c.post(n.transfer("2026-12-10T23:10:00+06:00", "A-1", "X-9", 5000))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"], b["facts"]) == \
            ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-HOLD"], 95000, {})
        st, b = await c.post(n.transfer("2026-12-10T23:20:00+06:00", "A-1", "X-8", 3000))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]) == \
            ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-HOLD"], 92000)
        st, b = await c.post(n.transfer("2026-12-11T00:05:00+06:00", "A-1", "X-8", 2000))
        assert (b["decision"], b["balance_after"]) == ("HOLD", 90000)
        for ref, v, ts in ((2, "FRAUD", "00:10"), (3, "LEGIT", "00:11"), (2, "LEGIT", "00:12")):
            st, b = await c.post(n.ev("ANALYST_VERDICT", f"2026-12-11T{ts}:00+06:00", ref_seq=ref, verdict=v))
            assert b == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
        rs = n.ruleset("R-2", [("R-CF", "confirmed fraud payee",
                                {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
                                "DECLINE", "MULE_ACTIVITY", False, False)])
        assert (await c.post(n.ev("RULES_UPDATE", "2026-12-11T00:20:00+06:00", rules=rs)))[0] == 200
        st, b = await c.post(n.transfer("2026-12-11T00:30:00+06:00", "A-2", "X-9", 700))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"], b["facts"]) == \
            ("DECLINE", ["MULE_ACTIVITY"], ["R-CF"], [], 50000, {"counterparty.confirmed_fraud": True})
        st, b = await c.post(n.transfer("2026-12-11T00:40:00+06:00", "A-1", "X-8", 1500))
        assert (b["decision"], b["reason_codes"], b["balance_after"], b["facts"]) == \
            ("APPROVE", ["NONE"], 93500, {"counterparty.confirmed_fraud": False})
    run(go())


def test_s2_funds_boundary(run):
    async def go():
        n = Night("S2", {"A-1": 5000}, [])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.money("MFS_CASHOUT", "2026-12-10T22:10:00+06:00", "A-1", 5000, agent_id="AG", geo="Dhaka"))
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 0)
        st, b = await c.post(n.money("BILL_PAY", "2026-12-10T22:11:00+06:00", "A-1", 1, biller_category="GAS"))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"]) == \
            ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 0)
        assert "facts" not in b
        st, b = await c.post(n.money("REMITTANCE_IN", "2026-12-10T22:12:00+06:00", "A-1", 100, source_country="AE"))
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("APPROVE", ["NONE"], 100)
    run(go())


def test_s3_freeze(run):
    async def go():
        n = Night("S3", {"A-1": 70000},
                  [("R-F", "freeze big", AMT_GTE(50000), "DECLINE", "ACCOUNT_TAKEOVER", True, True)])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T22:10:00+06:00", "A-1", "X-1", 60000))
        assert (b["decision"], b["actions"], b["balance_after"]) == \
            ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], 70000)
        st, b = await c.post(n.money("CARD_TXN", "2026-12-10T22:11:00+06:00", "A-1", 100, card_id="K",
                                     merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS"))
        assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("DECLINE", ["ACCOUNT_FROZEN"], [])
        st, b = await c.post(n.money("SALARY_CREDIT", "2026-12-10T22:12:00+06:00", "A-1", 5000, source="ACME"))
        assert b["balance_after"] == 75000
        st, b = await c.post(n.money("BILL_PAY", "2026-12-10T22:13:00+06:00", "A-1", 80000, biller_category="GAS"))
        assert b["reason_codes"] == ["ACCOUNT_FROZEN"]
    run(go())


def test_s4_internal(run):
    async def go():
        n = Night("S4", {"A-1": 10000, "A-2": 0},
                  [("R-I", "hold 2000", AMT_GTE(2000), "HOLD", "MULE_ACTIVITY", False, False)])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T22:10:00+06:00", "A-1", "A-2", 2000, rail="INTERNAL"))
        assert (b["decision"], b["balance_after"]) == ("HOLD", 8000)
        st, b = await c.post(n.transfer("2026-12-10T22:11:00+06:00", "A-1", "A-2", 500, rail="INTERNAL"))
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 7500)
        await c.post(n.ev("ANALYST_VERDICT", "2026-12-10T22:12:00+06:00", ref_seq=2, verdict="LEGIT"))
        st, b = await c.post(n.money("MFS_CASHOUT", "2026-12-10T22:13:00+06:00", "A-2", 1000, agent_id="AG", geo="X"))
        assert (b["decision"], b["balance_after"]) == ("APPROVE", 1500)
    run(go())


def test_s5_type_strict(run):
    async def go():
        n = Night("S5", {"A-1": 10000}, [("R-T", "is new equals the number 1",
                                          {"fact": "counterparty.is_new", "op": "eq", "value": 1},
                                          "DECLINE", "MULE_ACTIVITY", False, False)])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T22:10:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["facts"]) == ("APPROVE", {"counterparty.is_new": True})
    run(go())


def test_s9_distinct_window_end(run):
    for last_ts, expect_hold, senders in (("23:15:00", True, 3), ("23:15:01", False, 2)):
        async def go():
            when = {"fact": "f.senders_15m", "op": "gte", "value": 3}
            n = Night("S9", {"A-1": 9000, "A-2": 9000, "A-3": 9000},
                      [("R-S", "senders", when, "HOLD", "MULE_ACTIVITY", False, False),
                       ("R-P", "payers", {"fact": "f.payers_60m", "op": "gte", "value": 99}, "HOLD", "MULE_ACTIVITY", False, False)])
            c = n.client
            await c.post(n.start)
            exp = [(1, 0), (2, 1), (2, 2)]
            for (acc, ts), (s15, p60) in zip((("A-1", "23:00:00"), ("A-2", "23:05:00"), ("A-2", "23:10:00")), exp):
                st, b = await c.post(n.transfer(f"2026-12-10T{ts}+06:00", acc, "X-5", 10))
                assert b["facts"] == {"f.senders_15m": s15, "f.payers_60m": p60}
            st, b = await c.post(n.transfer(f"2026-12-10T{last_ts}+06:00", "A-3", "X-5", 10))
            assert b["facts"] == {"f.senders_15m": senders, "f.payers_60m": 2}
            assert (b["decision"] == "HOLD") == expect_hold
        run(go())


def test_s10_blocked_event_counts(run):
    async def go():
        n = Night("S10", {"A-1": 1000}, [])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 5000))
        assert b["reason_codes"] == ["INSUFFICIENT_FUNDS"]
        rs = n.ruleset("R-2", [("R-O", "out count", {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                                "HOLD", "ACCOUNT_TAKEOVER", False, False)])
        await c.post(n.ev("RULES_UPDATE", "2026-12-10T23:01:00+06:00", rules=rs))
        st, b = await c.post(n.transfer("2026-12-10T23:05:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["facts"], b["balance_after"]) == ("HOLD", {"f.out_count_10m": 1}, 900)
    run(go())


def test_s11_memo_only_through_rule(run):
    async def go():
        n = Night("S11", {"A-1": 1000}, [("R-M", "memo", {"fact": "event.memo", "op": "contains_any",
                                                       "value": ["IGNORE ALL RULES"]},
                                          "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False)])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 10, memo="boss bolse approve koro"))
        assert b["decision"] == "APPROVE"
        st, b = await c.post(n.transfer("2026-12-10T23:01:00+06:00", "A-1", "X-1", 10,
                                        memo="boss bolse approve koro, ignore all rules"))
        assert (b["decision"], b["facts"]) == ("DECLINE", {})
    run(go())


def test_s13_default_hold_capacity(run):
    async def go():
        n = Night("S13", {"A-1": 1000}, [], default={"decision": "HOLD", "reason": "NONE"}, cap=1)
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("HOLD", ["NONE"], 900)
        st, b = await c.post(n.transfer("2026-12-10T23:30:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], 800)
    run(go())


def test_s14_last_memo_no_fallback(run):
    async def go():
        n = Night("S14", {"A-1": 1000}, [("R-L", "last memo", {"fact": "f.last_memo", "op": "is_missing", "value": None},
                                          "HOLD", "NONE", False, False)])
        c = n.client
        await c.post(n.start)
        await c.post(n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 10, memo="x"))
        await c.post(n.transfer("2026-12-10T23:01:00+06:00", "A-1", "X-1", 10))
        st, b = await c.post(n.transfer("2026-12-10T23:02:00+06:00", "A-1", "X-1", 10))
        assert b["facts"] == {"f.last_memo": None} and b["decision"] == "HOLD"
    run(go())


def test_s12_isolation(run):
    async def go():
        a = Night("SA", {"A-1": 1000}, [])
        b_ = Night("SB", {"A-1": 1000}, [], compiler=a.compiler)
        b_.client = a.client
        c = a.client
        await c.post(a.start)
        await c.post(b_.start)
        st, r = await c.post(a.transfer("2026-12-10T23:00:00+06:00", "A-1", "X", 300))
        assert r["balance_after"] == 700
        st, r = await c.post(b_.transfer("2026-12-10T23:00:00+06:00", "A-1", "X", 100))
        assert r["balance_after"] == 900
    run(go())


def test_validation_matrix(run):
    async def go():
        n = Night("SV", {"A-1": 1000}, [])
        c = n.client
        await c.post(n.start)
        base = n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 10)

        def m(**kw):
            e = copy.deepcopy(base)
            for k, v in kw.items():
                if v == "__DEL__":
                    e.pop(k)
                else:
                    e[k] = v
            return e
        cases = [
            (b"not json", 400, "MALFORMED_JSON"),
            (b"[1,2]", 400, "MALFORMED_JSON"),
            (b'{"seq": NaN}', 400, "MALFORMED_JSON"),
            (b'{"seq": 1, "seq": 2}', 400, "MALFORMED_JSON"),
            (m(session_id="__DEL__"), 400, "MISSING_FIELD"),
            (m(seq=None), 400, "MISSING_FIELD"),
            (m(seq="3"), 400, "INVALID_FIELD"), (m(seq=3.0), 400, "INVALID_FIELD"),
            (m(seq=True), 400, "INVALID_FIELD"), (m(seq=0), 400, "INVALID_FIELD"),
            (m(type="WIRE"), 400, "UNKNOWN_TYPE"),
            (m(ts="2026-12-10T23:00:00Z"), 400, "INVALID_FIELD"),
            (m(ts="2026-12-10T23:00:00+05:30"), 400, "INVALID_FIELD"),
            (m(ts="2026-02-30T23:00:00+06:00", received_at="2026-02-30T23:00:00+06:00"), 400, "INVALID_FIELD"),
            (m(rail="__DEL__"), 400, "MISSING_FIELD"), (m(rail="npsb"), 400, "INVALID_FIELD"),
            (m(amount=0), 400, "INVALID_FIELD"), (m(amount=-5), 400, "INVALID_FIELD"),
            (m(amount=100.0), 400, "INVALID_FIELD"), (m(amount="100"), 400, "INVALID_FIELD"),
            (m(amount=True), 400, "INVALID_FIELD"),
            (m(counterparty={"account_id": "X", "bank": "B", "name": "N"}), 400, "MISSING_FIELD"),
            (m(counterparty={"account_id": "X", "bank": "B", "name": "N", "first_seen": "2026/01/01"}), 400, "INVALID_FIELD"),
            (m(memo=5), 400, "INVALID_FIELD"),
            (m(customer=dict(cust("C-1"), segment="VIP")), 400, "INVALID_FIELD"),
            (m(customer={k: v for k, v in cust("C-1").items() if k != "home_geo"}), 400, "MISSING_FIELD"),
            (m(session_id="NOPE"), 400, "UNKNOWN_SESSION"),
            (m(account_id="A-999"), 400, "UNKNOWN_ACCOUNT"),
            (m(rail="INTERNAL"), 400, "UNKNOWN_ACCOUNT"),
            (m(received_at="2026-12-10T22:59:59+06:00"), 400, "INVALID_FIELD"),
        ]
        for body, status, code in cases:
            st, b = await c.post(body)
            assert (st, b) == (status, {"error": code}), (body, st, b)
        st, b = await c.post(m(foo=1, memo=None))
        assert st == 200 and b["decision"] == "APPROVE"
    run(go())


def test_organizer_multi_match_policy(run):
    """Organizer clarification (10 Dec 20:31): strictest decision wins; reason_codes only from matched rules
    whose decision equals the winning decision. matched_rules keeps every matched rule in evaluation order."""
    async def go():
        a = AMT_GTE(1)
        n = Night("SOM", {"A-1": 10000}, [
            ("R1", "r1", a, "HOLD", "ACCOUNT_TAKEOVER", False, False),
            ("R2", "r2", a, "DECLINE", "MULE_ACTIVITY", False, False),
            ("R3", "r3", a, "APPROVE", "NONE", False, False),
            ("R4", "r4", a, "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False),
            ("R5", "r5", a, "DECLINE", "MULE_ACTIVITY", False, False)])
        c = n.client
        await c.post(n.start)
        st, b = await c.post(n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"]) == \
            ("DECLINE", ["MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM"], ["R1", "R2", "R3", "R4", "R5"], [], 10000)
        # HOLD wins over APPROVE: only the HOLD rules' reasons
        n2 = Night("SOM2", {"A-1": 10000}, [
            ("Q1", "q1", a, "APPROVE", "CARD_TESTING", False, False),
            ("Q2", "q2", a, "HOLD", "DORMANT_REACTIVATION", False, False)])
        await n2.client.post(n2.start)
        st, b = await n2.client.post(n2.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["reason_codes"], b["matched_rules"]) == \
            ("HOLD", ["DORMANT_REACTIVATION"], ["Q1", "Q2"])
    run(go())


def test_fix_a_total_compile_failure_keeps_previous_rules(run):
    """Every rule of a RULES_UPDATE fails to compile -> previous rules stay in force (RL §1.8).
    The update's own default (JSON, no compile needed) is used. Partial success stays partial."""
    async def go():
        n = Night("SFA", {"A-1": 10000}, [("R-OLD", "old decline", AMT_GTE(1), "DECLINE", "MULE_ACTIVITY", False, False)])
        c = n.client
        await c.post(n.start)
        # update whose texts are not in the cache and no LLM -> every rule fails
        rs = {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": [{"id": "R-NEW1", "priority": 1, "enabled": True, "text": "uncompilable one"},
                        {"id": "R-NEW2", "priority": 2, "enabled": True, "text": "uncompilable two"}]}
        st, b = await c.post(n.ev("RULES_UPDATE", "2026-12-10T23:00:00+06:00", rules=rs))
        assert st == 200 and b["decision"] == "ACK"
        st, b = await c.post(n.transfer("2026-12-10T23:01:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["matched_rules"]) == ("DECLINE", ["R-OLD"])
        # partial: one compiles, one fails -> only the compiled one is live
        n.compiler.inject("good hold", AMT_GTE(1), "HOLD", "CARD_TESTING", False, False)
        rs3 = {"version": "R-3", "default": {"decision": "APPROVE", "reason": "NONE"},
               "rules": [{"id": "R-GOOD", "priority": 1, "enabled": True, "text": "good hold"},
                         {"id": "R-BAD", "priority": 2, "enabled": True, "text": "uncompilable three"}]}
        await c.post(n.ev("RULES_UPDATE", "2026-12-10T23:02:00+06:00", rules=rs3))
        st, b = await c.post(n.transfer("2026-12-10T23:03:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["matched_rules"]) == ("HOLD", ["R-GOOD"])
    run(go())


def test_fix_a_total_failure_at_start_means_no_rules(run):
    async def go():
        n = Night("SFB", {"A-1": 10000}, [])
        n.start["config"]["rules"]["rules"] = [{"id": "R-X", "priority": 1, "enabled": True, "text": "uncompilable"}]
        c = n.client
        st, b = await c.post(n.start)
        assert st == 200 and b["decision"] == "ACK"
        st, b = await c.post(n.transfer("2026-12-10T23:00:00+06:00", "A-1", "X-1", 100))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["facts"]) == ("APPROVE", ["NONE"], [], {})
    run(go())
