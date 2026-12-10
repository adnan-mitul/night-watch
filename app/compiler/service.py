"""Compiler orchestration: cache, single-flight, Groq calls, dual compile, deadline (plan §9.7-9.8)."""
import asyncio
import hashlib
import json
import os
import time

import httpx

from .. import config
from ..model import CompiledRule
from .core import IRError, build_rule, canonical, mask_literals
from .prompt import FRAMING_B, SYSTEM


def cache_key(text: str) -> str:
    raw = f"{config.COMPILER_VERSION}|{config.PROMPT_VERSION}|{config.REGISTRY_VERSION}|{text}"
    return hashlib.sha256(raw.encode()).hexdigest()


class GroqClient:
    """Groq chat-completions client with round-robin key rotation and per-key cooldown.

    Keys come only from the environment (GROQ_API_KEYS, comma-separated, and/or GROQ_API_KEY).
    Keys are never logged; logs name a key only by its position (#1, #2, ...).
    """

    def __init__(self, keys: list | None = None):
        self.keys = list(keys if keys is not None else config.GROQ_API_KEYS)
        self.http = httpx.AsyncClient(timeout=config.LLM_CALL_TIMEOUT_S)
        self.sem = asyncio.Semaphore(config.LLM_MAX_CONCURRENCY)
        self.next_idx = 0
        self.cooldown_until = [0.0] * len(self.keys)
        self.uses = [0] * len(self.keys)

    def _pick(self, now: float, tried: set):
        n = len(self.keys)
        for step in range(n):
            i = (self.next_idx + step) % n
            if i not in tried and self.cooldown_until[i] <= now:
                self.next_idx = (i + 1) % n
                return i
        # every untried key is cooling down: use the one that frees up first
        rest = [i for i in range(n) if i not in tried]
        return min(rest, key=lambda i: self.cooldown_until[i]) if rest else None

    async def complete_json(self, model: str, system: str, user: str, timeout: float) -> dict:
        if not self.keys:
            raise RuntimeError("no Groq API key configured (GROQ_API_KEYS / GROQ_API_KEY)")
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        body = {"model": model, "temperature": 0, "max_tokens": 2500,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        tried: set = set()
        last = "no attempt"
        while True:
            now = loop.time()
            remaining = end - now
            if remaining < 0.3:
                raise RuntimeError(f"groq: out of time ({last})")
            i = self._pick(now, tried)
            if i is None:
                raise RuntimeError(f"groq: all keys failed ({last})")
            tried.add(i)
            self.uses[i] += 1
            try:
                async with self.sem:
                    r = await self.http.post(f"{config.GROQ_BASE_URL}/chat/completions", json=body,
                                             headers={"Authorization": f"Bearer {self.keys[i]}"},
                                             timeout=remaining)
            except httpx.HTTPError as e:
                last = f"key #{i + 1}: {type(e).__name__}"
                self.cooldown_until[i] = loop.time() + 5
                continue
            if r.status_code == 200:
                return json.loads(r.json()["choices"][0]["message"]["content"])
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("retry-after", "10"))
                except ValueError:
                    wait = 10.0
                self.cooldown_until[i] = loop.time() + min(max(wait, 1.0), 120.0)
            elif r.status_code in (401, 403):
                self.cooldown_until[i] = loop.time() + 3600  # bad or revoked key
            elif r.status_code >= 500:
                self.cooldown_until[i] = loop.time() + 5
            else:  # 400 etc.: the request itself is wrong; another key will not help
                raise RuntimeError(f"groq {r.status_code}: {r.text[:200]}")
            last = f"key #{i + 1}: HTTP {r.status_code}"
            print(f"[groq] {last}, rotating", flush=True)


class Compiler:
    def __init__(self, llm=None, cache_path: str | None = None):
        self.llm = llm
        self.cache: dict[str, dict] = {}
        self.inflight: dict[str, asyncio.Task] = {}
        self.cache_path = cache_path
        self.stats = {"llm_calls": 0, "cache_hits": 0, "failures": 0}
        if cache_path and os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                        self.cache[rec["key"]] = rec["rule"]
                    except Exception:
                        pass

    # -- tests only: inject a gold compile for a rule text
    def inject(self, text: str, when: dict, decision: str, reason: str, freeze: bool, stop: bool):
        self.cache[cache_key(text)] = {"when": when, "decision": decision, "reason": reason,
                                       "freeze": freeze, "stop": stop}

    def _store(self, key: str, rule: dict):
        self.cache[key] = rule
        if self.cache_path:
            os.makedirs(os.path.dirname(self.cache_path) or ".", exist_ok=True)
            with open(self.cache_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"key": key, "rule": rule}, ensure_ascii=False) + "\n")

    # -- public: called by the sequencer on arrival of SESSION_START / RULES_UPDATE
    def start(self, meta: list, deadline: float) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        return loop.create_task(self._compile_ruleset(meta, deadline))

    async def _compile_ruleset(self, meta: list, deadline: float):
        results = await asyncio.gather(*(self._compile_text(m["text"], deadline) for m in meta),
                                       return_exceptions=True)
        rules = []
        for m, res in zip(meta, results):
            if isinstance(res, dict):
                rules.append(CompiledRule(m["id"], m["priority"], m["enabled"], res["when"], res["decision"],
                                          res["reason"], res["freeze"], res["stop"]))
            else:
                self.stats["failures"] += 1
                print(f"[compiler] rule {m['id']} dropped: {res!r}", flush=True)
        return rules

    async def _compile_text(self, text: str, deadline: float) -> dict:
        key = cache_key(text)
        if key in self.cache:
            self.stats["cache_hits"] += 1
            return self.cache[key]
        task = self.inflight.get(key)
        if task is None:
            task = asyncio.get_running_loop().create_task(self._compile_llm(text, deadline))
            self.inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self.inflight.pop(k, None))
        res = await asyncio.shield(task)
        return res

    async def _one(self, model: str, text: str, masked: str, literals: dict, deadline: float, framing: str):
        """One model's compile with at most one repair retry. Returns (rule, warnings) or raises."""
        loop = asyncio.get_running_loop()
        user = f"<rule_text>{masked}</rule_text>"
        if framing:
            user = framing + "\n" + user
        last_err = None
        for attempt in range(2):
            remaining = deadline - loop.time()
            if remaining < 0.8:
                break
            timeout = min(config.LLM_CALL_TIMEOUT_S, remaining - 0.3)
            try:
                self.stats["llm_calls"] += 1
                ir = await self.llm.complete_json(model, SYSTEM, user, timeout)
                when, outcome, warnings = build_rule(ir, masked, literals)
                return {"when": when, **outcome}, warnings
            except (IRError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
                last_err = e
                user = user + f"\n<errors>{e}</errors>\nFix the errors and return the full JSON again."
            except Exception as e:  # timeout, HTTP error
                last_err = e
                if attempt == 0 and deadline - loop.time() > 2.0:
                    continue
                break
        raise RuntimeError(f"{model}: {last_err!r}")

    async def _compile_llm(self, text: str, deadline: float) -> dict:
        if self.llm is None:
            raise RuntimeError("no LLM configured")
        masked, literals = mask_literals(text)
        t0 = time.monotonic()
        jobs = [self._one(config.GROQ_MODEL_A, text, masked, literals, deadline, "")]
        if config.DUAL_COMPILE and config.GROQ_MODEL_B:
            jobs.append(self._one(config.GROQ_MODEL_B, text, masked, literals, deadline, FRAMING_B))
        results = await asyncio.gather(*jobs, return_exceptions=True)
        ok = [r for r in results if not isinstance(r, BaseException)]
        if not ok:
            raise RuntimeError(f"all compiles failed: {results!r}")
        if len(ok) == 2 and canonical(ok[0][0]["when"]) != canonical(ok[1][0]["when"]):
            print(f"[compiler] A/B disagree on: {text[:120]!r}", flush=True)
        # choose: agreement -> A; disagreement -> fewer warnings, tie -> A (first in list)
        best = min(ok, key=lambda r: len(r[1]))
        if len(ok) == 2 and len(ok[0][1]) == len(ok[1][1]):
            best = ok[0]
        rule, warnings = best
        if warnings:
            print(f"[compiler] warnings {warnings} for {text[:80]!r}", flush=True)
        print(f"[compiler] compiled in {time.monotonic() - t0:.2f}s", flush=True)
        self._store(cache_key(text), rule)
        return rule
