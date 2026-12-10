"""Deterministic parts of the compiler: pre-pass, outcome extraction, signature resolution, IR checks (plan §9)."""
import json
import re

from ..registry import BUILTINS, ENUM_FIELDS, EVENT_FIELDS, FEATURE_BY_NAME, FEATURES, OUT4

QUOTE_RE = re.compile(r'["“]([^"“”]*)["”]')
NUM_RE = re.compile(r"(?<![\w.⟦])-?\d+(?![\w⟧])")
AGE_RE = re.compile(r"\b(18-25|26-35|36-45|46-59)\b|\b60\s*\+")


def mask_literals(text: str):
    """Replace quoted literals by ⟦S1⟧... and return (masked_text, {"S1": literal}).

    Any pre-existing ⟦ ⟧ brackets in the text are neutralised first so they cannot collide with placeholders.
    """
    text = text.replace("⟦", "[").replace("⟧", "]")
    table = {}

    def repl(m):
        n = f"S{len(table) + 1}"
        table[n] = m.group(1)
        return f"⟦{n}⟧"

    return QUOTE_RE.sub(repl, text), table


def number_tokens(masked: str) -> list[int]:
    stripped = AGE_RE.sub(" ", masked)
    return [int(x) for x in NUM_RE.findall(stripped)]


# Outcome phrases (RL §1.7): "approve it · hold it (for the analysts) · decline it"; the form may vary.
DECISION_STRICT = {
    "APPROVE": re.compile(r"\bapprove\s+it\b|\bit\s+(?:should|must|will|shall)?\s*(?:be\s+)?approved\b"),
    "HOLD": re.compile(r"\bhold\s+it\b|\bit\s+(?:should|must|will|shall)?\s*(?:be\s+)?held\b"),
    "DECLINE": re.compile(r"\bdecline\s+it\b|\bit\s+(?:should|must|will|shall)?\s*(?:be\s+)?declined\b"),
}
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
STOP_RE = re.compile(r"\b(?:do\s+not|don['’]?t|dont|never|no\s+need\s+to)\s+(?:check|evaluate|look\s+at)\s+(?:any\s+)?(?:further|more|other|later)\b"
                     r"|\bcheck\s+no\s+(?:further|more|other)\b|\bno\s+further\s+rules\b")
CONT_RE = re.compile(r"\b(?:keep|carry\s+on|continue)\s+(?:on\s+)?checking\b")
# "and freeze the account" (RL §1.7). Only the outcome phrase counts; condition words like "frozen" do not.
FREEZE_RE = re.compile(r"\bfreez\w*\s+(?:the\s+|their\s+|this\s+|that\s+)?(?:customer['’]s\s+)?account\b")


def _one_of(patterns: dict, low: str):
    hits = [k for k, p in patterns.items() if p.search(low)]
    return hits[0] if len(hits) == 1 else None


def extract_outcome(masked: str):
    """Deterministic outcome from the fixed outcome vocabulary (RL §1.7). None fields = ambiguous."""
    low = masked.lower()
    decision = _one_of(DECISION_STRICT, low) or _one_of(DECISION_PATTERNS, low)
    stop = STOP_RE.search(low) is not None
    cont = CONT_RE.search(low) is not None
    return {
        "decision": decision,
        "reason": _one_of(REASON_PATTERNS, low),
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
# The current event counts only when the text says so (RL §1.7: exactly one keyword fits).
INC_RE = re.compile(r"\b(?:including|counting|plus|includes)\s+(?:this|the\s+current)\b|\bif\s+it\s+qualifies\b"
                    r"|\b(?:this|the\s+current)\s+(?:one|event|transfer|payment|cash-?out)?\s*(?:also\s+)?(?:counts|is\s+included|included)\b")
EXC_RE = re.compile(r"\b(?:not\s+counting|excluding|without)\s+(?:this|the\s+current)\b"
                    r"|\b(?:this|the\s+current)\s+(?:one|event|transfer|payment)?\s*(?:does\s+not|doesn't)\s+count\b")
AGE60_RE = re.compile(r"\b60\s+or\s+(?:more|older|above)\b|\bat\s+least\s+60\b")


def phrase_counts(masked: str) -> dict:
    low = masked.lower()
    out = {}
    for op, p in PHRASES:
        out[op] = len(p.findall(low))
    return out


# --------------------------------------------------------------- signature resolution

def resolve_feature(sig: dict):
    """Return (keyword | None, error | None).

    keyword None + error None = UNKNOWN: the described feature is not in the table (RL §1.6 item 5), so it reads
    as missing. Every stated attribute must match exactly; nothing is snapped to a nearby keyword.
    error = genuinely ambiguous signature (several rows fit) -> retry.
    """
    measure = sig.get("measure")
    window = sig.get("window_minutes")
    if measure in ("latest", "since"):
        window = None
    cands = [f for f in FEATURES if f.measure == measure and f.window == window]
    events = set(sig.get("events") or [])
    if "OUT4" in events:
        events = (events - {"OUT4"}) | set(OUT4)
    if events:
        cands = [f for f in cands if set(f.events) == events]
    flt = sig.get("filter") or "none"
    cands = [f for f in cands if f.filter == flt]
    field = sig.get("field")
    if field not in (None, "null", ""):
        cands = [f for f in cands if f.field is None and measure == "count" or f.field == field]
    key = sig.get("key")
    if key:
        cands = [f for f in cands if f.key == key]
    inc = sig.get("includes_current", "unspecified")
    if inc == "yes":
        cands = [f for f in cands if f.inc]
    elif inc == "no":
        cands = [f for f in cands if not f.inc]
    elif len(cands) > 1:
        cands = [f for f in cands if not f.inc] or cands
    if not cands:
        return None, None
    if len(cands) == 1:
        return cands[0].name, None
    return None, f"ambiguous: {[f.name for f in cands]}"


# --------------------------------------------------------------- IR -> AST

class IRError(Exception):
    pass


NUM_OPS = {"gt", "gte", "lt", "lte"}
OPS = NUM_OPS | {"eq", "neq", "in", "not_in", "contains_any", "is_missing"}


_TEXT = {"masked": ""}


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
    if kind in ("event_field", "builtin"):
        # models sometimes put a built-in under event_field or vice versa: resolve by name, not by kind
        name = str(subj.get("path") or subj.get("name") or "")
        if name in BUILTINS:
            fact = name
        elif name in EVENT_FIELDS:
            fact = name
        elif "event." + name in EVENT_FIELDS:
            fact = "event." + name
        else:
            fact = f"UNKNOWN:{name}"
    elif kind == "feature":
        if subj.get("window_minutes") is not None:
            windows.append(subj.get("window_minutes"))
        inc = subj.get("includes_current", "unspecified")
        low = _TEXT["masked"].lower()
        if inc == "yes" and not INC_RE.search(low):
            subj = dict(subj, includes_current="unspecified")
        elif inc == "no" and not EXC_RE.search(low):
            subj = dict(subj, includes_current="unspecified")
        name, e = resolve_feature(subj)
        guess = subj.get("keyword_guess")
        if e is not None:
            raise IRError(f"feature signature problem: {e}")
        if name is None:
            fact = f"UNKNOWN:feature({subj.get('measure')},{subj.get('window_minutes')})"
            if guess in FEATURE_BY_NAME:
                warnings.append(f"keyword_guess {guess} but the signature is not in the table")
        else:
            fact = name
            g = FEATURE_BY_NAME.get(guess)
            r = FEATURE_BY_NAME[name]
            same_but_inclusion = g is not None and g.signature()[:5] == r.signature()[:5]
            if g is not None and guess != name and not same_but_inclusion:
                warnings.append(f"keyword_guess {guess} != resolved {name}")
            if r.filter == "amount_lte_100":
                windows.append(("absorb", 100, "lte"))
            elif r.filter == "amount_gte_10000":
                windows.append(("absorb", 10000, "gte"))
    elif kind == "unknown":
        fact = f"UNKNOWN:{subj.get('description', '')}"
    else:
        raise IRError(f"unknown subject kind {kind}")
    if fact.startswith("UNKNOWN:"):
        warnings.append(f"leaf reads a fact not in the table ({fact[8:60]}): second opinion")
    raw = ir.get("value")
    if _has_enum(raw) and fact not in ENUM_FIELDS:
        raise IRError(f"enum value on {fact}: open-text values must come from quoted placeholders")
    value = conv_value(raw, literals, used, ints, op)
    if op in ("eq", "neq") and isinstance(value, list):
        raise IRError(f"{op} cannot take a list")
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


def _has_enum(v) -> bool:
    if not isinstance(v, dict):
        return False
    if "enum" in v:
        return True
    return isinstance(v.get("list"), list) and any(_has_enum(e) for e in v["list"])


def _has_unknown(ast) -> bool:
    if "all" in ast or "any" in ast:
        return any(_has_unknown(c) for c in ast.get("all", ast.get("any", [])))
    if "not" in ast:
        return _has_unknown(ast["not"])
    return str(ast.get("fact", "")).startswith("UNKNOWN:")


def _values(ast, out):
    if "all" in ast or "any" in ast:
        for c in ast.get("all", ast.get("any", [])):
            _values(c, out)
    elif "not" in ast:
        _values(ast["not"], out)
    else:
        v = ast.get("value")
        out.extend(v if isinstance(v, list) else [v])
    return out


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
    _TEXT["masked"] = masked
    when = ir_to_ast(ir["condition"], literals, used, ints, windows, warnings)
    # grounding: placeholders used exactly once each
    for n in literals:
        if used.count(n) != 1:
            raise IRError(f"placeholder {n} used {used.count(n)} times (must be exactly once)")
    absorbed = [w for w in windows if isinstance(w, tuple)]
    windows = [w for w in windows if not isinstance(w, tuple)]
    toks = number_tokens(masked)
    pool = list(toks)
    for w in windows:  # a feature window must be stated in the text (never snapped)
        if type(w) is not int or w not in toks:
            raise IRError(f"window {w!r} minutes does not appear in the rule text")
    for x in ints + windows:
        if x in pool:
            pool.remove(x)
        elif x in ints and x not in toks:
            raise IRError(f"integer {x} does not appear in the rule text")
    pc = phrase_counts(masked)
    for _, num, op in absorbed:  # "card payments of 100 Taka or less" is part of the feature's filter
        if num in pool:
            pool.remove(num)
        if pc.get(op):
            pc[op] -= 1
    if "60+" in _values(when, []) and AGE60_RE.search(masked.lower()):
        if 60 in pool:
            pool.remove(60)
        if pc.get("gte"):
            pc["gte"] -= 1
    if pool and not _has_unknown(when):
        warnings.append(f"numbers not used: {pool}")
    # soft: phrase counts vs ops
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
    # freeze is said only as "freeze the account"; not said means false (RL §1.2) - the model never decides it
    outcome["freeze"] = bool(det["freeze"])
    if mo.get("freeze") is not None and bool(mo.get("freeze")) != outcome["freeze"]:
        warnings.append("model freeze overridden by text")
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
