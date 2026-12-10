"""Strict JSON-type helpers. Python treats True as 1; the rule language does not (RL §1.4)."""


class _Missing:
    _inst = None

    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst

    def __repr__(self):
        return "MISSING"

    def __bool__(self):
        return False


MISSING = _Missing()


def is_int(x) -> bool:
    return type(x) is int


def is_str(x) -> bool:
    return type(x) is str


def is_bool(x) -> bool:
    return type(x) is bool


def same_type(a, b) -> bool:
    return type(a) is type(b) and type(a) in (int, str, bool)


def strict_eq(a, b) -> bool:
    return same_type(a, b) and a == b


def distinct_key(v):
    """'values of different types differ' (RL §2): 1 and True must not collapse."""
    return (type(v).__name__, v)
