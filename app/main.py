"""FastAPI entrypoint."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, agent
from .api import chat, ops, webhooks
from .api import eval as eval_api
from .config import settings
from .db import get_db
from .pii import install_log_masking
from .services import client_for, default_tenant

STATIC = os.path.join(os.path.dirname(__file__), "static")
log = logging.getLogger("app")


async def _loop(name: str, interval: float, fn) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("background task %s failed", name)
        await asyncio.sleep(interval)


async def _poll() -> None:
    tid = default_tenant()
    if tid:
        res = await agent.ingest_once(tid)
        if res["new"]:
            log.info("poll: %s new NDRs, %s contacted", res["new"], res["started"])


async def _register_webhook() -> None:
    tid = default_tenant()
    if tid and settings.public_base_url:
        url = f"{settings.public_base_url}/api/webhooks/tms/{tid}"
        try:
            await client_for(tid).register_webhook(url, key=f"webhook:{url}")
            log.info("registered TMS webhook")
        except Exception as e:
            log.warning("webhook registration failed: %s", type(e).__name__)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    install_log_masking()
    get_db()
    tasks: list[asyncio.Task] = []
    if settings.background_tasks:
        tasks.append(asyncio.create_task(_loop("scheduler", settings.scheduler_interval_s, agent.run_scheduler_once)))
        if settings.poll_enabled:
            tasks.append(asyncio.create_task(_loop("poller", settings.poll_interval_s, _poll)))
        if settings.register_webhook:
            tasks.append(asyncio.create_task(_register_webhook()))
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="Dellivery NDR Rescue", version=__version__, lifespan=lifespan)
app.include_router(eval_api.router)
app.include_router(chat.router)
app.include_router(ops.router)
app.include_router(webhooks.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/console")


@app.get("/console", include_in_schema=False)
async def console():
    return FileResponse(os.path.join(STATIC, "console.html"))


@app.get("/healthz")
async def healthz():
    get_db().one("SELECT 1")
    return {"ok": True, "version": __version__, "eval_hooks": settings.eval_hooks_enabled}
