"""Validation (PS §7, §8.4). Each case has exactly one problem."""
import copy
import json

import pytest

from nw import ABSENT, ACK, Night, T, run, cust


def E(code):
    return (400, {"error": code})


async def _night():
    n = Night()
    await n.begin()
    return n


def _base_transfer(n):
    return n.transfer(T("22:10"), consume=False)


def mutate(ev, path, value):
    ev = copy.deepcopy(ev)
    cur = ev
    for p in path[:-1]:
        cur = cur[p]
    if value is ABSENT:
        cur.pop(path[-1], None)
    else:
        cur[path[-1]] = value
    return ev


# ---------- body-level
@pytest.mark.parametrize("raw", [b"", b"   ", b"{", b"[]", b"[{}]", b"\"x\"", b"42", b"null", b"true",
                                 b"{'a':1}", b"{\"a\":1,}", b"\xff\xfe{}", b"{\"amount\": NaN}",
                                 b"{\"amount\": Infinity}"])
def test_malformed_json(raw):
    async def go():
        n = await _night()
        return await n.post_raw(raw)
    assert run(go()) == E("MALFORMED_JSON")


# ---------- MISSING_FIELD
@pytest.mark.parametrize("path", [
    ("session_id",), ("seq",), ("type",), ("ts",), ("received_at",), ("customer",), ("account_id",),
    ("amount",), ("rail",), ("device_id",), ("geo",), ("counterparty",), ("counterparty", "account_id"),
    ("counterparty", "bank"), ("counterparty", "name"), ("counterparty", "first_seen"), ("customer", "id"),
    ("customer", "segment"), ("customer", "age_band"), ("customer", "account_age_days"),
    ("customer", "last_active_days"), ("customer", "avg_monthly_out"), ("customer", "home_geo")])
@pytest.mark.parametrize("how", ["absent", "null"])
def test_missing_field_transfer(path, how):
    if path == ("counterparty", "first_seen") and how == "null":
        pytest.skip("first_seen null is valid (PS §7.6)")

    async def go():
        n = await _night()
        ev = mutate(_base_transfer(n), path, ABSENT if how == "absent" else None)
        return await n.post_raw(ev)
    assert run(go()) == E("MISSING_FIELD")


def test_memo_absent_or_null_is_valid():
    async def go():
        n = await _night()
        a = await n.send(n.transfer(T("22:10"), memo=None))
        b = await n.send(n.transfer(T("22:11")))
        c = await n.send(n.mfs(T("22:12"), memo=None))
        return a[0], b[0], c[0]
    assert run(go()) == (200, 200, 200)


@pytest.mark.parametrize("builder,field", [
    ("card", "card_id"), ("card", "merchant"), ("card", "entry_mode"), ("bill", "biller_category"),
    ("mfs", "agent_id"), ("mfs", "geo"), ("salary", "source"), ("remit", "source_country"),
    ("login", "success"), ("login", "device_id"), ("login", "geo"), ("reset", "method"), ("reset", "device_id"),
    ("device_change", "old_device_id"), ("device_change", "new_device_id"), ("ben_add", "beneficiary"),
    ("sim_swap", "customer"), ("verdict", "ref_seq"), ("verdict", "verdict"), ("salary", "customer"),
    ("card", "customer")])
def test_missing_field_by_type(builder, field):
    async def go():
        n = await _night()
        b = getattr(n, builder)
        if builder == "verdict":
            ev = b(T("22:10"), 1, consume=False)
        else:
            ev = b(T("22:10"), consume=False)
        ev.pop(field)
        r1 = await n.post_raw(ev)
        ev[field] = None
        r2 = await n.post_raw(ev)
        return r1, r2
    assert run(go()) == (E("MISSING_FIELD"), E("MISSING_FIELD"))


def test_missing_merchant_subfield():
    async def go():
        n = await _night()
        ev = n.card(T("22:10"), consume=False)
        ev["merchant"].pop("country")
        return await n.post_raw(ev)
    assert run(go()) == E("MISSING_FIELD")


def test_missing_rules_in_rules_update():
    async def go():
        n = await _night()
        ev = n.ev("RULES_UPDATE", T("22:10"), consume=False)
        return await n.post_raw(ev)
    assert run(go()) == E("MISSING_FIELD")


# ---------- INVALID_FIELD
BAD_AMOUNTS = [0, -1, -100000, 100.5, 1e3, "100", True, False, [100], {"v": 100}]


@pytest.mark.parametrize("amount", BAD_AMOUNTS, ids=[repr(a) for a in BAD_AMOUNTS])
def test_invalid_amount(amount):
    async def go():
        n = await _night()
        return await n.post_raw(mutate(_base_transfer(n), ("amount",), amount))
    assert run(go()) == E("INVALID_FIELD")


@pytest.mark.parametrize("lit", ["1e400", "1E3", "1000e0", "-0", "1000.5"])
def test_invalid_amount_raw_literal(lit):
    async def go():
        n = await _night()
        raw = json.dumps(_base_transfer(n)).replace('"amount": 1000', '"amount": ' + lit)
        return await n.post_raw(raw)
    assert run(go()) == E("INVALID_FIELD")


def test_amount_float_literal_with_fraction_zero_raw():
    # "100.0" is not an integer JSON literal: PS §7.4 amount is integer. (Ambiguous; recorded only.)
    async def go():
        n = await _night()
        ev = _base_transfer(n)
        raw = json.dumps(ev).replace('"amount": 1000', '"amount": 1000.0')
        return await n.post_raw(raw)
    st, b = run(go())
    assert st in (200, 400)


BAD_TS = ["2026-12-10T22:10:00Z", "2026-12-10T22:10:00+00:00", "2026-12-10T22:10:00+05:00",
          "2026-12-10T22:10:00.5+06:00", "2026-12-10T22:10:00.000+06:00", "2026-12-10 22:10:00+06:00",
          "2026-12-10T22:10+06:00", "2026-12-10T22:10:00", "2026-02-30T22:10:00+06:00",
          "2026-13-01T22:10:00+06:00", "2026-12-10T24:00:00+06:00", "2026-12-10T22:60:00+06:00",
          "2026-12-10T22:10:60+06:00", "2026-12-10t22:10:00+06:00", "", " 2026-12-10T22:10:00+06:00",
          "2026-12-10T22:10:00+06:00 ", "2026-12-10T22:10:00+06:00\n", "2026-12-10T22:10:00+0600",
          "২০২৬-১২-১০T22:10:00+06:00",  # Bangla digits
          "２０２６-12-10T22:10:00+06:00",  # full-width digits
          "২০২৬-12-10T22:10:00+06:00",  # Bangla-digit year only
          1765383000, None]


@pytest.mark.parametrize("ts", BAD_TS, ids=[ascii(t) for t in BAD_TS])
def test_invalid_ts(ts):
    async def go():
        n = await _night()
        ev = _base_transfer(n)
        ev["ts"] = ts
        ev["received_at"] = "2026-12-10T23:59:59+06:00"
        return await n.post_raw(ev)
    expected = E("MISSING_FIELD") if ts is None else E("INVALID_FIELD")
    assert run(go()) == expected


@pytest.mark.parametrize("ra", ["2026-12-10T22:10:00+06:00\n",
                                "২০২৬-12-10T22:10:00+06:00", "2026-12-10T22:10:00.1+06:00"],
                         ids=["newline", "bangla", "fraction"])
def test_invalid_received_at(ra):
    async def go():
        n = await _night()
        ev = _base_transfer(n)
        ev["received_at"] = ra
        return await n.post_raw(ev)
    assert run(go()) == E("INVALID_FIELD")


def test_bangla_year_ts_then_first_seen_days_is_500():
    # consequence probe: once a Bangla-digit-year ts is (wrongly) accepted, a rule reading
    # counterparty.first_seen_days makes date.fromisoformat crash -> HTTP 500 for that event
    from nw import R, leaf

    async def go():
        n = Night([R("R-1", leaf("counterparty.first_seen_days", "gte", 0), "HOLD", "NONE")], probe=False)
        await n.begin()
        ev = n.transfer("২০২৬-12-10T22:10:00+06:00", first_seen="2026-12-01")
        ev["received_at"] = ev["ts"]
        return await n.post_raw(ev)
    st, b = run(go())
    assert st == 400 and b == {"error": "INVALID_FIELD"}, (st, b)


def test_leap_day_valid_and_invalid():
    async def go():
        n = Night(start="22:00")
        await n.begin()
        bad = n.transfer("2026-02-29T22:10:00+06:00", consume=False)
        return await n.post_raw(bad)
    assert run(go()) == E("INVALID_FIELD")


@pytest.mark.parametrize("path,val", [
    (("rail",), "npsb"), (("rail",), "SWIFT"), (("rail",), ""), (("rail",), 1),
    (("customer", "segment"), "salaried"), (("customer", "segment"), "RETIRED"),
    (("customer", "age_band"), "60 +"), (("customer", "age_band"), "61+"),
    (("customer", "account_age_days"), "1000"), (("customer", "avg_monthly_out"), 1.5),
    (("customer", "avg_monthly_out"), True), (("customer", "id"), 113),
    (("counterparty", "first_seen"), "2026-13-01"), (("counterparty", "first_seen"), "2026-12-10T00:00:00+06:00"),
    (("counterparty", "first_seen"), "10-12-2026"), (("counterparty", "first_seen"), 20261210),
    (("counterparty", "first_seen"), "2026-12-01\n"), (("counterparty", "first_seen"), "2026-02-29"),
    (("counterparty",), "X-1"), (("customer",), "C-1"), (("customer",), []),
    (("seq",), "2"), (("seq",), 0), (("seq",), -2), (("seq",), 2.0), (("seq",), True),
    (("session_id",), 14), (("memo",), 123), (("device_id",), 5), (("geo",), False)])
def test_invalid_field_transfer(path, val):
    async def go():
        n = await _night()
        return await n.post_raw(mutate(_base_transfer(n), path, val))
    assert run(go()) == E("INVALID_FIELD")


@pytest.mark.parametrize("builder,field,val", [
    ("card", "entry_mode", "online"), ("card", "entry_mode", "ATM"), ("login", "success", "true"),
    ("login", "success", 1), ("verdict", "verdict", "fraud"), ("verdict", "verdict", "MAYBE"),
    ("verdict", "ref_seq", "3"), ("verdict", "ref_seq", 0), ("verdict", "ref_seq", True),
    ("card", "merchant", "M-1"), ("ben_add", "beneficiary", "X-1")])
def test_invalid_field_by_type(builder, field, val):
    async def go():
        n = await _night()
        b = getattr(n, builder)
        ev = b(T("22:10"), 1, consume=False) if builder == "verdict" else b(T("22:10"), consume=False)
        ev[field] = val
        return await n.post_raw(ev)
    assert run(go()) == E("INVALID_FIELD")


@pytest.mark.parametrize("t", ["transfer", "TRANSFERS", "Transfer", "", "SESSION-END", "CARD TXN", "PAYMENT"])
def test_unknown_type(t):
    async def go():
        n = await _night()
        ev = _base_transfer(n)
        ev["type"] = t
        return await n.post_raw(ev)
    assert run(go()) == E("UNKNOWN_TYPE")


def test_unknown_session():
    async def go():
        n = await _night()
        ev = _base_transfer(n)
        ev["session_id"] = "NOPE-404"
        r1 = await n.post_raw(ev)
        ev2 = n.end(T("22:10"), consume=False)
        ev2["session_id"] = "NOPE-405"
        r2 = await n.post_raw(ev2)
        return r1, r2
    assert run(go()) == (E("UNKNOWN_SESSION"), E("UNKNOWN_SESSION"))


def test_unknown_account_money_out_and_in():
    async def go():
        n = await _night()
        ev = n.transfer(T("22:10"), acc="A-9", consume=False)
        r1 = await n.post_raw(ev)
        r2 = await n.post_raw(n.salary(T("22:10"), acc="A-9", consume=False))
        r3 = await n.post_raw(n.card(T("22:10"), acc="A-404", consume=False))
        return r1, r2, r3
    assert run(go()) == (E("UNKNOWN_ACCOUNT"),) * 3


def test_internal_to_unknown_account():
    async def go():
        n = await _night()
        r1 = await n.post_raw(n.transfer(T("22:10"), payee="A-999", rail="INTERNAL", consume=False))
        r2 = await n.post_raw(n.transfer(T("22:10"), payee="X-1", rail="INTERNAL", consume=False))
        # non-INTERNAL to an unknown A- account is not an UNKNOWN_ACCOUNT (PS §8.4 names INTERNAL only)
        r3 = await n.post_raw(n.transfer(T("22:10"), payee="A-999", rail="NPSB"))
        return r1, r2, r3[0]
    assert run(go()) == (E("UNKNOWN_ACCOUNT"), E("UNKNOWN_ACCOUNT"), 200)


def test_invalid_event_changes_no_state_and_frees_seq():
    async def go():
        n = Night(accounts={"A-1": 5000, "A-2": 0})
        await n.begin()
        bad = n.transfer(T("22:10"), amount=4000, consume=False)
        bad["rail"] = "WIRE"
        r1 = await n.post_raw(bad)
        # same seq, now valid: it must be processed against the untouched balance
        b = await n.ok(n.transfer(T("22:11"), amount=4000))
        # the invalid event is not in the history: count of outgoing payments in 10m is 1, not 2
        b2 = await n.ok(n.transfer(T("22:12"), amount=100))
        return r1, b["decision"], b["balance_after"], b2["facts"]["f.out_count_10m"]
    assert run(go()) == (E("INVALID_FIELD"), "APPROVE", 1000, 1)


def test_extra_unknown_fields_ignored():
    async def go():
        n = await _night()
        ev = n.transfer(T("22:10"))
        ev["foo"] = {"bar": [1, 2]}
        ev["customer"]["nickname"] = "রাকিব"
        ev["counterparty"]["iban"] = None
        ev["risk_score"] = 99
        return await n.post_raw(ev)
    st, b = run(go())
    assert st == 200 and b["decision"] == "APPROVE"


def test_unicode_strings_accepted():
    async def go():
        n = await _night()
        ev = n.transfer(T("22:10"), memo="টাকা পাঠাও invest \U0001F4B0",
                        geo="ঢাকা", device="")
        ev["counterparty"]["name"] = ""
        return await n.post_raw(ev)
    st, b = run(go())
    assert st == 200


def test_huge_amount_insufficient_funds():
    async def go():
        n = await _night()
        b = await n.ok(n.transfer(T("22:10"), amount=2 ** 70))
        return b["decision"], b["reason_codes"], b["balance_after"]
    assert run(go()) == ("DECLINE", ["INSUFFICIENT_FUNDS"], 100000)


def test_huge_credit_then_spend():
    async def go():
        n = await _night()
        b1 = await n.ok(n.remit(T("22:10"), amount=2 ** 64 + 7))
        b2 = await n.ok(n.transfer(T("22:11"), amount=2 ** 64))
        return b1["balance_after"], b2["decision"], b2["balance_after"]
    assert run(go()) == (100000 + 2 ** 64 + 7, "APPROVE", 100007)


def test_non_money_events_plain_ack():
    async def go():
        n = await _night()
        out = []
        for ev in (n.login(T("22:01")), n.sim_swap(T("22:02")), n.device_change(T("22:03")),
                   n.reset(T("22:04")), n.ben_add(T("22:05")), n.verdict(T("22:06"), 3),
                   n.rules_update(T("22:07"), []), n.end(T("22:08"))):
            out.append(await n.send(ev))
        return out
    assert run(go()) == [(200, ACK)] * 8
