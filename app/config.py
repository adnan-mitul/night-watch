"""Constants and provisional policies. Every ASSUMPTION from plan.md §15 that changes output lives here."""
import os


def _load_dotenv(path=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")):
    """Minimal .env loader (the file is git-ignored). Real environment variables win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()
# A1 (organizer clarification, 10 Dec 20:31): strictest decision wins, DECLINE > HOLD > APPROVE ("severity").
DECISION_POLICY = os.environ.get("NW_DECISION_POLICY", "severity")
# A2 (organizer clarification, 10 Dec 20:31): reason_codes only from matched rules whose decision equals the
# winning decision. Duplicates removed; NONE dropped when another reason is present.
# Options: "deciding_only" | "all_dedupe_drop_none" | "all_raw".
REASON_POLICY = os.environ.get("NW_REASON_POLICY", "deciding_only")

MAX_BODY_BYTES = 2 * 1024 * 1024
REQUEST_CEILING_S = 7.2          # a request never waits longer than this (grader limit 8 s incl. network)
MONEY_WAIT_FOR_RULES_S = 6.0      # a money-out event never waits for compilation past arrival + this
COMPILE_DEADLINE_S = 25.0         # LLM budget from arrival; the compile keeps going after a money event stops waiting
LLM_CALL_TIMEOUT_S = float(os.environ.get("NW_LLM_TIMEOUT", "4.0"))
LLM_MAX_CONCURRENCY = int(os.environ.get("NW_LLM_CONCURRENCY", "64"))

DATA_DIR = os.environ.get("DATA_DIR", "./data")
JOURNAL_ENABLED = os.environ.get("NW_JOURNAL", "1") == "1"

COMPILER_VERSION = "c5"
PROMPT_VERSION = "p2"
REGISTRY_VERSION = "r1"

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
# Several keys, comma-separated, used round-robin; a key that hits 429/401/5xx is cooled down and skipped.
GROQ_API_KEYS = [k.strip() for k in os.environ.get("GROQ_API_KEYS", "").split(",") if k.strip()]
if GROQ_API_KEY and GROQ_API_KEY not in GROQ_API_KEYS:
    GROQ_API_KEYS.append(GROQ_API_KEY)
GROQ_BASE_URL = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
# Primary and secondary models are configurable; verify availability with tools/groq_check.py.
GROQ_MODEL_A = os.environ.get("GROQ_MODEL_A", "openai/gpt-oss-120b")
GROQ_MODEL_B = os.environ.get("GROQ_MODEL_B", "openai/gpt-oss-20b")
GROQ_MODEL_C = os.environ.get("GROQ_MODEL_C", "qwen/qwen3.8-27b")
GROQ_MODELS = [GROQ_MODEL_A, GROQ_MODEL_B, GROQ_MODEL_C]
# Free tier = 8000 tokens/min per key per model: chain models instead of calling two at once.
DUAL_COMPILE = os.environ.get("NW_DUAL_COMPILE", "1") == "1"
# One compile call costs about 3.4k tokens (measured): rest a key/model when fewer remain this minute.
LLM_TOKENS_PER_CALL = int(os.environ.get("NW_TOKENS_PER_CALL", "3500"))
