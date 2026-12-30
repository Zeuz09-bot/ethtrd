"""FastAPI entrypoint for ETHUSD Trading Assistant."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.api.ws import ConnectionManager
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import SlidingWindowRateLimiter
from app.services.monitor_worker import MonitorWorker

settings = get_settings()
ws_manager = ConnectionManager()
rate_limiter = SlidingWindowRateLimiter(max_requests=settings.rate_limit_requests_per_minute, window_seconds=60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_db()
    worker = MonitorWorker(ws_broadcast=ws_manager.broadcast)
    app.state.worker = worker
    app.state.ws_manager = ws_manager
    if not settings.is_vercel:
        await worker.start()
    yield
    if not settings.is_vercel:
        await worker.stop()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Read-only ETHUSD NY Range Breakout monitor, signal confirmation & journal dashboard.",
    lifespan=lifespan,
)

# Strict CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    # Global API rate limiting
    if request.url.path.startswith("/api/"):
        client_ip = request.client.host if request.client else "unknown"
        if not rate_limiter.allow(client_ip):
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded. Slow down."})

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


app.include_router(api_router)


@app.websocket("/ws/live")
async def websocket_live(ws: WebSocket):
    await ws_manager.connect(ws)
    try:
        if app.state.worker.last_snapshot:
            await ws.send_json({"type": "state_update", "data": app.state.worker.last_snapshot})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


# Serve the single-page dashboard (works both locally and inside Vercel Python serverless)
_CANDIDATE_FRONTEND_DIRS = [
    Path(__file__).resolve().parents[2] / "frontend" / "public",
    Path.cwd() / "frontend" / "public",
]
FRONTEND_PUBLIC = next((p for p in _CANDIDATE_FRONTEND_DIRS if p.exists()), _CANDIDATE_FRONTEND_DIRS[0])
if FRONTEND_PUBLIC.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_PUBLIC)), name="static")

    @app.get("/")
    async def serve_spa():
        return FileResponse(str(FRONTEND_PUBLIC / "index.html"))

    @app.get("/styles.css")
    async def serve_css():
        return FileResponse(str(FRONTEND_PUBLIC / "styles.css"))

    @app.get("/app.js")
    async def serve_js():
        return FileResponse(str(FRONTEND_PUBLIC / "app.js"))
