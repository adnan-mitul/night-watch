"""Judge: real-socket tests against a uvicorn server (python real_http.py http://127.0.0.1:8799).

Rulesets here have no rule texts (rules: []) so no LLM compile is ever triggered; the default decision
is used to exercise HOLD / capacity paths.
"""
import asyncio
import json
import random
import socket
import statistics
import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1].startswith("http") else "http://127.0.0.1:8799"
HOST, PORT = BASE.split("//")[1].split(":")[0], int(BASE.rsplit(":", 1)[1])
CUST = {"segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}", flush=True)


def ts(seq):
    m = 1 + seq
    return f"2026-12-10T{22 + m // 60:02d}:{m % 60:02d}:00+06:00"


def start(sid, accounts, default=("APPROVE", "NONE"), cap=50):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(1), "received_at": ts(1),
            "config": {"night_start": ts(1), "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": a, "customer_id": "C" + a[1:], "balance": b}
                                    for a, b in accounts.items()],
                       "rules": {"version": "R-1", "default": {"decision": default[0], "reason": default[1]},
                                 "rules": []}}}


def transfer(sid, seq, acc, amount, payee="X-9", rail="NPSB"):
    return {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts(seq), "received_at": ts(seq),
            "customer": dict(CUST, id="C" + acc[1:]), "account_id": acc, "amount": amount, "rail": rail,
            "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": payee, "bank": "B", "name": "N", "first_seen": None}}


def login(sid, seq, acc="A-1"):
    return {"session_id": sid, "seq": seq, "type": "LOGIN", "ts": ts(seq), "received_at": ts(seq),
            "customer": dict(CUST, id="C" + acc[1:]), "device_id": "D-1", "geo": "Dhaka", "success": True}


async def post(cl, ev, delay=0.0, timeout=None):
    if delay:
        await asyncio.sleep(delay)
    t0 = time.perf_counter()
    content = ev if isinstance(ev, bytes) else json.dumps(ev).encode()
    kw = {"timeout": timeout} if timeout else {}
    r = await cl.post(BASE + "/decide", content=content, headers={"content-type": "application/json"}, **kw)
    dt = time.perf_counter() - t0
    try:
        b = r.json()
    except Exception:
        b = ("NONJSON", r.text[:100])
    return r.status_code, b, dt


async def t_health(cl):
    r = await cl.get(BASE + "/health")
    rec("GET /health", (r.status_code, r.json()) == (200, {"status": "ok"}), f"{r.status_code} {r.text}")
    for m, p in (("GET", "/decide"), ("PUT", "/decide"), ("DELETE", "/decide"), ("POST", "/health")):
        r = await cl.request(m, BASE + p, content=b"{}")
        is_json = r.headers.get("content-type", "").startswith("application/json")
        rec(f"{m} {p} (not used by grader)", True, f"-> {r.status_code} json={is_json} {r.text[:40]!r}")


async def t_bodies(cl):
    cases = {"non-utf8": b'{"session_id":"\xff\xfe"}', "empty": b"",
             "deep-1e6": b"[" * 1_000_000 + b"]" * 1_000_000, "array": b"[1,2]",
             "huge-10MB": b'{"x":"' + b"a" * (10 * 1024 * 1024) + b'"}'}
    for name, body in cases.items():
        st, b, dt = await post(cl, body)
        rec(f"body {name}", (st, b) == (400, {"error": "MALFORMED_JSON"}) and dt < 3, f"{st} {b} {dt:.3f}s")


async def rush_night(cl, sid, lats):
    acc = {"A-1": 100000}
    st, b, dt = await post(cl, start(sid, acc, default=("HOLD", "SOCIAL_ENGINEERING_SCAM"), cap=5))
    assert (st, b) == (200, ACK), (st, b)
    seqs = list(range(2, 32))
    order = seqs[:]
    random.shuffle(order)
    res = await asyncio.gather(*(post(cl, transfer(sid, s, "A-1", 5000)) for s in order))
    got = dict(zip(order, res))
    bad = []
    holds = 0
    bal = 100000
    for s in seqs:
        st, b, dt = got[s]
        lats.append(dt)
        if bal < 5000:
            exp = ("DECLINE", ["INSUFFICIENT_FUNDS"], bal)
        elif holds < 5:
            holds += 1
            bal -= 5000
            exp = ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], bal)
        else:
            bal -= 5000
            exp = ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], bal)
        act = (b.get("decision"), b.get("reason_codes"), b.get("balance_after")) if isinstance(b, dict) else b
        if st != 200 or act != exp:
            bad.append((s, st, act, exp))
    return bad


async def t_rush_parallel(cl):
    lats = []
    t0 = time.perf_counter()
    bads = await asyncio.gather(*(rush_night(cl, f"JR-{random.randint(0, 1 << 30)}-{k}", lats) for k in range(20)))
    wall = time.perf_counter() - t0
    allbad = [x for b in bads for x in b]
    q = statistics.quantiles(lats, n=100)
    rec("20 parallel nights x 30-request rush, same account ids", not allbad,
        f"wall={wall:.2f}s p50={q[49]:.3f}s p99={q[98]:.3f}s max={max(lats):.3f}s bad={allbad[:3]}")


async def t_disconnect(cl):
    sid = f"JD-{random.randint(0, 1 << 30)}"
    await post(cl, start(sid, {"A-1": 100000}))
    # seq 3 is buffered behind missing seq 2; client gives up after 0.3 s (disconnect)
    try:
        await post(cl, transfer(sid, 3, "A-1", 1000), timeout=0.3)
        rec("disconnect setup", False, "request did not time out client-side")
    except httpx.TimeoutException:
        pass
    st2, b2, _ = await post(cl, transfer(sid, 2, "A-1", 500))
    st3, b3, dt3 = await post(cl, transfer(sid, 3, "A-1", 1000))
    st4, b4, _ = await post(cl, transfer(sid, 4, "A-1", 1))
    rec("client disconnect mid-wait: state consistent",
        (st2, b2.get("balance_after"), st3, b3.get("balance_after"), b4.get("balance_after")) ==
        (200, 99500, 200, 98500, 98499),
        f"seq2={st2},{b2.get('balance_after')} dup3={st3},{b3.get('balance_after')} ({dt3:.3f}s) "
        f"seq4={b4.get('balance_after')}")
    # disconnect while gap never filled: event must still be processed exactly once at gap timeout
    sid = f"JD2-{random.randint(0, 1 << 30)}"
    await post(cl, start(sid, {"A-1": 100000}))
    try:
        await post(cl, transfer(sid, 3, "A-1", 1000), timeout=0.2)
    except httpx.TimeoutException:
        pass
    await asyncio.sleep(2.0)
    st, b, _ = await post(cl, transfer(sid, 3, "A-1", 1000))
    st4, b4, _ = await post(cl, transfer(sid, 4, "A-1", 1))
    rec("disconnect behind never-filled gap", (st, b.get("balance_after"), b4.get("balance_after")) ==
        (200, 99000, 98999), f"dup3={st} {b} seq4={b4.get('balance_after')}")


async def t_slowloris():
    """A client that sends half a body and stalls must not block other nights."""
    s = socket.create_connection((HOST, PORT))
    s.sendall(b"POST /decide HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{\"a\":")
    async with httpx.AsyncClient(timeout=10) as cl:
        sid = f"JS-{random.randint(0, 1 << 30)}"
        t0 = time.perf_counter()
        st, b, dt = await post(cl, start(sid, {"A-1": 10}))
        st2, b2, dt2 = await post(cl, login(sid, 2))
        rec("stalled half-body connection does not block others", st == 200 and st2 == 200 and dt2 < 1,
            f"{dt:.3f}s {dt2:.3f}s")
    s.close()


async def t_wave_latency(cl):
    sid = f"JW-{random.randint(0, 1 << 30)}"
    await post(cl, start(sid, {"A-1": 100000}))
    await post(cl, login(sid, 2))
    order = [6, 5, 4, 3]
    res = await asyncio.gather(*(post(cl, transfer(sid, s, "A-1", 1000), delay=0.1 * k) for k, s in enumerate(order)))
    got = dict(zip(order, res))
    ok = all(got[s][1].get("balance_after") == 100000 - 1000 * (s - 2) for s in order)
    rec("ooo wave over real HTTP", ok, " ".join(f"seq{s}={got[s][2]:.3f}s" for s in (3, 4, 5, 6)))


async def main():
    async with httpx.AsyncClient(timeout=20, limits=httpx.Limits(max_connections=1000)) as cl:
        await t_health(cl)
        await t_bodies(cl)
        await t_wave_latency(cl)
        # rush concurrency: see rawrush.py (httpx on Windows serialises connection setup and
        # produced client-side artifacts: requests reaching the server >1.5 s late -> STALE_SEQ)
        await t_disconnect(cl)
    await t_slowloris()
    async with httpx.AsyncClient(timeout=20) as cl:
        r = await cl.get(BASE + "/health")
        rec("server alive at end", r.status_code == 200)
    print("\nSUMMARY:", sum(ok for _, ok, _ in RESULTS), "/", len(RESULTS), "passed")


if __name__ == "__main__":
    asyncio.run(main())
