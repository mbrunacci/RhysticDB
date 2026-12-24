from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from rhysticdb import __version__

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """App settings, overridable via environment variables or a .env file."""

    model_config = SettingsConfigDict(env_prefix="RHYSTICDB_", env_file=".env", extra="ignore")

    # Scryfall requires an accurate, app-specific User-Agent. Never let httpx pick it.
    user_agent: str = f"RhysticDB/{__version__} (+https://github.com/mbrunacci/RhysticDB)"
    scryfall_base_url: str = "https://api.scryfall.com"
    # Scryfall asks clients to cache data for at least 24 hours.
    cache_ttl_seconds: int = 86400
    # Where bulk downloads and local databases live (git-ignored).
    data_dir: Path = REPO_ROOT / "data"
    # Local SQLite database (decks, cubes, local card copy). Git-ignored.
    db_path: Path = REPO_ROOT / "data" / "rhysticdb.sqlite"


class MetaSettings(BaseSettings):
    """The optional TopDeck.gg key. Read when needed, so adding one needs no restart."""

    model_config = SettingsConfigDict(env_prefix="RHYSTICDB_", env_file=".env", extra="ignore")
    topdeck_api_key: str | None = None


settings = Settings()
