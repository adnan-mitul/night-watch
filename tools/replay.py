"""Replay a Night JSON file against a URL, honouring waves (ooo order, 50 ms stagger) and comparing graded fields.

Usage:  python tools/replay.py https://your-host  [fixtures/night0.json]  [--session SUFFIX]
"""
import asyncio
import json
import sys
import uuid

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts", "error")


def graded(b):
    return {k: b.get(k) for k in GRADED if k in b}


async def main(url, path):
    night = json.load(open(path, encoding="utf-8"))
    sid = f"{night['deliveries'][0]['event']['session_id']}-{uuid.uuid4().hex[:6]}"
    deliveries = night["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}
    fails = 0
    async with httpx.AsyncClient(timeout=10) as c:
        h = await c.get(f"{url}/health")
        print("health", h.status_code, h.text)

        async def send(d, delay=0.0):
            await asyncio.sleep(delay)
            ev = dict(d["event"], session_id=sid)
            r = await c.post(f"{url}/decide", json=ev)
            return d, r

        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d["wave"] == "ooo":
                seqs = night["waves"][d["block"]]["order"]
                res = await asyncio.gather(*(send(by_seq[s], 0.05 * k) for k, s in enumerate(seqs)))
                i += len(seqs)
            else:
                res = [await send(d)]
                i += 1
            for dd, r in res:
                good = r.status_code == dd["status"] and graded(r.json()) == graded(dd["body"])
                fails += not good
                print(("OK  " if good else "FAIL"), dd["event"]["seq"], r.status_code,
                      f"{r.elapsed.total_seconds():.2f}s", "" if good else r.text)
        for d in deliveries:  # duplicates must repeat the first answer
            _, r = await send(d)
            good = r.status_code == d["status"] and graded(r.json()) == graded(d["body"])
            fails += not good
            print(("DUP OK  " if good else "DUP FAIL"), d["event"]["seq"])
    print("FAILURES:", fails)
    return fails


if __name__ == "__main__":
    u = sys.argv[1].rstrip("/")
    p = sys.argv[2] if len(sys.argv) > 2 else "fixtures/night0.json"
    sys.exit(1 if asyncio.run(main(u, p)) else 0)
