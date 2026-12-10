"""Deterministic parts of the compiler: pre-pass, outcome extraction, signature resolution, IR checks (plan §9)."""
import json
import re

from ..registry import BUILTINS, ENUM_FIELDS, EVENT_FIELDS, FEATURES, OUT4

QUOTE_RE = re.compile(r'"([^"]*)"|“([^”]*)”')
NUM_RE = re.compile(r"(?<![\w.⟦])-?\d+(?![\w⟧])")
AGE_RE = re.compile(r"\b(18-25|26-35|36-45|46-59)\b|\b60\s*\+")


def mask_literals(text: str):
    """Replace quoted literals by ⟦S1⟧... and return (masked_text, {"S1": literal})."""
    table = {}

    def repl(m):
        n = f"S{len(table) + 1}"
        table[n] = m.group(1) if m.group(1) is not None else m.group(2)
        return f"⟦{n}⟧"

    return QUOTE_RE.sub(repl, text), table


def number_tokens(masked: str) -> list[int]:
    stripped = AGE_RE.sub(" ", masked)
    return [int(x) for x in NUM_RE.findall(stripped)]


DECISION_PATTERNS = {
    "APPROVE": re.compile(r"\bapprov\w*"),
    "HOLD": re.compile(r"\b(hold|holds|holding|held)\b"),
    "DECLINE": re.compile(r"\bdeclin\w*"),
}
REASON_PATTERNS = {
    "ACCOUNT_TAKEOVER": re.compile(r"account[\s-]+takeover"),
    "MULE_ACTIVITY": re.compile(r"mule[\s-]+activity"),
    "SOCIAL_ENGINEERING_SCAM": re.compile(r"social[\s-]+engineering[\s-]+scam"),
    "CARD_TESTING": re.compile(r"card[\s-]+testing"),
    "DORMANT_REACTIVATION": re.compile(r"dormant[\s-]+reactivation"),
    "NONE": re.compile(r"no[\s-]+fraud[\s-]+reason"),
}
STOP_RE = re.compile(r"\b(do\s+not|don['’]?t|dont)\s+check\s+any\s+further")
CONT_RE = re.compile(r"\bkeep\s+checking\b")
FREEZE_RE = re.compile(r"\bfr(ee|o)z\w*")


def extract_outcome(masked: str):
    """Deterministic outcome from the fixed outcome vocabulary (RL §1.7). None fields = ambiguous."""
    low = masked.lower()
    decs = [d for d, p in DECISION_PATTERNS.items() if p.search(low)]
    reas = [r for r, p in REASON_PATTERNS.items() if p.search(low)]
    stop = STOP_RE.search(low) is not None
    cont = CONT_RE.search(low) is not None
    return {
        "decision": decs[0] if len(decs) == 1 else None,
        "reason": reas[0] if len(reas) == 1 else None,
        "freeze": FREEZE_RE.search(low) is not None,
        "stop": True if (stop and not cont) else False if (cont and not stop) else None,
    }


PHRASES = [
    ("lte", re.compile(r"\bno more than\b|\bor less\b")),
    ("gte", re.compile(r"\bor more\b|\bat least\b")),
    ("gt", re.compile(r"(?<!no )\bmore than\b")),
    ("lt", re.compile(r"\bless than\b")),
    ("neq", re.compile(r"\bis not equal to\b|\bsomething other than\b")),
    ("not", re.compile(r"\bit(?: is|['’]s) not the case\b")),
    ("in", re.compile(r"\bis one of\b")),
    ("not_in", re.compile(r"\bis none of\b")),
    ("contains_any", re.compile(r"\bcontains any of\b")),
    ("is_missing", re.compile(r"\bis missing or null\b")),
]


def phrase_counts(masked: str) -> dict:
    low = masked.lower()
    out = {}
    for op, p in PHRASES:
        out[op] = len(p.findall(low))
    return out


# --------------------------------------------------------------- signature resolution

def resolve_feature(sig: dict):
    """Return (keyword | None, error | None). None keyword with no error = UNKNOWN (no such window/measure)."""
    measure = sig.get("measure")
    window = sig.get("window_minutes")
    if measure in ("latest", "since"):
        window = None
    cands = [f for f in FEATURES if f.measure == measure and f.window == window]
    if not cands:
        return None, None
    events = set(sig.get("events") or [])
    if "OUT4" in events:
        events = (events - {"OUT4"}) | set(OUT4)
    if events:
        exact = [f for f in cands if set(f.events) == events]
        if exact:
            cands = exact
        else:
            return None, f"no feature with events {sorted(events)} among {[f.name for f in cands]}"
    flt = sig.get("filter") or "none"
    c2 = [f for f in cands if f.filter == flt]
    if not c2:
        return None, f"no feature with filter {flt} among {[f.name for f in cands]}"
    cands = c2
    field = sig.get("field")
    if field and len(cands) > 1:
        c2 = [f for f in cands if f.field == field]
        if c2:
            cands = c2
    key = sig.get("key")
    if key and len(cands) > 1:
        c2 = [f for f in cands if f.key == key]
        if c2:
            cands = c2
    if key and len(cands) == 1 and cands[0].key != key:
        if {key, cands[0].key} != {"account", "customer"}:
            return None, f"key {key} does not match {cands[0].name} (key {cands[0].key})"
    inc = sig.get("includes_current", "unspecified")
    if len(cands) > 1:
        if inc == "yes":
            c2 = [f for f in cands if f.inc]
        elif inc == "no":
            c2 = [f for f in cands if not f.inc]
        else:
            c2 = [f for f in cands if not f.inc] or cands
        cands = c2 or cands
    if len(cands) == 1:
        return cands[0].name, None
    return None, f"ambiguous: {[f.name for f in cands]}"


# --------------------------------------------------------------- IR -> AST

class IRError(Exception):
    pass


NUM_OPS = {"gt", "gte", "lt", "lte"}
OPS = NUM_OPS | {"eq", "neq", "in", "not_in", "contains_any", "is_missing"}


def ir_to_ast(ir: dict, literals: dict, used: list, ints: list, windows: list, warnings: list, depth=1):
    if depth > 6:
        raise IRError("nesting deeper than 5")
    if not isinstance(ir, dict):
        raise IRError("node is not an object")
    for g in ("all", "any"):
        if g in ir:
            if not isinstance(ir[g], list):
                raise IRError(f"{g} must be a list")
            return {g: [ir_to_ast(c, literals, used, ints, windows, warnings, depth + 1) for c in ir[g]]}
    if "not" in ir:
        return {"not": ir_to_ast(ir["not"], literals, used, ints, windows, warnings, depth + 1)}
    subj = ir.get("subject")
    op = ir.get("op")
    if op not in OPS:
        raise IRError(f"unknown op {op}")
    if not isinstance(subj, dict):
        raise IRError("leaf without subject")
    kind = subj.get("kind")
    if kind == "event_field":
        fact = subj.get("path")
        if fact not in EVENT_FIELDS:
            fact = f"UNKNOWN:{fact}"
    elif kind == "builtin":
        fact = subj.get("name")
        if fact not in BUILTINS:
            raise IRError(f"unknown builtin {fact}")
    elif kind == "feature":
        if subj.get("window_minutes") is not None:
            windows.append(subj.get("window_minutes"))
        name, e = resolve_feature(subj)
        guess = subj.get("keyword_guess")
        if e is not None:
            raise IRError(f"feature signature problem: {e}")
        if name is None:
            fact = f"UNKNOWN:feature({subj.get('measure')},{subj.get('window_minutes')})"
        else:
            fact = name
            if guess and guess != name:
                warnings.append(f"keyword_guess {guess} != resolved {name}")
    elif kind == "unknown":
        fact = f"UNKNOWN:{subj.get('description', '')}"
    else:
        raise IRError(f"unknown subject kind {kind}")
    value = conv_value(ir.get("value"), literals, used, ints, op)
    if op in NUM_OPS and not (type(value) is int):
        warnings.append(f"{op} with non-integer value")
    if op in ("in", "not_in", "contains_any") and not isinstance(value, list):
        raise IRError(f"{op} needs a list")
    if fact in ENUM_FIELDS and op in ("eq", "neq", "in", "not_in"):
        vals = value if isinstance(value, list) else [value]
        for v in vals:
            if type(v) is str and v not in ENUM_FIELDS[fact]:
                raise IRError(f"{v!r} is not a value of {fact}")
    return {"fact": fact, "op": op, "value": value}


def conv_value(v, literals, used, ints, op):
    if op == "is_missing":
        return None
    if not isinstance(v, dict) or len(v) != 1:
        raise IRError(f"bad value {v!r}")
    (k, x), = v.items()
    if k == "int":
        if type(x) is not int:
            raise IRError(f"int value must be an integer, got {x!r}")
        ints.append(x)
        return x
    if k == "str":
        name = str(x).strip("⟦⟧")
        if name not in literals:
            raise IRError(f"unknown placeholder {x!r}")
        used.append(name)
        return literals[name]
    if k == "bool":
        if type(x) is not bool:
            raise IRError("bool value must be true/false")
        return x
    if k == "null":
        return None
    if k == "enum":
        if type(x) is not str:
            raise IRError("enum must be a string")
        return x
    if k == "list":
        if not isinstance(x, list):
            raise IRError("list value must be a list")
        return [conv_value(e, literals, used, ints, "eq") for e in x]
    if k == "none":
        return None
    raise IRError(f"bad value kind {k}")


def count_ops(ast, out=None):
    out = out if out is not None else {}
    if "all" in ast:
        for c in ast["all"]:
            count_ops(c, out)
    elif "any" in ast:
        for c in ast["any"]:
            count_ops(c, out)
    elif "not" in ast:
        out["not"] = out.get("not", 0) + 1
        count_ops(ast["not"], out)
    else:
        out[ast["op"]] = out.get(ast["op"], 0) + 1
    return out


def build_rule(ir: dict, masked: str, literals: dict):
    """IR -> (when_ast, outcome, warnings). Raises IRError on hard failures."""
    if not isinstance(ir, dict) or "condition" not in ir:
        raise IRError("missing condition")
    used, ints, windows, warnings = [], [], [], []
    when = ir_to_ast(ir["condition"], literals, used, ints, windows, warnings)
    # grounding: placeholders used exactly once each
    for n in literals:
        if used.count(n) != 1:
            raise IRError(f"placeholder {n} used {used.count(n)} times (must be exactly once)")
    toks = number_tokens(masked)
    pool = list(toks)
    for x in ints + [w for w in windows if type(w) is int]:
        if x in pool:
            pool.remove(x)
        elif x in ints and x not in toks:
            raise IRError(f"integer {x} does not appear in the rule text")
    if pool:
        warnings.append(f"numbers not used: {pool}")
    # soft: phrase counts vs ops
    pc = phrase_counts(masked)
    oc = count_ops(when)
    for op, n in pc.items():
        if n and oc.get(op, 0) != n:
            warnings.append(f"text has {n} '{op}' phrase(s), AST has {oc.get(op, 0)}")
    # outcome: deterministic wins when unambiguous
    det = extract_outcome(masked)
    mo = ir.get("outcome") or {}
    outcome = {}
    for k in ("decision", "reason", "stop"):
        if det[k] is not None:
            if mo.get(k) is not None and mo.get(k) != det[k]:
                warnings.append(f"model outcome {k}={mo.get(k)} overridden by text ({det[k]})")
            outcome[k] = det[k]
        else:
            outcome[k] = mo.get(k)
            warnings.append(f"outcome {k} taken from model")
    outcome["freeze"] = bool(det["freeze"]) if det["freeze"] else bool(mo.get("freeze", False))
    if outcome["decision"] not in ("APPROVE", "HOLD", "DECLINE"):
        raise IRError("no decision")
    if outcome["reason"] not in REASON_PATTERNS:
        raise IRError("no reason")
    if outcome["stop"] not in (True, False):
        raise IRError("no stop flag")
    if outcome["decision"] != "DECLINE":
        outcome["freeze"] = False
    return when, outcome, warnings


def canonical(ast) -> str:
    def canon(n):
        if "all" in n:
            return {"all": sorted((canon(c) for c in n["all"]), key=lambda c: json.dumps(c, sort_keys=True))}
        if "any" in n:
            return {"any": sorted((canon(c) for c in n["any"]), key=lambda c: json.dumps(c, sort_keys=True))}
        if "not" in n:
            return {"not": canon(n["not"])}
        return n
    return json.dumps(canon(ast), sort_keys=True, ensure_ascii=False)


_ = OUT4  # re-export for tests
