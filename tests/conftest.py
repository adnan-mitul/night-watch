import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.compiler.service import Compiler  # noqa: E402
from app.main import create_app  # noqa: E402
from app.sequencer import Store  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

N0_R1 = json.load(open(os.path.join(ROOT, "fixtures", "night0.json"), encoding="utf-8"))

ATO02_WHEN = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}
ATO03_WHEN = {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}


def gold_compiler():
    c = Compiler(llm=None)
    d = N0_R1["deliveries"]
    c.inject(d[0]["event"]["config"]["rules"]["rules"][0]["text"], ATO02_WHEN, "DECLINE", "ACCOUNT_TAKEOVER", True, True)
    r2 = d[4]["event"]["rules"]["rules"]
    c.inject(r2[0]["text"], ATO02_WHEN, "DECLINE", "ACCOUNT_TAKEOVER", True, True)
    c.inject(r2[1]["text"], ATO03_WHEN, "HOLD", "ACCOUNT_TAKEOVER", False, False)
    return c


class Client:
    """Async client against the ASGI app with an injected compiler."""

    def __init__(self, compiler):
        self.store = Store(compiler)
        self.app = create_app(self.store)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t")

    async def post(self, ev):
        body = ev if isinstance(ev, (bytes, str)) else json.dumps(ev)
        r = await self.http.post("/decide", content=body)
        return r.status_code, r.json()


@pytest.fixture
def run():
    def _run(coro):
        return asyncio.run(coro)
    return _run
