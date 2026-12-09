# API-Football v3 access with local caching and a daily free-plan guard.
from __future__ import annotations

import base64
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests

API_BASE = "https://v3.football.api-sports.io"
ASSETS = Path(os.environ.get("FOOTBALL_ASSETS_DIR", "assets"))
STATE_FILE = Path(os.environ.get("FOOTBALL_STATE_FILE", "football_state.json"))
CACHE_SECONDS = {
    "fixtures": 300, "fixtures/lineups": 300, "fixtures/events": 120,
    "fixtures/players": 300, "predictions": 3600, "injuries": 14400,
    "standings": 3600, "players": 86400, "leagues": 86400,
}

class FootballAPIError(RuntimeError):
    pass

def read_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

def write_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)

class APIFootball:
    def __init__(self, state):
        self.key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not self.key:
            raise FootballAPIError("Не задан секрет API_FOOTBALL_KEY")
        self.state = state
        self.state.setdefault("api_cache", {})
        self.state.setdefault("api_usage", {"date": "", "count": 0})
        self.session = requests.Session()
        self.session.headers.update({"x-apisports-key": self.key})

    def get(self, endpoint, params=None, ttl=None, force=False):
        params = params or {}
        cache_key = endpoint + "?" + urlencode(sorted((str(k), str(v)) for k, v in params.items()))
        now = time.time()
        cached = self.state["api_cache"].get(cache_key)
        age_limit = ttl if ttl is not None else CACHE_SECONDS.get(endpoint, 300)
        if not force and cached and now - cached.get("saved_at", 0) < age_limit:
            return cached.get("response", {}).get("response", [])
        today = datetime.now(timezone.utc).date().isoformat()
        usage = self.state["api_usage"]
        if usage.get("date") != today:
            usage.update({"date": today, "count": 0})
        url = f"{API_BASE}/{endpoint.lstrip('/')}"
        # Reserve a quota unit before the network call so timeouts also count
        # conservatively toward the local daily ceiling.
        usage["count"] = int(usage.get("count", 0)) + 1
        write_state(self.state)
        try:
            response = self.session.get(url, params=params, timeout=25)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise FootballAPIError(f"Ошибка запроса {endpoint}: {exc}") from exc
        errors = payload.get("errors")
        if errors:
            raise FootballAPIError(f"API-Football {endpoint}: {errors}")
        self.state["api_cache"][cache_key] = {"saved_at": now, "response": payload}
        # Keep cache bounded for GitHub Actions state storage.
        if len(self.state["api_cache"]) > 300:
            oldest = sorted(self.state["api_cache"], key=lambda k: self.state["api_cache"][k].get("saved_at", 0))
            for key in oldest[:len(oldest) - 250]:
                self.state["api_cache"].pop(key, None)
        write_state(self.state)
        return payload.get("response") or []

    def fixture(self, fixture_id, force=False):
        rows = self.get("fixtures", {"id": fixture_id}, ttl=60, force=force)
        return rows[0] if rows else None

    def download_image(self, url, target, min_bytes=256):
        target = Path(target)
        if target.exists() and target.stat().st_size >= min_bytes:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            r = requests.get(url, timeout=20)
            r.raise_for_status()
            if "image" not in r.headers.get("content-type", "").lower() or len(r.content) < min_bytes:
                return None
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(r.content)
            tmp.replace(target)
            return target
        except requests.RequestException:
            return None

    def team_logo(self, team_id, url=None):
        target = ASSETS / "teams" / f"{int(team_id)}.png"
        return self.download_image(url, target) if url else None

    def player_photo(self, player_id):
        target = ASSETS / "players" / f"{int(player_id)}.png"
        return self.download_image(
            f"https://media.api-sports.io/football/players/{int(player_id)}.png", target
        )
