from __future__ import annotations

import html
import json
import os
import re
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from api_football_provider import APIFootball, FootballAPIError, read_state, write_state, ASSETS
from sofascore_provider import SofaScore
from football_svg_renderer import render_card
from image_provider import get_team_logo, get_player_photo
from publisher import publish_photo

MSK = ZoneInfo("Europe/Moscow")
UTC = timezone.utc

def now_utc():
    return datetime.now(UTC)

def parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None

def msk(value):
    dt = parse_dt(value)
    return dt.astimezone(MSK).strftime("%d.%m.%Y %H:%M МСК") if dt else "время уточняется"

def msk_date(value):
    dt = parse_dt(value)
    return dt.astimezone(MSK).strftime("%d.%m.%Y") if dt else "дата уточняется"

def msk_time(value):
    dt = parse_dt(value)
    return dt.astimezone(MSK).strftime("%H:%M МСК") if dt else "время уточняется"

def _html(value):
    return html.escape(str(value or ""), quote=True)

def _safe(v, fallback="—"):
    return str(v) if v not in (None, "", [], {}) else fallback

def _player_response(rows):
    return rows[0] if rows else None

def resolve_player(api):
    player_id = (os.environ.get("SOFASCORE_PLAYER_ID", "").strip()
                 if isinstance(api, SofaScore) else os.environ.get("FOOTBALL_PLAYER_ID", "").strip())
    query = os.environ.get("FOOTBALL_PLAYER_TAG", "").strip()
    if player_id:
        year = now_utc().year
        rows = api.get("players", {"id": player_id, "season": year}, ttl=86400)
        if not rows:
            rows = api.get("players", {"id": player_id, "season": year - 1}, ttl=86400)
        if rows:
            return rows[0]
    if not query:
        raise FootballAPIError("Задайте SOFASCORE_PLAYER_ID (числовой ID игрока SofaScore). ID клуба обычно определяется автоматически.")
    # Search is cached for a day; the API decides which seasons are present.
    rows = api.get("players", {"search": query}, ttl=86400)
    normalized = re.sub(r"\s+", " ", query.casefold()).strip()
    exact = [r for r in rows if re.sub(r"\s+", " ", str((r.get("player") or {}).get("name", "")).casefold()).strip() == normalized]
    if len(exact) == 1:
        return exact[0]
    if len(rows) == 1:
        return rows[0]
    if len(exact) > 1:
        ids = {str((r.get("player") or {}).get("id")) for r in exact}
        if len(ids) == 1:
            return exact[0]
    names = ", ".join(
        f"{(r.get('player') or {}).get('name')} (id {(r.get('player') or {}).get('id')})"
        for r in rows[:8]
    )
    raise FootballAPIError(
        f"Нельзя однозначно определить игрока по запросу «{query}». "
        f"Укажите SOFASCORE_PLAYER_ID. Найдены: {names or 'совпадений нет'}"
    )

def _current_team_candidates(player_row):
    current_year = now_utc().year
    player = player_row.get("player") or {}
    profile_team = player.get("team") or {}
    if profile_team.get("id"):
        return [profile_team]

    candidates = []
    for stat in player_row.get("statistics") or []:
        team = stat.get("team") or {}
        league = stat.get("league") or {}
        if not team.get("id"):
            continue
        season = int(league.get("season") or 0)
        if season and season < current_year - 1:
            continue
        candidates.append((season, team))

    # A player may have historical statistics for multiple clubs in the same
    # season. The search must follow one current club, so use only the newest
    # eligible team entry returned by the provider.
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [candidates[0][1]] if candidates else []

def _next_fixture(api, player_row):
    candidates = []
    teams = _current_team_candidates(player_row)
    if not teams:
        print("Не удалось определить клуб игрока из его профиля/статистики SofaScore.")
        return None

    print("Ищу будущие, текущие и недавно завершённые матчи клуба игрока SofaScore: " + ", ".join(
        f"{team.get('name') or 'команда'} (ID {team.get('id')})" for team in teams
    ))
    now = now_utc()
    live_statuses = {"1H", "2H", "HT", "ET", "BT", "P", "LIVE", "INT"}
    final_statuses = {"FT", "AET", "PEN"}

    def add_if_relevant(row, tracked_team):
        fixture = row.get("fixture") or {}
        fixture_id = fixture.get("id")
        status = (fixture.get("status") or {}).get("short")
        date = parse_dt(fixture.get("date"))
        if not fixture_id or not date:
            return False
        is_live = status in live_statuses
        is_final = status in final_statuses and timedelta(0) <= now - date <= timedelta(hours=5)
        is_future = status in {"NS", "TBD"} and date > now
        if not (is_live or is_final or is_future):
            return False
        row["_tracked_player_team_id"] = int(tracked_team["id"])
        priority = 0 if is_live else 1 if is_final else 2
        # Prefer the newest recently finished event; for future fixtures take
        # the earliest kickoff. Live fixtures always have the highest priority.
        ordering = -date.timestamp() if is_final else date.timestamp()
        candidates.append((priority, ordering, row))
        home = (row.get("teams") or {}).get("home") or {}
        away = (row.get("teams") or {}).get("away") or {}
        print(
            f"Подходящее событие для team_id={tracked_team['id']}: "
            f"fixture_id={fixture_id}, status={status}, "
            f"{home.get('name') or 'хозяева'} — {away.get('name') or 'гости'}."
        )
        return is_live

    for team in teams:
        if isinstance(api, SofaScore):
            try:
                rows = api.get("fixtures", {"team": team["id"], "span": "both",
                                            "timezone": "Europe/Moscow"},
                               ttl=600, force=True)
            except FootballAPIError as exc:
                print(f"Не удалось получить события команды {team.get('name') or team['id']}: {exc}")
                rows = []
        else:
            rows = []
            for span in ("next", "last"):
                try:
                    rows.extend(api.get("fixtures", {
                        "team": team["id"], span: 5, "timezone": "Europe/Moscow"
                    }, ttl=3600, force=True))
                except FootballAPIError as exc:
                    print(f"Не удалось получить события команды {team.get('name') or team['id']} ({span}): {exc}")

        unique_rows = {}
        for row in rows:
            fixture_id = (row.get("fixture") or {}).get("id")
            if fixture_id:
                unique_rows[str(fixture_id)] = row
        print(f"Событий команды {team.get('name') or team['id']} получено: {len(unique_rows)}.")
        for row in unique_rows.values():
            add_if_relevant(row, team)

    # Team pages and their scraper fallback can omit an event while it is live.
    # Ask SofaScore's live feed too, then keep only games involving the tracked team.
    if isinstance(api, SofaScore) and not any(candidate[0] == 0 for candidate in candidates):
        try:
            live_rows = api.get("fixtures", {"live": True}, ttl=60, force=True)
            matched_live = 0
            for row in live_rows:
                event_teams = row.get("teams") or {}
                home = event_teams.get("home") or {}
                away = event_teams.get("away") or {}
                for team in teams:
                    if str(team.get("id")) in {str(home.get("id")), str(away.get("id"))}:
                        if add_if_relevant(row, team):
                            matched_live += 1
                        break
            print(f"В общей live-ленте SofaScore найдено матчей отслеживаемых команд: {matched_live}.")
        except FootballAPIError as exc:
            print(f"Не удалось получить общую live-ленту SofaScore: {exc}")

    if not candidates:
        print("Для указанной команды не найдены будущие, текущие или недавние завершённые события.")
        return None
    selected = min(candidates, key=lambda item: (item[0], item[1]))[2]
    selected_fixture = selected.get("fixture") or {}
    print(
        f"Выбран fixture_id={selected_fixture.get('id')} "
        f"со статусом {(selected_fixture.get('status') or {}).get('short')}."
    )
    return selected

def _fixture_ids(fixture):
    fx = fixture.get("fixture") or {}
    teams = fixture.get("teams") or {}
    league = fixture.get("league") or {}
    return fx, teams, league

def _find_player_name(api_row):
    p = api_row.get("player") or {}
    return str(p.get("name") or p.get("id") or "Игрок")

def _fixture_lineup(api, fixture_id, player_id, league_id=None, season=None, team_id=None):
    if league_id and season and not (_coverage(api, league_id, season).get("fixtures") or {}).get("lineups"):
        return [], None, "not_covered"
    rows = api.get("fixtures/lineups", {"fixture": fixture_id}, ttl=600)
    for team in rows:
        start = team.get("startXI") or []
        bench = team.get("substitutes") or []
        for row in start + bench:
            p = row.get("player") or {}
            if str(p.get("id")) == str(player_id):
                return rows, team, ("starter" if row in start else "bench")
    team_row = next((r for r in rows if str((r.get("team") or {}).get("id")) == str(team_id)), None)
    return rows, team_row, "absent"

def _injury_reason(api, fixture_id, team_id, player_id, league_id, season):
    if league_id and season and not _coverage(api, league_id, season).get("injuries"):
        return ""
    rows = api.get("injuries", {"fixture": fixture_id}, ttl=14400)
    for row in rows:
        player = row.get("player") or {}
        team = row.get("team") or {}
        if str(player.get("id")) == str(player_id) and (not team_id or str(team.get("id")) == str(team_id)):
            return str(player.get("reason") or player.get("type") or "причина не указана")
    return ""

def _last_results(api, team_id):
    rows = api.get("fixtures", {"team": team_id, "last": 3, "timezone": "Europe/Moscow"}, ttl=3600)
    done = []
    for row in rows:
        status = ((row.get("fixture") or {}).get("status") or {}).get("short")
        if status in {"FT", "AET", "PEN"}:
            teams, goals = row.get("teams") or {}, row.get("goals") or {}
            done.append(f"{(teams.get('home') or {}).get('name','?')} {goals.get('home','-')}:{goals.get('away','-')} {(teams.get('away') or {}).get('name','?')}")
    lines = []
    for match in done[-3:]:
        wrapped = textwrap.wrap(match, width=36, break_long_words=False) or [match]
        lines.append("• " + wrapped[0])
        lines.extend("  " + line for line in wrapped[1:])
    return "\n".join(lines) if lines else "• Нет доступных\n  завершённых\n  матчей"

def _coverage(api, league_id, season):
    if not league_id:
        return {}
    if isinstance(api, SofaScore):
        return {"standings": True, "predictions": True, "injuries": True,
                "fixtures": {"lineups": True, "events": True, "statistics_players": True}}
    if not season:
        return {}
    rows = api.get("leagues", {"id": league_id, "season": season}, ttl=86400)
    return (rows[0].get("league") or {}).get("coverage") or {} if rows else {}

def _standings(api, league_id, season, team_ids=None, season_id=None):
    if not league_id or (not season and not season_id):
        return "Турнирная таблица недоступна"
    if not _coverage(api, league_id, season).get("standings"):
        return "Турнирная таблица недоступна у выбранного источника"
    standing_params = {"league": league_id, "season": season}
    if season_id:
        standing_params["seasonId"] = season_id
    rows = api.get("standings", standing_params, ttl=3600)
    if not rows:
        return "Положение в таблице не предоставлено"
    league = rows[0].get("league") or {}
    groups = league.get("standings") or []
    teams = [t for group in groups for t in (group or [])]
    wanted = {str(x) for x in (team_ids or []) if x}
    found = []
    for t in teams:
        team = t.get("team") or {}
        if not wanted or str(team.get("id")) in wanted:
            found.append(f"{team.get('name','Команда')}: {t.get('rank','—')} место, {t.get('points','—')} очков")
    return " • ".join(found[:2]) if found else "Турнирная таблица для команд недоступна"

def _predictions(api, fixture_id, league_id=None, season=None):
    if league_id and season and not _coverage(api, league_id, season).get("predictions"):
        return "Прогноз не предоставляется источником данных", ""
    rows = api.get("predictions", {"fixture": fixture_id}, ttl=3600)
    if not rows:
        return "Прогноз пока недоступен", ""
    row = rows[0]
    pred = row.get("predictions") or {}
    comparison = row.get("comparison") or {}
    percentages = pred.get("percent") or {}
    if isinstance(percentages, dict):
        pct = " • ".join(f"{key}: {value}" for key, value in percentages.items() if value)
    else:
        pct = str(percentages or "")
    return _safe(pred.get("advice"), "Прогноз не предоставлен"), pct

def _short_player_name(value):
    parts = str(value or "Игрок").strip().split()
    if len(parts) < 2 or parts[0].endswith("."):
        return " ".join(parts)
    return f"{parts[0][0].upper()}. {' '.join(parts[1:])}"

def _injuries_summary(api, fixture_id, team_id, league_id=None, season=None):
    if league_id and season and not _coverage(api, league_id, season).get("injuries"):
        return "Нет данных об отсутствующих игроках", 0
    rows = api.get("injuries", {"fixture": fixture_id}, ttl=14400)
    entries = []
    for row in rows:
        team = row.get("team") or {}
        if str(team.get("id")) != str(team_id):
            continue
        player = row.get("player") or {}
        reason = player.get("reason") or player.get("type") or "Причина не указана"
        entries.append(f"• {_short_player_name(player.get('name'))}: {reason}")
    total = len(entries)
    visible = entries[:5]
    if total > 5 and visible:
        visible[-1] += " и др."
    lines = []
    for entry in visible:
        lines.extend(textwrap.wrap(entry, width=54 if total > 5 else 38, subsequent_indent="  ", break_long_words=False) or [entry])
    return ("\n".join(lines) if lines else "Нет отсутствующих по данным SofaScore"), total

def _lineup_lists(rows, team_id):
    team_row = next((r for r in rows if str((r.get("team") or {}).get("id")) == str(team_id)), None)
    if not team_row:
        return "", "", "Состав пока не опубликован"

    def surname(item):
        player = item.get("player") or {}
        name = str(player.get("name") or player.get("shortName") or "Игрок").strip()
        return name.split()[-1] if name else "Игрок"

    starter_names = [surname(row) for row in team_row.get("startXI") or []]
    bench_names = [surname(row) for row in team_row.get("substitutes") or []]

    def pack_surnames(names, max_chars=46):
        lines = []
        current = ""
        for name in names:
            candidate = f"{current} • {name}" if current else name
            if current and len(candidate) > max_chars:
                lines.append(current)
                current = name
            else:
                current = candidate
        if current:
            lines.append(current)
        return "\n".join(lines)

    return pack_surnames(starter_names), pack_surnames(bench_names), "Состав SofaScore"

def _event_lines(api, fixture_id, league_id=None, season=None):
    if league_id and season and not (_coverage(api, league_id, season).get("fixtures") or {}).get("events"):
        return "События не покрываются для этой лиги/сезона", "Данные о карточках не покрываются для этой лиги/сезона"
    rows = api.get("fixtures/events", {"fixture": fixture_id}, ttl=120)
    goals, cards = [], []
    for row in rows:
        typ = (row.get("type") or "").lower()
        detail = row.get("detail") or ""
        time = row.get("time") or {}
        minute = str(time.get("elapsed") or "")
        player = (row.get("player") or {}).get("name") or "Игрок"
        assist = (row.get("assist") or {}).get("name")
        if typ == "goal":
            goals.append(f"{minute}′ {player}" + (f" (пас: {assist})" if assist else ""))
        elif typ == "card":
            team = (row.get("team") or {}).get("name") or ""
            cards.append(f"{minute}′ {player} — {detail} ({team})")
    return (" • ".join(goals) or "Голы не отмечены"), (" • ".join(cards) or "Карточки не отмечены")

def _player_fixture_stat(api, fixture_id, player_id, league_id=None, season=None):
    if league_id and season and not (_coverage(api, league_id, season).get("fixtures") or {}).get("statistics_players"):
        return None
    rows = api.get("fixtures/players", {"fixture": fixture_id}, ttl=600)
    for team in rows:
        for row in team.get("players") or []:
            p = row.get("player") or {}
            if str(p.get("id")) == str(player_id):
                stat = (row.get("statistics") or [{}])[0]
                goals = stat.get("goals") or {}
                passes = stat.get("passes") or {}
                shots = stat.get("shots") or {}
                dribbles = stat.get("dribbles") or {}
                tackles = stat.get("tackles") or {}
                return {
                    "player": p, "rating": stat.get("games", {}).get("rating"),
                    "minutes": stat.get("games", {}).get("minutes"),
                    "goals": goals.get("total"), "assists": goals.get("assists"),
                    "key_passes": passes.get("key"), "shots": shots.get("total"),
                    "on_target": shots.get("on"), "blocked": shots.get("blocked"),
                    "xgot": None, "touches": stat.get("touches"),
                    "dribbles": dribbles.get("success"), "tackles": tackles.get("won"),
                    "interceptions": tackles.get("interceptions"),
                }
    return None

def _metric_text(stats):
    entries = [
        ("Сыграно минут", stats.get("minutes")),
        ("Голы", stats.get("goals")),
        ("Голевые передачи", stats.get("assists")),
        ("Ключевые пасы", stats.get("key_passes")),
        ("Удары", stats.get("shots")),
        ("Ожидаемые голы в створ (xGOT)", stats.get("xgot")),
        ("Удары в створ", stats.get("on_target")),
        ("Заблокированные удары", stats.get("blocked")),
        ("Касания", stats.get("touches")),
        ("Успешные обводки", stats.get("dribbles")),
        ("Выигранные отборы", stats.get("tackles")),
        ("Перехваты", stats.get("interceptions")),
    ]
    return [f"{label}: {value}" for label, value in entries if value not in (None, 0, "0", "")]

def _post_match(api, tracked, fixture, state):
    fx, teams, league = _fixture_ids(fixture)
    fixture_id = fx.get("id")
    home, away = teams.get("home") or {}, teams.get("away") or {}
    goals = fixture.get("goals") or {}
    score = f"{goals.get('home','—')} : {goals.get('away','—')}"
    goals_text, cards = _event_lines(api, fixture_id, league.get("id"), league.get("season"))
    goals_text = "\n".join(textwrap.wrap(goals_text, width=34, break_long_words=False))
    cards = "\n".join(textwrap.wrap(cards, width=28, break_long_words=False))
    # Use the highest available SofaScore match rating as a clearly labelled proxy.
    player_data = api.get("fixtures/players", {"fixture": fixture_id}, ttl=600) if (_coverage(api, league.get("id"), league.get("season")).get("fixtures") or {}).get("statistics_players") else []
    rated = []
    for team in player_data:
        for row in team.get("players") or []:
            p = row.get("player") or {}
            stat = (row.get("statistics") or [{}])[0]
            rating = (stat.get("games") or {}).get("rating")
            try:
                if rating not in (None, ""):
                    rated.append((float(rating), p.get("name") or "Игрок"))
            except (TypeError, ValueError):
                pass
    best, rating = (max(rated) if rated else ("Лучший игрок не указан", ""))
    standings = _standings(api, league.get("id"), league.get("season"), [home.get("id"), away.get("id")], league.get("season_id"))
    team_text = f"{home.get('name','Хозяева')} — {away.get('name','Гости')}"
    card = render_card("03_full_time.svg", {
        "ТУРНИР": _safe(league.get("name")), "НОМЕР_ТУРА": _safe(league.get("round"), "Этап не указан"),
        "ХОЗЯЕВА": _safe(home.get("name")), "СЧЁТ": score, "ГОСТИ": _safe(away.get("name")),
        "ПАРА_СЧЁТ": f"{_safe(home.get('name'))}  {score}  {_safe(away.get('name'))}",
        "ДАТА": msk(fx.get("date")), "СТАДИОН": _safe((fx.get("venue") or {}).get("name")),
        "АВТОРЫ_ГОЛОВ_И_АССИСТЫ": goals_text, "КЛЮЧЕВЫЕ_СОБЫТИЯ": "Матч завершён",
        "ЖЁЛТЫЕ_И_КРАСНЫЕ": cards, "ИГРОК": best, "ОЦЕНКА": rating,
        "ПОЛОЖЕНИЕ_ПОСЛЕ_МАТЧА": standings,
    }, images={"home_logo": get_team_logo(api, home.get("id"), home.get("logo")), "away_logo": get_team_logo(api, away.get("id"), away.get("logo"))}, output_name=f"ft_{fixture_id}.png")
    caption = (
        f"🏁 <b>Матч завершился!</b>\n\n⚔️ {_html(team_text)}\n"
        f"🔢 Счёт: <b>{_html(score)}</b>\n⚽ Голы и передачи:\n{_html(goals_text)}\n"
        f"🟨 Карточки:\n{_html(cards)}\n"
        f"⭐ Лучший по доступному рейтингу: {_html(best)}"
        f"{(' — ' + _html(rating)) if rating else ''}\n🏆 Положение: {_html(standings)}"
    )
    if not tracked.get("final_card_posted"):
        if not publish_photo(card, caption):
            return False
        tracked["final_card_posted"] = True
        write_state(state)
    if tracked.get("player_stats_posted"):
        return True

    player_id = tracked.get("player_id")
    stat = _player_fixture_stat(api, fixture_id, player_id, league.get("id"), league.get("season"))
    if stat:
        name = _safe((stat.get("player") or {}).get("name"), tracked.get("player_name"))
        opponent = away.get("name") if str(tracked.get("team_id")) == str(home.get("id")) else home.get("name")
        metrics = _metric_text(stat)
        one = " • ".join(metrics[:4]) or "Нет ненулевых показателей"
        two = " • ".join(metrics[4:8]) or ""
        three = " • ".join(metrics[8:]) or ""
        photo = get_player_photo(api, player_id)
        player_card = render_card("04_player_performance.svg", {
            "ИГРОК": name, "КОМАНДА": f"vs {opponent or 'соперник'}",
            "ОЦЕНКА": _safe(stat.get("rating")), "МИНУТЫ": _safe(stat.get("minutes")),
            "ГОЛЫ": _safe(stat.get("goals"), "0"), "АССИСТЫ": _safe(stat.get("assists"), "0"),
            "КЛЮЧЕВЫЕ_ПАСЫ": one, "УДАРЫ": two, "В_СТВОР": three,
            "ЗАБЛОКИРОВАНО": "", "xGOT": "",
            "ТЕПЛОВАЯ_КАРТА": "",
            "СТРОКА_МИНУТЫ_ГОЛЫ_АССИСТЫ": " • ".join(metrics[:3]),
            "СТАТИСТИКА_1": " • ".join(metrics[3:7]),
            "СТАТИСТИКА_2": " • ".join(metrics[7:10]),
            "СТАТИСТИКА_3": " • ".join(metrics[10:13]),
            "СТАТИСТИКА_4": " • ".join(metrics[13:16]),
            "ПРОФИЛЬ_АКТИВНОСТИ": "Сводка числовых показателей, не карта позиций",
        }, images={"player": photo}, activity=stat, output_name=f"player_{fixture_id}_{player_id}.png")
        stats_lines = "\n".join(f"• {_html(v)}" for v in metrics)
        pcaption = (
            f"📊 <b>{_html(name)} vs {_html(opponent or 'соперник')}</b>\n"
            f"⭐ Оценка SofaScore: {_html(stat.get('rating') or '—')}\n\n"
            f"{stats_lines or 'Нет ненулевых показателей'}"
        )
        if not publish_photo(player_card, pcaption):
            return False
    else:
        print(f"Для player_id={player_id} источник не вернул статистику игрока; статистический пост пропущен.")
        tracked["player_stats_posted"] = True
        write_state(state)
        return True
    return True

def _pre_match(api, tracked, fixture):
    fx, teams, league = _fixture_ids(fixture)
    fixture_id = fx.get("id")
    home, away = teams.get("home") or {}, teams.get("away") or {}
    tracked_team_id = tracked.get("team_id")
    tracked_team = next((team for team in (home, away)
                         if str(team.get("id")) == str(tracked_team_id)), {})
    tracked_team_id = tracked_team.get("id") or tracked_team_id
    tracked_team_name = tracked_team.get("name") or "Команда игрока"
    prediction, percent = _predictions(api, fixture_id, league.get("id"), league.get("season"))
    match_results = _last_results(api, tracked_team_id) if tracked_team_id else "• Нет данных о команде игрока"
    matches_panel = "\n".join(["Предыдущие матчи", tracked_team_name, "", *match_results.splitlines()])
    injury_results, injury_count = _injuries_summary(
        api, fixture_id, tracked_team_id, league.get("id"), league.get("season")
    ) if tracked_team_id else ("Нет данных об отсутствующих игроках", 0)
    injuries_panel = "\n".join([
        "Травмы и дисквалификации", tracked_team_name, "", *injury_results.splitlines()
    ])
    standings = _standings(api, league.get("id"), league.get("season"), [home.get("id"), away.get("id")], league.get("season_id"))
    logos = {
        "home_logo": get_team_logo(api, home.get("id"), home.get("logo")),
        "away_logo": get_team_logo(api, away.get("id"), away.get("logo")),
    }
    card = render_card("01_match_day.svg", {
        "ТУРНИР": _safe(league.get("name")), "НОМЕР_ТУРА": _safe(league.get("round"), "Этап не указан"),
        "КОМАНДА_ДОМА": _safe(home.get("name")), "КОМАНДА_ГОСТЕЙ": _safe(away.get("name")),
        "ПАРА_КОМАНД": f"{_safe(home.get('name'))} - {_safe(away.get('name'))}",
        "ДАТА": msk_date(fx.get("date")), "ВРЕМЯ_МСК": msk_time(fx.get("date")),
        "ПРЕДЫДУЩИЕ_МАТЧИ": matches_panel,
        "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ": injuries_panel, "ЧИСЛО_ТРАВМ": injury_count,
    }, images=logos, output_name=f"match_{fixture_id}.png")
    round_name = league.get("round") or "этап не указан"
    caption = (
        f"‼️ <b>День матча!</b>\n\n"
        f"⚔️ {_html(home.get('name'))} (дома) — {_html(away.get('name'))} (в гостях)\n"
        f"🏁 {_html(league.get('name'))}, {_html(round_name)}\n"
        f"📆 {msk_date(fx.get('date'))}\n⏰ {msk_time(fx.get('date'))}\n\n"
        f"🏆 <b>Турнирное положение:</b>\n{_html(standings)}\n\n"
        f"🔮 <b>Прогноз SofaScore:</b> {_html(prediction)}"
        f"{(' — ' + _html(percent)) if percent else ''}"
    )
    return publish_photo(card, caption)

def _lineup_post(api, tracked, fixture, rows, selected_team, status):
    fx, teams, league = _fixture_ids(fixture)
    team_id = tracked.get("team_id")
    team = teams.get("home") if str((teams.get("home") or {}).get("id")) == str(team_id) else teams.get("away")
    opponent = teams.get("away") if team is teams.get("home") else teams.get("home")
    starters, bench, lineup_status = _lineup_lists(rows, team_id)
    name = str(tracked.get("player_name") or "").strip()
    if not name or name.casefold() == "игрок":
        for lineup_team in rows:
            roster = (lineup_team.get("startXI") or []) + (lineup_team.get("substitutes") or [])
            player_entry = next(
                (entry.get("player") or {} for entry in roster
                 if str((entry.get("player") or {}).get("id")) == str(tracked.get("player_id"))),
                {},
            )
            if player_entry.get("name") or player_entry.get("shortName"):
                name = str(player_entry.get("name") or player_entry.get("shortName")).strip()
                break
    name = name or "Игрок"
    if status == "starter":
        headline = f"✅ <b>{_html(name)}</b> в стартовом составе!"
    elif status == "bench":
        headline = f"🪑 <b>{_html(name)}</b> начнёт матч на скамейке запасных"
    else:
        reason = _injury_reason(api, fx.get("id"), team_id, tracked.get("player_id"), league.get("id"), league.get("season"))
        if not reason:
            # Do not claim a reason that the provider does not supply.
            return None
        headline = f"🚑 <b>{_html(name)}</b> не попал в заявку: {_html(reason)}"
    card = render_card("02_starting_xi.svg", {
        "КОМАНДА": _safe((team or {}).get("name")), "СОПЕРНИК": _safe((opponent or {}).get("name")),
        "ТУРНИР": _safe(league.get("name")),
        "МАТЧ_ДАТА_ВРЕМЯ": f"{msk_date(fx.get('date'))} · {msk_time(fx.get('date')).removesuffix(' МСК')}",
        "СХЕМА": _safe((selected_team or {}).get("formation")),
        "СПИСОК_ЗАПАСНЫХ": bench or "Список запасных не опубликован",
    }, images={"home_logo": get_team_logo(api, (team or {}).get("id"), (team or {}).get("logo"))}, lineup={
        "formation": (selected_team or {}).get("formation"),
        "players": [
            {"player": item.get("player") or {}}
            for item in ((selected_team or {}).get("startXI") or [])
        ],
    }, output_name=f"xi_{fx.get('id')}.png")
    caption = (
        f"{headline}\n\n⚔️ {_html((team or {}).get('name'))} — "
        f"{_html((opponent or {}).get('name'))}\n"
        f"🏁 {_html(league.get('name'))}\n"
        f"📆 {msk_date(fx.get('date'))} · ⏰ {msk_time(fx.get('date'))}"
    )
    return publish_photo(card, caption)

def run_football_step():
    state = read_state()
    source = os.environ.get("FOOTBALL_DATA_PROVIDER", "sofascore").strip().lower()
    api = APIFootball(state) if source == "api-football" else SofaScore(state)
    player_row = resolve_player(api)
    player = player_row.get("player") or {}
    player_id = str(player.get("id"))
    player_name = (player.get("name") or " ".join(filter(None, (player.get("firstName"), player.get("lastName")))) or player.get("shortName") or os.environ.get("FOOTBALL_PLAYER_TAG") or "Игрок")
    now = now_utc()
    previous_discovery = parse_dt(state.get("last_discovery_at"))
    print(
        "Обновляю поиск ближайшего матча" +
        (f"; предыдущая проверка была {previous_discovery.isoformat()} UTC." if previous_discovery else "; сохранённой даты проверки нет.")
    )
    next_fixture = _next_fixture(api, player_row)
    state["last_discovery_at"] = now.isoformat()
    if next_fixture:
        fx, teams, league = _fixture_ids(next_fixture)
        tracked_team_id = next_fixture.get("_tracked_player_team_id")
        opponent = teams.get("home") if str((teams.get("away") or {}).get("id")) == str(tracked_team_id) else teams.get("away")
        tracked = state.setdefault("fixtures", {}).setdefault(str(fx.get("id")), {})
        tracked.update({
            "fixture_id": fx.get("id"), "player_id": player_id, "player_name": player_name,
            "team_id": tracked_team_id, "opponent_id": (opponent or {}).get("id"),
            "kickoff": fx.get("date"),
        })
        for flag in ("pre_posted", "lineup_posted", "final_posted"):
            tracked.setdefault(flag, False)
        tracked.setdefault("last_lineup_check", None)
        remaining = parse_dt(fx.get("date")) - now if parse_dt(fx.get("date")) else None
        print(
            f"Найден ближайший матч fixture_id={fx.get('id')}: "
            f"{(teams.get('home') or {}).get('name') or 'команда дома'} — "
            f"{(teams.get('away') or {}).get('name') or 'команда гостей'}, "
            f"начало {fx.get('date')} UTC" +
            (f" (через {remaining})." if remaining is not None else ".")
        )
    else:
        print("Ближайший матч не добавлен в состояние: поиск не вернул будущих событий.")
    write_state(state)

    for fixture_key, tracked in list((state.get("fixtures") or {}).items()):
        kickoff = parse_dt(tracked.get("kickoff"))
        if not kickoff:
            print(f"Пропускаю сохранённый fixture_id={fixture_key}: время начала отсутствует или некорректно.")
            continue

        now = now_utc()
        remaining = kickoff - now
        # До старта проверяем события в пределах 12 часов; это позволяет
        # сразу заметить состав, если SofaScore опубликует его заранее.
        if remaining > timedelta(hours=12):
            print(f"fixture_id={fixture_key}: до матча больше 12 часов; пока нет проверок публикации.")
            continue
        fixture = api.fixture(tracked["fixture_id"], force=True)
        if not fixture:
            print(f"fixture_id={fixture_key} пока отсутствует в API.")
            continue
        fx, teams, league = _fixture_ids(fixture)
        status_short = (fx.get("status") or {}).get("short")
        now = now_utc()
        scheduled_statuses = {"NS", "TBD"}
        live_statuses = {"1H", "2H", "HT", "ET", "BT", "P", "LIVE", "INT"}
        final_statuses = {"FT", "AET", "PEN"}
        is_live = status_short in live_statuses

        if is_live:
            tracked["last_live_at"] = now.isoformat()
            write_state(state)

        # Предматчевый анонс: от T-12h до T-1h включительно.
        remaining = kickoff - now
        if (status_short in scheduled_statuses and not tracked.get("pre_posted")
                and timedelta(hours=1) <= remaining <= timedelta(hours=12)):
            if _pre_match(api, tracked, fixture):
                tracked["pre_posted"] = True
                write_state(state)
                print(f"Анонс матча fixture_id={fixture_key} опубликован.")
            else:
                print(f"Анонс матча fixture_id={fixture_key} не опубликован: отправка фото/поста не подтвердилась.")
        elif status_short in scheduled_statuses and not tracked.get("pre_posted") and remaining < timedelta(hours=1):
            print(f"fixture_id={fixture_key}: окно предматчевого анонса закрыто (до начала меньше 1 часа).")

        # Проверяем состав в пределах 12-часового окна и во время игры.
        # Как только источник сообщает завершённый статус, состав уже не публикуем.
        if (not tracked.get("lineup_posted")
                and (status_short in scheduled_statuses or is_live)
                and (is_live or remaining <= timedelta(hours=12))):
            last = parse_dt(tracked.get("last_lineup_check"))
            if not last or now - last >= timedelta(minutes=45):
                tracked["last_lineup_check"] = now.isoformat()
                rows, selected_team, lineup_status = _fixture_lineup(
                    api, tracked["fixture_id"], tracked["player_id"],
                    league.get("id"), league.get("season"), tracked.get("team_id")
                )
                write_state(state)
                if lineup_status in {"starter", "bench"}:
                    ok = _lineup_post(api, tracked, fixture, rows, selected_team, lineup_status)
                    if ok:
                        tracked["lineup_posted"] = True
                        write_state(state)
                        print(f"Пост о составе fixture_id={fixture_key} опубликован (статус игрока: {lineup_status}).")
                    else:
                        print(f"Пост о составе fixture_id={fixture_key} не отправлен.")
                elif rows and selected_team:
                    result = _lineup_post(api, tracked, fixture, rows, selected_team, "absent")
                    if result:
                        tracked["lineup_posted"] = True
                        write_state(state)
                        print(f"Пост о заявке игрока для fixture_id={fixture_key} опубликован.")
                    else:
                        print(f"Состав опубликован, но подтверждённая причина отсутствия игрока пока не найдена.")
                else:
                    print(f"Состав fixture_id={fixture_key} пока не опубликован в SofaScore; проверю снова позже.")
            else:
                print(f"fixture_id={fixture_key}: состав проверялся менее 45 минут назад.")

        if status_short in final_statuses and not tracked.get("final_posted") and not tracked.get("final_expired"):
            # last_live_at — консервативная верхняя граница времени после финального свистка:
            # игра завершилась после последней проверки, когда она ещё шла.
            last_live = parse_dt(tracked.get("last_live_at"))
            elapsed_since_reference = now - (last_live or kickoff)
            if elapsed_since_reference > timedelta(hours=5):
                tracked["final_expired"] = True
                write_state(state)
                print(
                    f"Итоговый пост fixture_id={fixture_key} пропущен: "
                    "прошло больше 5 часов после последнего наблюдения матча в эфире/начала."
                )
            elif _post_match(api, tracked, fixture, state):
                tracked["final_posted"] = True
                tracked["finished_at"] = now.isoformat()
                write_state(state)
                print(f"Итоговые посты fixture_id={fixture_key} опубликованы.")
            else:
                print(f"Итоговые посты fixture_id={fixture_key} не опубликованы.")
        elif status_short not in final_statuses and not tracked.get("final_posted"):
            print(f"fixture_id={fixture_key}: матч ещё не завершён (статус {status_short or 'неизвестен'}).")
    # Retain recent final fixture IDs to prevent duplicate discovery and keep state small.
    current = state.get("fixtures", {})
    if len(current) > 30:
        ordered = sorted(current.items(), key=lambda item: item[1].get("kickoff", ""), reverse=True)
        state["fixtures"] = dict(ordered[:20])
    write_state(state)
    usage = state.get("api_usage", {})
    print(f"Шаг 5 завершён. API-запросов этого шага сегодня: {usage.get('count', 0)}.")
