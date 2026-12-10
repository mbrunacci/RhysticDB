"""HTTP routes. For now these just shape Scryfall data for the demo page.

Note: Scryfall's terms say we must not simply repackage or proxy their data.
These routes are a development scaffold; the real value will come from our own
analysis (synergy scores, combos, etc.) layered on top.
"""

import httpx
from fastapi import APIRouter, HTTPException, Query, Request

from rhysticdb.scryfall import ScryfallClient, ScryfallError, ScryfallRateLimited

router = APIRouter(prefix="/api")


def _client(request: Request) -> ScryfallClient:
    return request.app.state.scryfall


def _summarize(card: dict) -> dict:
    """Keep only the fields we care about, and handle double-faced cards."""
    faces = card.get("card_faces") or []
    image_uris = card.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
    oracle_text = card.get("oracle_text") or "\n//\n".join(f.get("oracle_text", "") for f in faces)
    return {
        "id": card.get("id"),
        "oracle_id": card.get("oracle_id") or (faces[0].get("oracle_id") if faces else None),
        "name": card.get("name"),
        "mana_cost": card.get("mana_cost") or " // ".join(f.get("mana_cost", "") for f in faces),
        "cmc": card.get("cmc"),
        "type_line": card.get("type_line"),
        "oracle_text": oracle_text,
        "colors": card.get("colors"),
        "color_identity": card.get("color_identity"),
        "keywords": card.get("keywords", []),
        "legalities": card.get("legalities", {}),
        "set_name": card.get("set_name"),
        "rarity": card.get("rarity"),
        "artist": card.get("artist"),
        "image": image_uris.get("normal"),
        "image_back": (faces[1].get("image_uris") or {}).get("normal") if len(faces) > 1 else None,
        "scryfall_uri": card.get("scryfall_uri"),
    }


async def _call(coro):
    try:
        return await coro
    except ScryfallRateLimited as e:
        # Tell the browser to back off too; we are not contacting Scryfall meanwhile.
        raise HTTPException(
            status_code=503,
            detail="Scryfall rate limit hit, please wait a bit and try again.",
            headers={"Retry-After": str(int(e.retry_after) + 1)},
        ) from e
    except ScryfallError as e:
        status = e.status if e.status < 500 else 502
        raise HTTPException(status_code=status, detail=e.details) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Could not reach Scryfall: {e}") from e


@router.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@router.get("/cards/named")
async def card_named(request: Request, name: str = Query(..., min_length=1)) -> dict:
    return _summarize(await _call(_client(request).named(name)))


@router.get("/cards/random")
async def card_random(request: Request, q: str | None = None) -> dict:
    return _summarize(await _call(_client(request).random(q)))


@router.get("/cards/search")
async def card_search(request: Request, q: str = Query(..., min_length=1), page: int = 1) -> dict:
    data = await _call(_client(request).search(q, page))
    return {
        "total_cards": data.get("total_cards"),
        "has_more": data.get("has_more"),
        "cards": [_summarize(c) for c in data.get("data", [])],
    }


@router.get("/cards/autocomplete")
async def card_autocomplete(request: Request, q: str = Query(..., min_length=2)) -> list[str]:
    data = await _call(_client(request).autocomplete(q))
    return data.get("data", [])
