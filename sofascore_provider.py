"""SofaScore data adapter with Crawlora and Apify as ordered fallbacks.

The adapter exposes the small API-Football-shaped interface used by football_step.py
so the card generation logic can keep consuming one normalized event/player shape.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from crawlora_pool import CrawloraPool
from api_football_provider import ASSETS, FootballAPIError, write_state
from glossary import ru_injury, ru_name

BASE = "https://www.sofascore.com/api/v1"
ACTOR = "rl1987/sofascore-api-scraper"
HEATMAP_ACTOR = "abotapi/sofascore-scraper"


def _event(raw):
    """Convert native SofaScore or Actor event into the shape step 5 expects."""
    if not isinstance(raw, dict):
        return {}
    native = raw.get("event") if isinstance(raw.get("event"), dict) else raw
    home = native.get("homeTeam") or {}
    away = native.get("awayTeam") or {}
    home = home if isinstance(home, dict) else {}
    away = away if isinstance(away, dict) else {}
    home_id = home.get("id") or native.get("homeTeamId")
    away_id = away.get("id") or native.get("awayTeamId")
    tournament = native.get("tournament") or {}
    tournament = tournament if isinstance(tournament, dict) else {}
    unique = tournament.get("uniqueTournament") or {}
    season = native.get("season") or {}
    status = native.get("status") or {}
    season = season if isinstance(season, dict) else {}
    status = status if isinstance(status, dict) else {}
    start = native.get("startTimestamp")
    try:
        date = datetime.fromtimestamp(float(start), timezone.utc).isoformat() if start is not None else native.get("date")
    except (TypeError, ValueError, OverflowError, OSError):
        date = native.get("date")
    status_type = str(status.get("type") or native.get("statusType") or status.get("description") or "").strip().casefold()
    status_type = status_type.replace("-", "_").replace(" ", "_")
    if status_type in {"notstarted", "not_started"}:
        status_short = "NS"
    elif status_type in {"finished", "ended", "after_extra_time", "after_penalties"}:
        status_short = "FT"
    elif status_type in {"inprogress", "in_progress", "live", "1st_half", "2nd_half", "halftime"}:
        status_short = "1H"
    elif status_type in {"canceled", "cancelled", "postponed", "abandoned", "suspended"}:
        status_short = "CANC"
    else:
        status_short = "TBD"
    return {
        "fixture": {"id": native.get("id"), "date": date,
                    "status": {"short": status_short, "long": status.get("description") or native.get("statusDescription") or ""}},
         "teams": {"home": {"id": home_id,
                             "name": ru_name(home, "team") or ru_name(native.get("homeTeam"), "team"),
                              "logo": home.get("logo") or (f"https://img.sofascore.com/api/v1/team/{home_id}/image" if home_id else None)},
                  "away": {"id": away_id,
                             "name": ru_name(away, "team") or ru_name(native.get("awayTeam"), "team"),
                              "logo": away.get("logo") or (f"https://img.sofascore.com/api/v1/team/{away_id}/image" if away_id else None)}},
        "league": {"id": unique.get("id") or tournament.get("id") or native.get("uniqueTournamentId"),
                   "name": ru_name(unique or tournament or native.get("tournament"), "competition"),
                    "season_id": season.get("id") or native.get("seasonId"),
                   "season": season.get("year") or native.get("seasonYear"),
                   "round": ru_name((native.get("roundInfo") or {}).get("name") or native.get("round"), "competition")},
        "venue": native.get("venue") or {},
        "goals": {"home": (native.get("homeScore") or {}).get("current") if isinstance(native.get("homeScore"), dict) else native.get("homeScore"),
                  "away": (native.get("awayScore") or {}).get("current") if isinstance(native.get("awayScore"), dict) else native.get("awayScore")},
        "_native": native,
    }


class SofaScore:
    def __init__(self, state):
        self.state = state
        self.state.setdefault("api_cache", {})
        self.state.setdefault("api_usage", {"date": "", "count": 0})
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; BotFleetControl/1.0)", "Accept": "application/json",
                                    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8", "X-Language": "ru",
                                    "Referer": "https://www.sofascore.com/ru/"})
        # Пул ключей Crawlora (CRAWLORA_API_KEYS и/или CRAWLORA_API_KEY).
        # crawlora_api_key оставлен как признак «Crawlora настроен» для проверок ниже.
        self.crawlora_pool = CrawloraPool(on_attempt=self._record_api_request)
        self.crawlora_api_key = self.crawlora_pool.keys[0] if self.crawlora_pool.keys else ""
        self.apify_pool_url = (os.environ.get("APIFY_POOL_URL") or "").strip().rstrip("/")
        self.apify_pool_secret = (os.environ.get("APIFY_POOL_SECRET") or "").strip()
        self.apify_token = (os.environ.get("APIFY_TOKEN") or "").strip()
        # The fallback is active by default. Keep each Actor call small and
        # bounded; the free Apify plan has a monthly spend limit/credit pool.
        self.apify_enabled = os.environ.get("SOFASCORE_APIFY_FALLBACK_ENABLED", "1").strip() == "1"
        self.apify_max_charge = (
            os.environ.get("SOFASCORE_APIFY_MAX_CHARGE_USD", "").strip()
            or os.environ.get("APIFY_MAX_TOTAL_CHARGE_USD", "").strip()
            or "0.05"
        )

    def _record_api_request(self):
        """Count actual SofaScore/Crawlora/Apify HTTP calls, not cache hits."""
        today = datetime.now(timezone.utc).date().isoformat()
        usage = self.state.setdefault("api_usage", {"date": "", "count": 0})
        if usage.get("date") != today:
            usage.update({"date": today, "count": 0})
        usage["count"] = int(usage.get("count", 0)) + 1
        write_state(self.state)

    def _cached(self, key, ttl, fetch, force=False):
        now = time.time()
        cached = self.state["api_cache"].get(key)
        if not force and cached and now - cached.get("saved_at", 0) < ttl:
            return cached.get("value")
        value = fetch()
        self.state["api_cache"][key] = {"saved_at": now, "value": value}
        if len(self.state["api_cache"]) > 300:
            oldest = sorted(self.state["api_cache"], key=lambda k: self.state["api_cache"][k].get("saved_at", 0))
            for old in oldest[:len(oldest) - 250]:
                self.state["api_cache"].pop(old, None)
        write_state(self.state)
        return value

    def _direct(self, route, ttl=600, force=False):
        key = "sofa:" + route
        def fetch():
            try:
                self._record_api_request()
                response = self.session.get(BASE + "/" + route.lstrip("/"), timeout=20)
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict) and payload.get("error"):
                    raise FootballAPIError(f"SofaScore: {payload['error']}")
                return payload if isinstance(payload, dict) else {}
            except (requests.RequestException, ValueError) as exc:
                raise FootballAPIError(f"Ошибка запроса SofaScore {route}: {exc}") from exc
        try:
            return self._cached(key, ttl, fetch, force)
        except FootballAPIError as direct_error:
            try:
                return self._api_direct(route, ttl, force)
            except FootballAPIError as api_error:
                try:
                    result = self._crawlora_route(route, ttl, force)
                    print(f"Crawlora fallback loaded SofaScore route={route}")
                    return result
                except (FootballAPIError, TypeError, ValueError, KeyError) as crawlora_error:
                    print(f"Crawlora fallback failed for SofaScore route={route}: {crawlora_error}")
                    raise direct_error from api_error

    def _api_direct(self, route, ttl=600, force=False):
        key = "sofa-api:" + route
        def fetch():
            try:
                self._record_api_request()
                response = self.session.get("https://api.sofascore.com/api/v1/" + route.lstrip("/"), timeout=20)
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict) and payload.get("error"):
                    raise FootballAPIError(f"SofaScore API host: {payload['error']}")
                return payload if isinstance(payload, dict) else {}
            except (requests.RequestException, ValueError) as exc:
                raise FootballAPIError(f"Ошибка запроса SofaScore API {route}: {exc}") from exc
        return self._cached(key, ttl, fetch, force)

    def _crawlora_request(self, endpoint, params, ttl=600, force=False):
        """Call Crawlora as the first reserve after both official SofaScore hosts."""
        if not self.crawlora_api_key:
            raise FootballAPIError("CRAWLORA_API_KEYS / CRAWLORA_API_KEY is not configured")
        query = urlencode(sorted((str(k), str(v)) for k, v in params.items() if v is not None))
        cache_key = f"crawlora:{endpoint}?{query}"

        def fetch():
            url = f"https://api.crawlora.net/api/v1/sofascore/{endpoint}"
            try:
                self._record_api_request()
                response = self.crawlora_pool.get(self.session, url, params=params, timeout=30)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or payload.get("code") not in (None, 200, "200"):
                    raise FootballAPIError(
                        f"Crawlora {endpoint} returned {payload.get('code') if isinstance(payload, dict) else 'invalid JSON'}"
                    )
                data = payload.get("data") or {}
                if not isinstance(data, dict):
                    raise FootballAPIError(f"Crawlora {endpoint} returned an invalid data object")
                return data
            except (requests.RequestException, ValueError) as exc:
                raise FootballAPIError(f"Crawlora {endpoint} request failed: {exc}") from exc

        return self._cached(cache_key, ttl, fetch, force)

    @staticmethod
    def _crawlora_event_native(event):
        """Translate Crawlora's snake_case match fields to SofaScore's native shape."""
        if not isinstance(event, dict):
            return {}
        extras = event.get("extras") or {}
        tournament = event.get("tournament") or extras.get("tournament") or {}
        home = event.get("home_team") or extras.get("homeTeam") or {}
        away = event.get("away_team") or extras.get("awayTeam") or {}
        season = event.get("season") or extras.get("season") or {}

        def team(value):
            team_id = value.get("id")
            return {
                "id": team_id, "name": value.get("name"), "shortName": value.get("short_name"),
                "slug": value.get("slug"), "country": value.get("country"),
                "logo": f"https://img.sofascore.com/api/v1/team/{team_id}/image" if team_id else None,
            }

        def score(value):
            if not isinstance(value, dict):
                return value
            return {"current": value.get("current"), "period1": value.get("period1"),
                    "period2": value.get("period2")}

        unique_id = tournament.get("unique_tournament_id") or tournament.get("id")
        native = {
            "id": event.get("id"), "slug": event.get("slug"),
            "startTimestamp": event.get("start_timestamp"), "date": event.get("start_time"),
            "status": event.get("status") or {}, "homeTeam": team(home), "awayTeam": team(away),
            "homeScore": score(event.get("home_score")), "awayScore": score(event.get("away_score")),
            "tournament": {
                "id": tournament.get("id"), "name": tournament.get("name"),
                "uniqueTournament": {"id": unique_id, "name": tournament.get("unique_tournament_name") or tournament.get("name")},
                "category": {"name": tournament.get("category")},
            },
            "season": season,
        }
        round_name = event.get("round") or (extras.get("roundInfo") or {}).get("name")
        if round_name is not None:
            native["roundInfo"] = {"name": round_name}
        return native

    def _crawlora_route(self, route, ttl=600, force=False):
        """Adapt Crawlora's match data for the existing football step."""
        parsed = urlsplit(route)
        path = parsed.path.strip("/")

        if path.startswith("event/"):
            parts = path.split("/")
            if len(parts) == 2 and parts[1].isdigit():
                data = self._crawlora_request("event", {"id": parts[1]}, ttl, force)
                return {"event": self._crawlora_event_native(data.get("event") or data)}
            if len(parts) == 3 and parts[1].isdigit() and parts[2] == "lineups":
                data = self._crawlora_request("event-lineups", {"id": parts[1]}, ttl, force)
                mapped = {}
                for side in ("home", "away"):
                    group = data.get(side) or {}
                    players = []
                    for row in group.get("players") or []:
                        player = row.get("player") or {}
                        extras = row.get("extras") or {}
                        raw_stats = extras.get("statistics") or row.get("statistics") or {}
                        raw_stats = self._crawlora_statistics({"statistics": raw_stats}) if isinstance(raw_stats, dict) else raw_stats
                        players.append({
                            "player": {**player, "shortName": player.get("short_name"),
                                       "jerseyNumber": row.get("jersey_number")},
                            "shirtNumber": row.get("jersey_number"), "position": row.get("position"),
                            "substitute": bool(row.get("substitute")),
                            "statistics": raw_stats,
                        })
                    extras = group.get("extras") or {}
                    mapped[side] = {
                        "formation": group.get("formation"), "players": players,
                        "missingPlayers": extras.get("missingPlayers") or extras.get("missing_players") or group.get("missing_players") or [],
                    }
                return mapped
            if len(parts) == 3 and parts[1].isdigit() and parts[2] == "incidents":
                data = self._crawlora_request("event-incidents", {"id": parts[1]}, ttl, force)
                incidents = []
                for row in data.get("incidents") or []:
                    player, assist = row.get("player"), row.get("assist")
                    if not isinstance(player, dict):
                        player = {"name": player} if player else {}
                    if not isinstance(assist, dict):
                        assist = {"name": assist} if assist else {}
                    kind = str(row.get("type") or "").casefold()
                    incidents.append({
                        "incidentType": "goal" if "goal" in kind else "card" if "card" in kind else kind,
                        "incidentClass": row.get("card_color") or row.get("detail") or row.get("type"),
                        "time": row.get("time"), "player": player, "assist1": assist,
                        "teamSide": "home" if row.get("is_home") else "away",
                    })
                return {"incidents": incidents}
            if len(parts) == 3 and parts[1].isdigit() and parts[2] == "votes":
                data = self._crawlora_request("event-votes", {"id": parts[1]}, ttl, force)
                result = data.get("match_result") or {}
                counts = [result.get("home"), result.get("draw"), result.get("away")]
                try:
                    values = [float(value or 0) for value in counts]
                except (TypeError, ValueError):
                    values = []
                total = sum(values)
                votes = {"vote1": counts[0], "voteX": counts[1], "vote2": counts[2]}
                if total:
                    votes.update({key: value * 100 / total for key, value in zip(
                        ("vote1Percentage", "voteXPercentage", "vote2Percentage"), values)})
                return {"votes": votes}
            if len(parts) == 5 and parts[1].isdigit() and parts[2] == "player" and parts[3].isdigit() and parts[4] == "rating-breakdown":
                data = self._crawlora_request("event-player-actions", {
                    "id": parts[1], "player_id": parts[3],
                }, ttl, force)
                points = []
                for node in self._tree_nodes(data):
                    coords = node.get("player_coordinates") or node.get("coordinates") or node.get("position") or {}
                    if isinstance(coords, dict) and coords.get("x") is not None and coords.get("y") is not None:
                        points.append({"playerCoordinates": {"x": coords["x"], "y": coords["y"]}})
                return {"actions": points}
            if len(parts) == 5 and parts[1].isdigit() and parts[2] == "player" and parts[3].isdigit():
                fixture_id, player_id, detail = parts[1], parts[3], parts[4]
                if detail in {"statistics", "heatmap"}:
                    endpoint = "event-player-statistics" if detail == "statistics" else "event-player-heatmap"
                    data = self._crawlora_request(endpoint, {"id": fixture_id, "player_id": player_id}, ttl, force)
                    if detail == "statistics":
                        return {"player": data.get("player") or {}, "statistics": self._crawlora_statistics(data)}
                    return {"heatmap": data.get("points") or []}

        if path.startswith("team/") and "/events/" in path:
            parts = path.split("/")
            if len(parts) == 5 and parts[1].isdigit() and parts[3] in {"next", "last"}:
                data = self._crawlora_request("team-events", {
                    "id": parts[1], "direction": parts[3], "page": parts[4] if parts[4].isdigit() else 0,
                }, ttl, force)
                return {"events": [self._crawlora_event_native(item) for item in data.get("events") or []]}

        if path.startswith("player/"):
            parts = path.split("/")
            if len(parts) == 2 and parts[1].isdigit():
                data = self._crawlora_request("player", {"id": parts[1]}, ttl, force)
                player = data.get("player") or data
                return {"player": player}
        if path == "search/all":
            params = parse_qs(parsed.query)
            term = (params.get("q") or [""])[0]
            if term:
                data = self._crawlora_request("search-typed", {"q": term, "type": "player"}, ttl, force)
                found = data.get("players") or data.get("results") or []
                found = [row for row in found if not row.get("type") or row.get("type") == "player"]
                return {"players": {"results": [{"player": row} for row in found]}}

        if path.startswith("unique-tournament/") and path.endswith("/seasons"):
            parts = path.split("/")
            if len(parts) == 3 and parts[1].isdigit():
                data = self._crawlora_request("tournament-seasons", {"id": parts[1]}, ttl, force)
                return {"seasons": data.get("seasons") or []}
        if path.startswith("unique-tournament/") and path.endswith("/standings/total"):
            parts = path.split("/")
            if len(parts) == 6 and parts[1].isdigit() and parts[2] == "season" and parts[3].isdigit():
                data = self._crawlora_request("standings", {"id": parts[1], "season": parts[3], "type": "total"}, ttl, force)
                groups = data.get("groups") or []
                return {"standings": [{"rows": [{
                    "position": row.get("position"), "points": row.get("points"), "matches": row.get("matches"),
                    "wins": row.get("wins"), "draws": row.get("draws"), "losses": row.get("losses"),
                    "scoresFor": row.get("scores_for"), "scoresAgainst": row.get("scores_against"),
                    "team": {"id": (row.get("team") or {}).get("id"), "name": (row.get("team") or {}).get("name")},
                } for row in (group.get("rows") or [])]} for group in groups]}

        raise FootballAPIError(f"No Crawlora fallback mapping for SofaScore route: {route}")

    def _crawlora_player_data(self, endpoint, fixture_id, player_id):
        """Fetch one player's match data from Crawlora and cache it for one day."""
        if not self.crawlora_api_key or not fixture_id or not player_id:
            return {}
        event_id, person_id = str(fixture_id), str(player_id)
        key = f"crawlora:{endpoint}:{event_id}:{person_id}"

        def fetch():
            url = f"https://api.crawlora.net/api/v1/sofascore/{endpoint}"
            try:
                self._record_api_request()
                response = self.crawlora_pool.get(
                    self.session, url, params={"id": event_id, "player_id": person_id}, timeout=30,
                )
                if response.status_code == 404:
                    return {}
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    return {}
                code = payload.get("code")
                if code not in (None, 200, "200"):
                    raise FootballAPIError(
                        f"Crawlora returned code {code}: {payload.get('msg') or 'no details'}"
                    )
                data = payload.get("data") or {}
                return data if isinstance(data, dict) else {}
            except (requests.RequestException, ValueError) as exc:
                raise FootballAPIError(f"Crawlora {endpoint} request failed: {exc}") from exc

        try:
            return self._cached(key, 86400, fetch)
        except FootballAPIError as exc:
            print(f"Crawlora {endpoint} failed for fixture={event_id}, player={person_id}: {exc}")
            return {}

    @staticmethod
    def _crawlora_statistics(data):
        raw = data.get("statistics") or {}
        if not isinstance(raw, dict):
            return {}
        aliases = {
            "total_pass": "totalPass", "accurate_pass": "accuratePass",
            "total_cross": "totalCross", "accurate_cross": "accurateCross",
            "shots_total": "totalShots", "total_shots": "totalShots",
            "successful_dribbles": "successfulDribbles", "dribbles_won": "successfulDribbles",
            "total_distance_covered": "totalDistanceCovered", "total_distance": "totalDistance",
            "tackles_won": "tacklesWon", "interceptions": "interceptions",
            "minutes_played": "minutesPlayed", "key_passes": "keyPasses",
            "accurate_passes_percentage": "accuratePassesPercentage",
            "pass_accuracy": "passAccuracy", "shots_on_target": "shotsOnTarget",
            "goal_assist": "goalAssist",
        }
        normalized = {}
        for key, value in raw.items():
            if value is None:
                continue
            name = str(key)
            if name in aliases:
                target = aliases[name]
            else:
                parts = name.split("_")
                target = parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])
            normalized[target] = value
        accurate = normalized.get("accuratePass") or normalized.get("accuratePasses")
        total = normalized.get("totalPass") or normalized.get("totalPasses")
        if not normalized.get("passAccuracy") and not normalized.get("accuratePassesPercentage") and accurate is not None and total:
            try:
                normalized["passAccuracy"] = round(float(accurate) * 100 / float(total), 1)
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        return normalized

    def _apify_configured(self):
        if self.apify_pool_url:
            return bool(self.apify_pool_secret)
        return bool(self.apify_token)

    def _actor(self, actor_input, actor_id=ACTOR, ttl=900, timeout=90):
        if not self.apify_enabled or not self._apify_configured():
            raise FootballAPIError("Для резервного Apify-запроса настройте общий Apify pool (APIFY_POOL_URL и APIFY_POOL_SECRET) либо APIFY_TOKEN. Резерв можно отключить переменной SOFASCORE_APIFY_FALLBACK_ENABLED=0.")
        key = "apify:" + actor_id + ":" + json.dumps(actor_input, sort_keys=True)
        def fetch():
            actor_path = actor_id.replace("/", "~")
            if self.apify_pool_url:
                url = f"{self.apify_pool_url}/v1/actors/{actor_path}/run-sync-get-dataset-items"
                token = self.apify_pool_secret
            else:
                url = f"https://api.apify.com/v2/acts/{actor_path}/run-sync-get-dataset-items"
                token = self.apify_token
            params = {"format": "json", "clean": "1"}
        # Apify accepts a hard per-run charge ceiling; default to five cents.
            if self.apify_max_charge:
                params["maxTotalChargeUsd"] = self.apify_max_charge
            try:
                self._record_api_request()
                response = requests.post(url, params=params, json=actor_input,
                                         headers={"Authorization": "Bearer " + token,
                                                  "Content-Type": "application/json"}, timeout=timeout)
                response.raise_for_status()
                result = response.json()
                return result if isinstance(result, list) else []
            except (requests.RequestException, ValueError) as exc:
                raise FootballAPIError(f"Ошибка запуска резервного SofaScore Actor: {exc}") from exc
        return self._cached(key, ttl, fetch)

    def _actor_events(self, mode, **kwargs):
        rows = self._actor({"mode": mode, "sport": "football", "maxPages": 1,
                            "maxItems": 10, "requestDelaySecs": 1, **kwargs})
        kinds = {}
        for row in rows:
            kind = str(row.get("kind") or "<missing>") if isinstance(row, dict) else "<non-object>"
            kinds[kind] = kinds.get(kind, 0) + 1
        event_kinds = {"event", "event_detail", "team_event", "team_near_event"}
        parsed = [_event(row) for row in rows
                  if isinstance(row, dict) and row.get("kind") in event_kinds]
        print(f"SofaScore Actor mode={mode}: rows={len(rows)}, kinds={kinds}, parsed_events={len(parsed)}")
        return parsed

    def get(self, endpoint, params=None, ttl=None, force=False):
        params = params or {}
        ttl = ttl or 600
        if endpoint == "players":
            # An explicit search query must not be overridden by the configured
            # ID; otherwise resolve_player's keyword fallback silently repeats
            # the ID lookup instead of searching SofaScore.
            pid = params.get("id")
            if not pid and not params.get("search"):
                pid = os.environ.get("SOFASCORE_PLAYER_ID", "").strip()
            if pid:
                actor_row = {}
                try:
                    payload = self._direct(f"player/{pid}", ttl, force)
                    player = payload.get("player") or payload
                except FootballAPIError:
                    player = {}
                team = player.get("team") or {}
                team = team if isinstance(team, dict) else {}
                team_id = player.get("teamId") or team.get("id")
                team_name = player.get("teamName") or team.get("name")
                if not team_id:
                    if self.crawlora_api_key:
                        try:
                            fallback = self._crawlora_route(f"player/{pid}", ttl, force)
                            player = fallback.get("player") or player
                            team = player.get("team") or {}
                            team_id = player.get("teamId") or team.get("id")
                            team_name = player.get("teamName") or team.get("name")
                        except FootballAPIError as exc:
                            print(f"Crawlora player profile fallback failed for player={pid}: {exc}")
                if not team_id and self.apify_enabled and self._apify_configured():
                    try:
                        rows = self._actor({"mode": "player", "playerId": int(pid), "maxItems": 1})
                        actor_row = next((r for r in rows if r.get("kind") == "player"), {})
                        actor_player = actor_row.get("player") or {}
                        actor_team = actor_player.get("team") or actor_row.get("team") or {}
                        actor_team = actor_team if isinstance(actor_team, dict) else {}
                        team_id = (actor_player.get("teamId") or actor_row.get("teamId")
                                   or actor_team.get("id"))
                        team_name = (actor_player.get("teamName") or actor_row.get("teamName")
                                     or actor_team.get("name"))
                        player = actor_player or player
                    except FootballAPIError:
                        pass
                if not team_id:
                    raise FootballAPIError(
                        f"Не удалось определить клуб для SOFASCORE_PLAYER_ID={pid} "
                        "по профилю SofaScore, Crawlora и резервному профилю Actor."
                    )
                return [{"player": {"id": player.get("id") or pid, "name": ru_name(player, "player") or ru_name(player.get("shortName"), "player")},
                         "statistics": [{"team": {"id": team_id, "name": team_name},
                                         "league": {"season": datetime.now().year}}]}]
            query = params.get("search") or os.environ.get("FOOTBALL_PLAYER_TAG", "").strip()
            if query:
                try:
                    payload = self._direct("search/all?" + urlencode({"q": query}), ttl, force)
                    matches = payload.get("players", {}).get("results", [])
                    if matches:
                        exact = [x for x in matches if (x.get("player") or {}).get("name", "").casefold() == query.casefold()]
                        entity = (exact or matches)[0].get("player") or (exact or matches)[0]
                        return self.get("players", {"id": entity.get("id")}, ttl=ttl)
                except FootballAPIError:
                    matches = []
                if not matches and self.crawlora_api_key:
                    try:
                        payload = self._crawlora_route("search/all?" + urlencode({"q": query}), ttl, force)
                        matches = payload.get("players", {}).get("results", [])
                        if matches:
                            entity = (matches[0].get("player") or matches[0])
                            return self.get("players", {"id": entity.get("id")}, ttl=ttl)
                    except FootballAPIError as exc:
                        print(f"Crawlora player search fallback failed for query={query!r}: {exc}")
                rows = self._actor({"mode": "search", "searchQuery": query, "searchEntityType": "players", "maxItems": 10})
                found = [r for r in rows if r.get("kind") == "search_result" and r.get("resultType") == "player"]
                if found:
                    return self.get("players", {"id": found[0].get("entityId")}, ttl=ttl)
            return []
        if endpoint == "fixtures":
            if params.get("id"):
                row = self.fixture(params["id"], force=force)
                return [row] if row else []

            if params.get("live"):
                try:
                    payload = self._direct("sport/football/events/live", ttl, force)
                    rows = [_event(event) for event in payload.get("events", [])]
                except FootballAPIError as exc:
                    print(f"SofaScore live-events direct request failed: {exc}")
                    rows = []
                if not rows and self.apify_enabled:
                    try:
                        # Keep the fallback small so the configured Apify charge cap
                        # remains effective on hourly workflow runs.
                        rows = self._actor_events("live", maxItems=10)
                    except FootballAPIError as exc:
                        print(f"SofaScore live-events Actor fallback failed: {exc}")
                return rows

            team_id = params.get("team")
            if not team_id:
                return []
            span = params.get("span") or ("next" if params.get("next") else "last")
            spans = ("next", "last") if span == "both" else (span,)
            rows = []
            for direction in spans:
                try:
                    payload = self._direct(f"team/{team_id}/events/{direction}/0", ttl, force)
                    rows.extend(_event(event) for event in payload.get("events", []))
                except FootballAPIError as exc:
                    print(f"SofaScore team-events direct request failed for team={team_id}, span={direction}: {exc}")
            def is_live_or_recent_final(row):
                fixture = row.get("fixture") or {}
                status = (fixture.get("status") or {}).get("short")
                if status in {"1H", "2H", "HT", "ET", "BT", "P", "LIVE", "INT"}:
                    return True
                if status not in {"FT", "AET", "PEN"}:
                    return False
                try:
                    started = datetime.fromisoformat(str(fixture.get("date") or "").replace("Z", "+00:00"))
                    if started.tzinfo is None:
                        started = started.replace(tzinfo=timezone.utc)
                    age = datetime.now(timezone.utc) - started.astimezone(timezone.utc)
                    return 0 <= age.total_seconds() <= 5 * 60 * 60
                except (TypeError, ValueError):
                    return False

            has_live_or_recent_final = any(is_live_or_recent_final(row) for row in rows)
            if (not rows or (span == "both" and not has_live_or_recent_final)) and self.crawlora_api_key:
                try:
                    for direction in spans:
                        crawlora_payload = self._crawlora_route(
                            f"team/{team_id}/events/{direction}/0", ttl, force
                        )
                        rows.extend(_event(event) for event in crawlora_payload.get("events", []))
                except (FootballAPIError, TypeError, ValueError) as exc:
                    print(f"Crawlora team-events fallback failed for team={team_id}, span={span}: {exc}")
            has_live_or_recent_final = any(is_live_or_recent_final(row) for row in rows)
            if self.apify_enabled and (not rows or (span == "both" and not has_live_or_recent_final)):
                try:
                    actor_rows = self._actor_events(
                        "team", teamId=int(team_id), entityEventsSpan=span,
                        includeEntityEvents=True, includeNearEvents=True, maxItems=10
                    )
                    rows.extend(actor_rows)
                except (FootballAPIError, TypeError, ValueError) as exc:
                    print(f"SofaScore team-events Actor fallback failed for team={team_id}, span={span}: {exc}")
            unique = {}
            for row in rows:
                event_id = (row.get("fixture") or {}).get("id")
                if event_id:
                    unique[str(event_id)] = row
            return list(unique.values())
        if endpoint == "fixtures/lineups":
            try:
                payload = self._direct(f"event/{params.get('fixture')}/lineups", ttl, force)
                rows = self._lineups(payload)
                if rows and any(row.get("players") or row.get("missingPlayers") for row in rows):
                    return self._attach_lineup_teams(rows, params.get("fixture"), force)
                if self.crawlora_api_key:
                    crawlora_payload = self._crawlora_route(f"event/{params.get('fixture')}/lineups", ttl, force)
                    rows = self._lineups(crawlora_payload)
                    if rows and any(row.get("players") or row.get("missingPlayers") for row in rows):
                        return self._attach_lineup_teams(rows, params.get("fixture"), force)
            except FootballAPIError:
                pass
            rows = self._actor({"mode": "event_detail", "eventIds": [str(params.get("fixture"))],
                                "includeLineups": True, "includeIncidents": True, "maxItems": 3})
            detail = next((r.get("event") or r for r in rows), {})
            return self._attach_lineup_teams(self._lineups(detail.get("lineups") or {}), params.get("fixture"), force)
        if endpoint == "fixtures/events":
            try:
                payload = self._direct(f"event/{params.get('fixture')}/incidents", ttl, force)
                incidents = payload.get("incidents", [])
            except FootballAPIError:
                rows = self._actor({"mode": "event_detail", "eventIds": [str(params.get("fixture"))],
                                    "includeIncidents": True, "maxItems": 3})
                detail = next((r.get("event") or r for r in rows), {})
                incidents = detail.get("incidents") or []
            return [{"type": "goal" if str(i.get("incidentType") or i.get("type") or "").lower() in {"goal", "penalty"} else "card" if "card" in str(i.get("incidentType") or i.get("type") or "").lower() else str(i.get("incidentType") or i.get("type") or ""),
                     "detail": i.get("incidentClass") or i.get("incidentType") or "", "time": {"elapsed": i.get("time")},
                     "player": {**(i.get("player") or {}), "sourceName": (i.get("player") or {}).get("name"), "name": ru_name(i.get("player") or {}, "player")},
                      "assist": {**(i.get("assist1") or i.get("assist") or {}), "sourceName": (i.get("assist1") or i.get("assist") or {}).get("name"), "name": ru_name(i.get("assist1") or i.get("assist") or {}, "player")},
                     "team": {"name": ru_name(i.get("teamName") or i.get("teamSide") or "", "team")}} for i in incidents]
        if endpoint == "fixtures/players":
            return self.get("fixtures/lineups", params, ttl=ttl, force=force)
        if endpoint == "predictions":
            fixture_id = params.get("fixture")
            try:
                payload = self._direct(f"event/{fixture_id}/votes", ttl, force)
            except FootballAPIError:
                rows = self._actor({"mode": "event_detail", "eventIds": [str(fixture_id)],
                                    "includeVotes": True, "maxItems": 3})
                payload = next((r.get("event") or r for r in rows
                                if str(r.get("id")) == str(fixture_id)), {})
            votes = payload.get("vote") or payload.get("votes") or {}
            if not votes and self.crawlora_api_key:
                try:
                    payload = self._crawlora_route(f"event/{fixture_id}/votes", ttl, force)
                    votes = payload.get("vote") or payload.get("votes") or {}
                except FootballAPIError as exc:
                    print(f"Crawlora prediction fallback failed for fixture={fixture_id}: {exc}")
            if not votes and self.apify_enabled:
                rows = self._actor({"mode": "event_detail", "eventIds": [str(fixture_id)],
                                    "includeVotes": True, "maxItems": 3})
                payload = next((r.get("event") or r for r in rows
                                if str(r.get("id")) == str(fixture_id)), {})
                votes = payload.get("vote") or payload.get("votes") or {}
            raw_counts = [votes.get("vote1"), votes.get("voteX"), votes.get("vote2")]
            raw_percentages = [votes.get("vote1Percentage"), votes.get("voteXPercentage"), votes.get("vote2Percentage")]
            try:
                percentages = [float(value) for value in raw_percentages]
            except (TypeError, ValueError):
                try:
                    counts = [float(value or 0) for value in raw_counts]
                except (TypeError, ValueError):
                    counts = [0.0, 0.0, 0.0]
                total = sum(counts)
                percentages = [value * 100 / total for value in counts] if total else []
            if not percentages:
                return []
            names = ("победа хозяев", "ничья", "победа гостей")
            winner = names[max(range(3), key=lambda i: percentages[i])]
            pct_text = " • ".join(f"{label}: {value:.0f}%" for label, value in zip(("1", "X", "2"), percentages))
            return [{"predictions": {"advice": f"Опрос сообщества SofaScore: {winner}", "percent": pct_text}}]
        if endpoint == "injuries":
            lineups = self.get("fixtures/lineups", {"fixture": params.get("fixture")}, ttl=ttl, force=force)
            result = []
            for entry in lineups:
                team = entry.get("team") or {}
                for missing in entry.get("missingPlayers") or []:
                    player = missing.get("player") or {}
                    reason = (missing.get("description") or missing.get("reasonDescription")
                              or missing.get("reason") or missing.get("type") or "Причина не указана")
                    reason = ru_injury(reason)
                    result.append({"team": team, "player": {"id": player.get("id"),
                                   "name": ru_name(player, "player"), "reason": str(reason),
                                   "type": missing.get("type")}})
            return result
        if endpoint == "standings":
            tournament = params.get("league")
            season_id = params.get("seasonId")
            season_rows = []
            if not season_id:
                try:
                    season_rows = self._direct(f"unique-tournament/{tournament}/seasons", ttl, force).get("seasons", [])
                except FootballAPIError as exc:
                    print(f"SofaScore seasons lookup failed for tournament={tournament}: {exc}")
                if not season_rows and self.crawlora_api_key:
                    try:
                        seasons_payload = self._crawlora_route(f"unique-tournament/{tournament}/seasons", ttl, force)
                        season_rows = seasons_payload.get("seasons", [])
                    except FootballAPIError as exc:
                        print(f"Crawlora seasons fallback failed for tournament={tournament}: {exc}")
                target = str(params.get("season") or "").strip().casefold()
                def compact(value):
                    return "".join(char for char in str(value or "").casefold() if char.isalnum())
                season = next((item for item in season_rows
                               if str(item.get("year") or "").strip().casefold() == target), None)
                if season is None and target:
                    season = next((item for item in season_rows
                                   if compact(target) in compact(item.get("year"))
                                   or compact(item.get("year")) in compact(target)), None)
                season = season or (season_rows[0] if season_rows else {})
                season_id = season.get("id")
            table_rows = []
            if season_id:
                try:
                    table = self._direct(f"unique-tournament/{tournament}/season/{season_id}/standings/total", ttl, force)
                    standings = table.get("standings") or []
                    table_rows = (standings[0].get("rows") or []) if standings and isinstance(standings[0], dict) else []
                except FootballAPIError as exc:
                    print(f"SofaScore standings request failed for tournament={tournament}, season={season_id}: {exc}")
            if not table_rows and season_id and self.crawlora_api_key:
                try:
                    table = self._crawlora_route(
                        f"unique-tournament/{tournament}/season/{season_id}/standings/total", ttl, force
                    )
                    standings = table.get("standings") or []
                    table_rows = (standings[0].get("rows") or []) if standings and isinstance(standings[0], dict) else []
                except FootballAPIError as exc:
                    print(f"Crawlora standings fallback failed for tournament={tournament}, season={season_id}: {exc}")
            if not table_rows and self.apify_enabled and self._apify_configured():
                try:
                    actor_rows = self._actor({"mode": "standings", "uniqueTournamentId": int(tournament),
                                              **({"seasonId": int(season_id)} if season_id else {}),
                                              "standingsType": "total", "maxItems": 40})
                    table_rows = [{"position": row.get("position"), "points": row.get("points"),
                                   "matches": row.get("matches"), "wins": row.get("wins"),
                                   "draws": row.get("draws"), "losses": row.get("losses"),
                                   "scoresFor": row.get("scoresFor", 0), "scoresAgainst": row.get("scoresAgainst", 0),
                                   "team": {"id": row.get("teamId"), "name": row.get("teamName")}}
                                  for row in actor_rows if row.get("kind") == "standings_row"]
                except (FootballAPIError, TypeError, ValueError) as exc:
                    print(f"SofaScore standings Actor fallback failed for tournament={tournament}, season={season_id}: {exc}")
            print(f"SofaScore standings lookup: tournament={tournament}, season={params.get('season')}, season_id={season_id}, rows={len(table_rows)}")
            normalized = [{"rank": row.get("position"),
                           "team": {"id": (row.get("team") or {}).get("id"),
                                    "name": ru_name(row.get("team") or {}, "team")},
                           "points": row.get("points"),
                           "all": {"played": row.get("matches"), "win": row.get("wins"),
                                   "draw": row.get("draws"), "lose": row.get("losses")},
                           "goalsDiff": (row.get("scoresFor") or 0) - (row.get("scoresAgainst") or 0)}
                          for row in table_rows]
            return [{"league": {"standings": [normalized]}}] if normalized else []
        # No SofaScore adapter is registered for this API-shaped endpoint.
        return []

    @staticmethod
    def _lineups(payload):
        result = []
        for side in ("home", "away"):
            entry = payload.get(side) or {}
            team = entry.get("team") or {}
            people = []
            for item in entry.get("players") or []:
                player = item.get("player") or {}
                raw_stats = item.get("statistics") or {}
                if isinstance(raw_stats, list):
                    raw_stats = raw_stats[0] if raw_stats else {}
                player_row = {"player": {"id": player.get("id"), "sourceName": player.get("name"), "fieldTranslations": player.get("fieldTranslations"), "name": ru_name(player, "player"),
                                          "number": item.get("shirtNumber") or player.get("jerseyNumber")},
                              "statistics": [{
                                  "games": {"rating": raw_stats.get("rating"), "minutes": raw_stats.get("minutesPlayed") or raw_stats.get("minutes")},
                                  "goals": {"total": raw_stats.get("goals"), "assists": raw_stats.get("goalAssist") or raw_stats.get("assists")},
                                  "passes": {"key": raw_stats.get("keyPasses"), "accurate": raw_stats.get("accuratePasses"), "total": raw_stats.get("totalPasses"), "accuracy": raw_stats.get("accuratePassesPercentage") or raw_stats.get("passAccuracy")},
                                  "crosses": {"total": raw_stats.get("totalCrosses") or raw_stats.get("crosses"), "accurate": raw_stats.get("accurateCrosses")},
                                  "distance": raw_stats.get("totalDistance") or raw_stats.get("totalDistanceCovered"),
                                  "shots": {"total": raw_stats.get("totalShots") or raw_stats.get("shots"), "on": raw_stats.get("shotsOnTarget"), "blocked": raw_stats.get("blockedShots")},
                                  "dribbles": {"success": raw_stats.get("successfulDribbles")},
                                  "tackles": {"won": raw_stats.get("tackles"), "interceptions": raw_stats.get("interceptions")},
                                  "touches": raw_stats.get("touches"),
                              }]}
                people.append(player_row)
            start = [p for p, item in zip(people, entry.get("players") or []) if not item.get("substitute") and (item.get("position") or "") != "substitute"]
            bench = [p for p, item in zip(people, entry.get("players") or []) if item.get("substitute") or (item.get("position") or "") == "substitute"]
            missing_players = []
            for missing in entry.get("missingPlayers") or entry.get("missing_players") or []:
                player = missing.get("player") or {}
                missing_players.append({
                    "player": {"id": player.get("id"), "sourceName": player.get("name"), "fieldTranslations": player.get("fieldTranslations"), "name": ru_name(player, "player")},
                    "description": ru_injury(missing.get("description") or missing.get("reasonDescription")),
                    "reason": ru_injury(missing.get("reason")) if missing.get("reason") else "",
                    "type": missing.get("type") or missing.get("status"),
                })
            result.append({"team": {"id": team.get("id"), "name": ru_name(team, "team"), "logo": team.get("logo")},
                           "formation": entry.get("formation"), "confirmed": payload.get("confirmed"), "startXI": start,
                           "substitutes": bench, "players": people, "missingPlayers": missing_players})
        return result

    def _attach_lineup_teams(self, rows, fixture_id, force=False):
        if not rows or all((row.get("team") or {}).get("id") for row in rows):
            return rows
        try:
            teams = (self.fixture(fixture_id, force=force).get("teams") or {})
        except (FootballAPIError, TypeError, ValueError):
            return rows
        for side, row in zip(("home", "away"), rows):
            current = row.setdefault("team", {})
            source = teams.get(side) or {}
            for key in ("id", "name", "logo"):
                if not current.get(key) and source.get(key):
                    current[key] = source[key]
        return rows

    def fixture(self, fixture_id, force=False):
        try:
            payload = self._direct(f"event/{fixture_id}", 60, force)
            event = payload.get("event") or payload
        except FootballAPIError:
            rows = self._actor({"mode": "event_detail", "eventIds": [str(fixture_id)], "includeLineups": True,
                                "includeIncidents": True, "includeStatistics": True, "maxItems": 3})
            event = next((r.get("event") or r for r in rows if str(r.get("id")) == str(fixture_id)), None)
            if not event:
                raise
        return _event(event)

    def team_logo(self, team_id, url=None):
        if not team_id:
            return None
        target = ASSETS / "teams" / f"sofascore_{int(team_id)}.png"
        candidates = [url, f"https://img.sofascore.com/api/v1/team/{int(team_id)}/image",
                      f"https://api.sofascore.com/api/v1/team/{int(team_id)}/image",
                      f"{BASE}/team/{int(team_id)}/image"]
        for image_url in dict.fromkeys(candidate for candidate in candidates if candidate):
            image = self.download_image(image_url, target)
            if image:
                return image
        return None

    def _match_enrichment(self, fixture_id, include_player_heatmaps=False):
        """Fetch one match with player stats and heatmaps through the dedicated Actor."""
        if not fixture_id or not self.apify_enabled or not self._apify_configured():
            return {}
        event_id = str(fixture_id)
        actor_input = {
            "mode": "url",
            "urls": [f"https://www.sofascore.com/event/{event_id}"],
            "sports": ["football"],
            "includeStatistics": True,
            "includeLineups": True,
            "includeIncidents": False,
            "includeOdds": False,
            "includeVotes": False,
            "includeH2H": False,
            "includeShotmap": False,
            "includePlayerHeatmaps": bool(include_player_heatmaps),
            "includeStandings": False,
            "includeSquad": False,
            "maxItems": 1,
        }
        try:
            rows = self._actor(actor_input, actor_id=HEATMAP_ACTOR, ttl=86400, timeout=300)
        except FootballAPIError as exc:
            print(f"SofaScore player-enrichment Actor failed for fixture={event_id}: {exc}")
            return {}
        row = next((item for item in rows if isinstance(item, dict)
                    and str(item.get("id") or (item.get("event") or {}).get("id")) == event_id), None)
        if row is None:
            row = next((item for item in rows if isinstance(item, dict)), {})
        print(
            f"SofaScore player-enrichment Actor fixture={event_id}: rows={len(rows)}, "
            f"heatmap_rows={len(row.get('playerHeatmaps') or []) if isinstance(row, dict) and isinstance(row.get('playerHeatmaps'), list) else 0}"
        )
        return row if isinstance(row, dict) else {}

    @staticmethod
    def _tree_nodes(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from SofaScore._tree_nodes(child)
        elif isinstance(value, list):
            for child in value:
                yield from SofaScore._tree_nodes(child)

    @staticmethod
    def _id_matches(node, player_id):
        expected = str(player_id)
        player = node.get("player") if isinstance(node.get("player"), dict) else {}
        return any(str(value) == expected for value in (
            node.get("playerId"), node.get("player_id"), node.get("id"),
            player.get("id"), player.get("playerId"),
        ) if value is not None)

    @staticmethod
    def _stat_mapping(value):
        if isinstance(value, list):
            mapped = {}
            for entry in value:
                if isinstance(entry, dict):
                    key = entry.get("name") or entry.get("key") or entry.get("statistic")
                    val = entry.get("value")
                    if key is not None and val is not None:
                        mapped[str(key)] = val
            return mapped or (value[0] if value and isinstance(value[0], dict) else {})
        return value if isinstance(value, dict) else {}

    def _enriched_player_stats(self, fixture_id, player_id):
        match = self._match_enrichment(fixture_id)
        # Prefer the normalized lineups, then inspect raw payloads for Actor versions
        # that nest the player data differently.
        for root in (match.get("lineups"), match.get("raw"), match):
            if not root:
                continue
            for node in self._tree_nodes(root):
                if not self._id_matches(node, player_id):
                    continue
                player = node.get("player") if isinstance(node.get("player"), dict) else {}
                stats = node.get("statistics") or node.get("stats") or player.get("statistics") or player.get("stats")
                stats = self._stat_mapping(stats)
                if stats:
                    return {"player": player, "statistics": stats}
        return {}

    @staticmethod
    def _heatmap_points(value):
        points = []
        for node in SofaScore._tree_nodes(value):
            x, y = node.get("x"), node.get("y")
            if x is None or y is None:
                position = node.get("position") or node.get("coordinates") or {}
                if isinstance(position, dict):
                    x, y = position.get("x"), position.get("y")
            if x is None or y is None:
                continue
            try:
                points.append({"x": float(x), "y": float(y)})
            except (TypeError, ValueError):
                continue
        return points

    def player_heatmap(self, fixture_id, player_id):
        if not fixture_id or not player_id:
            return []
        event_id, person_id = int(fixture_id), int(player_id)
        route = f"event/{event_id}/player/{person_id}/heatmap"
        try:
            payload = self._direct(route, ttl=3600)
            points = payload.get("heatmap") or []
            if isinstance(points, list):
                points = [point for point in points
                          if isinstance(point, dict) and point.get("x") is not None and point.get("y") is not None]
                if points:
                    return points
        except (FootballAPIError, TypeError, ValueError) as exc:
            print(f"SofaScore/Crawlora heatmap request failed for {event_id}/{person_id}: {exc}")

        if self.crawlora_api_key:
            try:
                data = self._crawlora_request("event-player-heatmap", {
                    "id": event_id, "player_id": person_id,
                }, ttl=3600)
                points = self._heatmap_points(data.get("points") or [])
                if points:
                    print(f"Crawlora heatmap loaded for fixture={event_id}, player={person_id}, points={len(points)}")
                    return points
            except FootballAPIError as exc:
                print(f"Crawlora heatmap failed for {event_id}/{person_id}: {exc}")
        # Use the action coordinates from rating-breakdown if no heatmap is returned.
        route = f"event/{event_id}/player/{person_id}/rating-breakdown"
        try:
            breakdown = self._direct(route, ttl=3600)
            points, seen = [], set()
            def collect(node):
                if isinstance(node, dict):
                    coords = node.get("playerCoordinates")
                    if isinstance(coords, dict) and coords.get("x") is not None and coords.get("y") is not None:
                        key = (coords.get("x"), coords.get("y"))
                        if key not in seen:
                            seen.add(key)
                            points.append({"x": coords["x"], "y": coords["y"]})
                    for value in node.values():
                        collect(value)
                elif isinstance(node, list):
                    for value in node:
                        collect(value)
            collect(breakdown)
            if points:
                return points
        except (FootballAPIError, TypeError, ValueError) as exc:
            print(f"SofaScore/Crawlora rating-breakdown request failed for {event_id}/{person_id}: {exc}")

        # Apify is deliberately last. Its match actor can retrieve heatmaps for
        # every player, so invoke it only after both direct SofaScore and Crawlora fail.
        try:
            match = self._match_enrichment(event_id, include_player_heatmaps=True)
            points = []
            for node in self._tree_nodes(match.get("playerHeatmaps") or match.get("player_heatmaps") or []):
                if not self._id_matches(node, person_id):
                    continue
                points.extend(self._heatmap_points(node.get("heatmap") or node.get("points") or node))
            if points:
                return points
        except (FootballAPIError, TypeError, ValueError) as exc:
            print(f"Apify heatmap fallback failed for fixture={event_id}, player={person_id}: {exc}")
        print(f"SofaScore returned no heatmap/action coordinates for fixture={event_id}, player={person_id}")
        return []

    def player_match_statistics(self, fixture_id, player_id):
        if not fixture_id or not player_id:
            return {}
        route = f"event/{int(fixture_id)}/player/{int(player_id)}/statistics"
        payloads = []
        try:
            payload = self._direct(route, ttl=900)
            statistics = payload.get("statistics") or {}
            if isinstance(statistics, list):
                mapped = {}
                for entry in statistics:
                    if not isinstance(entry, dict):
                        continue
                    key = entry.get("name") or entry.get("key") or entry.get("statistic")
                    value = entry.get("value")
                    if key and value is not None:
                        mapped[str(key)] = value
                statistics = mapped or (statistics[0] if statistics and isinstance(statistics[0], dict) else {})
            if isinstance(statistics, dict) and statistics:
                payloads.append((len(statistics), payload, statistics))
        except (FootballAPIError, TypeError, ValueError) as exc:
            print(f"SofaScore/Crawlora player statistics failed for {fixture_id}/{player_id}: {exc}")

        if not payloads and self.crawlora_api_key:
            try:
                data = self._crawlora_request("event-player-statistics", {
                    "id": fixture_id, "player_id": player_id,
                }, ttl=900)
                statistics = self._crawlora_statistics(data)
                if statistics:
                    payloads.append((len(statistics), {
                        "player": data.get("player") or {}, "statistics": statistics
                    }, statistics))
                    print(f"Crawlora player statistics loaded for fixture={fixture_id}, player={player_id}, fields={len(statistics)}")
            except FootballAPIError as exc:
                print(f"Crawlora player statistics failed for {fixture_id}/{player_id}: {exc}")
        if not payloads:
            enriched = self._enriched_player_stats(fixture_id, player_id)
            if enriched:
                stats = enriched.get("statistics") or {}
                payloads.append((len(stats), enriched, stats))
        if not payloads:
            return {}
        _, payload, statistics = max(payloads, key=lambda item: item[0])
        return {"player": payload.get("player") or {}, "statistics": statistics}

    def player_photo(self, player_id):
        if not player_id:
            return None
        target = ASSETS / "players" / f"sofascore_{int(player_id)}.png"
        candidates = (
            f"https://img.sofascore.com/api/v1/player/{int(player_id)}/image",
            f"{BASE}/player/{int(player_id)}/image",
            f"https://api.sofascore.com/api/v1/player/{int(player_id)}/image",
        )
        for url in candidates:
            image = self.download_image(url, target)
            if image:
                return image
        return None

    @staticmethod
    def download_image(url, target):
        target = Path(target)
        for cached in (target, target.with_suffix(".jpg"), target.with_suffix(".png")):
            if cached.exists() and cached.stat().st_size >= 128:
                return cached
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            response = requests.get(url, headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "image/png,image/jpeg,image/*;q=0.8,*/*;q=0.5",
                "Referer": "https://www.sofascore.com/ru/",
                "Origin": "https://www.sofascore.com",
            }, timeout=20)
            response.raise_for_status()
            if "image" not in response.headers.get("content-type", "").lower() or len(response.content) < 128:
                return None
            content_type = response.headers.get("content-type", "").lower()
            if "jpeg" in content_type or "jpg" in content_type:
                target = target.with_suffix(".jpg")
            temp = target.with_suffix(target.suffix + ".tmp")
            temp.write_bytes(response.content)
            temp.replace(target)
            return target
        except requests.RequestException:
            return None

