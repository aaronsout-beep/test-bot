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
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    unique = {}
    for season, team in candidates:
        unique.setdefault(str(team.get("id")), team)
    return list(unique.values())

def _next_fixture(api, player_row):
    candidates = []
    teams = _current_team_candidates(player_row)
    if not teams:
        print("Не удалось определить клуб игрока из его профиля/статистики SofaScore.")
        return None

    print("Ищу ближайшие матчи игрока по командам SofaScore: " + ", ".join(
        f"{team.get('name') or 'команда'} (ID {team.get('id')})" for team in teams
    ))
    now = now_utc()
    for team in teams:
        try:
            # Шаг запускается по часовому расписанию. Обходим кэш именно для
            # списка ближайших матчей, чтобы отрицательный/устаревший ответ
            # прошлой проверки не скрывал уже появившийся матч.
            rows = api.get("fixtures", {
                "team": team["id"], "next": 5, "timezone": "Europe/Moscow"
            }, ttl=3600, force=True)
        except FootballAPIError as exc:
            print(f"Не удалось получить ближайшие матчи команды {team.get('name') or team['id']}: {exc}")
            continue
        print(f"SofaScore вернул ближайших событий для {team.get('name') or team['id']}: {len(rows)}.")
        for row in rows:
            fixture = row.get("fixture") or {}
            status = (fixture.get("status") or {}).get("short")
            date = parse_dt(fixture.get("date"))
            if status not in {"NS", "TBD"}:
                print(f"Отбрасываю fixture_id={fixture.get('id')}: статус {status or 'неизвестен'}, это не будущий матч.")
                continue
            if not date or date <= now:
                print(f"Отбрасываю fixture_id={fixture.get('id')}: время начала отсутствует или уже прошло.")
                continue
            if not fixture.get("id"):
                print("Пропускаю событие SofaScore без ID матча.")
                continue
            row["_tracked_player_team_id"] = int(team["id"])
            candidates.append((date, row))

    if not candidates:
        print("Подходящий будущий матч (статус NS/TBD) в ответах SofaScore не найден.")
        return None
    return min(candidates, key=lambda x: x[0])[1]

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
    return "\n".join(f"• {match}" for match in done[-3:]) if done else "• Нет доступных завершённых матчей"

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

def _injuries_summary(api, fixture_id, home_id, away_id, league_id=None, season=None):
    if league_id and season and not _coverage(api, league_id, season).get("injuries"):
        return "Данные о травмах и дисквалификациях недоступны у источника"
    rows = api.get("injuries", {"fixture": fixture_id}, ttl=14400)
    parts = []
    for row in rows:
        team = row.get("team") or {}
        player = row.get("player") or {}
        if str(team.get("id")) not in {str(home_id), str(away_id)}:
            continue
        reason = player.get("reason") or player.get("type") or "причина не указана"
        parts.append(f"{team.get('name','Команда')}: {player.get('name','Игрок')} — {reason}")
    return "\n".join(f"• {part}" for part in parts[:5]) if parts else "Нет отсутствующих, указанных SofaScore"

def _lineup_lists(rows, team_id):
    team_row = next((r for r in rows if str((r.get("team") or {}).get("id")) == str(team_id)), None)
    if not team_row:
        return "", "", "Состав пока не опубликован"
    def fmt(item):
        p = item.get("player") or {}
        num = p.get("number")
        return (f"{num}. " if num is not None else "") + str(p.get("name") or "Игрок")
    starter_names = [fmt(r) for r in team_row.get("startXI") or []]
    bench_names = [fmt(r) for r in team_row.get("substitutes") or []]
    starters = "\n".join(" • ".join(starter_names[i:i+3]) for i in range(0, len(starter_names), 3))
    bench = "\n".join(" • ".join(bench_names[i:i+3]) for i in range(0, len(bench_names), 3))
    return starters, bench, "Состав SofaScore"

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
    prediction, percent = _predictions(api, fixture_id, league.get("id"), league.get("season"))
    home_results = _last_results(api, home.get("id"))
    away_results = _last_results(api, away.get("id"))
    results = (
        f"{home.get('name','Хозяева')}:\n{home_results}\n\n"
        f"{away.get('name','Гости')}:\n{away_results}"
    )
    injuries = _injuries_summary(api, fixture_id, home.get("id"), away.get("id"), league.get("id"), league.get("season"))
    standings = _standings(api, league.get("id"), league.get("season"), [home.get("id"), away.get("id")], league.get("season_id"))
    logos = {
        "home_logo": get_team_logo(api, home.get("id"), home.get("logo")),
        "away_logo": get_team_logo(api, away.get("id"), away.get("logo")),
    }
    card = render_card("01_match_day.svg", {
        "ТУРНИР": _safe(league.get("name")), "НОМЕР_ТУРА": _safe(league.get("round"), "Этап не указан"),
        "ПАРА_КОМАНД": f"{_safe(home.get('name'))} (дома) — {_safe(away.get('name'))} (в гостях)",
        "ДАТА": msk_date(fx.get("date")), "ВРЕМЯ_МСК": msk_time(fx.get("date")),
        "ПРОГНОЗ": prediction.replace("SofaScore:", "SofaScore:\n", 1), "ВЕРОЯТНОСТИ_ИСХОДА": percent,
        "ПОСЛЕДНИЕ_3_МАТЧА": results, "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ": injuries,
    }, images=logos, output_name=f"match_{fixture_id}.png")
    round_name = league.get("round") or "этап не указан"
    caption = (
        f"‼️ <b>День матча!</b>\n\n"
        f"⚔️ {_html(home.get('name'))} (дома) — {_html(away.get('name'))} (в гостях)\n"
        f"🏁 {_html(league.get('name'))}, {_html(round_name)}\n"
        f"📆 {msk_date(fx.get('date'))}\n⏰ {msk_time(fx.get('date'))}\n\n"
        f"🏆 <b>Турнирное положение:</b>\n{_html(standings)}"
    )
    return publish_photo(card, caption)

def _lineup_post(api, tracked, fixture, rows, selected_team, status):
    fx, teams, league = _fixture_ids(fixture)
    team_id = tracked.get("team_id")
    team = teams.get("home") if str((teams.get("home") or {}).get("id")) == str(team_id) else teams.get("away")
    opponent = teams.get("away") if team is teams.get("home") else teams.get("home")
    starters, bench, lineup_status = _lineup_lists(rows, team_id)
    name = tracked.get("player_name") or "Игрок"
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
        "ТУРНИР": _safe(league.get("name")), "ДАТА": msk_date(fx.get("date")),
        "ВРЕМЯ_МСК": msk_time(fx.get("date")), "СХЕМА": _safe((selected_team or {}).get("formation")),
        "ИГРОКИ_СТАРТОВОГО_СОСТАВА": starters or "Состав не опубликован",
        "СПИСОК_ЗАПАСНЫХ": bench or "Список запасных не опубликован",
        "СТАТУС": "Состав SofaScore",
    }, images={"lineup_home": get_team_logo(api, (team or {}).get("id"), (team or {}).get("logo"))},
       output_name=f"xi_{fx.get('id')}.png")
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
    player_name = player.get("name") or os.environ.get("FOOTBALL_PLAYER_TAG", "Игрок")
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
        remaining_before_refresh = kickoff - now
        # Avoid checking fixture details while the match is still more than 12 hours away.
        if remaining_before_refresh > timedelta(hours=1):
            if tracked.get("pre_posted") or remaining_before_refresh > timedelta(hours=12):
                reason = "анонс уже опубликован" if tracked.get("pre_posted") else "до матча больше 12 часов"
                print(f"fixture_id={fixture_key}: пока не публикую анонс ({reason}; до начала {remaining_before_refresh}).")
                continue
            last_pre_check = parse_dt(tracked.get("last_pre_check"))
            if last_pre_check and now - last_pre_check < timedelta(minutes=30):
                print(f"fixture_id={fixture_key}: повторная проверка анонса отложена, прошло меньше 30 минут.")
                continue
            tracked["last_pre_check"] = now.isoformat()
            write_state(state)
            fixture = api.fixture(tracked["fixture_id"], force=False)
        else:
            fixture = api.fixture(tracked["fixture_id"], force=True)
        if not fixture:
            print(f"fixture_id={fixture_key} пока отсутствует в API.")
            continue
        fx, teams, league = _fixture_ids(fixture)
        status_short = (fx.get("status") or {}).get("short")
        now = now_utc()
        # Pre-match post: first five-minute workflow tick at/after T-12h.
        if status_short in {"NS", "TBD"} and not tracked.get("pre_posted") and timedelta(0) < kickoff - now <= timedelta(hours=12):
            if _pre_match(api, tracked, fixture):
                tracked["pre_posted"] = True
                write_state(state)
                print(f"Анонс матча fixture_id={fixture_key} опубликован.")
            else:
                print(f"Анонс матча fixture_id={fixture_key} не опубликован: отправка фото/поста не подтвердилась.")
        # Query only during the last hour; API lineups become available around T-20 to T-40.
        remaining = kickoff - now
        if status_short in {"NS", "TBD"} and not tracked.get("lineup_posted") and timedelta(0) < remaining <= timedelta(hours=1):
            last = parse_dt(tracked.get("last_lineup_check"))
            if not last or now - last >= timedelta(minutes=15):
                tracked["last_lineup_check"] = now.isoformat()
                rows, selected_team, lineup_status = _fixture_lineup(api, tracked["fixture_id"], tracked["player_id"], league.get("id"), league.get("season"), tracked.get("team_id"))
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
                    # Official lineup exists; an omitted player may be announced only with a documented reason.
                    result = _lineup_post(api, tracked, fixture, rows, selected_team, "absent")
                    if result:
                        tracked["lineup_posted"] = True
                        write_state(state)
                        print(f"Пост о заявке игрока для fixture_id={fixture_key} опубликован.")
                    else:
                        print(f"Пост о заявке игрока для fixture_id={fixture_key} не отправлен.")
                else:
                    print(f"Состав fixture_id={fixture_key} пока не опубликован в SofaScore; проверю снова позже.")
            else:
                print(f"fixture_id={fixture_key}: состав уже проверялся менее 15 минут назад.")
        elif not tracked.get("lineup_posted") and status_short not in {"NS", "TBD"}:
            print(f"fixture_id={fixture_key}: проверку состава пропускаю из-за статуса матча {status_short or 'неизвестен'}.")
        if status_short in {"FT", "AET", "PEN"} and not tracked.get("final_posted"):
            if _post_match(api, tracked, fixture, state):
                tracked["final_posted"] = True
                tracked["finished_at"] = now.isoformat()
                write_state(state)
                print(f"Итоговые посты fixture_id={fixture_key} опубликованы.")
            else:
                print(f"Итоговые посты fixture_id={fixture_key} не опубликованы.")
        elif status_short not in {"FT", "AET", "PEN"} and not tracked.get("final_posted"):
            print(f"fixture_id={fixture_key}: итоговый пост пока рано публиковать (статус {status_short or 'неизвестен'}).")
    # Retain recent final fixture IDs to prevent duplicate discovery and keep state small.
    current = state.get("fixtures", {})
    if len(current) > 30:
        ordered = sorted(current.items(), key=lambda item: item[1].get("kickoff", ""), reverse=True)
        state["fixtures"] = dict(ordered[:20])
    write_state(state)
    usage = state.get("api_usage", {})
    print(f"Шаг 5 завершён. API-запросов этого шага сегодня: {usage.get('count', 0)}.")
