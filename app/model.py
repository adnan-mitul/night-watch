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
        """Rules for the event being processed now.

        Once the compile finishes successfully its result is fixed for good. While it is still running
        (a money event waited as long as it can), the fallback is used for that event only, so later
        events pick up the compiled rules as soon as they exist.
        """
        if self.fixed is not None:
            return self.fixed
        if self.future is not None and self.future.done():
            result = None
            if not self.future.cancelled() and self.future.exception() is None:
                result = self.future.result()
            if result is not None:
                self.fixed = result
                return result
            self.fixed = self._fallback()  # compile failed for good
            return self.fixed
        return self._fallback()

    def _fallback(self) -> list:
        if self.fallback is not None:
            return list(self.fallback)
        if self.prev is not None:
            return list(self.prev.resolve())
        return []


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
