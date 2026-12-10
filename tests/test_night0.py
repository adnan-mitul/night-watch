"""Night 0 [N0] end to end, engine mode (gold ASTs injected into the compile cache)."""
import asyncio
import copy

from conftest import N0_R1, Client, gold_compiler

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts", "error")


def graded(body):
    return {k: body.get(k) for k in GRADED if k in body}


def check(status, body, d):
    assert status == d["status"], (d["event"]["seq"], status, body)
    assert graded(body) == graded(d["body"]), (d["event"]["seq"], body, d["body"])


async def _replay_waves(dup=False):
    c = Client(gold_compiler())
    deliveries = N0_R1["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}
    i = 0
    while i < len(deliveries):
        d = deliveries[i]
        if d["wave"] == "ooo":
            wave = N0_R1["waves"][d["block"]]
            seqs = wave["order"]

            async def send(seq, delay):
                await asyncio.sleep(delay)
                return seq, await c.post(by_seq[seq]["event"])
            res = await asyncio.gather(*(send(s, 0.05 * k) for k, s in enumerate(seqs)))
            for seq, (st, body) in res:
                check(st, body, by_seq[seq])
            i += len(seqs)
        else:
            st, body = await c.post(d["event"])
            check(st, body, d)
            i += 1
    if dup:
        for d in deliveries:
            ev = copy.deepcopy(d["event"])
            ev["received_at"] = "2026-12-11T03:59:59+06:00"  # different received_at, same payload
            st, body = await c.post(ev)
            check(st, body, d)


def test_night0_wave_order(run):
    run(_replay_waves())


def test_night0_duplicates(run):
    run(_replay_waves(dup=True))


def test_night0_file_order(run):
    async def go():
        c = Client(gold_compiler())
        for d in N0_R1["deliveries"]:
            st, body = await c.post(d["event"])
            check(st, body, d)
    run(go())


def test_night0_drop_seq3(run):
    """Synthetic: seq 3 never arrives in time -> given up; seq 6 becomes APPROVE; late seq 3 -> STALE_SEQ."""
    async def go():
        c = Client(gold_compiler())
        by = {d["event"]["seq"]: d for d in N0_R1["deliveries"]}
        for s in (1, 2):
            await c.post(by[s]["event"])
        st, body = await c.post(by[4]["event"])  # waits gap_timeout (1.5 s), then 3 is given up
        assert st == 200 and body["decision"] == "ACK"
        st, body = await c.post(by[5]["event"])
        st, body = await c.post(by[6]["event"])
        assert st == 200
        assert body["decision"] == "APPROVE" and body["reason_codes"] == ["NONE"]
        assert body["matched_rules"] == [] and body["balance_after"] == 65000
        assert body["facts"] == {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
                                 "f.out_count_10m": 0, "f.failed_logins_45m": 1}
        st, body = await c.post(by[3]["event"])
        assert (st, body) == (409, {"error": "STALE_SEQ"})
    run(go())


def test_payload_mismatch(run):
    async def go():
        c = Client(gold_compiler())
        by = {d["event"]["seq"]: d for d in N0_R1["deliveries"]}
        await c.post(by[1]["event"])
        await c.post(by[2]["event"])
        ev = copy.deepcopy(by[2]["event"])
        ev["success"] = True
        assert await c.post(ev) == (409, {"error": "PAYLOAD_MISMATCH"})
    run(go())
