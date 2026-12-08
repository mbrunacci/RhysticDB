"""FastAPI entrypoint. Run with:  uv run uvicorn rhysticdb.main:app --reload"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from rhysticdb import __version__
from rhysticdb.api.routes import router
from rhysticdb.config import REPO_ROOT
from rhysticdb.scryfall import ScryfallClient

FRONTEND_DIR = REPO_ROOT / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.scryfall = ScryfallClient()
    yield
    await app.state.scryfall.aclose()


app = FastAPI(title="RhysticDB", version=__version__, lifespan=lifespan)
app.include_router(router)

# Serve the static demo page at "/". Mounted last so /api routes win.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
