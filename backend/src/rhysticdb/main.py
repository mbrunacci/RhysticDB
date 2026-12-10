"""FastAPI entrypoint. Run with:  uv run uvicorn rhysticdb.main:app --reload"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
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

# Serve the static demo page at "/". Mounted last so /api routes win.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
