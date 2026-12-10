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
        self.cooldown: dict = {}       # (key index, model) -> loop time when usable again (rate limits are per model)
        self.dead: dict = {}           # key index -> loop time (401/403: bad key for every model)
        self.uses = [0] * len(self.keys)

    def _free_at(self, i: int, model: str) -> float:
        return max(self.cooldown.get((i, model), 0.0), self.dead.get(i, 0.0))

    def _pick(self, now: float, model: str):
        n = len(self.keys)
        for step in range(n):
            i = (self.next_idx + step) % n
            if self._free_at(i, model) <= now:
                self.next_idx = (i + 1) % n
                return i
        return None

    @staticmethod
    def _secs(v: str | None) -> float:
        """Parse Groq reset values like '48.42s', '2m52.8s', '120ms'."""
        if not v:
            return 0.0
        total, num = 0.0, ""
        i = 0
        while i < len(v):
            ch = v[i]
            if ch.isdigit() or ch == ".":
                num += ch
            elif v.startswith("ms", i):
                total += float(num or 0) / 1000
                num = ""
                i += 1
            elif ch in "hms":
                total += float(num or 0) * {"h": 3600, "m": 60, "s": 1}[ch]
                num = ""
            i += 1
        return total

    async def complete_json(self, model: str, system: str, user: str, timeout: float) -> dict:
        if not self.keys:
            raise RuntimeError("no Groq API key configured (GROQ_API_KEYS / GROQ_API_KEY)")
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        body = {"model": model, "temperature": 0, "max_tokens": 2500,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"  # fewer tokens against the per-minute token limit, lower latency
        last = "no attempt"
        while True:
            now = loop.time()
            remaining = end - now
            if remaining < 0.3:
                raise RuntimeError(f"groq {model}: out of time ({last})")
            i = self._pick(now, model)
            if i is None:
                soonest = min(self._free_at(k, model) for k in range(len(self.keys)))
                if soonest < end - 1.0:
                    await asyncio.sleep(max(0.05, soonest - now))  # wait inside the deadline, then retry
                    continue
                raise RuntimeError(f"groq {model}: every key rate-limited ({last})")
            self.uses[i] += 1
            try:
                async with self.sem:
                    r = await self.http.post(f"{config.GROQ_BASE_URL}/chat/completions", json=body,
                                             headers={"Authorization": f"Bearer {self.keys[i]}"},
                                             timeout=remaining)
            except httpx.HTTPError as e:
                last = f"key #{i + 1}: {type(e).__name__}"
                self.cooldown[(i, model)] = loop.time() + 5
                continue
            if r.status_code == 200:
                # proactive: if this key/model is nearly out of tokens, rest it until the window resets
                try:
                    rem = int(r.headers.get("x-ratelimit-remaining-tokens", "999999"))
                    if rem < config.LLM_TOKENS_PER_CALL:
                        self.cooldown[(i, model)] = loop.time() + min(
                            self._secs(r.headers.get("x-ratelimit-reset-tokens")), 90.0)
                except ValueError:
                    pass
                return json.loads(r.json()["choices"][0]["message"]["content"])
            if r.status_code == 429:
                wait = self._secs(r.headers.get("x-ratelimit-reset-tokens"))
                try:
                    wait = max(wait, float(r.headers.get("retry-after", "0")))
                except ValueError:
                    pass
                self.cooldown[(i, model)] = loop.time() + min(max(wait, 1.0), 120.0)
            elif r.status_code in (401, 403):
                self.dead[i] = loop.time() + 3600  # bad or revoked key
            elif r.status_code >= 500:
                self.cooldown[(i, model)] = loop.time() + 5
            else:  # 400/404: the request or model itself is wrong; another key will not help
                raise RuntimeError(f"groq {r.status_code}: {r.text[:200]}")
            last = f"key #{i + 1}: HTTP {r.status_code}"
            print(f"[groq] {model} {last}, rotating", flush=True)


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
        if meta and not rules:
            # Every rule failed: the ruleset as a whole failed (RL §1.8). Ruleset.resolve() then keeps the
            # previous rules for a RULES_UPDATE, or no rules for a SESSION_START. Partial success stays partial.
            raise RuntimeError(f"all {len(meta)} rules failed to compile")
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
        models = [m for m in config.GROQ_MODELS if m]
        if config.DUAL_COMPILE and len(models) >= 3:
            # high-limit tier: two different models in parallel; on disagreement a third vote decides
            def sig(r):
                return canonical(r[0]["when"]) + json.dumps([r[0][k] for k in ("decision", "reason", "freeze", "stop")])
            jobs = [self._one(models[0], text, masked, literals, deadline, ""),
                    self._one(models[2], text, masked, literals, deadline, "")]
            results = list(await asyncio.gather(*jobs, return_exceptions=True))
            ok = [r for r in results if not isinstance(r, BaseException)]
            disagree = len(ok) == 2 and sig(ok[0]) != sig(ok[1])
            if (disagree or len(ok) < 2) and deadline - asyncio.get_running_loop().time() > 2.0:
                try:
                    third = await self._one(models[0], text, masked, literals, deadline, FRAMING_B)
                    ok.append(third)
                except Exception as e:
                    results.append(e)
                if disagree:
                    print(f"[compiler] A/B disagreed, third vote taken: {text[:80]!r}", flush=True)
        else:
            # rate-limited tier: chain. Next model only if the previous failed or left warnings.
            ok, results = [], []
            for k, m in enumerate(models):
                if ok and not ok[-1][1]:
                    break
                if len(ok) >= 2 and canonical(ok[-1][0]["when"]) == canonical(ok[-2][0]["when"]):
                    break  # two models agree
                if ok and deadline - asyncio.get_running_loop().time() < 2.0:
                    break
                try:
                    ok.append(await self._one(m, text, masked, literals, deadline, FRAMING_B if k else ""))
                except Exception as e:
                    results.append(e)
        if not ok:
            raise RuntimeError(f"all compiles failed: {results!r}")
        # choose: two results that agree win; else fewest warnings; tie -> earlier (stronger) model
        best = None
        sigs = [canonical(r[0]["when"]) + json.dumps([r[0][k] for k in ("decision", "reason", "freeze", "stop")])
                for r in ok]
        for a in range(len(ok)):
            for b in range(a + 1, len(ok)):
                if best is None and sigs[a] == sigs[b]:
                    best = ok[a]
        if best is None:
            best = min(ok, key=lambda r: len(r[1]))  # min() keeps the first on ties
        rule, warnings = best
        if warnings:
            print(f"[compiler] warnings {warnings} for {text[:80]!r}", flush=True)
        print(f"[compiler] compiled in {time.monotonic() - t0:.2f}s", flush=True)
        self._store(cache_key(text), rule)
        return rule
