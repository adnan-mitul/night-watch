"""Rush scaling probe: N parallel nights x 30 concurrent transfers. Usage: python rush_scale.py BASE N [warm]"""
import asyncio, random, statistics, sys, time
import httpx
import real_http as R

async def main(n, warm):
    async with httpx.AsyncClient(timeout=30, limits=httpx.Limits(max_connections=2000, max_keepalive_connections=2000)) as cl:
        if warm:  # open connections first so TCP setup is not measured
            await asyncio.gather(*(cl.get(R.BASE + "/health") for _ in range(30 * n)))
        lats = []
        t0 = time.perf_counter()
        bads = await asyncio.gather(*(R.rush_night(cl, f"JX-{random.randint(0,1<<30)}-{k}", lats) for k in range(n)))
        wall = time.perf_counter() - t0
        bad = [x for b in bads for x in b]
        q = statistics.quantiles(lats, n=100)
        print(f"nights={n} warm={warm} reqs={len(lats)} wall={wall:.2f}s p50={q[49]:.3f} p99={q[98]:.3f} max={max(lats):.3f} wrong={len(bad)} {bad[:2]}")

R.BASE = sys.argv[1]
asyncio.run(main(int(sys.argv[2]), len(sys.argv) > 3))
