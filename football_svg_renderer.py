from __future__ import annotations

import base64
import html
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

def render_card(template_name, variables, *, images=None, activity=None, output_name=None):
    images = images or {}
    relevant_images = {
        "01_match_day.svg": (("team", "home_logo"), ("team", "away_logo")),
        "02_starting_xi.svg": (("team", "lineup_home"),),
        "03_full_time.svg": (("team", "home_logo"), ("team", "away_logo")),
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
        if key in {"ПАРА_КОМАНД", "ПАРА_СЧЁТ"}:
            fitted_size = max(22, min(36, round(36 * 30 / max(len(value_text), 30))))
            svg = re.sub(
                r'(font-size=")36(" font-weight="800">)' + re.escape(placeholder),
                rf'\g<1>{fitted_size}\g<2>{placeholder}',
                svg,
                count=1,
            )
        if "\n" in value_text:
            pattern = re.compile(r"(<text\b[^>]*>)" + re.escape(placeholder) + r"(</text>)")
            match = pattern.search(svg)
            if match:
                opening = match.group(1)
                x_match = re.search(r'\bx="([^"]+)"', opening)
                x = x_match.group(1) if x_match else "92"
                line_gap = 26 if key == "ПОСЛЕДНИЕ_3_МАТЧА" else 25 if key == "ТРАВМЫ_И_ДИСКВАЛИФИКАЦИИ" else 22 if key in {"АВТОРЫ_ГОЛОВ_И_АССИСТЫ", "ЖЁЛТЫЕ_И_КРАСНЫЕ"} else 30
                spans = "".join(
                    f'<tspan x="{x}" dy="{0 if i == 0 else line_gap}">{html.escape(line, quote=True)}</tspan>'
                    for i, line in enumerate(value_text.splitlines())
                )
                svg = svg[:match.start()] + opening + spans + match.group(2) + svg[match.end():]
                continue
        svg = svg.replace(placeholder, html.escape(value_text, quote=True))
    svg = re.sub(r"{{[^}]+}}", "—", svg)
    if template_name in {"01_match_day.svg", "03_full_time.svg"}:
        if images.get("home_logo"):
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 100, 316, 64, 64, 32) + "</svg>")
        if images.get("away_logo"):
            svg = svg.replace("</svg>", _image_tag(images["away_logo"], 916, 316, 64, 64, 32) + "</svg>")
    else:
        if images.get("home_logo"):
            svg = svg.replace("</svg>", _image_tag(images["home_logo"], 875, 345, 64, 64, 32) + "</svg>")
        if images.get("away_logo"):
            svg = svg.replace("</svg>", _image_tag(images["away_logo"], 875, 465, 64, 64, 32) + "</svg>")
    if images.get("player"):
        svg = svg.replace("</svg>", _image_tag(images["player"], 800, 294, 160, 160, 80) + "</svg>")
    if images.get("lineup_home"):
        svg = svg.replace("</svg>", _image_tag(images["lineup_home"], 895, 435, 80, 80, 40) + "</svg>")
    if activity is not None:
        svg = svg.replace("</svg>", _activity_chart(activity) + "</svg>")
    if re.search(r"{{[^}]+}}", svg):
        raise ValueError(f"В SVG остались неподставленные поля: {template_name}")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUTPUT_DIR / (output_name or template_name.replace(".svg", ".png"))
    cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(target), output_width=1080, output_height=1350)
    return validate_png(target)
