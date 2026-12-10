"""Features (RL §1.6), built-in facts (RL §1.5), evaluator and aggregation (RL §1.1-1.4, PS §8.2)."""
import unicodedata
from datetime import date

from . import config
from .registry import BUILTINS, EVENT_FIELDS, FEATURE_BY_NAME, FIELD_PATHS, KEY_PATHS, Feature
from .types_ import MISSING, distinct_key, is_int, is_str, same_type, strict_eq

EVENT_FIELD_SET = set(EVENT_FIELDS)


def _path(ev: dict, path) -> object:
    cur = ev
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return MISSING
        cur = cur[p]
    return MISSING if cur is None else cur


def _passes(f: Feature, e: dict) -> bool:
    flt = f.filter
    if flt == "none":
        return True
    if flt == "login_failed":
        return e.get("success") is False
    if flt == "login_succeeded":
        return e.get("success") is True
    if flt == "amount_gte_10000":
        a = e.get("amount")
        return is_int(a) and a >= 10000
    if flt == "amount_lte_100":
        a = e.get("amount")
        return is_int(a) and a <= 100
    if flt == "payee_first_seen_missing":
        cp = e.get("counterparty")
        return not isinstance(cp, dict) or cp.get("first_seen") is None
    raise ValueError(flt)


def compute_feature(f: Feature, history: list, ev: dict):
    kp = KEY_PATHS[f.key]
    key_val = _path(ev, kp)
    if key_val is MISSING:
        return MISSING
    t = ev["_epoch"]
    lo = t - f.window * 60 if f.window is not None else None

    def qualifies(e):
        if e["type"] not in f.events:
            return False
        k = _path(e, kp)
        if k is MISSING or not strict_eq(k, key_val):
            return False
        if lo is not None and not (lo <= e["_epoch"] <= t):
            return False
        return _passes(f, e)

    m = f.measure
    if m in ("latest", "since"):
        latest = None
        for e in reversed(history):
            if qualifies(e):
                latest = e
                break
        if latest is None:
            return MISSING
        if m == "since":
            return (t - latest["_epoch"]) // 60
        return _path(latest, FIELD_PATHS[f.field])

    items = [e for e in history if qualifies(e)]
    if f.inc and qualifies(ev):
        items.append(ev)
    if m == "count":
        return len(items)
    fp = FIELD_PATHS[f.field] if f.field else None
    if m == "distinct":
        vals = {distinct_key(v) for v in (_path(e, fp) for e in items) if v is not MISSING}
        return len(vals)
    amounts = [v for v in (_path(e, fp) for e in items) if is_int(v)]
    if m == "sum":
        return sum(amounts)
    if m == "max":
        return max(amounts) if amounts else MISSING
    raise ValueError(m)


def builtin_fact(name: str, s, ev: dict):
    t = ev["type"]
    is_out = t in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
    if name == "account.balance":
        return s.accounts[ev["account_id"]].available if is_out else MISSING
    if name == "txn.hour":
        return int(ev["ts"][11:13]) if is_out else MISSING
    if name == "txn.geo_is_home":
        if not is_out or "geo" not in ev:
            return MISSING
        return ev["geo"] == ev["customer"]["home_geo"]
    if name == "txn.amount_pct_of_monthly_avg":
        return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"]) if is_out else MISSING
    if t != "TRANSFER":
        return MISSING
    cp = ev["counterparty"]
    if name == "counterparty.is_new":
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        if cp["first_seen"] is None:
            return MISSING
        return (date.fromisoformat(ev["ts"][:10]) - date.fromisoformat(cp["first_seen"])).days
    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in s.confirmed_payees
    if name == "counterparty.mins_since_beneficiary_add":
        cid = ev["customer"]["id"]
        for e in reversed(s.history):
            if e["type"] == "BENEFICIARY_ADD" and e["customer"]["id"] == cid \
                    and e["beneficiary"]["account_id"] == cp["account_id"]:
                return (ev["_epoch"] - e["_epoch"]) // 60
        return MISSING
    return MISSING


def fact_value(keyword: str, s, ev: dict):
    if keyword in EVENT_FIELD_SET:
        return _path(ev, keyword.split(".")[1:])
    if keyword in BUILTINS:
        return builtin_fact(keyword, s, ev)
    f = FEATURE_BY_NAME.get(keyword)
    if f is not None:
        return compute_feature(f, s.history, ev)
    return MISSING  # UNKNOWN / not in table (RL §1.6 item 5)


# ---------------------------------------------------------------- evaluator

def _nfc_lower(x: str) -> str:
    return unicodedata.normalize("NFC", x).lower()


def eval_leaf(op: str, v, value) -> bool:
    if op == "is_missing":
        return v is MISSING
    if v is MISSING:
        return False
    if op == "eq":
        return same_type(v, value) and v == value
    if op == "neq":
        return same_type(v, value) and v != value
    if op in ("gt", "gte", "lt", "lte"):
        if not (is_int(v) and is_int(value)):
            return False
        return {"gt": v > value, "gte": v >= value, "lt": v < value, "lte": v <= value}[op]
    if op == "in":
        return isinstance(value, list) and any(strict_eq(v, e) for e in value)
    if op == "not_in":
        return isinstance(value, list) and not any(strict_eq(v, e) for e in value)
    if op == "contains_any":
        if not is_str(v) or not isinstance(value, list):
            return False
        nv = _nfc_lower(v)
        return any(is_str(e) and _nfc_lower(e) in nv for e in value)
    return False


def eval_cond(cond: dict, get) -> bool:
    try:
        if "all" in cond:
            return all(eval_cond(c, get) for c in cond["all"])
        if "any" in cond:
            return any(eval_cond(c, get) for c in cond["any"])
        if "not" in cond:
            return not eval_cond(cond["not"], get)
        return eval_leaf(cond["op"], get(cond["fact"]), cond.get("value"))
    except Exception:
        return False


def leaf_facts(cond: dict, out: list):
    if "all" in cond:
        for c in cond["all"]:
            leaf_facts(c, out)
    elif "any" in cond:
        for c in cond["any"]:
            leaf_facts(c, out)
    elif "not" in cond:
        leaf_facts(cond["not"], out)
    elif "fact" in cond:
        out.append(cond["fact"])


SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def aggregate(matched: list, default: dict):
    """ASSUMPTIONS A1/A2 (plan §15). The only place multi-match policy lives."""
    if not matched:
        return default["decision"], [default["reason"]]
    if config.DECISION_POLICY == "first":
        decision = matched[0].decision
    else:
        decision = max((r.decision for r in matched), key=lambda d: SEVERITY[d])
    if config.REASON_POLICY == "all_raw":
        return decision, [r.reason for r in matched]
    if config.REASON_POLICY == "deciding_only":
        src = [r.reason for r in matched if r.decision == decision]
    else:
        src = [r.reason for r in matched]
    reasons = []
    for r in src:
        if r not in reasons:
            reasons.append(r)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons = [r for r in reasons if r != "NONE"]
    return decision, reasons


def evaluate(rules: list, default: dict, s, ev: dict):
    cache = {}

    def get(k):
        if k not in cache:
            cache[k] = fact_value(k, s, ev)
        return cache[k]

    enabled = sorted((r for r in rules if r.enabled), key=lambda r: (r.priority, r.id))
    matched = []
    for r in enabled:
        if eval_cond(r.when, get):
            matched.append(r)
            if r.stop:
                break
    decision, reasons = aggregate(matched, default)
    facts = {}
    for r in enabled:
        names = []
        leaf_facts(r.when, names)
        for k in names:
            if k.startswith("event.") or k not in BUILTINS and k not in FEATURE_BY_NAME:
                continue
            v = get(k)
            facts[k] = None if v is MISSING else v
    freeze = any(r.decision == "DECLINE" and r.freeze for r in matched)
    return decision, reasons, [r.id for r in matched], freeze, facts
