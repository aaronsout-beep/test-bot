#!/usr/bin/env python3
"""
build_style_dataset.py

Собирает JSON-датасет для дообучения локальной модели перевода/редактуры
из лога переводов в Google-таблице.

Источник данных — та же таблица, куда bot.py пишет через TRANSLATION_LOG_URL
(см. apps_script.js). Скрипт умеет читать данные двумя способами:

  1. Из локального CSV-файла — выгрузите таблицу через
     Файл → Скачать → Значения, разделённые запятой (.csv)
     и передайте путь через --input.

  2. Напрямую по URL экспорта Google Sheets (если у скрипта есть доступ
     в сеть и таблица доступна по ссылке для чтения) через --url, например:
     https://docs.google.com/spreadsheets/d/<ID>/export?format=csv&gid=<GID>

Что делает:
  - Берёт строки с Status == "ok" и заполненной колонкой Good translation.
  - На вход модели (request) кладёт Original Text.
  - На выход (response) кладёт Good translation как обычную строку:
    готовый русский текст для публикации, без JSON replacements.
  - Отбрасывает дубликаты (request, response).
  - Делит на train/val (--val-ratio, по умолчанию 0.1) и пишет два
    JSON-файла: style_train.json и style_val.json.

Пример запуска:
    python build_style_dataset.py --input translation_log.csv --output-dir dataset

Результат:
    dataset/style_train.json
    dataset/style_val.json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import re
import sys
from pathlib import Path

# ─────────────────────────────────────────────────────────────────────────
# ВАЖНО: этот шаблон должен быть идентичен промпту в edit_style_gemini()
# внутри bot.py. Если промпт в боте меняется — обновите и здесь, иначе
# датасет будет учить модель на промпте, который в проде уже не используется.
# ─────────────────────────────────────────────────────────────────────────
STYLE_PROMPT_TEMPLATE = (
    "Ты аккуратный русскоязычный переводчик и редактор футбольного Telegram-канала.\n"
    "Переведи текст на русский язык и сразу оформи его как готовый пост для Telegram.\n"
    "Исходный текст может быть на английском, испанском, французском, португальском, итальянском или другом языке. Определи язык сам.\n"
    "Текст должен звучать естественно по-русски, но НЕЛЬЗЯ менять смысл.\n\n"
    "Строгие запреты:\n"
    "1) Не добавляй факты, вопросы, ответы, цитаты, имена, клубы, источники и числа.\n"
    "2) Не заменяй имена и термины на другие, но ОБЯЗАТЕЛЬНО адаптируй их по правилам русского языка.\n"
    "3) Сохраняй смысл, порядок абзацев, эмодзи и важные акценты исходного текста.\n"
    "4) Не используй Markdown, ссылки или пояснения.\n"
    "5) Для Telegram-разметки разрешены только HTML-теги <b>, <i>, <blockquote>.\n\n"
    "Обязательно исправляй:\n"
    "- Заглавную букву в начале предложений\n"
    "- Склонение имён после ЛЮБОГО предлога или глагола, а не только в частых случаях "
    "(например: «у», «с», «для», «про», «на», «в», «к», «из-за», «шутка про», «пост про»)\n"
    "- Очевидные грамматические ошибки, даже если они связаны с именами\n"
    "- Пробелы, переносы строк, пунктуацию и капитализацию, чтобы текст был готов к публикации\n"
    "- Если в тексте есть ссылка на аккаунт в формате @account, не переводи имя аккаунта, а замени @ на -, чтобы получилось -account\n\n"
    "Верни только готовый русский текст без комментариев, без JSON и без Markdown.\n\n"
    "ТЕКСТ:\n"
    "__TEXT_PLACEHOLDER__"
)


def render_style_prompt(text: str) -> str:
    """Подставляет исходный текст в шаблон промпта.

    Не используем str.format(): простая замена токена безопаснее для любых
    фигурных скобок, эмодзи и переносов строк во входном тексте.
    """
    return STYLE_PROMPT_TEMPLATE.replace("__TEXT_PLACEHOLDER__", text)

# Соответствие "человеческое имя колонки в таблице" -> "внутренний ключ".
# Сравнение регистронезависимое и с обрезкой пробелов, так что порядок
# колонок в таблице менять можно — главное, чтобы заголовки совпадали
# по смыслу (или добавьте свой вариант в список синонимов ниже).
COLUMN_ALIASES = {
    "status": {"status"},
    "original_text": {"original text", "original_text"},
    "translated_text": {"translated text", "translated_text"},
    "glossary_text": {"glossary text", "glossary_text"},
    "glossary_model": {"glossary_model"},
    "style_text": {"style text", "style_text"},
    "style_model": {"style_model"},
    "raw_style_response": {"raw_style_response", "raw style response"},
    "good_translation": {"good translation", "good_translation"},
    "good_translation_comment": {
        "good translation comment",
        "good_translation_comment",
        "good comment",
    },
    "layout_model": {"layout_model"},
    "result_text": {"result text", "result_text"},
    "post_id": {"post id", "post_id"},
    "url": {"url"},
}


def normalize_header(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def build_column_index(header: list[str]) -> dict[str, int]:
    normalized = [normalize_header(h) for h in header]
    index: dict[str, int] = {}
    for key, aliases in COLUMN_ALIASES.items():
        for i, h in enumerate(normalized):
            if h in aliases:
                index[key] = i
                break
    missing = [key for key in ("status", "original_text", "good_translation") if key not in index]
    if missing:
        print(
            "  ВНИМАНИЕ: в CSV не найдены колонки: "
            + ", ".join(missing)
            + ". Проверьте заголовки листа (см. apps_script.js) — "
            "без них скрипт не сможет надежно собрать датасет для локальной модели.",
            file=sys.stderr,
        )
    return index


def read_rows(text: str) -> list[dict]:
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        return []
    header = rows[0]
    col = build_column_index(header)

    def get(row: list[str], key: str) -> str:
        i = col.get(key)
        if i is None or i >= len(row):
            return ""
        return (row[i] or "").strip()

    parsed = []
    for row in rows[1:]:
        if not row or all(not c.strip() for c in row):
            continue
        parsed.append(
            {
                "status": get(row, "status"),
                "original_text": get(row, "original_text"),
                "translated_text": get(row, "translated_text"),
                "glossary_text": get(row, "glossary_text"),
                "glossary_model": get(row, "glossary_model"),
                "style_text": get(row, "style_text"),
                "style_model": get(row, "style_model"),
                "raw_style_response": get(row, "raw_style_response"),
                "good_translation": get(row, "good_translation"),
                "good_translation_comment": get(row, "good_translation_comment"),
                "layout_model": get(row, "layout_model"),
                "result_text": get(row, "result_text"),
                "post_id": get(row, "post_id"),
                "url": get(row, "url"),
            }
        )
    return parsed


def make_example(row: dict, input_text: str, response_text: str, source: str) -> dict:
    return {
        "request": [{"role": "user", "text": render_style_prompt(input_text)}],
        "response": response_text.strip(),
        "_post_id": row.get("post_id", ""),
        "_url": row.get("url", ""),
        "_source": source,
        "_good_translation_comment": row.get("good_translation_comment", ""),
    }


def build_examples(rows: list[dict]) -> tuple[list[dict], dict]:
    positive: list[dict] = []
    stats = {
        "total_rows": len(rows),
        "skipped_not_ok": 0,
        "skipped_no_input_text": 0,
        "skipped_no_good_translation": 0,
        "positive_good_translation": 0,
        "duplicates_removed": 0,
    }

    seen: set[tuple[str, str]] = set()

    for row in rows:
        status = (row["status"] or "").strip().lower()
        if status and status != "ok":
            stats["skipped_not_ok"] += 1
            continue

        # Вход модели: именно Original Text. Так локальная модель учится полному
        # пути "исходный пост -> готовый русский текст", а не редактированию
        # промежуточного машинного перевода.
        input_text = row["original_text"]
        if not input_text or len(input_text) < 3:
            stats["skipped_no_input_text"] += 1
            continue

        good_translation = (row.get("good_translation") or "").strip()
        if not good_translation:
            stats["skipped_no_good_translation"] += 1
            continue

        key = (input_text, good_translation)
        if key in seen:
            stats["duplicates_removed"] += 1
            continue
        seen.add(key)
        positive.append(make_example(row, input_text, good_translation, source="good_translation"))
        stats["positive_good_translation"] += 1

    examples = positive
    random.shuffle(examples)
    return examples, stats


def write_json_dataset(examples: list[dict], path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        rows = [{"request": ex["request"], "response": ex["response"]} for ex in examples]
        json.dump(rows, f, ensure_ascii=False, indent=2)
        f.write("\n")


def warn_about_legacy_jsonl_files(output_dir: Path) -> None:
    legacy_paths = [
        output_dir / "style_train.jsonl",
        output_dir / "style_val.jsonl",
    ]
    existing = [path for path in legacy_paths if path.exists()]
    if not existing:
        return

    print(
        "\nВНИМАНИЕ: в папке результата остались старые JSONL-файлы. "
        "Скрипт их больше не обновляет; для нового обучения используйте .json:",
        file=sys.stderr,
    )
    for path in existing:
        print(f"  {path}", file=sys.stderr)


def write_report_csv(examples: list[dict], path: Path) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "source",
                "post_id",
                "url",
                "good_translation_comment",
                "response",
            ],
        )
        writer.writeheader()
        for ex in examples:
            writer.writerow(
                {
                    "source": ex.get("_source", ""),
                    "post_id": ex.get("_post_id", ""),
                    "url": ex.get("_url", ""),
                    "good_translation_comment": ex.get("_good_translation_comment", ""),
                    "response": ex.get("response", ""),
                }
            )


def load_csv_text(input_path: str = "", url: str = "") -> str:
    if url:
        try:
            import requests
        except ImportError:
            raise RuntimeError("Для --url нужен пакет requests: pip install requests")
        print(f"Скачиваю CSV из {url} ...")
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        return resp.content.decode("utf-8-sig")

    path = Path(input_path)
    if not path.exists():
        raise FileNotFoundError(f"Файл не найден: {path}")
    return path.read_text(encoding="utf-8-sig")


def build_dataset_files(
    input_path: str = "",
    url: str = "",
    output_dir: str = "dataset",
    val_ratio: float = 0.1,
    seed: int = 42,
) -> dict:
    random.seed(seed)
    text = load_csv_text(input_path=input_path, url=url)

    rows = read_rows(text)
    print(f"Прочитано строк (без заголовка): {len(rows)}")

    examples, stats = build_examples(rows)

    print("\n== Статистика сборки ==")
    for key, value in stats.items():
        print(f"  {key}: {value}")
    print(f"  Итого примеров в датасете: {len(examples)}")

    if not examples:
        raise RuntimeError(
            "Примеров не найдено. Проверьте, что в таблице есть колонка "
            "Good translation и в ней заполнены хорошие ручные варианты."
        )

    val_size = max(1, int(len(examples) * val_ratio)) if len(examples) >= 10 else 0
    val_examples = examples[:val_size]
    train_examples = examples[val_size:]

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    train_path = out_dir / "style_train.json"
    val_path = out_dir / "style_val.json"
    report_path = out_dir / "style_dataset_report.csv"

    write_json_dataset(train_examples, train_path)
    if val_examples:
        write_json_dataset(val_examples, val_path)
    write_report_csv(examples, report_path)
    warn_about_legacy_jsonl_files(out_dir)

    print(f"\nГотово:")
    print(f"  {train_path}  ({len(train_examples)} примеров)")
    if val_examples:
        print(f"  {val_path}  ({len(val_examples)} примеров)")
    else:
        print("  Валидационный файл не создан — примеров меньше 10, весь датасет пошёл в train.")
    print(f"  {report_path}  (отчёт по строкам)")

    if len(train_examples) < 300:
        print(
            "\nВНИМАНИЕ: в train меньше 300 примеров — для устойчивого дообучения "
            "этого может быть мало. Дайте боту поработать дольше и повторите сборку "
            "позже, когда в таблице накопится больше заполненных Good translation.",
            file=sys.stderr,
        )

    return {
        "rows": len(rows),
        "examples": len(examples),
        "train_examples": len(train_examples),
        "val_examples": len(val_examples),
        "train_path": str(train_path),
        "val_path": str(val_path) if val_examples else "",
        "report_path": str(report_path),
        "stats": stats,
    }


def run_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext

    root = tk.Tk()
    root.title("Сборка JSON-датасета для локальной модели")
    root.geometry("760x560")

    input_var = tk.StringVar()
    url_var = tk.StringVar()
    output_var = tk.StringVar(value=str(Path.cwd() / "dataset"))
    val_ratio_var = tk.StringVar(value="0.1")
    def choose_input():
        path = filedialog.askopenfilename(
            title="Выберите CSV с логами",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if path:
            input_var.set(path)

    def choose_output():
        path = filedialog.askdirectory(title="Выберите папку для датасета")
        if path:
            output_var.set(path)

    def log(message: str):
        output_box.insert(tk.END, message + "\n")
        output_box.see(tk.END)
        root.update_idletasks()

    def run():
        output_box.delete("1.0", tk.END)
        try:
            if not input_var.get().strip() and not url_var.get().strip():
                messagebox.showerror("Нет источника", "Выберите CSV-файл или вставьте URL CSV-экспорта.")
                return
            if not output_var.get().strip():
                messagebox.showerror("Нет папки", "Выберите папку, куда сохранить датасет.")
                return

            log("Собираю датасет...")
            result = build_dataset_files(
                input_path=input_var.get().strip(),
                url=url_var.get().strip(),
                output_dir=output_var.get().strip(),
                val_ratio=float(val_ratio_var.get().strip() or "0.1"),
            )
            log("")
            log("Готово.")
            log(f"Train: {result['train_path']}")
            if result["val_path"]:
                log(f"Validation: {result['val_path']}")
            log(f"Отчёт: {result['report_path']}")
            log(f"Примеров всего: {result['examples']}")
            messagebox.showinfo("Готово", "Датасет собран. Пути к файлам показаны в окне.")
        except Exception as e:
            log(f"ОШИБКА: {e}")
            messagebox.showerror("Ошибка", str(e))

    pad = {"padx": 10, "pady": 5}

    tk.Label(root, text="CSV-файл с логами из Google Sheets").grid(row=0, column=0, sticky="w", **pad)
    tk.Entry(root, textvariable=input_var, width=78).grid(row=1, column=0, sticky="we", **pad)
    tk.Button(root, text="Выбрать CSV", command=choose_input).grid(row=1, column=1, sticky="we", **pad)

    tk.Label(root, text="Или URL CSV-экспорта Google Sheets").grid(row=2, column=0, sticky="w", **pad)
    tk.Entry(root, textvariable=url_var, width=78).grid(row=3, column=0, columnspan=2, sticky="we", **pad)

    tk.Label(root, text="Папка результата").grid(row=4, column=0, sticky="w", **pad)
    tk.Entry(root, textvariable=output_var, width=78).grid(row=5, column=0, sticky="we", **pad)
    tk.Button(root, text="Выбрать папку", command=choose_output).grid(row=5, column=1, sticky="we", **pad)

    tk.Label(root, text="Доля validation").grid(row=6, column=0, sticky="w", **pad)
    tk.Entry(root, textvariable=val_ratio_var, width=12).grid(row=6, column=1, sticky="w", **pad)

    tk.Button(root, text="Собрать датасет", command=run, height=2).grid(row=7, column=0, columnspan=2, sticky="we", **pad)

    output_box = scrolledtext.ScrolledText(root, height=14)
    output_box.grid(row=8, column=0, columnspan=2, sticky="nsew", **pad)

    root.columnconfigure(0, weight=1)
    root.rowconfigure(8, weight=1)
    root.mainloop()


def main() -> None:
    if len(sys.argv) == 1:
        run_gui()
        return

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gui", action="store_true", help="Открыть окно для запуска без командной строки")
    parser.add_argument("--input", type=str, help="Путь к локальному CSV-экспорту таблицы")
    parser.add_argument("--url", type=str, help="URL экспорта Google Sheets в CSV (нужен requests и доступ в сеть)")
    parser.add_argument("--output-dir", type=str, default="dataset", help="Куда писать train/val json")
    parser.add_argument("--val-ratio", type=float, default=0.1, help="Доля валидационной выборки (0..1)")
    parser.add_argument("--seed", type=int, default=42, help="Seed для случайного разбиения/сэмплинга")
    args = parser.parse_args()

    if args.gui:
        run_gui()
        return

    if not args.input and not args.url:
        parser.error("Укажите --input <файл.csv>, --url <ссылка на CSV-экспорт> или --gui")

    build_dataset_files(
        input_path=args.input or "",
        url=args.url or "",
        output_dir=args.output_dir,
        val_ratio=args.val_ratio,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
