"""Event validation (PS §7, §8.4). Returns a clean event holding only known fields, or an error code."""
import re
from datetime import date, datetime

from .types_ import is_bool, is_int, is_str

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT
EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
    "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}

TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00", re.ASCII)
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


class VErr(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"


def _get(obj, key):
    if key not in obj or obj[key] is None:
        raise VErr(MISSING_FIELD)
    return obj[key]


def _str(obj, key):
    v = _get(obj, key)
    if not is_str(v):
        raise VErr(INVALID_FIELD)
    return v


def _int(obj, key, minimum=None):
    v = _get(obj, key)
    if not is_int(v):
        raise VErr(INVALID_FIELD)
    if minimum is not None and v < minimum:
        raise VErr(INVALID_FIELD)
    return v


def _bool(obj, key):
    v = _get(obj, key)
    if not is_bool(v):
        raise VErr(INVALID_FIELD)
    return v


def _enum(obj, key, allowed):
    v = _get(obj, key)
    if not is_str(v) or v not in allowed:
        raise VErr(INVALID_FIELD)
    return v


def _obj(obj, key):
    v = _get(obj, key)
    if not isinstance(v, dict):
        raise VErr(INVALID_FIELD)
    return v


_BASE = datetime(1970, 1, 1)


def _epoch(s: str) -> int:
    dt = datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
    return int((dt - _BASE).total_seconds()) - 6 * 3600


def _ts(obj, key):
    v = _get(obj, key)
    if not is_str(v) or not TS_RE.fullmatch(v):
        raise VErr(INVALID_FIELD)
    try:
        datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise VErr(INVALID_FIELD)
    return v


def _customer(obj):
    c = _obj(obj, "customer")
    return {
        "id": _str(c, "id"),
        "segment": _enum(c, "segment", SEGMENTS),
        "age_band": _enum(c, "age_band", AGE_BANDS),
        "account_age_days": _int(c, "account_age_days", 0),
        "last_active_days": _int(c, "last_active_days", 0),
        "avg_monthly_out": _int(c, "avg_monthly_out", 0),
        "home_geo": _str(c, "home_geo"),
    }


def _memo(obj):
    if "memo" not in obj or obj["memo"] is None:
        return None
    if not is_str(obj["memo"]):
        raise VErr(INVALID_FIELD)
    return obj["memo"]


def _ruleset(v):
    if v is None:
        raise VErr(MISSING_FIELD)
    if not isinstance(v, dict):
        raise VErr(INVALID_FIELD)
    version = _str(v, "version")
    d = _obj(v, "default")
    default = {"decision": _enum(d, "decision", DECISIONS), "reason": _enum(d, "reason", REASONS)}
    rules_raw = _get(v, "rules")
    if not isinstance(rules_raw, list):
        raise VErr(INVALID_FIELD)
    rules = []
    for r in rules_raw:
        if not isinstance(r, dict):
            raise VErr(INVALID_FIELD)
        rules.append({"id": _str(r, "id"), "priority": _int(r, "priority"),
                      "enabled": _bool(r, "enabled"), "text": _str(r, "text")})
    return {"version": version, "default": default, "rules": rules}


def validate(obj: dict):
    """Returns (clean_event, None) or (None, error_code). Session/account checks happen later."""
    try:
        return _validate(obj), None
    except VErr as e:
        return None, e.code


def _validate(o: dict) -> dict:
    for k in ("session_id", "seq", "type", "ts", "received_at"):
        _get(o, k)
    t = o["type"]
    if not is_str(t):
        raise VErr(INVALID_FIELD)
    if t not in EVENT_TYPES:
        raise VErr("UNKNOWN_TYPE")
    ev = {
        "session_id": _str(o, "session_id"),
        "seq": _int(o, "seq", 1),
        "type": t,
        "ts": _ts(o, "ts"),
        "received_at": _ts(o, "received_at"),
    }
    if _epoch(ev["received_at"]) < _epoch(ev["ts"]):
        raise VErr(INVALID_FIELD)  # PS §7.2 guarantees received_at >= ts on valid events
    if t == "SESSION_START" and ev["seq"] != 1:
        raise VErr(INVALID_FIELD)  # PS §6: seq 1 is always SESSION_START
    # another type with seq 1 reaches the sequencer: seq 1 is already held -> 409 PAYLOAD_MISMATCH

    if t == "SESSION_START":
        c = _obj(o, "config")
        accounts_raw = _get(c, "accounts")
        if not isinstance(accounts_raw, list):
            raise VErr(INVALID_FIELD)
        accounts = []
        for a in accounts_raw:
            if not isinstance(a, dict):
                raise VErr(INVALID_FIELD)
            accounts.append({"account_id": _str(a, "account_id"), "customer_id": _str(a, "customer_id"),
                             "balance": _int(a, "balance", 0)})
        ev["config"] = {
            "night_start": _ts(c, "night_start"),
            "night_end": _ts(c, "night_end"),
            "hold_capacity_per_hour": _int(c, "hold_capacity_per_hour", 0),
            "gap_timeout_ms": _int(c, "gap_timeout_ms", 0),
            "accounts": accounts,
            "rules": _ruleset(c.get("rules")),
        }
    elif t == "RULES_UPDATE":
        ev["rules"] = _ruleset(o.get("rules"))
    elif t == "SESSION_END":
        pass
    elif t == "ANALYST_VERDICT":
        ev["ref_seq"] = _int(o, "ref_seq", 1)
        ev["verdict"] = _enum(o, "verdict", VERDICTS)
    else:
        ev["customer"] = _customer(o)
        if t == "BENEFICIARY_ADD":
            b = _obj(o, "beneficiary")
            ev["beneficiary"] = {"account_id": _str(b, "account_id"), "bank": _str(b, "bank"),
                                 "name": _str(b, "name")}
        elif t == "DEVICE_CHANGE":
            ev["old_device_id"] = _str(o, "old_device_id")
            ev["new_device_id"] = _str(o, "new_device_id")
        elif t == "LOGIN":
            ev["device_id"] = _str(o, "device_id")
            ev["geo"] = _str(o, "geo")
            ev["success"] = _bool(o, "success")
        elif t == "PASSWORD_RESET":
            ev["device_id"] = _str(o, "device_id")
            ev["method"] = _str(o, "method")
        elif t == "SIM_SWAP":
            pass
        else:  # money events
            ev["account_id"] = _str(o, "account_id")
            ev["amount"] = _int(o, "amount", 1)
            if t == "BILL_PAY":
                ev["biller_category"] = _str(o, "biller_category")
            elif t == "CARD_TXN":
                ev["card_id"] = _str(o, "card_id")
                m = _obj(o, "merchant")
                ev["merchant"] = {"id": _str(m, "id"), "category": _str(m, "category"),
                                  "country": _str(m, "country")}
                ev["entry_mode"] = _enum(o, "entry_mode", ENTRY_MODES)
            elif t == "MFS_CASHOUT":
                ev["agent_id"] = _str(o, "agent_id")
                ev["geo"] = _str(o, "geo")
                ev["memo"] = _memo(o)
            elif t == "REMITTANCE_IN":
                ev["source_country"] = _str(o, "source_country")
            elif t == "SALARY_CREDIT":
                ev["source"] = _str(o, "source")
            elif t == "TRANSFER":
                ev["rail"] = _enum(o, "rail", RAILS)
                ev["device_id"] = _str(o, "device_id")
                ev["geo"] = _str(o, "geo")
                cp = _obj(o, "counterparty")
                if "first_seen" not in cp:
                    raise VErr(MISSING_FIELD)
                fs = cp["first_seen"]
                if fs is not None:
                    if not is_str(fs) or not DATE_RE.fullmatch(fs):
                        raise VErr(INVALID_FIELD)
                    try:
                        date.fromisoformat(fs)
                    except ValueError:
                        raise VErr(INVALID_FIELD)
                ev["counterparty"] = {"account_id": _str(cp, "account_id"), "bank": _str(cp, "bank"),
                                      "name": _str(cp, "name"), "first_seen": fs}
                ev["memo"] = _memo(o)
    ev["_epoch"] = _epoch(ev["ts"])
    return ev


def check_accounts(ev: dict, accounts: dict):
    """UNKNOWN_ACCOUNT checks (PS §8.4) and customer/account consistency (PS §7.4). Returns code or None."""
    t = ev["type"]
    if t in MONEY:
        acc = accounts.get(ev["account_id"])
        if acc is None:
            return "UNKNOWN_ACCOUNT"
        if t == "TRANSFER" and ev["rail"] == "INTERNAL":
            if ev["counterparty"]["account_id"] not in accounts:
                return "UNKNOWN_ACCOUNT"
            if ev["counterparty"]["account_id"] == ev["account_id"]:
                return INVALID_FIELD  # PS §7.4: INTERNAL payee is "another" A- account
        if acc.customer_id != ev["customer"]["id"]:
            return INVALID_FIELD
    return None
