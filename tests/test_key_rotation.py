"""Groq key rotation: round-robin, skip keys after 429/401, never send to a bad key twice in a row."""
import asyncio
import json

import httpx

from app.compiler.service import GroqClient


def make(keys, behaviour):
    seen = []

    def handler(request):
        key = request.headers["Authorization"].split()[1]
        seen.append(key)
        code = behaviour.get(key, 200)
        if code == 200:
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"ok": key})}}]})
        return httpx.Response(code, headers={"retry-after": "30"}, text="err")

    c = GroqClient(keys=keys)
    c.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c, seen


def test_round_robin(run):
    async def go():
        c, seen = make(["k1", "k2", "k3"], {})
        for _ in range(4):
            await c.complete_json("m", "s", "u", 2.0)
        assert seen == ["k1", "k2", "k3", "k1"]
    run(go())


def test_rate_limited_and_bad_keys_are_skipped(run):
    async def go():
        c, seen = make(["k1", "k2", "k3"], {"k1": 429, "k2": 401})
        assert await c.complete_json("m", "s", "u", 2.0) == {"ok": "k3"}
        assert seen == ["k1", "k2", "k3"]
        seen.clear()
        assert await c.complete_json("m", "s", "u", 2.0) == {"ok": "k3"}  # k1, k2 cooling down
        assert seen == ["k3"]
    run(go())


def test_all_keys_fail(run):
    async def go():
        c, _ = make(["k1", "k2"], {"k1": 429, "k2": 429})
        try:
            await c.complete_json("m", "s", "u", 2.0)
            raise AssertionError("expected failure")
        except RuntimeError as e:
            assert "k1" not in str(e) and "k2" not in str(e)  # keys never leak into errors
    run(go())
