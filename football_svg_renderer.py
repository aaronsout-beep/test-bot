from __future__ import annotations

import base64
import html
import math
import re
from pathlib import Path

import cairosvg
from api_football_provider import ASSETS
from image_validator import validate_png

TEMPLATE_DIR = Path(__file__).parent / "football_templates_ru"
OUTPUT_DIR = Path("football_output")

def _image_tag(path, x, y, width, height, radius=18):
    if not path or not Path(path).exists():
        return ""
    data = Path(path).read_bytes()
    suffix = Path(path).suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    encoded = base64.b64encode(data).decode("ascii")
    clip = f"clip{abs(hash((str(path), x, y))) % 999999}"
    return (
        f'<defs><clipPath id="{clip}"><rect x="{x}" y="{y}" width="{width}" '
        f'height="{height}" rx="{radius}"/></clipPath></defs>'
        f'<image x="{x}" y="{y}" width="{width}" height="{height}" '
        f'preserveAspectRatio="xMidYMid slice" clip-path="url(#{clip})" '
        f'href="data:{mime};base64,{encoded}"/>'
    )

def _activity_chart(metrics):
    # This is explicitly an illustrative summary of match statistics, not a spatial heatmap.
    def number(value):
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    labels = [
        ("Удары", number(metrics.get("shots"))),
        ("Ключевые пасы", number(metrics.get("key_passes"))),
        ("Дриблинг", number(metrics.get("dribbles"))),
        ("Отборы", number(metrics.get("tackles"))),
        ("Перехваты", number(metrics.get("interceptions"))),
    ]
    maximum = max((value for _, value in labels), default=0) or 1
    pieces = ['<g font-family="Arial">']
    for i, (name, value) in enumerate(labels):
        y = 1095 + i * 21
        width = 270 * value / maximum if value else 0
        pieces.append(
            f'<text x="575" y="{y}" fill="#9EADBD" font-size="15">{html.escape(name)}</text>'
            f'<rect x="705" y="{y-13}" width="270" height="9" rx="4" fill="#24384E"/>'
            f'<rect x="705" y="{y-13}" width="{width:.1f}" height="9" rx="4" fill="#D8B45A"/>'
            f'<text x="990" y="{y}" text-anchor="end" fill="#F4F6F8" font-size="15">{value:g}</text>'
        )
    pieces.append('</g>')
    return "".join(pieces)


def _heatmap_visual(points):
    if isinstance(points, dict):
        points = points.get("heatmap") or []
    if not isinstance(points, (list, tuple)) or not points:
        return ""
    # SofaScore heatmap coordinates run from 0 to 100 on both pitch axes.
    bins = {}
    for point in points:
        try:
            x = max(0.0, min(100.0, float(point.get("x"))))
            y = max(0.0, min(100.0, float(point.get("y"))))
        except (AttributeError, TypeError, ValueError):
            continue
        key = (round(x / 4) * 4, round(y / 4) * 4)
        bins[key] = bins.get(key, 0) + 1
    if not bins:
        return ""
    max_count = max(bins.values()) or 1
    x0, y0, width, height = 100.0, 555.0, 880.0, 600.0
    pieces = [
        '<defs><radialGradient id="touchHeat"><stop offset="0" stop-color="#f21b12" stop-opacity=".95"/>'
        '<stop offset=".30" stop-color="#ff4c11" stop-opacity=".85"/>'
        '<stop offset=".62" stop-color="#ffe51b" stop-opacity=".58"/>'
        '<stop offset="1" stop-color="#ffe51b" stop-opacity="0"/></radialGradient></defs>',
        f'<rect x="{x0}" y="{y0}" width="{width}" height="{height}" rx="16" fill="#c7edbf"/>',
        f'<g stroke="#FFFFFF" stroke-width="3" fill="none" opacity=".92">'
        f'<rect x="{x0+12}" y="{y0+12}" width="{width-24}" height="{height-24}"/>'
        f'<line x1="{x0+width/2}" y1="{y0+12}" x2="{x0+width/2}" y2="{y0+height-12}"/>'
        f'<circle cx="{x0+width/2}" cy="{y0+height/2}" r="62"/>'
        f'<rect x="{x0+12}" y="{y0+height*.28}" width="{width*.18}" height="{height*.44}"/>'
        f'<rect x="{x0+width*.82-12}" y="{y0+height*.28}" width="{width*.18}" height="{height*.44}"/>'
        f'<rect x="{x0+12}" y="{y0+height*.40}" width="{width*.07}" height="{height*.20}"/>'
        f'<rect x="{x0+width*.93-12}" y="{y0+height*.40}" width="{width*.07}" height="{height*.20}"/>'
        f'</g>',
        '<g>'
    ]
    for (x, y), count in bins.items():
        px = x0 + 18 + (width - 36) * x / 100
        py = y0 + 18 + (height - 36) * y / 100
        radius = min(74, 34 + count * 2.2)
        opacity = min(.92, .42 + .5 * count / max_count)
        pieces.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{radius:.1f}" fill="url(#touchHeat)" opacity="{opacity:.2f}"/>')
    pieces.append('</g>')
    return "".join(pieces)


def _lineup_pitch(lineup):
    lineup = lineup or {}
    players = lineup.get("players") or []
    formation = str(lineup.get("formation") or "")
    counts = [int(value) for value in re.findall(r"\d+", formation)]
    if not players:
        return '<text x="540" y="735" text-anchor="middle" fill="#F4F6F8" font-family="Arial" font-size="38">Стартовый состав пока недоступен</text>'

    if len(counts) < 1 or sum(counts) != len(players) - 1:
        outfield = len(players) - 1
        counts = [max(1, round(outfield / 3)) for _ in range(3)]
        while sum(counts) > outfield:
            counts[-1] -= 1
            if counts[-1] <= 0:
                counts.pop()
        while sum(counts) < outfield:
            counts[-1] += 1
    goalkeeper = players[:1]
    cursor = 1
    groups = []
    for count in counts:
        groups.append(players[cursor:cursor + count])
        cursor += count
    if cursor < len(players):
        groups[-1].extend(players[cursor:])

    rows = []
    field_top, field_bottom = 500.0, 855.0
    for index, group in enumerate(reversed(groups)):
        y = field_top if len(groups) == 1 else field_top + (field_bottom - field_top) * index / (len(groups) - 1)
        rows.append((group, y))
    rows.append((goalkeeper, 962.0))

    pieces = ['<g font-family="Arial" text-anchor="middle">']
    for group, y in rows:
        count = len(group)
        if not count:
            continue
        cell_width = 850.0 / max(1, count)
        for index, item in enumerate(group):
            player = item.get("player") or {}
            full_name = str(player.get("name") or "Игрок").strip()
            surname = full_name.split()[-1] if full_name else "Игрок"
            x = 540.0 + (index - (count - 1) / 2) * cell_width
            font_size = max(25, min(44, math.floor((cell_width - 12) / max(1, len(surname) * 0.58))))
            pieces.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="13" fill="#D8B45A" stroke="#F4F6F8" stroke-width="3"/>'
                f'<text x="{x:.1f}" y="{y + 47:.1f}" fill="#FFFFFF" font-size="{font_size}" font-weight="700">{html.escape(surname, quote=True)}</text>'
            )
    pieces.append("</g>")
    return "".join(pieces)


def _placeholder(kind):
    ASSETS.mkdir(parents=True, exist_ok=True)
    target = ASSETS / f"{kind}_placeholder.png"
    if not target.exists():
        label = "ЭМБЛЕМА" if kind == "team" else "ФОТО"
        color = "#33465B" if kind == "team" else "#435366"
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256">'
            f'<rect width="256" height="256" rx="128" fill="{color}"/>'
            f'<text x="128" y="140" text-anchor="middle" fill="#F4F6F8" '
            f'font-family="Arial" font-size="24">{label}</text></svg>'
        )
        cairosvg.svg2png(
            bytestring=svg.encode("utf-8"), write_to=str(target),
            output_width=256, output_height=256,
        )
    return target

def render_card(template_name, variables, *, images=None, activity=None, lineup=None, heatmap=None, output_name=None):
    images = images or {}
    relevant_images = {
        "01_match_day.svg": (("team", "home_logo"), ("team", "away_logo")),
        "03_full_time.svg": (("team", "home_logo"), ("team", "away_logo")),
        "02_starting_xi.svg": (("team", "home_logo"),),
        "04_player_performance.svg": (("player", "player"),),
    }.get(template_name, ())
    for kind, key in relevant_images:
        if not images.get(key) or not Path(images[key]).exists():
            images[key] = _placeholder(kind)
    template_path = TEMPLATE_DIR / template_name
    svg = template_path.read_text(encoding="utf-8")
    for key, value in variables.items():
        value_text = str(value or "—")
        placeholder = "{{" + key + "}}"
        if template_name == "02_starting_xi.svg" and key in {"ТУРНИР", "МАТЧ_ДАТА_ВРЕМЯ"}:
            tag_match = next(
                (match for match in re.finditer(r'(<text\b(?=[^>]*data-fit-width="([0-9.]+)")[^>]*>)(.*?)</text>', svg, re.S)
                 if placeholder in match.group(3)),
                None,
            )
            if tag_match:
                fit_width = float(tag_match.group(2))
                units = sum(0.28 if ch in ".,:;•" else 0.30 if ch.isspace() else 0.78 if ch in "мшщжфыюМШЩЖФЫЮ" else 0.63 if ch.isupper() else 0.53 for ch in value_text)
                fitted = max(30, min(42, math.floor(fit_width / max(units, 1))))
                updated = re.sub(r'font-size="[0-9.]+"', f'font-size="{fitted}"', tag_match.group(1), count=1)
                svg = svg[:tag_match.start(1)] + updated + svg[tag_match.end(1):]
        if template_name == "01_match_day.svg" and key == "ПАРА_КОМАНД":
            tag_match = re.search(r'<text\b(?=[^>]*data-pair-line="true")[^>]*>', svg)
            if tag_match:
                units = sum(0.30 if ch.isspace() else 0.78 if ch in "мшщжфыюМШЩЖФЫЮ" else 0.63 if ch.isupper() else 0.53 for ch in value_text)
                fitted = max(36, min(72, math.floor(740 / max(units, 1))))
                updated = re.sub(r'font-size="[0-9.]+"', f'font-size="{fitted}"', tag_match.group(0), count=1)
                svg = svg[:tag_match.start()] + updated + svg[tag_match.end():]
        if key in {"КОМАНДА_ДОМА", "КОМАНДА_ГОСТЕЙ"}:
            fitted_size = max(40, min(72, round(72 * 8 / max(len(value_text), 8))))
            svg = re.sub(
                r'(font-size=")72(" font-weight="800">)' + re.escape(placeholder),
                rf'\g<1>{fitted_size}\g<2>{placeholder}',
                svg,
                count=1,
            )
        elif key == "ПАРА_СЧЁТ":
            fitted_size = max(30, min(54, round(54 * 26 / max(len(value_text), 26))))
            svg = re.sub(
                r'(font-size=")54(" font-weight="800">)' + re.escape(placeholder),
                rf'\g<1>{fitted_size}\g<2>{placeholder}',
                svg,
                count=1,
            )
        elif template_name == "03_full_time.svg" and key == "ИГРОК":
            longest = max((len(line) for line in value_text.splitlines()), default=1)
            fitted_size = max(28, min(42, round(42 * 14 / max(longest, 14))))
            svg = re.sub(
                r'(font-size=")42(" font-weight="600">)' + re.escape(placeholder),
                rf'\g<1>{fitted_size}\g<2>{placeholder}',
                svg,
                count=1,
            )
        elif key == "КОМАНДА":
            fitted_size = max(23, min(34, round(34 * 30 / max(len(value_text), 30))))
            svg = re.sub(
                r'(font-size=")34(" font-weight="700">)' + re.escape(placeholder),
                rf'\g<1>{fitted_size}\g<2>{placeholder}',
                svg,
                count=1,
            )
        if key in {"ПРЕДЫДУЩИЕ_МАТЧИ", "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ"} and "\n" in value_text:
            pattern = re.compile(r"(<text\b[^>]*>)" + re.escape(placeholder) + r"(</text>)")
            match = pattern.search(svg)
            if match:
                opening = match.group(1)
                x_match = re.search(r'\bx="([^"]+)"', opening)
                center_match = re.search(r'data-center-y="([^"]+)"', opening)
                height_match = re.search(r'data-center-height="([^"]+)"', opening)
                center_y = float(center_match.group(1)) if center_match else 700.0
                available_height = float(height_match.group(1)) if height_match else 300.0
                lines = value_text.splitlines()
                if key == "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ":
                    try:
                        injury_count = int(variables.get("ЧИСЛО_ТРАВМ", 0))
                    except (TypeError, ValueError):
                        injury_count = 0
                    scale = 0.70 if injury_count >= 5 else 0.85 if injury_count == 4 else 1.0
                    target_size = round(46 * scale)
                else:
                    target_size = 46
                maximum_gap = int(available_height / max(1, len(lines) - 1))
                line_gap = max(24, min(target_size + 2, maximum_gap))
                body_size = max(24, min(target_size, line_gap - 2))
                heading_size = min(44, body_size + 2)
                first_y = center_y - line_gap * max(0, len(lines) - 1) / 2
                opening = re.sub(r'\by="[^"]+"', f'y="{first_y:g}"', opening, count=1)
                spans = "".join(
                    f'<tspan x="{540 if i < 2 else (112 if line.startswith("  ") else 92)}" '
                    + ('' if i < 2 else 'text-anchor="start" ')
                    + f'dy="{0 if i == 0 else line_gap}"'
                    + (f' font-size="{heading_size}" font-weight="800" fill="#D8B45A"' if i < 2
                       else f' font-size="{body_size}" font-weight="600" fill="#F4F6F8"')
                    + f'>{html.escape(line.strip() if i >= 2 else line, quote=True)}</tspan>'
                    for i, line in enumerate(lines)
                )
                svg = svg[:match.start()] + opening + spans + match.group(2) + svg[match.end():]
                continue
        if "\n" in value_text:
            pattern = re.compile(r"(<text\b[^>]*>)" + re.escape(placeholder) + r"(</text>)")
            match = pattern.search(svg)
            if match:
                opening = match.group(1)
                x_match = re.search(r'\bx="([^"]+)"', opening)
                x = x_match.group(1) if x_match else "92"
                injury_font_size = 46
                if key == "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ":
                    line_count = max(1, len(value_text.splitlines()))
                    line_gap = max(28, min(44, 255 // max(1, line_count - 1)))
                    injury_font_size = max(28, min(46, line_gap + 2))
                else:
                    line_gap = 54 if key == "ГОЛЫ" else 36 if key == "ПОЛОЖЕНИЕ" else 50 if key == "ИГРОК" else 46 if key in {"ПОСЛЕДНИЕ_МАТЧИ_ДОМА", "ПОСЛЕДНИЕ_МАТЧИ_ГОСТЕЙ"} else 30
                spans = "".join(
                    f'<tspan x="{x}" dy="{0 if i == 0 else 18 if key == "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ" and not line else line_gap}"'
                    + (f' font-size="{injury_font_size + 2}" font-weight="800" fill="#D8B45A"'
                       if key == "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ" and line.strip() and not line.startswith(("•", " "))
                       else f' font-size="{injury_font_size}"' if key == "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ" else "")
                    + f'>{html.escape(line, quote=True)}</tspan>'
                    for i, line in enumerate(value_text.splitlines())
                )
                svg = svg[:match.start()] + opening + spans + match.group(2) + svg[match.end():]
                continue
        svg = svg.replace(placeholder, html.escape(value_text, quote=True))
    if template_name == "02_starting_xi.svg":
        svg = svg.replace("<!--LINEUP_PLAYERS-->", _lineup_pitch(lineup))
    svg = re.sub(r"{{[^}]+}}", "—", svg)
    if template_name == "02_starting_xi.svg":
        if images.get("home_logo"):
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 910, 32, 96, 96, 48) + "</svg>")
    elif template_name in {"01_match_day.svg", "03_full_time.svg"}:
        if images.get("home_logo"):
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 100, 220 if template_name == "01_match_day.svg" else 284, 64, 64, 32) + "</svg>")
        if images.get("away_logo"):
            svg = svg.replace("</svg>", _image_tag(images["away_logo"], 916, 220 if template_name == "01_match_day.svg" else 284, 64, 64, 32) + "</svg>")
    else:
        if images.get("home_logo"):
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 875, 345, 64, 64, 32) + "</svg>")
        if images.get("away_logo"):
            svg = svg.replace("</svg>", _image_tag(images["away_logo"], 875, 465, 64, 64, 32) + "</svg>")
    if template_name == "04_player_performance.svg":
        heatmap_svg = _heatmap_visual(heatmap)
        if heatmap_svg:
            svg = svg.replace("<!--PLAYER_HEATMAP-->", heatmap_svg)
            svg = re.sub(r'<text[^>]*>Тепловая карта SofaScore пока недоступна</text>', "", svg)
        else:
            svg = svg.replace("<!--PLAYER_HEATMAP-->", "")
        if images.get("player"):
            svg = svg.replace("</svg>", _image_tag(images["player"], 866, 202, 132, 132, 66) + "</svg>")
    elif images.get("player"):
        svg = svg.replace("</svg>", _image_tag(images["player"], 800, 294, 160, 160, 80) + "</svg>")
    if activity is not None:
        svg = svg.replace("</svg>", _activity_chart(activity) + "</svg>")
    if re.search(r"{{[^}]+}}", svg):
        raise ValueError(f"В SVG остались неподставленные поля: {template_name}")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUTPUT_DIR / (output_name or template_name.replace(".svg", ".png"))
    cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(target), output_width=1080, output_height=1350)
    return validate_png(target)
