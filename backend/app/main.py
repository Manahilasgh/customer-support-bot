import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse

from .auth import current_user
from .db import close_pool, init_pool
from .routes_private import router as private_router
from .routes_public import router as public_router

load_dotenv()

STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await init_pool()
    yield
    await close_pool()


app = FastAPI(title="Support Widget API", lifespan=lifespan)
app.include_router(private_router)
app.include_router(public_router)


@app.middleware("http")
async def cors(request: Request, call_next):
    """/public/* is callable from any website (the route itself checks the bot's allowed domains);
    everything else only from the dashboard origins listed in ALLOWED_ORIGINS."""
    origin = request.headers.get("origin")
    is_preflight = request.method == "OPTIONS" and origin
    response = Response(status_code=204) if is_preflight else await call_next(request)
    if origin:
        if request.url.path.startswith("/public/"):
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        elif origin in [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    return response


@app.get("/health")
async def health():
    row = await app.state.pool.fetchval("select 1")
    return {"ok": row == 1}


@app.get("/me")
async def me(user: dict = Depends(current_user)):
    return user


@app.get("/widget.js", include_in_schema=False)
async def widget_js():
    return FileResponse(STATIC / "widget.js", media_type="application/javascript",
                        headers={"Cache-Control": "public, max-age=300"})


@app.get("/demo", include_in_schema=False)
async def demo(request: Request):
    """A fake customer website for trying the widget. Only reachable when the server is opened as localhost."""
    if request.url.hostname not in ("localhost", "127.0.0.1"):
        raise HTTPException(404)
    return FileResponse(STATIC / "demo.html", media_type="text/html")
