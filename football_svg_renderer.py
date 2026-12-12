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

def render_card(template_name, variables, *, images=None, activity=None, lineup=None, output_name=None):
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
            fitted_size = max(22, min(36, round(36 * 30 / max(len(value_text), 30))))
            svg = re.sub(
                r'(font-size=")36(" font-weight="800">)' + re.escape(placeholder),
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
                    line_gap = 46 if key in {"ПОСЛЕДНИЕ_МАТЧИ_ДОМА", "ПОСЛЕДНИЕ_МАТЧИ_ГОСТЕЙ"} else 22 if key in {"АВТОРЫ_ГОЛОВ_И_АССИСТЫ", "ЖЁЛТЫЕ_И_КРАСНЫЕ"} else 30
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
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 100, 220 if template_name == "01_match_day.svg" else 316, 64, 64, 32) + "</svg>")
        if images.get("away_logo"):
            svg = svg.replace("</svg>", _image_tag(images["away_logo"], 916, 220 if template_name == "01_match_day.svg" else 316, 64, 64, 32) + "</svg>")
    else:
        if images.get("home_logo"):
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 875, 345, 64, 64, 32) + "</svg>")
        if images.get("away_logo"):
            svg = svg.replace("</svg>", _image_tag(images["away_logo"], 875, 465, 64, 64, 32) + "</svg>")
    if images.get("player"):
        svg = svg.replace("</svg>", _image_tag(images["player"], 800, 294, 160, 160, 80) + "</svg>")
    if activity is not None:
        svg = svg.replace("</svg>", _activity_chart(activity) + "</svg>")
    if re.search(r"{{[^}]+}}", svg):
        raise ValueError(f"В SVG остались неподставленные поля: {template_name}")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUTPUT_DIR / (output_name or template_name.replace(".svg", ".png"))
    cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(target), output_width=1080, output_height=1350)
    return validate_png(target)
