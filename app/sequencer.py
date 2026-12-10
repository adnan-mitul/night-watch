"""Per-session ordering, idempotency and gap handling (plan §6, PS §6, §8.4)."""
import asyncio
import hashlib
import json

from . import config
from .model import Account, Ruleset, Session, Slot
from .pipeline import ACK, dumps, needs_rules, process
from .validate import check_accounts


def fingerprint(ev: dict) -> str:
    """Known fields only, received_at excluded (ASSUMPTION A4)."""
    core = {k: v for k, v in ev.items() if k != "received_at" and not k.startswith("_")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def err(status: int, code: str):
    return status, dumps({"error": code})


class Store:
    def __init__(self, compiler, journal=None):
        self.sessions: dict[str, Session] = {}
        self.compiler = compiler
        self.journal = journal

    # ------------------------------------------------------------------ helpers
    def _ruleset(self, rs: dict, now: float, fallback):
        r = Ruleset(version=rs["version"], default=rs["default"], meta=rs["rules"],
                    deadline=now + config.COMPILE_DEADLINE_S, fallback=fallback)
        r.future = self.compiler.start(rs["rules"], r.deadline)
        return r

    # ------------------------------------------------------------------ entry
    async def handle(self, ev: dict):
        loop = asyncio.get_running_loop()
        now = loop.time()
        fp = fingerprint(ev)
        sid = ev["session_id"]
        t = ev["type"]

        if t == "SESSION_START":
            s = self.sessions.get(sid)
            if s is not None:
                slot = s.slots[1]
                if slot.fp != fp:
                    return err(409, "PAYLOAD_MISMATCH")
                return slot.status, slot.body
            accounts = {a["account_id"]: Account(a["account_id"], a["customer_id"], a["balance"])
                        for a in ev["config"]["accounts"]}
            # A failed SESSION_START leaves the night with no rules (RL §1.8): fallback = [].
            rs = self._ruleset(ev["config"]["rules"], now, fallback=[])
            s = Session(sid=sid, config=ev["config"], accounts=accounts, ruleset=rs)
            fut = loop.create_future()
            slot = Slot(1, fp, ev, now, fut, state="DONE", status=200, body=dumps(ACK), decision="ACK")
            fut.set_result((slot.status, slot.body))
            s.slots[1] = slot
            s.history.append(ev)
            self.sessions[sid] = s
            self._journal(s, slot)
            return slot.status, slot.body

        s = self.sessions.get(sid)
        if s is None:
            return err(400, "UNKNOWN_SESSION")
        code = check_accounts(ev, s.accounts)
        if code:
            return err(400, code)

        seq = ev["seq"]
        slot = s.slots.get(seq)
        if slot is not None:
            if slot.fp != fp:
                return err(409, "PAYLOAD_MISMATCH")
            if slot.state == "DONE":
                return slot.status, slot.body
            return await self._wait(slot, now)
        if seq < s.next_seq or s.ended:
            return err(409, "STALE_SEQ")

        if t == "RULES_UPDATE":
            # Compile starts on arrival, even out of order; it becomes visible at its own seq.
            ev["_ruleset"] = self._ruleset(ev["rules"], now, fallback=None)
        slot = Slot(seq, fp, ev, now, loop.create_future())
        s.slots[seq] = slot
        self.drain(s)
        return await self._wait(slot, now)

    async def _wait(self, slot: Slot, now: float):
        remaining = slot.arrival + config.REQUEST_CEILING_S - now
        try:
            return await asyncio.wait_for(asyncio.shield(slot.future), timeout=max(0.0, remaining))
        except asyncio.TimeoutError:
            return err(503, "TIMEOUT")

    # ------------------------------------------------------------------ drain
    def drain(self, s: Session):
        loop = asyncio.get_running_loop()
        while True:
            slot = s.slots.get(s.next_seq)
            if slot is not None and slot.state == "PENDING":
                ev = slot.clean
                if needs_rules(s, ev) and not s.ruleset.ready():
                    # bound the wait by the OLDEST request queued behind it, so nobody passes the 8 s limit
                    oldest = min(x.arrival for x in s.slots.values() if x.state == "PENDING")
                    limit = min(s.ruleset.deadline, oldest + config.MONEY_WAIT_FOR_RULES_S)
                    if loop.time() < limit:
                        rs = s.ruleset
                        if not rs.armed and rs.future is not None:
                            rs.armed = True
                            rs.future.add_done_callback(lambda _f, s=s: self.drain(s))
                        self._schedule(s, limit)
                        return
                if ev["type"] == "RULES_UPDATE":
                    ev["_ruleset"].prev = s.ruleset
                try:
                    status, body, decision = process(s, ev, s.ruleset.resolve)
                    data = dumps(body)
                except Exception as e:  # never kill the session; log and answer 500
                    print(f"[nightwatch] internal error {s.sid} seq {slot.seq}: {e!r}", flush=True)
                    status, data, decision = 500, dumps({"error": "INTERNAL"}), None
                slot.status, slot.body, slot.decision, slot.state = status, data, decision, "DONE"
                s.history.append(ev)
                s.next_seq += 1
                self._journal(s, slot)
                if not slot.future.done():
                    slot.future.set_result((status, data))
                continue
            pending = [x for x in s.slots.values() if x.state == "PENDING" and x.seq > s.next_seq]
            if not pending:
                return
            deadline = min(x.arrival for x in pending) + s.config["gap_timeout_ms"] / 1000.0
            if loop.time() >= deadline:
                s.next_seq = min(x.seq for x in pending)  # give up every missing slot below it
                continue
            self._schedule(s, deadline)
            return

    def _schedule(self, s: Session, when: float):
        loop = asyncio.get_running_loop()
        if s.timer is not None:
            s.timer.cancel()
        s.timer = loop.call_at(when, self.drain, s)

    def _journal(self, s: Session, slot: Slot):
        if self.journal is not None:
            self.journal.append(s.sid, slot)
