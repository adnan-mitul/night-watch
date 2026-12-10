"""Keyword registry (RL §2) as data: the single source for features, facts, compiler lookup and tests."""
from dataclasses import dataclass

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})

EVENT_FIELDS = [
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id",
    "event.rail", "event.memo", "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq", "event.verdict",
]

EVENT_FIELD_MEANING = {
    "event.type": "the event type (one of the event types)",
    "event.amount": "the amount in whole Taka (money events)",
    "event.account_id": "the customer's own account at the bank (money events)",
    "event.customer.id": "the customer",
    "event.customer.segment": "segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL",
    "event.customer.age_band": "age band: 18-25, 26-35, 36-45, 46-59, 60+",
    "event.customer.account_age_days": "days since the customer's account was opened",
    "event.customer.last_active_days": "days since the customer was last active before tonight",
    "event.customer.avg_monthly_out": "the customer's average monthly outgoing amount in Taka",
    "event.customer.home_geo": "the customer's usual city or district",
    "event.geo": "where this event was made (transfer, MFS cash-out, login)",
    "event.device_id": "the device used (transfer, login, password reset)",
    "event.rail": "transfer rail: NPSB, BEFTN, RTGS, INTERNAL",
    "event.memo": "free text the customer wrote on a transfer or MFS cash-out",
    "event.counterparty.account_id": "the payee's account (transfer)",
    "event.counterparty.bank": "the payee's bank (transfer)",
    "event.counterparty.name": "the payee's name (transfer)",
    "event.counterparty.first_seen": "the date this customer first paid this payee, or null if never",
    "event.agent_id": "the MFS agent who paid the cash out",
    "event.card_id": "the card used (card payment)",
    "event.merchant.id": "the merchant (card payment)",
    "event.merchant.category": "what the merchant sells, e.g. GROCERY",
    "event.merchant.country": "the merchant's country, e.g. BD",
    "event.entry_mode": "how the card was used: ONLINE or POS",
    "event.biller_category": "what kind of bill, e.g. ELECTRICITY",
    "event.source": "who paid the salary",
    "event.source_country": "where the remittance came from",
    "event.success": "whether the login worked",
    "event.old_device_id": "the device before the change",
    "event.new_device_id": "the device after the change",
    "event.method": "how the password was reset, e.g. SMS_OTP or CALL_CENTER",
    "event.beneficiary.account_id": "the account saved as a payee (beneficiary add)",
    "event.beneficiary.bank": "the saved payee's bank",
    "event.beneficiary.name": "the saved payee's name",
    "event.ref_seq": "the seq of the earlier event the verdict is about",
    "event.verdict": "FRAUD or LEGIT (analyst verdict)",
}

ENUM_FIELDS = {
    "event.type": {"ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
                   "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
                   "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER"},
    "event.rail": {"NPSB", "BEFTN", "RTGS", "INTERNAL"},
    "event.customer.segment": {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"},
    "event.customer.age_band": {"18-25", "26-35", "36-45", "46-59", "60+"},
    "event.entry_mode": {"ONLINE", "POS"},
    "event.verdict": {"FRAUD", "LEGIT"},
}

BUILTINS = {
    "account.balance": "what the customer could still spend from the account just before this event (int)",
    "txn.hour": "the hour a clock in Dhaka showed when the event happened, 0-23 (int)",
    "txn.geo_is_home": "whether the event's geo is exactly the customer's home geo (bool)",
    "txn.amount_pct_of_monthly_avg": "floor(amount x 100 / max(1, avg_monthly_out)) (int)",
    "counterparty.is_new": "whether this is a transfer to a payee this customer has never paid before (bool)",
    "counterparty.first_seen_days": "how many days ago (Dhaka calendar) the customer first paid this payee (int)",
    "counterparty.confirmed_fraud": "whether the bank's analysts have confirmed this payee as a fraudster (bool)",
    "counterparty.mins_since_beneficiary_add":
        "full minutes since this customer last added this payee as a beneficiary (int)",
}

KEY_PATHS = {
    "account": ("account_id",),
    "customer": ("customer", "id"),
    "card": ("card_id",),
    "device": ("device_id",),
    "payee": ("counterparty", "account_id"),
}

FIELD_PATHS = {
    "agent_id": ("agent_id",),
    "account_id": ("account_id",),
    "customer_id": ("customer", "id"),
    "device_id": ("device_id",),
    "memo": ("memo",),
    "method": ("method",),
    "new_device_id": ("new_device_id",),
    "amount": ("amount",),
}


@dataclass(frozen=True)
class Feature:
    name: str
    measure: str            # count | distinct | sum | max | latest | since
    events: frozenset
    key: str                # account | customer | card | device | payee
    filter: str = "none"    # none | login_failed | login_succeeded | amount_gte_10000 | amount_lte_100 | payee_first_seen_missing
    window: int | None = None
    inc: bool = False       # current event counts if it qualifies
    field: str | None = None
    meaning: str = ""

    def signature(self):
        return (self.measure, self.events, self.key, self.filter, self.window, self.inc, self.field)


def F(name, measure, events, key, filt="none", window=None, inc=False, field=None, meaning=""):
    return Feature(name, measure, frozenset(events), key, filt, window, inc, field, meaning)


L = {"LOGIN"}
FEATURES = [
    F("f.agents_90m", "distinct", {"MFS_CASHOUT"}, "account", window=90, inc=True, field="agent_id",
      meaning="number of different MFS agents among the account's MFS cash-outs in the 90 minutes before, current counts"),
    F("f.bills_20m", "count", {"BILL_PAY"}, "account", window=20, meaning="bill payments of the same account in 20 min before"),
    F("f.card_30m", "count", {"CARD_TXN"}, "card", window=30, meaning="card payments of the same card in 30 min before"),
    F("f.card_cnt_5m", "count", {"CARD_TXN"}, "card", window=5, meaning="card payments of the same card in 5 min before"),
    F("f.card_count_10m", "count", {"CARD_TXN"}, "card", window=10, meaning="card payments of the same card in 10 min before"),
    F("f.card_max_120m", "max", {"CARD_TXN"}, "card", window=120, inc=True, field="amount",
      meaning="largest amount among card payments of the same card in 120 min before, current counts"),
    F("f.card_max_30m", "max", {"CARD_TXN"}, "card", window=30, field="amount",
      meaning="largest amount among earlier card payments of the same card in 30 min before"),
    F("f.card_txn_15m", "count", {"CARD_TXN"}, "card", window=15, meaning="card payments of the same card in 15 min before"),
    F("f.cash_count_60m", "count", {"MFS_CASHOUT"}, "customer", window=60, meaning="MFS cash-outs of the same customer in 60 min before"),
    F("f.cash_max_45m", "max", {"MFS_CASHOUT"}, "account", window=45, field="amount",
      meaning="largest amount among MFS cash-outs of the same account in 45 min before"),
    F("f.cashouts_10m", "count", {"MFS_CASHOUT"}, "account", window=10, meaning="MFS cash-outs of the same account in 10 min before"),
    F("f.cp_senders_30m", "distinct", {"TRANSFER"}, "payee", window=30, inc=True, field="account_id",
      meaning="number of different sending accounts among transfers to the same payee in 30 min before, current counts"),
    F("f.cust_amt_60m", "sum", {"TRANSFER", "LOGIN"}, "customer", window=60, field="amount",
      meaning="sum of amount over transfers or logins of the same customer in 60 min before"),
    F("f.dev_big_60m", "count", {"TRANSFER", "MFS_CASHOUT"}, "device", "amount_gte_10000", 60,
      meaning="transfers or MFS cash-outs of the same device with amount at least 10000 in 60 min before"),
    F("f.dev_fail_30m", "count", L, "device", "login_failed", 30, meaning="failed logins of the same device in 30 min before"),
    F("f.dev_people_60m", "distinct", {"LOGIN", "TRANSFER"}, "device", window=60, field="customer_id",
      meaning="number of different customers among logins or transfers of the same device in 60 min before"),
    F("f.devices_60m", "distinct", L, "customer", window=60, field="device_id",
      meaning="number of different devices among logins of the same customer in 60 min before"),
    F("f.failed_25m", "count", L, "customer", "login_failed", 25, meaning="failed logins of the same customer in 25 min before"),
    *[F(f"f.failed_logins_{n}m", "count", L, "customer", "login_failed", n,
        meaning=f"failed logins of the same customer in {n} min before") for n in (20, 30, 45, 60)],
    F("f.last_memo", "latest", {"TRANSFER"}, "account", field="memo", meaning="memo of the latest earlier transfer of the same account"),
    F("f.last_out_memo", "latest", {"TRANSFER", "MFS_CASHOUT"}, "account", field="memo",
      meaning="memo of the latest earlier transfer or MFS cash-out of the same account"),
    F("f.last_reset_method", "latest", {"PASSWORD_RESET"}, "customer", field="method",
      meaning="method of the latest earlier password reset of the same customer"),
    F("f.mins_since_device_change", "since", {"DEVICE_CHANGE"}, "customer", meaning="minutes since the customer's latest device change"),
    F("f.mins_since_fail", "since", L, "customer", "login_failed", meaning="minutes since the customer's latest failed login"),
    F("f.mins_since_login", "since", L, "customer", "login_succeeded", meaning="minutes since the customer's latest successful login"),
    F("f.mins_since_out", "since", OUT4, "account", meaning="minutes since the account's latest outgoing payment"),
    F("f.mins_since_reset", "since", {"PASSWORD_RESET"}, "customer", meaning="minutes since the customer's latest password reset"),
    F("f.mins_since_sim_swap", "since", {"SIM_SWAP"}, "customer", meaning="minutes since the customer's latest SIM swap"),
    F("f.new_device", "latest", {"DEVICE_CHANGE"}, "customer", field="new_device_id",
      meaning="new device id of the customer's latest device change"),
    F("f.out_cnt_60m", "count", OUT4, "account", window=60, meaning="outgoing payments of the same account in 60 min before"),
    *[F(f"f.out_count_{n}m", "count", OUT4, "account", window=n,
        meaning=f"outgoing payments of the same account in {n} min before") for n in (10, 15, 20, 25, 30)],
    F("f.out_new_sum_90m", "sum", {"TRANSFER"}, "account", "payee_first_seen_missing", 90, field="amount",
      meaning="sum of amounts of transfers of the same account to never-paid-before payees in 90 min before"),
    F("f.out_sum_30m_inc", "sum", OUT4, "account", window=30, inc=True, field="amount",
      meaning="sum of outgoing payment amounts of the same account in 30 min before, current counts"),
    *[F(f"f.out_sum_{n}m", "sum", OUT4, "account", window=n, field="amount",
        meaning=f"sum of outgoing payment amounts of the same account in {n} min before") for n in (15, 30, 60, 90)],
    F("f.payers_60m", "distinct", {"TRANSFER"}, "payee", window=60, field="account_id",
      meaning="number of different sending accounts among earlier transfers to the same payee in 60 min before"),
    F("f.senders_15m", "distinct", {"TRANSFER"}, "payee", window=15, inc=True, field="account_id",
      meaning="number of different sending accounts among transfers to the same payee in 15 min before, current counts"),
    F("f.senders_to_cp_60m", "distinct", {"TRANSFER"}, "payee", window=60, inc=True, field="account_id",
      meaning="number of different sending accounts among transfers to the same payee in 60 min before, current counts"),
    F("f.small_card_10m", "count", {"CARD_TXN"}, "card", "amount_lte_100", 10,
      meaning="card payments of the same card with amount at most 100 in 10 min before"),
    F("f.tr_max_60m", "max", {"TRANSFER"}, "account", window=60, field="amount",
      meaning="largest amount among transfers of the same account in 60 min before"),
]

FEATURE_BY_NAME = {f.name: f for f in FEATURES}
KNOWN_KEYWORDS = set(EVENT_FIELDS) | set(BUILTINS) | set(FEATURE_BY_NAME)


def render_catalog() -> str:
    """Compact catalog (token budget matters on rate-limited LLM tiers)."""
    lines = ["EVENT FIELDS (current event): " + "; ".join(f"{k} = {EVENT_FIELD_MEANING[k]}" for k in EVENT_FIELDS),
             "enums: rail NPSB|BEFTN|RTGS|INTERNAL; segment STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL; "
             "age_band 18-25|26-35|36-45|46-59|60+; entry_mode ONLINE|POS; verdict FRAUD|LEGIT",
             "BUILT-INS: account.balance (spendable balance before this event), txn.hour (Dhaka hour 0-23), "
             "txn.geo_is_home (geo equals home geo), txn.amount_pct_of_monthly_avg (amount*100/avg monthly out), "
             "counterparty.is_new (transfer to a payee never paid before), counterparty.first_seen_days (days since "
             "first paid this payee), counterparty.confirmed_fraud (analysts confirmed payee as fraudster), "
             "counterparty.mins_since_beneficiary_add (minutes since this payee was added as beneficiary)",
             "FEATURES name|measure|events|key|filter|window|includes_current|field  (OUT4=TRANSFER,MFS_CASHOUT,CARD_TXN,BILL_PAY)"]
    for f in FEATURES:
        ev = "OUT4" if f.events == OUT4 else ",".join(sorted(f.events))
        lines.append(f"{f.name}|{f.measure}|{ev}|{f.key}|{f.filter}|{f.window or '-'}|"
                     f"{'yes' if f.inc else 'no'}|{f.field or '-'}")
    return "\n".join(lines)
