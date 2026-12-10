"""Raw-socket rush probe (no httpx): pre-open one TCP connection per request, then fire all at once.
Usage: python rawrush.py HOST PORT NIGHTS"""
import asyncio, json, random, statistics, sys, time
import real_http as R

HOST, PORT, N = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])

async def req(conn, body: bytes):
    r, w = conn
    w.write(b"POST /decide HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
    t0 = time.perf_counter()
    await w.drain()
    head = await r.readuntil(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    clen = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0].split(b":")[1])
    data = await r.readexactly(clen)
    return status, json.loads(data), time.perf_counter() - t0

async def night(k, lats, bads):
    sid = f"RAW-{random.randint(0,1<<30)}-{k}"
    conns = [await asyncio.open_connection(HOST, PORT) for _ in range(31)]
    st, b, _ = await req(conns[30], json.dumps(R.start(sid, {"A-1": 100000}, default=("HOLD", "SOCIAL_ENGINEERING_SCAM"), cap=5)).encode())
    assert st == 200, b
    seqs = list(range(2, 32)); order = seqs[:]; random.shuffle(order)
    bodies = {s: json.dumps(R.transfer(sid, s, "A-1", 5000)).encode() for s in seqs}
    res = await asyncio.gather(*(req(conns[i], bodies[s]) for i, s in enumerate(order)))
    got = dict(zip(order, res)); holds = 0; bal = 100000
    for s in seqs:
        st, b, dt = got[s]; lats.append(dt)
        if bal < 5000: exp = ("DECLINE", bal)
        elif holds < 5: holds += 1; bal -= 5000; exp = ("HOLD", bal)
        else: bal -= 5000; exp = ("APPROVE", bal)
        if st != 200 or (b.get("decision"), b.get("balance_after")) != exp: bads.append((s, st, b))
    for c in conns: c[1].close()

async def main():
    lats, bads = [], []
    t0 = time.perf_counter()
    await asyncio.gather(*(night(k, lats, bads) for k in range(N)))
    q = statistics.quantiles(lats, n=100)
    print(f"RAW nights={N} reqs={len(lats)} wall={time.perf_counter()-t0:.2f}s p50={q[49]:.3f} p99={q[98]:.3f} max={max(lats):.3f} wrong={len(bads)} {bads[:2]}")

asyncio.run(main())
