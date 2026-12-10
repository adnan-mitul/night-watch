"""All 49 features and 8 built-ins (RL §1.5, §1.6, §2). Values read through a never-matching probe rule."""
from nw import ALL_BUILTINS, ALL_FEATURES, Night, R, T, cust, leaf, run


def test_registry_has_exactly_the_table():
    table = {
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_max_120m",
        "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m",
        "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
        "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m",
        "f.failed_logins_60m", "f.last_memo", "f.last_out_memo", "f.last_reset_method",
        "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
        "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_count_10m",
        "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m", "f.out_new_sum_90m",
        "f.out_sum_30m_inc", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m",
        "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m"}
    assert len(table) == 49
    assert set(ALL_FEATURES) == table
    assert set(ALL_BUILTINS) == {"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
                                 "counterparty.is_new", "counterparty.first_seen_days",
                                 "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"}


def test_first_event_all_values():
    async def go():
        n = Night()
        await n.begin()
        return (await n.ok(n.transfer(T("22:10"), amount=4500, memo="hi", geo="Rajshahi")))["facts"]
    f = run(go())
    zero = ["f.bills_20m", "f.cash_count_60m",
            "f.cashouts_10m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
            "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m",
            "f.failed_logins_60m", "f.out_cnt_60m", "f.out_count_10m", "f.out_count_15m", "f.out_count_20m",
            "f.out_count_25m", "f.out_count_30m", "f.out_new_sum_90m", "f.out_sum_15m", "f.out_sum_30m",
            "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m"]
    for k in zero:
        assert f[k] == 0 and f[k] is not False, k
    # key not applicable on a TRANSFER (card_id / agent): missing, not 0
    for k in ("f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_txn_15m", "f.small_card_10m"):
        assert f[k] is None, k
    assert f["f.agents_90m"] == 0      # account key present; no MFS cash-outs (current is a TRANSFER)
    assert f["f.card_max_120m"] is None and f["f.card_max_30m"] is None
    assert f["f.cash_max_45m"] is None and f["f.tr_max_60m"] is None
    assert f["f.cp_senders_30m"] == 1 and f["f.senders_15m"] == 1 and f["f.senders_to_cp_60m"] == 1
    assert f["f.out_sum_30m_inc"] == 4500
    for k in ("f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.mins_since_device_change",
              "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
              "f.mins_since_sim_swap", "f.new_device"):
        assert f[k] is None, k
    assert f["account.balance"] == 100000
    assert f["txn.hour"] == 22
    assert f["txn.geo_is_home"] is True
    assert f["txn.amount_pct_of_monthly_avg"] == 15
    assert f["counterparty.is_new"] is True
    assert f["counterparty.first_seen_days"] is None
    assert f["counterparty.confirmed_fraud"] is False
    assert f["counterparty.mins_since_beneficiary_add"] is None


def test_card_features_missing_on_transfer_key():
    async def go():
        n = Night()
        await n.begin()
        f = (await n.ok(n.transfer(T("22:10"))))["facts"]
        g = (await n.ok(n.card(T("22:11"))))["facts"]
        h = (await n.ok(n.mfs(T("22:12"))))["facts"]
        return f, g, h
    f, g, h = run(go())
    for k in ("f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_txn_15m", "f.small_card_10m",
              "f.card_max_120m", "f.card_max_30m"):
        assert f[k] is None, k
    # card payment: payee/device keyed features missing, transfer-only builtins missing, geo missing
    for k in ("f.cp_senders_30m", "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m", "f.dev_big_60m",
              "f.dev_fail_30m", "f.dev_people_60m", "counterparty.is_new", "counterparty.first_seen_days",
              "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add", "txn.geo_is_home"):
        assert g[k] is None, k
    assert g["f.card_max_120m"] == 1000 and g["f.card_max_30m"] is None
    # MFS cash-out has a geo but no device_id
    assert h["txn.geo_is_home"] is False
    assert h["f.dev_big_60m"] is None and h["f.dev_people_60m"] is None and h["f.dev_fail_30m"] is None
    assert h["f.agents_90m"] == 1


def test_window_boundaries_both_ends_inclusive():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.transfer(T("22:00:00"), amount=100))     # t-600 for the event at 22:10:00
        await n.ok(n.transfer(T("22:00:01"), amount=200))
        a = (await n.ok(n.transfer(T("22:10:00"), amount=300)))["facts"]
        b = (await n.ok(n.transfer(T("22:10:02"), amount=400)))["facts"]
        return a, b
    a, b = run(go())
    assert a["f.out_count_10m"] == 2 and a["f.out_sum_15m"] == 300 and a["f.out_sum_30m_inc"] == 600
    # at 22:10:02 the 22:00:00 event is 602 s ago (out), 22:00:01 is 601 s ago (out), 22:10:00 in
    assert b["f.out_count_10m"] == 1 and b["f.out_count_15m"] == 3
    assert b["f.mins_since_out"] == 0


def test_all_windows_exact_edges():
    # For each windowed count/sum, place an event exactly W minutes before, and one W min + 1 s before.
    async def go():
        res = {}
        for w, k_cnt, k_sum in ((15, "f.out_count_15m", "f.out_sum_15m"), (20, "f.out_count_20m", None),
                                (25, "f.out_count_25m", None), (30, "f.out_count_30m", "f.out_sum_30m"),
                                (60, "f.out_cnt_60m", "f.out_sum_60m"), (90, None, "f.out_sum_90m")):
            n = Night()
            await n.begin()
            base_m = 23 * 60 + 40
            def ts(sec_before):
                s = base_m * 60 - sec_before
                return T(f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}")
            await n.ok(n.bill(ts(w * 60 + 1), amount=7))
            await n.ok(n.bill(ts(w * 60), amount=11))
            f = (await n.ok(n.bill(ts(0), amount=13)))["facts"]
            res[w] = (f.get(k_cnt) if k_cnt else None, f.get(k_sum) if k_sum else None)
        return res
    r = run(go())
    assert r[15] == (1, 11) and r[20] == (1, None) and r[25] == (1, None)
    assert r[30] == (1, 11) and r[60] == (1, 11) and r[90] == (None, 11)


def test_out_features_count_all_four_kinds_and_declined():
    async def go():
        n = Night([R("R-D", leaf("event.amount", "eq", 13), "DECLINE", "MULE_ACTIVITY")], accounts={"A-1": 1000, "A-2": 10})
        await n.begin()
        await n.ok(n.transfer(T("22:01"), amount=13))      # declined by rule
        await n.ok(n.mfs(T("22:02"), amount=5000))          # insufficient funds: still history
        await n.ok(n.card(T("22:03"), amount=1))
        await n.ok(n.bill(T("22:04"), amount=2))
        await n.ok(n.salary(T("22:05"), amount=3))          # money in: not outgoing
        await n.ok(n.transfer(T("22:05"), acc="A-2", amount=1))   # other account
        return (await n.ok(n.transfer(T("22:06"), amount=4)))["facts"]
    f = run(go())
    assert f["f.out_count_10m"] == 4
    assert f["f.out_sum_15m"] == 13 + 5000 + 1 + 2
    assert f["f.out_sum_30m_inc"] == 13 + 5000 + 1 + 2 + 4
    assert f["f.mins_since_out"] == 2
    assert f["f.tr_max_60m"] == 13
    assert f["account.balance"] == 1000 - 1 - 2 + 3


def test_frozen_declines_are_history_too():
    async def go():
        n = Night([R("R-F", leaf("event.amount", "eq", 99), "DECLINE", "MULE_ACTIVITY", freeze=True, stop=True)])
        await n.begin()
        await n.ok(n.transfer(T("22:01"), amount=99))     # freeze
        await n.ok(n.transfer(T("22:02"), amount=5))      # ACCOUNT_FROZEN, still history
        return (await n.ok(n.transfer(T("22:03"), acc="A-2", payee="X-1", amount=1)))["facts"]
    f = run(go())
    assert f["f.cp_senders_30m"] == 2      # A-1 (both events) + A-2 current
    assert f["f.payers_60m"] == 1


def test_mins_since_rounding_and_latest():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.sim_swap(T("21:00:00") if False else T("22:00:00")))
        await n.ok(n.sim_swap(T("22:00:30")))
        await n.ok(n.device_change(T("22:01:00"), new="D-A"))
        await n.ok(n.device_change(T("22:01:10"), new="D-B"))
        await n.ok(n.reset(T("22:02:00"), method="CALL_CENTER"))
        await n.ok(n.reset(T("22:02:05"), method="SMS_OTP"))
        await n.ok(n.login(T("22:03:00"), success=False))
        await n.ok(n.login(T("22:04:00"), success=True))
        await n.ok(n.login(T("22:05:00"), cid="C-2", success=True))   # other customer
        await n.ok(n.sim_swap(T("22:05:30"), cid="C-2"))
        return (await n.ok(n.transfer(T("23:00:29"))))["facts"]
    f = run(go())
    assert f["f.mins_since_sim_swap"] == 59          # 59 m 59 s -> 59
    assert f["f.mins_since_device_change"] == 59     # 59 m 19 s
    assert f["f.new_device"] == "D-B"
    assert f["f.mins_since_reset"] == 58             # 58 m 24 s
    assert f["f.last_reset_method"] == "SMS_OTP"
    assert f["f.mins_since_fail"] == 57
    assert f["f.mins_since_login"] == 56


def test_latest_without_fallback_memo():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.transfer(T("22:01"), memo="first"))
        await n.ok(n.transfer(T("22:02")))                # no memo
        a = (await n.ok(n.transfer(T("22:03"), memo="third")))["facts"]
        await n.ok(n.mfs(T("22:04"), memo=None))
        b = (await n.ok(n.transfer(T("22:05"))))["facts"]
        await n.ok(n.mfs(T("22:06"), memo=""))
        c = (await n.ok(n.card(T("22:07"))))["facts"]
        await n.ok(n.transfer(T("22:08"), acc="A-2", memo="other account"))
        d = (await n.ok(n.bill(T("22:09"))))["facts"]
        return a, b, c, d
    a, b, c, d = run(go())
    assert a["f.last_memo"] is None and a["f.last_out_memo"] is None
    assert b["f.last_memo"] == "third" and b["f.last_out_memo"] is None
    assert c["f.last_memo"] is None
    assert c["f.last_out_memo"] == ""
    assert d["f.last_memo"] is None and d["f.last_out_memo"] == ""


def test_last_memo_latest_transfer_has_no_memo_after_c_check():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.transfer(T("22:01"), memo="x"))
        await n.ok(n.transfer(T("22:02")))
        return (await n.ok(n.card(T("22:03"))))["facts"]["f.last_memo"]
    assert run(go()) is None


def test_last_memo_transfer_with_memo_then_card():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.transfer(T("22:01"), memo="টাকা"))
        return (await n.ok(n.card(T("22:03"))))["facts"]["f.last_memo"]
    assert run(go()) == "টাকা"


def test_new_device_and_reset_method_latest_by_customer():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.device_change(T("22:01"), cid="C-1", new="D-X"))
        await n.ok(n.device_change(T("22:02"), cid="C-2", new="D-Y"))
        await n.ok(n.reset(T("22:03"), cid="C-2", method="CALL_CENTER"))
        return (await n.ok(n.mfs(T("22:04"))))["facts"]
    f = run(go())
    assert f["f.new_device"] == "D-X" and f["f.last_reset_method"] is None and f["f.mins_since_reset"] is None
    assert f["f.mins_since_device_change"] == 3


def test_failed_login_windows_customer_and_device():
    async def go():
        n = Night()
        await n.begin()
        # current at 23:00:00
        await n.ok(n.login(T("22:00:00"), success=False, device="D-9"))     # 60 m
        await n.ok(n.login(T("22:15:00"), success=False, device="D-9"))     # 45 m
        await n.ok(n.login(T("22:30:00"), success=False, device="D-1"))     # 30 m
        await n.ok(n.login(T("22:35:00"), success=False, device="D-1"))     # 25 m
        await n.ok(n.login(T("22:40:00"), success=False, device="D-1"))     # 20 m
        await n.ok(n.login(T("22:41:00"), success=True, device="D-1"))
        await n.ok(n.login(T("22:42:00"), cid="C-2", success=False, device="D-1"))
        return (await n.ok(n.transfer(T("23:00:00"), device="D-1")))["facts"]
    f = run(go())
    assert f["f.failed_logins_60m"] == 5
    assert f["f.failed_logins_45m"] == 4
    assert f["f.failed_logins_30m"] == 3
    assert f["f.failed_25m"] == 2
    assert f["f.failed_logins_20m"] == 1
    assert f["f.dev_fail_30m"] == 4            # D-1 failed logins at 22:30,22:35,22:40,22:42 (any customer)
    assert f["f.devices_60m"] == 2             # C-1 logins on D-9 and D-1
    assert f["f.dev_people_60m"] == 2          # D-1: C-1 and C-2 logins
    assert f["f.mins_since_fail"] == 20 and f["f.mins_since_login"] == 19


def test_dev_people_and_dev_big():
    async def go():
        n = Night(accounts={"A-1": 10 ** 6, "A-2": 10 ** 6, "A-3": 10 ** 6})
        await n.begin()
        await n.ok(n.transfer(T("22:00"), acc="A-2", device="D-7", amount=10000))
        await n.ok(n.transfer(T("22:01"), acc="A-3", device="D-7", amount=9999))
        await n.ok(n.mfs(T("22:02"), acc="A-1", amount=50000))                    # no device_id: never counts
        await n.ok(n.login(T("22:03"), cid="C-1", device="D-7"))
        await n.ok(n.reset(T("22:04"), cid="C-9", device="D-7"))                  # not a counted type
        a = (await n.ok(n.transfer(T("22:05"), acc="A-1", device="D-7", amount=10000)))["facts"]
        b = (await n.ok(n.transfer(T("23:00"), acc="A-1", device="D-7", amount=1)))["facts"]
        return a, b
    a, b = run(go())
    assert a["f.dev_people_60m"] == 3          # C-2, C-3, C-1 (C-9 reset not counted; current excluded)
    assert a["f.dev_big_60m"] == 1
    assert b["f.dev_big_60m"] == 2             # 22:00 (60 m, inclusive) and 22:05
    assert b["f.dev_people_60m"] == 3


def test_payee_distinct_features():
    async def go():
        n = Night(accounts={"A-1": 10 ** 6, "A-2": 10 ** 6, "A-3": 10 ** 6})
        await n.begin()
        await n.ok(n.transfer(T("22:00"), acc="A-1", payee="X-P"))
        await n.ok(n.transfer(T("22:30"), acc="A-2", payee="X-P"))
        await n.ok(n.transfer(T("22:31"), acc="A-2", payee="X-P"))
        await n.ok(n.transfer(T("22:40"), acc="A-3", payee="X-Q"))
        a = (await n.ok(n.transfer(T("23:00"), acc="A-1", payee="X-P")))["facts"]
        b = (await n.ok(n.transfer(T("23:01"), acc="A-3", payee="X-P")))["facts"]
        return a, b
    a, b = run(go())
    # at 23:00, window 30 m [22:30, 23:00]: A-2; current A-1 counts -> 2
    assert a["f.cp_senders_30m"] == 2
    assert a["f.payers_60m"] == 2              # A-1 (22:00 inclusive), A-2; current excluded
    assert a["f.senders_to_cp_60m"] == 2       # A-1, A-2 (+ current A-1 already in)
    assert a["f.senders_15m"] == 1             # only current
    # at 23:01: 22:00 out of 60 m; [22:01,23:01] -> A-2, A-1(23:00); current A-3
    assert b["f.payers_60m"] == 2
    assert b["f.senders_to_cp_60m"] == 3
    assert b["f.cp_senders_30m"] == 3          # [22:31,23:01] -> A-2 (22:31), A-1 (23:00), current A-3
    assert b["f.senders_15m"] == 2


def test_cust_amt_and_cash_features():
    async def go():
        n = Night(accounts={"A-1": 10 ** 6, "A-2": 10 ** 6})
        await n.begin()
        await n.ok(n.login(T("22:00"), cid="C-1"))
        await n.ok(n.transfer(T("22:01"), amount=700))
        await n.ok(n.card(T("22:02"), amount=50))                      # not a transfer
        await n.ok(n.mfs(T("22:10"), amount=300, agent="AG-1"))
        await n.ok(n.mfs(T("22:20"), amount=900, agent="AG-2"))
        await n.ok(n.mfs(T("22:25"), acc="A-2", amount=999999, agent="AG-3"))   # other account/customer
        await n.ok(n.mfs(T("22:26"), amount=100, agent="AG-1"))
        a = (await n.ok(n.mfs(T("22:30"), amount=50, agent="AG-4")))["facts"]
        b = (await n.ok(n.transfer(T("23:01"), amount=5)))["facts"]
        return a, b
    a, b = run(go())
    assert a["f.cust_amt_60m"] == 700
    assert a["f.cash_count_60m"] == 3
    assert a["f.cashouts_10m"] == 2           # 22:20 (exactly 10 m) and 22:26
    assert a["f.cash_max_45m"] == 900
    assert a["f.agents_90m"] == 3             # AG-1, AG-2, current AG-4
    assert b["f.cust_amt_60m"] == 700         # 22:01 is exactly 60 m before 23:01: inclusive


def test_cust_amt_inclusive_edge():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.transfer(T("22:01"), amount=700))
        a = (await n.ok(n.transfer(T("23:01"), amount=5)))["facts"]
        b = (await n.ok(n.transfer(T("23:01:01"), amount=5)))["facts"]
        return a["f.cust_amt_60m"], b["f.cust_amt_60m"], a["f.tr_max_60m"], b["f.tr_max_60m"]
    assert run(go()) == (700, 5, 700, 5)


def test_card_features():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.card(T("21:00") if False else T("22:00"), amount=5000, card="K-1"))   # 120 m before 00:00? no
        await n.ok(n.card(T("23:30"), amount=100, card="K-1"))
        await n.ok(n.card(T("23:31"), amount=101, card="K-1"))
        await n.ok(n.card(T("23:35"), amount=3, card="K-2"))
        await n.ok(n.card(T("23:36"), amount=60, card="K-1", acc="A-2"))     # same card id, other account
        await n.ok(n.card(T("23:38"), amount=1, card="K-1"))
        return (await n.ok(n.card(T("23:40"), amount=7000, card="K-1")))["facts"]
    f = run(go())
    assert f["f.card_cnt_5m"] == 2             # 23:36, 23:38 (23:35 is K-2)
    assert f["f.card_count_10m"] == 4          # 23:30 inclusive, 23:31, 23:36, 23:38
    assert f["f.card_txn_15m"] == 4
    assert f["f.card_30m"] == 4
    assert f["f.small_card_10m"] == 3          # 100 (<=100), 60, 1; 101 no
    assert f["f.card_max_30m"] == 101
    assert f["f.card_max_120m"] == 7000        # current counts
    assert f["f.bills_20m"] == 0


def test_card_count_10m_value():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.card(T("23:30"), amount=100, card="K-1"))
        await n.ok(n.card(T("23:31"), amount=101, card="K-1"))
        await n.ok(n.card(T("23:36"), amount=60, card="K-1", acc="A-2"))
        await n.ok(n.card(T("23:38"), amount=1, card="K-1"))
        return (await n.ok(n.card(T("23:40"), amount=7, card="K-1")))["facts"]
    f = run(go())
    assert f["f.card_count_10m"] == 4
    assert f["f.card_max_120m"] == 101
    assert f["f.card_max_30m"] == 101


def test_bills_20m_and_out_new_sum():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.bill(T("22:00"), amount=10))
        await n.ok(n.bill(T("22:20"), amount=10))
        await n.ok(n.transfer(T("22:21"), amount=100, first_seen=None))
        await n.ok(n.transfer(T("22:22"), amount=200, first_seen="2026-01-01"))
        await n.ok(n.transfer(T("22:23"), acc="A-2", amount=400, first_seen=None))
        return (await n.ok(n.bill(T("22:40"), amount=1)))["facts"]
    f = run(go())
    assert f["f.bills_20m"] == 1
    assert f["f.out_new_sum_90m"] == 100


def test_builtins_values():
    async def go():
        n = Night(accounts={"A-1": 100000})
        await n.begin()
        out = {}
        await n.ok(n.ben_add(T("22:00:00"), cid="C-1", acct="X-B"))
        await n.ok(n.ben_add(T("22:30:00"), cid="C-1", acct="X-B"))
        await n.ok(n.ben_add(T("22:40:00"), cid="C-2", acct="X-B"))     # another customer: ignored
        await n.ok(n.ben_add(T("22:45:00"), cid="C-1", acct="X-OTHER"))
        out["a"] = (await n.ok(n.transfer(T("23:10:59"), payee="X-B", amount=1001,
                                          first_seen="2026-12-10", geo="rajshahi")))["facts"]
        out["b"] = (await n.ok(n.transfer(T("00:30:00", 11), payee="X-B", amount=1,
                                          first_seen="2026-12-10")))["facts"]
        out["c"] = (await n.ok(n.transfer(T("00:31:00", 11), payee="X-B", amount=1,
                                          first_seen="2025-12-11")))["facts"]
        return out
    o = run(go())
    a, b, c = o["a"], o["b"], o["c"]
    assert a["counterparty.mins_since_beneficiary_add"] == 40       # latest C-1 add at 22:30:00, 40 m 59 s
    assert a["counterparty.is_new"] is False
    assert a["counterparty.first_seen_days"] == 0
    assert a["txn.geo_is_home"] is False                              # case-sensitive
    assert a["txn.amount_pct_of_monthly_avg"] == 3                    # floor(1001*100/30000)=3
    assert a["txn.hour"] == 23
    assert b["txn.hour"] == 0
    assert b["counterparty.first_seen_days"] == 1                     # Dhaka calendar (UTC date is still 12-10)
    assert c["counterparty.first_seen_days"] == 365
    assert b["account.balance"] == 100000 - 1001


def test_amount_pct_zero_avg_and_huge():
    async def go():
        n = Night(accounts={"A-1": 2 ** 70})
        await n.begin()
        e = n.transfer(T("22:10"), amount=2 ** 66 + 3, customer=cust("C-1", avg_monthly_out=0))
        f1 = (await n.ok(e))["facts"]
        e2 = n.transfer(T("22:11"), amount=7, customer=cust("C-1", avg_monthly_out=3))
        f2 = (await n.ok(e2))["facts"]
        return f1["txn.amount_pct_of_monthly_avg"], f2["txn.amount_pct_of_monthly_avg"], f2["account.balance"]
    assert run(go()) == ((2 ** 66 + 3) * 100, 233, 2 ** 70 - 2 ** 66 - 3)


def test_midnight_crossing_windows():
    async def go():
        n = Night()
        await n.begin()
        await n.ok(n.transfer(T("23:55"), amount=10))
        await n.ok(n.sim_swap(T("23:59:59")))
        return (await n.ok(n.transfer(T("00:05", 11), amount=20)))["facts"]
    f = run(go())
    assert f["f.out_count_10m"] == 1 and f["f.mins_since_sim_swap"] == 5 and f["txn.hour"] == 0
    assert f["f.mins_since_out"] == 10


def test_features_include_events_before_rules_update_and_invalid_excluded():
    async def go():
        n = Night([], probe=False)
        await n.begin()
        await n.ok(n.login(T("22:00"), success=False))
        bad = n.login(T("22:01"), success="no", consume=False)
        assert (await n.send(bad))[0] == 400
        await n.ok(n.login(T("22:02"), success=False))
        await n.ok(n.rules_update(T("22:03"), [R("R-X", leaf("f.failed_logins_20m", "gte", 2), "HOLD", "ACCOUNT_TAKEOVER")],
                                  probe=False))
        b = await n.ok(n.transfer(T("22:04")))
        return b["decision"], b["matched_rules"], b["facts"]
    assert run(go()) == ("HOLD", ["R-X"], {"f.failed_logins_20m": 2})


def test_night0_exact():
    """The official Night 0 (PS §14) through gold ASTs."""
    import json, os
    path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "Problem Statement", "Night_Watch_Night_0.json")
    d = json.load(open(path, encoding="utf-8"))
    from app.compiler.service import Compiler
    ato02 = {"all": [leaf("f.mins_since_sim_swap", "lte", 60), leaf("counterparty.is_new", "eq", True),
                     {"any": [leaf("event.amount", "gte", 50000), leaf("f.out_count_10m", "gte", 1)]}]}
    ato03 = {"all": [leaf("f.failed_logins_45m", "gte", 2), leaf("f.mins_since_sim_swap", "lte", 60)]}
    c = Compiler(llm=None)
    dl = d["deliveries"]
    c.inject(dl[0]["event"]["config"]["rules"]["rules"][0]["text"], ato02, "DECLINE", "ACCOUNT_TAKEOVER", True, True)
    r2 = [x for x in dl if x["event"]["type"] == "RULES_UPDATE"][0]["event"]["rules"]["rules"]
    c.inject(r2[0]["text"], ato02, "DECLINE", "ACCOUNT_TAKEOVER", True, True)
    c.inject(r2[1]["text"], ato03, "HOLD", "ACCOUNT_TAKEOVER", False, False)

    async def go():
        import asyncio
        n = Night(compiler=c)
        out = []
        # deliver in the official order; the ooo wave is sent concurrently
        i = 0
        while i < len(dl):
            if dl[i]["wave"] == "ooo":
                j = i
                while j < len(dl) and dl[j]["wave"] == "ooo":
                    j += 1
                async def one(x, delay):
                    await asyncio.sleep(delay)
                    return await n.post_raw(x["event"])
                res = await asyncio.gather(*(one(x, 0.02 * k) for k, x in enumerate(dl[i:j])))
                out.extend(res)
                i = j
            else:
                out.append(await n.post_raw(dl[i]["event"]))
                i += 1
        return out
    out = run(go())
    for x, (st, body) in zip(dl, out):
        assert st == x["status"]
        exp = dict(x["body"])
        got = dict(body)
        exp.pop("explanation", None)
        got.pop("explanation", None)
        assert got == exp, (x["event"]["seq"], got, exp)
