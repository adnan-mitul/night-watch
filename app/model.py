"""Core state dataclasses (plan §4.3)."""
import asyncio
from dataclasses import dataclass, field


@dataclass
class Account:
    account_id: str
    customer_id: str
    available: int
    frozen: bool = False


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_to: str | None
    status: str = "OPEN"  # OPEN | RELEASED | CAPTURED


@dataclass
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass
class Ruleset:
    version: str
    default: dict
    meta: list
    future: asyncio.Future | None = None       # resolves to list[CompiledRule]
    deadline: float = 0.0
    fallback: list | None = None               # rules to use if the compile is not done in time
    fixed: list | None = None                  # rules actually used once decided (never changes again)
    prev: object = None                        # previous ruleset (fallback for a failed RULES_UPDATE, RL §1.8)
    armed: bool = False

    def ready(self) -> bool:
        return self.fixed is not None or (self.future is not None and self.future.done())

    def resolve(self) -> list:
        """Freeze the rules this session will use for this ruleset."""
        if self.fixed is None:
            result = None
            if self.future is not None and self.future.done() and not self.future.cancelled() \
                    and self.future.exception() is None:
                result = self.future.result()
            if result is None:  # total failure or not done in time
                if self.fallback is not None:
                    result = list(self.fallback)
                elif self.prev is not None:
                    result = list(self.prev.resolve())
                else:
                    result = []
            self.fixed = result
        return self.fixed


@dataclass
class Slot:
    seq: int
    fp: str
    clean: dict
    arrival: float
    future: asyncio.Future
    state: str = "PENDING"   # PENDING | DONE
    status: int | None = None
    body: bytes | None = None
    decision: str | None = None


@dataclass
class Session:
    sid: str
    config: dict
    accounts: dict
    ruleset: Ruleset
    next_seq: int = 2
    slots: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    holds: dict = field(default_factory=dict)
    cap_used: dict = field(default_factory=dict)
    confirmed_payees: set = field(default_factory=set)
    ended: bool = False
    timer: object = None
    rules_wait_armed: bool = False
