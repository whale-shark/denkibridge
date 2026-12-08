"""FastAPI entrypoint for DenkiBridge (Standalone Web App + Home Assistant Ingress)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import AppConfig, load_config
from app.models import AppSnapshot, LogEntry
from app.service import DenkiBridgeService

STATIC_DIR = Path(__file__).parent / "web" / "static"


def _configure_logging(level_name: str, service: DenkiBridgeService) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        stream = logging.StreamHandler()
        stream.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root.addHandler(stream)
    if service.log_handler not in root.handlers:
        root.addHandler(service.log_handler)


def create_app(
    config: AppConfig | None = None,
    service: DenkiBridgeService | None = None,
) -> FastAPI:
    cfg = config or load_config()
    svc = service or DenkiBridgeService(cfg)
    _configure_logging(cfg.log_level, svc)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await svc.start()
        try:
            yield
        finally:
            await svc.stop()

    app = FastAPI(
        title="DenkiBridge",
        version=__version__,
        description="Wi-SUN Route-B (ECHONET Lite 0x0288) to Home Assistant MQTT & Web UI",
        lifespan=lifespan,
    )
    app.state.service = svc

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        snap = svc.snapshot()
        return {
            "status": "ok",
            "app": snap.app_name,
            "version": snap.version,
            "wisun_state": snap.wisun.state.value,
            "mqtt_connected": snap.mqtt.connected,
        }

    @app.get("/api/snapshot", response_model=AppSnapshot)
    async def get_snapshot() -> AppSnapshot:
        return svc.snapshot()

    @app.get("/api/logs", response_model=list[LogEntry])
    async def get_logs(limit: int = Query(default=100, ge=1, le=200)) -> list[LogEntry]:
        return svc.recent_logs(limit=limit)

    @app.get("/api/events")
    async def sse_events() -> StreamingResponse:
        async def event_stream() -> AsyncIterator[str]:
            queue = svc.subscribe()
            try:
                initial = svc.snapshot().model_dump(mode="json")
                yield f"data: {json.dumps(initial, ensure_ascii=False)}\n\n"
                while True:
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=25.0)
                        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                svc.unsubscribe(queue)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/actions/poll", response_model=AppSnapshot)
    async def action_poll() -> AppSnapshot:
        try:
            return await svc.poll_now()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/actions/reconnect", response_model=AppSnapshot)
    async def action_reconnect(force_scan: bool = Query(default=False)) -> AppSnapshot:
        try:
            return await svc.reconnect(force_scan=force_scan)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/actions/history/{day_offset}", response_model=AppSnapshot)
    async def action_history(day_offset: int) -> AppSnapshot:
        if not 0 <= day_offset <= 99:
            raise HTTPException(status_code=400, detail="day_offset must be between 0 and 99")
        try:
            return await svc.fetch_history1(day_offset=day_offset)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return app


app = create_app()


def run() -> None:
    import uvicorn

    cfg = load_config()
    uvicorn.run(
        "app.main:app",
        host=cfg.web_host,
        port=cfg.web_port,
        log_level=cfg.log_level.lower(),
    )


if __name__ == "__main__":
    run()
