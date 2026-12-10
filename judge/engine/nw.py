"""Judge harness: drive the ASGI app with injected gold ASTs (no LLM)."""
import asyncio
import itertools
import json

import httpx

from app.compiler.service import Compiler
from app.main import create_app
from app.registry import BUILTINS, FEATURE_BY_NAME
from app.sequencer import Store

ABSENT = object()
_ids = itertools.count(1)

CUST = {"segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

ALL_FEATURES = sorted(FEATURE_BY_NAME)
ALL_BUILTINS = sorted(BUILTINS)


def run(coro):
    return asyncio.run(coro)


def T(hm, day=10):
    """'23:05' or '23:05:30' -> Dhaka timestamp."""
    if hm.count(":") == 1:
        hm += ":00"
    return f"2026-12-{day:02d}T{hm}+06:00"


def cust(cid, **over):
    c = dict(CUST, id=cid)
    c.update(over)
    return c


def R(rid, when, decision="APPROVE", reason="NONE", freeze=False, stop=False, priority=10, enabled=True):
    return {"id": rid, "when": when, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop,
            "priority": priority, "enabled": enabled}


def leaf(fact, op, value=None):
    d = {"fact": fact, "op": op}
    if op != "is_missing":
        d["value"] = value
    return d


def probe_rule(names, rid="R-PROBE"):
    """A rule that reads every given fact and never changes the outcome (APPROVE/NONE, no stop)."""
    return R(rid, {"all": [{"any": [leaf(n, "is_missing") for n in names]},
                           {"all": []}, {"not": {"any": []}}, {"any": []}]},
             "APPROVE", "NONE", False, False, priority=999999)


class Night:
    def __init__(self, rules=(), default=("APPROVE", "NONE"), accounts=None, cap=5, start="22:00",
                 compiler=None, probe=True):
        self.compiler = compiler or Compiler(llm=None)
        self.store = Store(self.compiler)
        self.app = create_app(self.store)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t")
        self.sid = f"JUDGE-{next(_ids)}"
        self.seq = 1
        rules = list(rules)
        if probe:
            rules.append(probe_rule(ALL_FEATURES + ALL_BUILTINS))
        self.accounts = accounts if accounts is not None else {"A-1": 100000, "A-2": 100000, "A-3": 100000}
        self.start_ev = {
            "session_id": self.sid, "seq": 1, "type": "SESSION_START", "ts": T(start), "received_at": T(start),
            "config": {"night_start": T(start), "night_end": T("05:00", 11), "hold_capacity_per_hour": cap,
                       "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": a, "customer_id": "C" + a[1:], "balance": b}
                                    for a, b in self.accounts.items()],
                       "rules": self.ruleset("R-1", rules, default)}}

    _text_ids = itertools.count(1)

    def ruleset(self, version, rules, default=("APPROVE", "NONE")):
        out = []
        for r in rules:
            text = f"judge rule #{next(Night._text_ids)} " + json.dumps(r, sort_keys=True)
            self.compiler.inject(text, r["when"], r["decision"], r["reason"], r["freeze"], r["stop"])
            out.append({"id": r["id"], "priority": r["priority"], "enabled": r["enabled"], "text": text})
        return {"version": version, "default": {"decision": default[0], "reason": default[1]}, "rules": out}

    async def post_raw(self, body):
        if isinstance(body, dict) or isinstance(body, list):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        r = await self.http.post("/decide", content=body)
        try:
            return r.status_code, r.json()
        except Exception:
            return r.status_code, r.text

    async def begin(self):
        st, b = await self.post_raw(self.start_ev)
        assert (st, b) == (200, ACK), (st, b)

    # ---- builders: they take the next seq unless seq= is given; consume=False leaves the seq free
    def ev(self, type_, ts, seq=None, consume=True, **fields):
        if seq is None:
            seq = self.seq + 1
            if consume:
                self.seq = seq
        e = {"session_id": self.sid, "seq": seq, "type": type_, "ts": ts, "received_at": ts}
        for k, v in fields.items():
            if v is not ABSENT:
                e[k] = v
        return e

    def transfer(self, ts, acc="A-1", payee="X-1", amount=1000, rail="NPSB", first_seen=None, memo=ABSENT,
                 device="D-1", geo="Dhaka", customer=None, **kw):
        return self.ev("TRANSFER", ts, customer=customer or cust("C" + acc[1:]), account_id=acc, amount=amount,
                       rail=rail, device_id=device, geo=geo,
                       counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen},
                       memo=memo, **kw)

    def mfs(self, ts, acc="A-1", amount=1000, agent="AG-1", geo="Dhaka", memo=ABSENT, customer=None, **kw):
        return self.ev("MFS_CASHOUT", ts, customer=customer or cust("C" + acc[1:]), account_id=acc,
                       amount=amount, agent_id=agent, geo=geo, memo=memo, **kw)

    def card(self, ts, acc="A-1", amount=1000, card="K-1", entry="ONLINE", customer=None, **kw):
        return self.ev("CARD_TXN", ts, customer=customer or cust("C" + acc[1:]), account_id=acc, amount=amount,
                       card_id=card, merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
                       entry_mode=entry, **kw)

    def bill(self, ts, acc="A-1", amount=1000, customer=None, **kw):
        return self.ev("BILL_PAY", ts, customer=customer or cust("C" + acc[1:]), account_id=acc, amount=amount,
                       biller_category="ELECTRICITY", **kw)

    def salary(self, ts, acc="A-1", amount=1000, **kw):
        return self.ev("SALARY_CREDIT", ts, customer=cust("C" + acc[1:]), account_id=acc, amount=amount,
                       source="ACME", **kw)

    def remit(self, ts, acc="A-1", amount=1000, **kw):
        return self.ev("REMITTANCE_IN", ts, customer=cust("C" + acc[1:]), account_id=acc, amount=amount,
                       source_country="AE", **kw)

    def login(self, ts, cid="C-1", device="D-1", success=True, geo="Dhaka", **kw):
        return self.ev("LOGIN", ts, customer=cust(cid), device_id=device, geo=geo, success=success, **kw)

    def sim_swap(self, ts, cid="C-1", **kw):
        return self.ev("SIM_SWAP", ts, customer=cust(cid), **kw)

    def device_change(self, ts, cid="C-1", old="D-1", new="D-2", **kw):
        return self.ev("DEVICE_CHANGE", ts, customer=cust(cid), old_device_id=old, new_device_id=new, **kw)

    def reset(self, ts, cid="C-1", device="D-1", method="SMS_OTP", **kw):
        return self.ev("PASSWORD_RESET", ts, customer=cust(cid), device_id=device, method=method, **kw)

    def ben_add(self, ts, cid="C-1", acct="X-1", **kw):
        return self.ev("BENEFICIARY_ADD", ts, customer=cust(cid),
                       beneficiary={"account_id": acct, "bank": "B", "name": "N"}, **kw)

    def verdict(self, ts, ref, verdict="FRAUD", **kw):
        return self.ev("ANALYST_VERDICT", ts, ref_seq=ref, verdict=verdict, **kw)

    def rules_update(self, ts, rules, default=("APPROVE", "NONE"), probe=True, **kw):
        rules = list(rules)
        if probe:
            rules.append(probe_rule(ALL_FEATURES + ALL_BUILTINS))
        return self.ev("RULES_UPDATE", ts, rules=self.ruleset(f"R-{self.seq + 1}", rules, default), **kw)

    def end(self, ts, **kw):
        return self.ev("SESSION_END", ts, **kw)

    async def send(self, ev):
        return await self.post_raw(ev)

    async def ok(self, ev):
        st, b = await self.post_raw(ev)
        assert st == 200, (st, b, ev)
        return b
