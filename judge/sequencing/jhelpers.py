"""Judge harness (sequencing scope). Independent of tests/; imports only the app."""
import asyncio
import json
import os
import sys
import time

import httpx

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("NW_DUAL_COMPILE", "0")

from app.compiler.service import Compiler  # noqa: E402
from app.main import create_app  # noqa: E402
from app.sequencer import Store  # noqa: E402

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts", "error")
CUST = {"segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}

# gold rules (injected, no LLM)
HOLD_BIG = ("R-HOLD", "judge: hold anything of ten thousand or more",
            {"fact": "event.amount", "op": "gte", "value": 10000}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False)
DECL_HUGE = ("R-DECL", "judge: decline and freeze anything of seventy thousand or more",
             {"fact": "event.amount", "op": "gte", "value": 70000}, "DECLINE", "ACCOUNT_TAKEOVER", True, True)
DECL_ALL = ("R-ALL", "judge: decline every outgoing payment of one Taka or more",
            {"fact": "event.amount", "op": "gte", "value": 1}, "DECLINE", "MULE_ACTIVITY", False, False)


def graded(body):
    return {k: body.get(k) for k in GRADED if k in body}


class SlowCompiler(Compiler):
    """Gold compiler whose compile of selected texts takes `delay` seconds (simulates a slow LLM)."""

    def __init__(self, delay_by_text=None):
        super().__init__(llm=None)
        self.delay_by_text = delay_by_text or {}

    async def _compile_text(self, text, deadline):
        d = self.delay_by_text.get(text, 0)
        if d:
            await asyncio.sleep(d)
        return await super()._compile_text(text, deadline)


class Client:
    def __init__(self, compiler):
        self.store = Store(compiler)
        self.app = create_app(self.store)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t",
                                      timeout=30)

    async def raw(self, content, method="POST", path="/decide", headers=None):
        t0 = time.perf_counter()
        r = await self.http.request(method, path, content=content, headers=headers)
        dt = time.perf_counter() - t0
        try:
            body = r.json()
        except Exception:
            body = ("NON-JSON", r.text[:200])
        return r.status_code, body, dt, r.content

    async def post(self, ev, delay=0.0):
        if delay:
            await asyncio.sleep(delay)
        content = ev if isinstance(ev, (bytes, str)) else json.dumps(ev)
        st, body, dt, raw = await self.raw(content)
        return st, body, dt


class Night:
    """Builds events of one night. seq is explicit so tests can drop/reorder."""

    def __init__(self, sid, accounts, rules, compiler, default=None, cap=50, gap_ms=1500):
        self.sid = sid
        self.compiler = compiler
        self.accounts = accounts
        self.start = {"session_id": sid, "seq": 1, "type": "SESSION_START",
                      "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
                      "config": {"night_start": "2026-12-10T22:00:00+06:00",
                                 "night_end": "2026-12-11T04:00:00+06:00",
                                 "hold_capacity_per_hour": cap, "gap_timeout_ms": gap_ms,
                                 "accounts": [{"account_id": a, "customer_id": "C" + a[1:], "balance": b}
                                              for a, b in accounts.items()],
                                 "rules": self.ruleset("R-1", rules, default)}}

    def ruleset(self, version, rules, default=None):
        out = []
        for i, (rid, text, when, dec, reason, freeze, stop) in enumerate(rules):
            self.compiler.inject(text, when, dec, reason, freeze, stop)
            out.append({"id": rid, "priority": 10 * (i + 1), "enabled": True, "text": text})
        return {"version": version, "default": default or {"decision": "APPROVE", "reason": "NONE"},
                "rules": out}

    @staticmethod
    def ts(seq):
        # strictly increasing with seq (PS §7.2); one minute apart starting 22:01
        m = 1 + seq
        return f"2026-12-10T{22 + m // 60:02d}:{m % 60:02d}:00+06:00"

    def ev(self, seq, type_, **fields):
        e = {"session_id": self.sid, "seq": seq, "type": type_, "ts": self.ts(seq), "received_at": self.ts(seq)}
        e.update(fields)
        return e

    def transfer(self, seq, acc, amount, payee="X-9", rail="NPSB", first_seen=None):
        return self.ev(seq, "TRANSFER", customer=dict(CUST, id="C" + acc[1:]), account_id=acc, amount=amount,
                       rail=rail, device_id="D-1", geo="Dhaka",
                       counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen},
                       memo=None)

    def credit(self, seq, acc, amount):
        return self.ev(seq, "SALARY_CREDIT", customer=dict(CUST, id="C" + acc[1:]), account_id=acc,
                       amount=amount, source="ACME")

    def login(self, seq, acc, ok=True):
        return self.ev(seq, "LOGIN", customer=dict(CUST, id="C" + acc[1:]), device_id="D-1", geo="Dhaka",
                       success=ok)

    def verdict(self, seq, ref, v):
        return self.ev(seq, "ANALYST_VERDICT", ref_seq=ref, verdict=v)

    def end(self, seq):
        return self.ev(seq, "SESSION_END")

    def rules_update(self, seq, version, rules, default=None):
        return self.ev(seq, "RULES_UPDATE", rules=self.ruleset(version, rules, default))


def run(coro):
    return asyncio.run(coro)
