"""Bank mechanics (PS §10) and response building (PS §8)."""
import json

from .engine import evaluate
from .model import Hold
from .validate import MONEY_IN, MONEY_OUT

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def dumps(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _fmt(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    return str(v)


def _facts_text(facts: dict) -> str:
    return ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())


def needs_rules(s, ev) -> bool:
    """True if this event will reach step 4 (rule engine)."""
    if ev["type"] not in MONEY_OUT:
        return False
    acc = s.accounts[ev["account_id"]]
    return not acc.frozen and acc.available >= ev["amount"]


def process(s, ev: dict, rules_provider) -> tuple[int, dict, str | None]:
    """Apply one valid, new event in seq order. Returns (status, body, stored_decision)."""
    t = ev["type"]
    if t == "RULES_UPDATE":
        s.ruleset = ev["_ruleset"]
        return 200, dict(ACK), "ACK"
    if t == "SESSION_END":
        s.ended = True
        return 200, dict(ACK), "ACK"
    if t == "ANALYST_VERDICT":
        _verdict(s, ev)
        return 200, dict(ACK), "ACK"
    if t not in MONEY_IN and t not in MONEY_OUT:
        return 200, dict(ACK), "ACK"

    acc = s.accounts[ev["account_id"]]
    amount = ev["amount"]
    # Step 1: money coming in
    if t in MONEY_IN:
        acc.available += amount
        return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                     "balance_after": acc.available,
                     "explanation": f"APPROVE: credited {amount} to {acc.account_id} (NONE)."}, "APPROVE"
    # Step 2: frozen
    if acc.frozen:
        return 200, {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [],
                     "actions": [], "balance_after": acc.available,
                     "explanation": f"DECLINE: account {acc.account_id} is frozen (ACCOUNT_FROZEN)."}, "DECLINE"
    # Step 3: funds
    if acc.available < amount:
        return 200, {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                     "actions": [], "balance_after": acc.available,
                     "explanation": f"DECLINE: available balance {acc.available} is lower than amount {amount} "
                                    f"(INSUFFICIENT_FUNDS)."}, "DECLINE"
    # Step 4: rule engine
    rules = rules_provider()
    decision, reasons, matched, freeze, facts = evaluate(rules, s.ruleset.default, s, ev)
    if matched:
        expl = f"{decision} by {', '.join(matched)} ({', '.join(reasons)}); facts: {_facts_text(facts)}."
    else:
        expl = f"{decision} by default ({', '.join(reasons)}); facts: {_facts_text(facts)}."
    # Step 5: hold capacity (Dhaka hour of the event, date included)
    if decision == "HOLD":
        bucket = ev["ts"][:13]
        used = s.cap_used.get(bucket, 0)
        if used >= s.config["hold_capacity_per_hour"]:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            expl = (f"APPROVE: rules said HOLD by {', '.join(matched) or 'default'} but the hold capacity for "
                    f"{ev['ts'][:10]} {ev['ts'][11:13]}:00 is used up (HOLD_CAPACITY_EXCEEDED); "
                    f"facts: {_facts_text(facts)}.")
        else:
            s.cap_used[bucket] = used + 1
    # Step 6: freeze
    actions = []
    if decision == "DECLINE" and freeze:
        actions = [{"type": "FREEZE", "account_id": acc.account_id}]
        acc.frozen = True
        expl += f" Account {acc.account_id} frozen."
    # Step 7: apply
    internal_to = None
    if t == "TRANSFER" and ev["rail"] == "INTERNAL":
        internal_to = ev["counterparty"]["account_id"]
    if decision == "APPROVE":
        acc.available -= amount
        if internal_to is not None:
            s.accounts[internal_to].available += amount
    elif decision == "HOLD":
        acc.available -= amount
        s.holds[ev["seq"]] = Hold(ev["seq"], acc.account_id, amount, internal_to)
    body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched, "actions": actions,
            "balance_after": acc.available, "facts": facts, "explanation": expl}
    return 200, body, decision


def _verdict(s, ev):
    ref = ev["ref_seq"]
    slot = s.slots.get(ref)
    if slot is None or slot.state != "DONE":
        return  # never processed, given up, future: no effect (PS §10.4)
    if slot.decision == "HOLD":
        h = s.holds.get(ref)
        if h is not None and h.status == "OPEN":
            if ev["verdict"] == "FRAUD":
                s.accounts[h.account_id].available += h.amount
                h.status = "RELEASED"
            else:
                h.status = "CAPTURED"
                if h.internal_to is not None:
                    s.accounts[h.internal_to].available += h.amount
    if ev["verdict"] == "FRAUD" and slot.clean["type"] == "TRANSFER":
        s.confirmed_payees.add(slot.clean["counterparty"]["account_id"])
