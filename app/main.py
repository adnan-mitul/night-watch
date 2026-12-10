"""HTTP layer (PS §5). Raw bodies only: the framework never emits its own 422."""
import os

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from . import config
from .compiler.service import Compiler, GroqClient
from .jsonstrict import Malformed, parse
from .pipeline import dumps
from .sequencer import Store
from .validate import validate


def build_store(compiler=None) -> Store:
    if compiler is None:
        compiler = Compiler(llm=GroqClient(), cache_path=os.path.join(config.DATA_DIR, "compile_cache.jsonl"))
    return Store(compiler)


STORE: Store | None = None


def _json(status: int, data: bytes) -> Response:
    return Response(content=data, status_code=status, media_type="application/json")


async def health(_: Request):
    return _json(200, b'{"status":"ok"}')


async def decide(request: Request):
    try:
        raw = await request.body()
        if len(raw) > config.MAX_BODY_BYTES:
            return _json(400, dumps({"error": "MALFORMED_JSON"}))
        try:
            obj = parse(raw)
        except Malformed:
            return _json(400, dumps({"error": "MALFORMED_JSON"}))
        ev, code = validate(obj)
        if code:
            return _json(400, dumps({"error": code}))
        status, data = await get_store().handle(ev)
        return _json(status, data)
    except Exception as e:  # last resort: keep the service alive
        print(f"[nightwatch] unhandled: {e!r}", flush=True)
        return _json(500, dumps({"error": "INTERNAL"}))


def get_store() -> Store:
    global STORE
    if STORE is None:
        STORE = build_store()
    return STORE


def create_app(store: Store | None = None) -> Starlette:
    global STORE
    if store is not None:
        STORE = store
    return Starlette(routes=[
        Route("/health", health, methods=["GET", "HEAD"]),
        Route("/decide", decide, methods=["POST"]),
    ])


app = create_app()
