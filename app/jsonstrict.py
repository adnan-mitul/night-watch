"""Strict JSON parsing: reject NaN/Infinity, duplicate keys, non-objects (PS §8.4 MALFORMED_JSON)."""
import json


class Malformed(Exception):
    pass


def _no_constants(name):
    raise Malformed(f"constant {name}")


def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise Malformed(f"duplicate key {k}")
        d[k] = v
    return d


def parse(raw: bytes) -> dict:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise Malformed("utf8") from e
    try:
        obj = json.loads(text, parse_constant=_no_constants, object_pairs_hook=_pairs)
    except Malformed:
        raise
    except (ValueError, RecursionError) as e:
        raise Malformed(str(e)) from e
    if not isinstance(obj, dict):
        raise Malformed("not an object")
    return obj
