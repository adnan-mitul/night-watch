# Night Watch: real-time rule engine (Byte City AI Hackathon, Mission 01)

An HTTPS service with `GET /health` and `POST /decide`. It orders each night's events, keeps the bank state, compiles the risk desk's spoken English rules with an LLM, and returns the one correct response per event.

- **Live URL:** https://nightwatch.165.99.219.253.sslip.io
- **Deployed commit:** see `DEPLOYED_COMMIT` on the server and the submission form.

## Architecture
| Module | Responsibility |
|---|---|
| `app/main.py` | Starlette app. Reads raw bodies, so the framework never emits its own 422/500 for input problems. |
| `app/jsonstrict.py`, `app/validate.py` | Strict JSON and per-type validation (PS §7, §8.4). Produces a clean event with known fields only. |
| `app/sequencer.py` | Per-session ordering. Out-of-order events are buffered; a missing seq is given up when the earliest arrival of a higher seq plus `gap_timeout_ms` has passed. Handles duplicates (byte-identical replay, `received_at` ignored), `PAYLOAD_MISMATCH` and `STALE_SEQ`. |
| `app/pipeline.py` | Bank mechanics (PS §10.2): credit, frozen, funds, rules, hold capacity per Dhaka hour, freeze, apply. Also analyst verdicts and `confirmed_fraud`. |
| `app/registry.py`, `app/engine.py` | Data-driven keyword registry (36 event fields, 8 built-ins, 49 features), feature computation, strict-type evaluator. Multi-match handling per the organizer clarification: the strictest decision wins, and `reason_codes` come only from rules with the winning decision. |
| `app/compiler/` | AI rule compiler (see below). |

Single process, single worker. All state is in memory, one `Session` per `session_id`. Mutations run synchronously on one asyncio loop, so there are no data races and no global lock is held across I/O.

## AI rule compiler
1. **Deterministic pre-pass.** Quoted literals are replaced by placeholders, so the LLM never sees or alters them; this also neutralises prompt injection inside quotes. Number tokens are collected. The outcome (decision, reason, freeze, stop) comes from the fixed outcome vocabulary (RL §1.7).
2. **LLM (Groq)** returns a typed intermediate representation. Each feature leaf is a *semantic signature* (measure, events, key, filter, window, inclusion), not a keyword name.
3. **Deterministic resolution and checks.** The signature must match a registry row exactly; otherwise the leaf reads as missing (RL §1.6 item 5), so near-miss windows are never snapped to nearby features. Placeholders, integers and windows must be grounded in the text. Enum values are checked. Freeze comes only from the words "freeze the account".
4. **Model chain:** `openai/gpt-oss-120b`, then `openai/gpt-oss-20b`, then `qwen/qwen3.8-27b`. When results differ, agreement wins. Groq API keys rotate round-robin with per-key, per-model cooldown.
5. **Content-addressed cache** with single-flight. Compilation starts when a rules event *arrives* (even out of order) and takes effect at its own seq. `SESSION_START` and `RULES_UPDATE` are ACKed without waiting, because 422 is never the expected answer. Money events that reach the rule engine wait for the compile, up to the request budget.

Event data (memos, customers, balances) is never sent to the LLM. The model has no tools; its output is untrusted data that is validated and resolved by code.

## Run locally
```bash
pip install -r requirements.txt
cp .env.example .env        # put GROQ_API_KEYS=key1,key2 in .env (git-ignored)
python -m uvicorn app.main:app --port 8000 --workers 1
python tools/replay.py http://127.0.0.1:8000 fixtures/night0.json
```

## Deploy (as used)
```bash
docker compose -f docker-compose.vps.yml up -d --build   # app on 127.0.0.1:8090
# host nginx terminates TLS (deploy/nginx-nightwatch.conf + certbot)
```
`docker-compose.yml` + `Caddyfile` is an alternative for a host without nginx.

## Tests
```bash
python -m pytest -q tests                                 # team tests (Night 0, scenarios, validation, compiler)
python -m pytest -q judge/engine                          # independent judge: validation, bank, rules, 49 features
python -m pytest -q judge/sequencing/test_judge_seq.py    # independent judge: ordering, idempotency, load
python tools/groq_check.py                                # live compile of the Night 0 rules (needs a key)
```

## AI tools used and credits
- **AI coding assistant:** Claude Code (Anthropic), used for planning, implementation and test generation. The team reviewed and can explain all code.
- **LLM used by the service:** Groq API, models `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`.
- **Libraries:** Starlette, FastAPI (dependency only), Uvicorn, HTTPX, pytest. Hosting uses Docker, nginx and Let's Encrypt (certbot), with sslip.io for DNS.

## Assumptions (spec silent)
- Multi-match decision and reasons: confirmed by the organizer clarification (10 Dec, 20:31).
- 422 is never returned. If every rule of a ruleset fails to compile, the previous rules stay (or none, at `SESSION_START`). A partial compile installs the rules that compiled.
- `received_at` and unknown fields are excluded from duplicate detection (organizer-confirmed for `received_at`).
