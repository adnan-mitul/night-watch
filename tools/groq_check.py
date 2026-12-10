"""Gate G0: verify the Groq key, list models, compile the Night 0 rules live and compare with gold ASTs.

Usage:  GROQ_API_KEY=... python tools/groq_check.py
"""
import asyncio
import json
import os
import sys
import time

import httpx

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import config  # noqa: E402
from app.compiler.core import canonical  # noqa: E402
from app.compiler.service import Compiler, GroqClient  # noqa: E402

ATO02 = {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                 {"fact": "counterparty.is_new", "op": "eq", "value": True},
                 {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                          {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}
ATO03 = {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                 {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}


async def main():
    r = httpx.get(f"{config.GROQ_BASE_URL}/models", headers={"Authorization": f"Bearer {config.GROQ_API_KEYS[0]}"}, timeout=15)
    print("models status", r.status_code)
    if r.status_code == 200:
        ids = sorted(m["id"] for m in r.json().get("data", []))
        print("available:", ids)
        for m in (config.GROQ_MODEL_A, config.GROQ_MODEL_B):
            print(f"  {m}: {'OK' if m in ids else 'NOT AVAILABLE'}")
    n0 = json.load(open(os.path.join(os.path.dirname(__file__), "..", "fixtures", "night0.json"), encoding="utf-8"))
    d = n0["deliveries"]
    cases = [(d[0]["event"]["config"]["rules"]["rules"][0]["text"], ATO02, ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
             (d[4]["event"]["rules"]["rules"][0]["text"], ATO02, ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
             (d[4]["event"]["rules"]["rules"][1]["text"], ATO03, ("HOLD", "ACCOUNT_TAKEOVER", False, False))]
    comp = Compiler(llm=GroqClient())
    loop = asyncio.get_running_loop()
    ok = 0
    for text, gold, out in cases:
        t0 = time.monotonic()
        try:
            rule = await comp._compile_llm(text, loop.time() + 8.0)
        except Exception as e:
            print("FAIL", e)
            continue
        same = canonical(rule["when"]) == canonical(gold) and \
            (rule["decision"], rule["reason"], rule["freeze"], rule["stop"]) == out
        ok += same
        print(f"{'PASS' if same else 'DIFF'} {time.monotonic() - t0:.2f}s {json.dumps(rule)}")
    print(f"{ok}/{len(cases)} exact; stats {comp.stats}")


if __name__ == "__main__":
    asyncio.run(main())
