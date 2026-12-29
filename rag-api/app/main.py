"""rag-api — the guide assistant of ScenarioBot. Internal: only botbackend calls it."""
import json
import logging
import queue
import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import settings
from .llm import LLMError
from .models import RerankError
from .service import Service
from .wizard import BadState

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("rag.http")


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field("", max_length=4000)
    screen: str | None = Field(None, max_length=100)
    page_only: bool = False
    choice: str | None = Field(None, max_length=100)
    wizard: dict[str, Any] | None = None          # wizard.state of the previous response
    answer: str | int | None = None               # option id, text or number

    @model_validator(mode="after")
    def _check(self):
        if self.wizard is None and not self.question.strip():
            raise ValueError("question is required")
        if isinstance(self.answer, str) and len(self.answer) > 4000:
            raise ValueError("answer is too long")
        if self.wizard is not None and len(json.dumps(self.wizard)) > 200_000:
            raise ValueError("wizard state is too large")
        return self


class RegexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)


def _svc(request: Request) -> Service:
    return request.app.state.svc


def _prepare(svc, body):
    req = body.model_dump()
    if req["choice"] and req["choice"] not in svc.guide.chapters:
        raise HTTPException(422, "unknown choice")
    if req["screen"] and req["screen"] not in svc.guide.screen_ch:
        req["screen"] = None                      # a screen the guide does not cover: ask as if without it
    return req


def _problem(e):
    if isinstance(e, BadState):
        return 400, "wizard_state_invalid"
    if isinstance(e, RerankError):
        return 503, "rerank_unavailable"
    if isinstance(e, LLMError):
        return 503, "llm_unavailable"
    return 500, "internal_error"


def create_app(factory=Service):
    @asynccontextmanager
    async def lifespan(app):
        app.state.svc = factory()                 # loads everything first; a failure here stops the container
        yield
    app = FastAPI(title="rag-api", version=settings.VERSION, lifespan=lifespan)

    @app.post("/ask")
    def ask(body: AskRequest, request: Request):
        svc = _svc(request)
        req = _prepare(svc, body)
        try:
            return svc.ask(req)
        except Exception as e:
            code, detail = _problem(e)
            log.log(logging.ERROR if code == 500 else logging.WARNING, "/ask: %s", e, exc_info=code == 500)
            raise HTTPException(code, detail)

    @app.post("/ask/stream")
    def ask_stream(body: AskRequest, request: Request):
        """SSE: meta → delta* → actions → done (the full /ask body). A second meta means: drop the text so far."""
        svc = _svc(request)
        req = _prepare(svc, body)
        q: queue.Queue = queue.Queue()

        def work():
            try:
                res = svc.ask(req, emit=lambda ev, data: q.put((ev, data)))
                if res["actions"]:
                    q.put(("actions", res["actions"]))
                q.put(("done", res))
            except Exception as e:
                code, detail = _problem(e)
                log.log(logging.ERROR if code == 500 else logging.WARNING, "/ask/stream: %s", e, exc_info=code == 500)
                q.put(("error", {"status": code, "detail": detail}))
            q.put(None)

        def events():
            threading.Thread(target=work, daemon=True).start()
            while (item := q.get()) is not None:
                yield f"event: {item[0]}\ndata: {json.dumps(item[1], ensure_ascii=False)}\n\n"
        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/regex")
    def regex(body: RegexRequest, request: Request):
        """Regex AI. regex = null → error says why. {{payload.x}} is masked to PARAMA… by botbackend, before and after."""
        try:
            return _svc(request).pipe.regex_ai.generate(body.text)
        except Exception as e:
            code, detail = _problem(e)
            log.log(logging.ERROR if code == 500 else logging.WARNING, "/regex: %s", e, exc_info=code == 500)
            raise HTTPException(code, detail)

    @app.get("/health")
    def health(request: Request):
        ok, body = _svc(request).health()
        return JSONResponse(body, 200 if ok else 503)

    @app.get("/version")
    def version():
        return {"version": settings.VERSION}
    return app


app = create_app()
