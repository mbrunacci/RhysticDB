"""FastAPI entrypoint. Run with:  uv run uvicorn rhysticdb.main:app --reload"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from rhysticdb import __version__, db
from rhysticdb.api import analysis, collections, pages
from rhysticdb.api.routes import router
from rhysticdb.config import REPO_ROOT, settings
from rhysticdb.meta.schema import init_meta
from rhysticdb.scryfall import ScryfallClient

FRONTEND_DIR = REPO_ROOT / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_path = settings.db_path
    conn = db.connect(app.state.db_path)
    db.init_db(conn)
    init_meta(conn)
    conn.close()
    analysis.warm_up(app.state.db_path)  # build suggestion models in the background
    app.state.scryfall = ScryfallClient()
    yield
    await app.state.scryfall.aclose()


app = FastAPI(title="RhysticDB", version=__version__, lifespan=lifespan)
app.include_router(router)
app.include_router(collections.router)
app.include_router(analysis.router)
app.include_router(pages.router)


@app.middleware("http")
async def check_for_new_files(request: Request, call_next):
    """Make browsers ask for the page files (JS, CSS, icons) again on every load, so a `git pull`
    shows up right away instead of mixing old cached files with new ones. Unchanged files are
    answered with a cheap "not modified"."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/icons")
def icons() -> list[str]:
    """The icon files in frontend/icons (names without .svg). The frontend draws a mana symbol
    from its file when there is one, so adding an SVG there is all it takes."""
    folder = FRONTEND_DIR / "icons"
    return sorted(p.stem for p in folder.glob("*.svg")) if folder.is_dir() else []


# Serve the static demo page at "/". Mounted last so /api routes win.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
