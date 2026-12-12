"""
glossary.py — Словарь терминов и имён для редактуры.

Структура каждой записи:
    "bad": исходное (неправильное) написание, обычно в именительном падеже
    "good": правильное написание, обычно в именительном падеже
    "comment": необязательное пояснение
    "already_inflected" (опционально, bool): True, если "bad"/"good" — уже
        готовая падежная пара (не именительный), например
        "Ламина Ямала" → "Ламина Ямаля" (родительный) или
        "Нико Пазу" → "Нико Пасу" (дательный). Такие записи нужны, когда
        типичная ошибка модели/переводчика воспроизводится именно в
        косвенном падеже, а не в именительном.
        apply_case_aware_glossary_replacements() (bot.py) при этом флаге
        подставляет "good" как есть, БЕЗ повторного склонения последнего
        слова — иначе получится двойное склонение (например
        "Ямаля" → "Ямали", если попытаться просклонять уже готовый
        родительный падеж ещё раз).

ИИ получает этот список и сам склоняет «good»-форму по контексту предложения
(для записей без already_inflected — там "good" уже сам является нужной
формой и подстановка идёт буквально).
"""

import re
import unicodedata

GLOSSARY: list[dict] = [
    # ── Имена и фамилии ──────────────────────────────────────────────────────
    {
        "bad": "Ламин Ямал",
        "good": "Ламин Ямаль",
        "comment": "Испанский футболист Барселоны",
    },
    {
        "bad": "Исмаил Йыск",
        "good": "Исмаил Юксек",
        "comment": " ",
    },
    {
        "bad": "Дин Хуйсен",
        "good": "Дин Хаусен",
        "comment": " ",
    },
    {
        "bad": "Дин Хюйсен",
        "good": "Дин Хаусен",
        "comment": " ",
    },
    {
        "bad": "Хуйсен",
        "good": "Хаусен",
        "comment": " ",
    },
    {
        "bad": "Йыск",
        "good": "Юксек",
        "comment": " ",
    },
    {
        "bad": "Ахраф Хакими",
        "good": "Ашраф Хакими",
        "comment": " ",
    },
    {
        "bad": "Ламина Ямала",
        "good": "Ламина Ямаля",
        "comment": "Испанский футболист Барселоны, родительный",
        "already_inflected": True,
    },
    {
        "bad": "Ламине",
        "good": "Ламин",
        "comment": " ",
    },
    {
        "bad": "Ламину Ямалу",
        "good": "Ламину Ямалю",
        "comment": "Испанский футболист Барселоны, дательный",
        "already_inflected": True,
    },
    {
        "bad": "Ламином Ямалом",
        "good": "Ламином Ямалем",
        "comment": "Испанский футболист Барселоны, творительный",
        "already_inflected": True,
    },
    {
        "bad": "Нико Паз",
        "good": "Нико Пас",
        "comment": "Аргентинский футболист Комо",
    },
    {
        "bad": "Нико Паза",
        "good": "Нико Паса",
        "comment": "Аргентинский футболист Комо, родительный",
        "already_inflected": True,
    },
    {
        "bad": "Нико Пазу",
        "good": "Нико Пасу",
        "comment": "Аргентинский футболист Комо, дательный",
        "already_inflected": True,
    },
    {
        "bad": "Нико Пазом",
        "good": "Нико Пасом",
        "comment": "Аргентинский футболист Комо, творительный",
        "already_inflected": True,
    },
    {
        "bad": "Лиссандро Мартинес",
        "good": "Лисандро Мартинес",
        "comment": "Аргентинский защитник Манчестер Юнайтед",
    },
    {
        "bad": "Джуд Беллингхэм",
        "good": "Джуд Беллингем",
        "comment": "Не верно",
    },
    {
        "bad": "Виниций",
        "good": "Винисиус",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Виниций Жуниор",
        "good": "Винисиус Жуниор",
        "comment": "",
    },
    {
        "bad": "Маркус Рашфорд",
        "good": "Маркус Рэшфорд",
        "comment": "Английский форвард",
    },
    {
        "bad": "Рашфорд",
        "good": "Рэшфорд",
        "comment": "",
    },
    {
        "bad": "Беллингхэм",
        "good": "Беллингем",
        "comment": "",
    },
    {
        "bad": "Арда Гулер",
        "good": "Арда Гюлер",
        "comment": "",
    },
    {
        "bad": "Гулер",
        "good": "Гюлер",
        "comment": "",
    },
    {
        "bad": "Кан Узун",
        "good": "Джан Узун",
        "comment": "",
    },
    {
        "bad": "Винисиус-младший",
        "good": "Винисиус Жуниор",
        "comment": "",
    },
    {
        "bad": "Ло Сельсо",
        "good": "Ло Чельсо",
        "comment": "",
    },
    {
        "bad": "Марк Бернал",
        "good": "Марк Берналь",
        "comment": "",
    },
    {
        "bad": "Жильберто Мора",
        "good": "Гильберто Мора",
        "comment": "",
    },
    {
        "bad": "Криштиану Роналду-младший",
        "good": "Криш младший",
        "comment": "",
    },
    {
        "bad": "Гектор Форт",
        "good": "Эктор Форт",
        "comment": "",
    },
    {
        "bad": "Хектор Форт",
        "good": "Эктор Форт",
        "comment": "",
    },
    {
        "bad": "Kendry Páez",
        "good": "Кендри Паэс",
        "comment": "Эквадорский футболист",
    },
    {
        "bad": "Kendry Paez",
        "good": "Кендри Паэс",
        "comment": "Эквадорский футболист",
    },
    {
        "bad": "Кендри Паес",
        "good": "Кендри Паэс",
        "comment": "Эквадорский футболист",
    },
    {
        "bad": "Кендри Паэз",
        "good": "Кендри Паэс",
        "comment": "Эквадорский футболист",
    },
    {
        "bad": "Кендри Кавиедес",
        "good": "Кендри Паэс",
        "comment": "Ошибка автоперевода в постах про Кендри Паэса",
    },
    {
        "bad": "Кендри Кавидес",
        "good": "Кендри Паэс",
        "comment": "Ошибка автоперевода в постах про Кендри Паэса",
    },
    {
        "bad": "Паес",
        "good": "Паэс",
        "comment": "Фамилия Kendry Páez",
    },
    {
        "bad": "Паэз",
        "good": "Паэс",
        "comment": "Фамилия Kendry Páez",
    },
    {
        "bad": "йилдиз",
        "good": "Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Гильермо Мора",
        "good": "Гильберто Мора",
        "comment": "",
    },
    {
        "bad": "Жилберту Мора",
        "good": "Гильберто Мора",
        "comment": "",
    },
    {
        "bad": "Гильерто Мора",
        "good": "Гильберто Мора",
        "comment": " ",
    },
    {
        "bad": "Жильберту Мора",
        "good": "Гильберто Мора",
        "comment": " ",
    },
    {
        "bad": "Энрик",
        "good": "Эндрик",
        "comment": " ",
    },
    {
        "bad": "Хуан Гарсия",
        "good": "Жоан Гарсия",
        "comment": " ",
    },
    {
        "bad": "Аьмерик Лапорт",
        "good": "Аймерик Ляпорт:",
        "comment": " ",
    },
    {
        "bad": "Айmeric Ляпорт",
        "good": "Аймерик Ляпорт:",
        "comment": " ",
    },
    {
        "bad": "Дезье Дуэ",
        "good": "Дезире Дуэ",
        "comment": " ",
    },
    {
        "bad": "Пао Кубарси",
        "good": "Пау Кубарси",
        "comment": " ",
    },
    {
        "bad": "Жуан Канселу",
        "good": "Жоао Канселу",
        "comment": " ",
    },
    {
        "bad": "Дезире Доэ",
        "good": "Дезире Дуэ",
        "comment": " ",
    },
    {
        "bad": "Паu Кубарсí",
        "good": "Пау Кубарси",
        "comment": " ",
    },
    {
        "bad": "Лалинья Ямаль",
        "good": "Ламин Ямаль",
        "comment": " ",
    },
    {
        "bad": "Марч Берналь",
        "good": "Марк Берналь",
        "comment": " ",
    },
    {
        "bad": "Макс Доумен",
        "good": "Макс Дауман",
        "comment": " ",
    },
    {
        "bad": "Вини Жинью",
        "good": "Вини Жуниор",
        "comment": " ",
    },
    {
        "bad": "Мунір Насрауи",
        "good": "Мунир Насрауи",
        "comment": " ",
    },
    {
        "bad": "Ламинэ Ямаля",
        "good": "Ламина Ямаля",
        "comment": "Родительный падеж (опечатка «Ламинэ» вместо «Ламина»)",
        "already_inflected": True,
    },
    {
        "bad": "Дензел Дамфрис",
        "good": "Дензел Дюмфрис",
        "comment": " ",
    },
    {
        "bad": "Дензел Дамфрис",
        "good": "Дензел Дюмфрис",
        "comment": " ",
    },
    {
        "bad": "Хенс Флик",
        "good": "Ханси Флик",
        "comment": " ",
    },
    {
        "bad": "Хуилье Фернандес",
        "good": "Гиль Фернандес",
        "comment": " ",
    },
    {
        "bad": "Эктор Форд",
        "good": "Эктор Форт",
        "comment": " ",
    },
    {
        "bad": "Хектор Форд",
        "good": "Эктор Форт",
        "comment": " ",
    },
    {
        "bad": "Хектор",
        "good": "Эктор",
        "comment": " ",
    },
    {
        "bad": "Алехо Бэена",
        "good": "Алекс Баэна",
        "comment": " ",
    },
    {
        "bad": "Эштеван",
        "good": "Эстевао",
        "comment": " ",
    },
    {
        "bad": "Эштевао",
        "good": "Эстевао",
        "comment": " ",
    },
    {
        "bad": "Хилье Фернандес",
        "good": "Гиль Фернандес",
        "comment": " ",
    },
    {
        "bad": "Дезире Дюэ",
        "good": "Дезире Дуэ",
        "comment": " ",
    },
    {
        "bad": "Ялдыз",
        "good": "Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Хуан Лапорта",
        "good": "Жоан Лапорта",
        "comment": " ",
    },
    {
        "bad": "Дезире Доэ",
        "good": "Дезире Дуэ",
        "comment": " ",
    },
    {
        "bad": "Зекй Челик",
        "good": "Зеки Челик",
        "comment": " ",
    },
    {
        "bad": "Конде",
        "good": "Кюнде",
        "comment": " ",
    },
    {
        "bad": "Хектор Форр",
        "good": "Эктор Форт",
        "comment": " ",
    },
    {
        "bad": "Эктор Фор",
        "good": "Эктор Форт",
        "comment": " ",
    },
    {
        "bad": "анселотти",
        "good": "Анчелотти",
        "comment": " ",
    },
    {
        "bad": "Кенане Ылдызы",
        "good": "Кенан Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Нико Пац",
        "good": "Нико Пас",
        "comment": " ",
    },
    {
        "bad": "Мастандуоно",
        "good": "Мастантуоно",
        "comment": " ",
    },
    {
        "bad": "Ылдыз",
        "good": "Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Илдыза",
        "good": "Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Каминга",
        "good": "Камавинга",
        "comment": " ",
    },
    {
        "bad": "Георгина",
        "good": "Джорджина",
        "comment": " ",
    },

    # ── Имена (перенесено из CANONICAL_NAMES, маскирование убрано) ──────────
    #
    # Раньше эти написания защищались отдельной маской (@@NM<n>@@,
    # _mask_canonical_names()/_unmask_canonical_names() в bot.py) — текст
    # перед отправкой в переводчик прятал исходное слово, чтобы модель не
    # перевела его дословно как словарное слово исходного языка (например
    # турецкое "Güler" — "смеётся"). Побочный эффект маски: подставленное
    # русское имя приходилось СНОВА склонять отдельной эвристикой/AI-шагом
    # (см. bot.py, ранее fix_name_cases_ai), потому что после маски модель
    # теряла грамматическую связь имени с остальным предложением.
    #
    # Теперь вместо маски модель сама видит и переводит, и сама склоняет имя
    # по контексту — как и любое другое слово. Эти записи — safety-net на
    # случай, если модель всё же скопирует исходное (латинское) написание
    # как есть или ошибётся в транслитерации: apply_literal_glossary_replacements()
    # (bot.py) заменит его на верную русскую форму уже ПОСЛЕ перевода, с
    # сохранением падежа встретившейся словоформы (как и для остальных
    # записей GLOSSARY выше).
    {
        "bad": "Vinicius Junior",
        "good": "Винисиус Жуниор",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinícius Júnior",
        "good": "Винисиус Жуниор",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinicius Jr",
        "good": "Винисиус Жуниор",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinícius Jr",
        "good": "Винисиус Жуниор",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinì Jr",
        "good": "Винисиус Жуниор",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vini Jr",
        "good": "Винисиус Жуниор",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinicius",
        "good": "Винисиус",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinícius",
        "good": "Винисиус",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vinì",
        "good": "Винисиус",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Vini",
        "good": "Винисиус",
        "comment": "Бразильский вингер Реал Мадрид",
    },
    {
        "bad": "Arda Güler",
        "good": "Арда Гюлер",
        "comment": "Турецкий полузащитник Реал Мадрид",
    },
    {
        "bad": "Arda Guler",
        "good": "Арда Гюлер",
        "comment": "Турецкий полузащитник Реал Мадрид",
    },
    {
        "bad": "Brahim Díaz",
        "good": "Браим Диас",
        "comment": " ",
    },
    {
        "bad": "Brahim Diaz",
        "good": "Браим Диас",
        "comment": " ",
    },
    {
        "bad": "Lamine Yamal",
        "good": "Ламин Ямаль",
        "comment": "Испанский футболист Барселоны",
    },
    {
        "bad": "Lamine",
        "good": "Ламин",
        "comment": "Испанский футболист Барселоны",
    },
    {
        "bad": "Franco Mastantuono",
        "good": "Франко Мастантуоно",
        "comment": " ",
    },
    {
        "bad": "Mastantuono",
        "good": "Мастантуоно",
        "comment": " ",
    },
    {
        "bad": "Pau Cubarsí",
        "good": "Пау Кубарси",
        "comment": " ",
    },
    {
        "bad": "Pau",
        "good": "Пау",
        "comment": "Пау Кубарси",
    },
    {
        "bad": "Fabrizio",
        "good": "Фабрицио",
        "comment": "Фабрицио Романо, инсайдер трансферного рынка",
    },
    {
        "bad": "Yan Diomande",
        "good": "Ян Диоманде",
        "comment": " ",
    },
    {
        "bad": "Julián Alvarez",
        "good": "Хулиан Альварес",
        "comment": " ",
    },
    {
        "bad": "Hector Fort",
        "good": "Эктор Форт",
        "comment": " ",
    },
    {
        "bad": "Héctor Fort",
        "good": "Эктор Форт",
        "comment": " ",
    },
    {
        "bad": "Dean Huijsen",
        "good": "Дин Хаусен",
        "comment": " ",
    },
    {
        "bad": "Kenan Yıldız",
        "good": "Кенан Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Kenan Yildiz",
        "good": "Кенан Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Yıldız",
        "good": "Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Yildiz",
        "good": "Йылдыз",
        "comment": " ",
    },
    {
        "bad": "Guille Fernández",
        "good": "Гиль Фернандес",
        "comment": " ",
    },
    {
        "bad": "Guille Fernandez",
        "good": "Гиль Фернандес",
        "comment": " ",
    },
    {
        "bad": "Marc Bernal",
        "good": "Марк Берналь",
        "comment": " ",
    },
    {
        "bad": "Endrick",
        "good": "Эндрик",
        "comment": " ",
    },
    {
        "bad": "Joan García",
        "good": "Жоан Гарсия",
        "comment": " ",
    },
    {
        "bad": "Gilberto Mora",
        "good": "Гильберто Мора",
        "comment": " ",
    },
    {
        "bad": "Xavi Espart",
        "good": "Хави Эспарт",
        "comment": " ",
    },
    {
        "bad": "Estevao Willian",
        "good": "Эстевао Виллиан",
        "comment": " ",
    },
    {
        "bad": "Estevao",
        "good": "Эстевао",
        "comment": " ",
    },
    {
        "bad": "txuri urdin",
        "good": "Реал Сосьедад",
        "comment": "Баскский неофициальный клич/прозвище клуба",
    },
    {
        "bad": "txuri-urdin",
        "good": "Реал Сосьедад",
        "comment": "Баскский неофициальный клич/прозвище клуба",
    },

    # ── Названия клубов и турниров ───────────────────────────────────────────
    {
        "bad": "Лига Чемпионов",
        "good": "Лига чемпионов",
        "comment": "Второе слово со строчной",
    },
    {
        "bad": "Лига чемпионов уефа",
        "good": "Лига чемпионов",
        "comment": "Второе слово со строчной",
    },

    # ── Тактические и спортивные термины ────────────────────────────────────
    {
        "bad": "Последняя треть поля",
        "good": "Финальная треть поля",
        "comment": "Устойчивое тактическое выражение",
    },
    {
        "bad": "последняя треть",
        "good": "финальная треть",
        "comment": "",
    },
    {
        "bad": "атакующая треть поля",
        "good": "финальная треть поля",
        "comment": "",
    },
    {
        "bad": "стартовый 11",
        "good": "стартовый состав",
        "comment": "",
    },
    {
        "bad": "овертайм",
        "good": "дополнительное время",
        "comment": "Предпочтительная форма; «овертайм» допустим в разговорном контексте",
    },
    {
        "bad": "задняя линия",
        "good": "линия обороны",
        "comment": "Предпочтительная форма; «овертайм» допустим в разговорном контексте",
    },
    # ── Медиа и публикации ───────────────────────────────────────────────────
    
]


# ── Защищённые имена для Yandex Translate (glossaryConfig) ──────────────────
#
# Отдельный список — НЕ для edit_gemini()/AI-редактуры (там работает GLOSSARY
# выше), а для передачи в glossaryConfig при вызове Yandex Translate API
# (translate_yandex_translate_api() в bot.py). Здесь source — форма ИЗ
# ИСХОДНОГО (нерусского) текста, а не опечатка в уже переведённом русском.
#
# Задача: не дать Yandex Translate перевести имя дословно как словарное слово
# исходного языка. Пример: турецкая фамилия "Güler" переводится как "смеётся"
# (дословно), "Yıldız" — как "звезда". NMT не распознаёт такие слова как
# фамилии без подсказки.
#
# ВАЖНО: это только "мягкая" подсказка конкретно для glossaryConfig Yandex
# Translate (exact:false, не гарантирует полную замену на короткой
# малоконтекстной строке). Раньше эти же имена ДОПОЛНИТЕЛЬНО защищались через
# отдельную жёсткую маску текста (@@NM<n>@@) перед отправкой в ЛЮБОЙ
# переводчик — но у неё была своя цена: подставленное русское имя теряло
# грамматическую связь с предложением и требовало отдельной эвристики/AI-шага
# для повторного склонения. Маска убрана: модель сама переводит и сама
# склоняет имя по контексту, как и любое другое слово, а все эти имена
# продублированы в GLOSSARY выше как safety-net на случай, если модель всё же
# скопирует исходное написание как есть или ошибётся в транслитерации —
# apply_literal_glossary_replacements() (bot.py) поправит это уже ПОСЛЕ
# перевода, с сохранением падежа встретившейся словоформы.
#
# Кандидаты для добавления сюда — любое имя, которое:
#   1) совпадает со словарным словом исходного языка (тур./исп./порт. и т.д.), И
#   2) регулярно встречается в постах бота (обычно — герой бота и часто
#      упоминаемые вместе с ним игроки).
#
# Структура записи:
#   "source": список вариантов написания в исходном тексте (с учётом того, как
#             реально пишут в твитах/подписях — с диакритикой и без)
#   "ru":     правильная форма в именительном падеже (Yandex Translate вставит
#             её как есть, БЕЗ склонения — за падежи по-прежнему отвечает
#             edit_style_gemini() после перевода)
#   "exact":  False — разрешить Yandex Translate матчить словоформы source
#             (не только точное написание)
CANONICAL_NAMES: list[dict] = [
    {
        "source": [
            "Vinicius Junior", "Vinícius Júnior",
            "Vinicius Jr", "Vinícius Jr", "Vinì Jr", "Vini Jr",
            "Vinicius", "Vinícius", "Vinì", "Vini",
        ],
        "ru": "Винисиус Жуниор",
        "exact": False,
        "comment": "Бразильский футболист Реала. В твитах/подписях часто пишут "
                   "без диакритики или с ошибочным «Vinì» (грав) вместо «Vinícius» "
                   "(акут) — без этих вариантов в source AI-переводчик не узнаёт "
                   "имя и придумывает похожий по звучанию топоним вместо перевода",
    },
    {
        "source": ["Arda Güler", "Arda Guler"],
        "ru": "Арда Гюлер",
        "exact": False,
        "comment": "Güler дословно переводится с турецкого как «смеётся» — без "
                   "этой записи Yandex Translate путает фамилию со словом",
    },
    {
        "source": ["Brahim Díaz", "Brahim Diaz"],
        "ru": "Браим Диас",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Lamine Yamal", "Lamine Yamal"],
        "ru": "Ламин Ямаль",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Lamine", "Lamine"],
        "ru": "Ламин",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Franco Mastantuono"],
        "ru": "Франко Мастантуоно",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Mastantuono"],
        "ru": "Мастантуоно",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Pau Cubarsí"],
        "ru": "Пау Кубарси",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Pau"],
        "ru": "Пау",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Fabrizio"],
        "ru": "Фабрицио",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Yan Diomande"],
        "ru": "Ян Диоманде",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Julián Alvarez"],
        "ru": "Хулиан Альварес",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Hector Fort", "Héctor Fort"],
        "ru": "Эктор Форт",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Dean Huijsen"],
        "ru": "Дин Хаусен",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Kenan Yıldız", "Kenan Yildiz"],
        "ru": "Кенан Йылдыз",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Yıldız", "Yildiz"],
        "ru": "Йылдыз",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Guille Fernández", "Guille Fernandez"],
        "ru": "Гиль Фернандес",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Marc Bernal"],
        "ru": "Марк Берналь",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Endrick"],
        "ru": "Эндрик",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Joan García"],
        "ru": "Жоан Гарсия",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Gilberto Mora"],
        "ru": "Гильберто Мора",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Xavi Espart"],
        "ru": "Хави Эспарт",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Estevao Willian"],
        "ru": "Эстевао Виллиан",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["txuri urdin", "txuri-urdin"],
        "ru": "Реал Сосьедад",
        "exact": False,
        "comment": "",
    },
    {
        "source": ["Estevao"],
        "ru": "Эстевао",
        "exact": False,
        "comment": "",
    },
]


def yandex_translate_glossary_pairs() -> list[dict]:
    """Формирует glossaryPairs для Yandex Translate API (glossaryConfig) из
    CANONICAL_NAMES — по одной паре на каждый вариант написания в source.

    Используется в translate_yandex_translate_api() (bot.py). Не путать с
    GLOSSARY/glossary_for_prompt() — тот список работает уже ПОСЛЕ перевода,
    через edit_gemini(), и в основном содержит RU→RU-исправления, для которых
    у glossaryConfig просто нет соответствующего исходного текста.
    """
    pairs = []
    for entry in CANONICAL_NAMES:
        ru = str(entry.get("ru", "")).strip()
        if not ru:
            continue
        for source in entry.get("source", []):
            source = str(source).strip()
            if not source:
                continue
            pairs.append({
                "sourceText": source,
                "translatedText": ru,
                "exact": bool(entry.get("exact", False)),
            })
    return pairs


def glossary_for_prompt() -> str:
    """Возвращает словарь в виде строки для вставки в промпт ИИ."""
    lines = []
    for entry in GLOSSARY:
        bad = entry["bad"]
        good = entry["good"]
        comment = entry.get("comment", "")
        if bad == good:
            continue  # пропускаем «верно» записи
        line = f'  • Неверно: «{bad}» → Верно: «{good}»'
        if comment:
            line += f"  ({comment})"
        lines.append(line)
    return "\n".join(lines)


# ── SofaScore Russian names and fallback glossary ───────────────────────────
_TEAM_NAMES = {
    "como": "Комо", "bologna": "Болонья", "atalanta": "Аталанта",
    "inter": "Интер", "internazionale": "Интер", "ac milan": "Милан", "milan": "Милан",
    "juventus": "Ювентус", "roma": "Рома", "napoli": "Наполи", "lazio": "Лацио",
    "fiorentina": "Фиорентина", "torino": "Торино", "udinese": "Удинезе",
    "cagliari": "Кальяри", "genoa": "Дженоа", "sassuolo": "Сассуоло",
    "lecce": "Лечче", "parma": "Парма", "empoli": "Эмполи", "monza": "Монца",
    "verona": "Верона", "hellas verona": "Верона", "pisa": "Пиза",
    "palermo": "Палермо", "sampdoria": "Сампдория", "venezia": "Венеция",
    "arsenal": "Арсенал", "chelsea": "Челси", "liverpool": "Ливерпуль",
    "manchester city": "Манчестер Сити", "manchester united": "Манчестер Юнайтед",
    "tottenham": "Тоттенхэм", "tottenham hotspur": "Тоттенхэм", "newcastle united": "Ньюкасл Юнайтед",
    "real madrid": "Реал Мадрид", "barcelona": "Барселона", "atletico madrid": "Атлетико Мадрид",
    "real racing club": "Расинг", "racing club de santander": "Расинг", "racing santander": "Расинг", "racing club": "Расинг", "racing": "Расинг",
    "bayern munich": "Бавария", "bayern münchen": "Бавария", "borussia dortmund": "Боруссия Дортмунд",
    "paris saint-germain": "Пари Сен-Жермен", "psg": "Пари Сен-Жермен",
    "villarreal": "Вильярреал", "famalicao": "Фамаликан", "famalicão": "Фамаликан",
    "arsenal fc": "Арсенал", "ajax": "Аякс", "benfica": "Бенфика", "porto": "Порту",
    "sporting cp": "Спортинг", "celtic": "Селтик", "rangers": "Рейнджерс",
}
_COMPETITIONS = {
    "serie a": "Серия А", "serie b": "Серия Б", "premier league": "Премьер-лига",
    "la liga": "Ла Лига", "laliga": "Ла Лига", "bundesliga": "Бундеслига",
    "ligue 1": "Лига 1", "eredivisie": "Эредивизи", "champions league": "Лига чемпионов УЕФА",
    "uefa champions league": "Лига чемпионов УЕФА", "europa league": "Лига Европы УЕФА",
    "uefa europa league": "Лига Европы УЕФА", "conference league": "Лига конференций УЕФА",
}
_PLAYER_NAMES = {
    "jesús rodríguez": "Хесус Родригес", "luis milla": "Луис Милья",
    "moise kean": "Мойзе Кин", "emil holm": "Эмиль Хольм", "martin vitik": "Мартин Витик",
}
_INJURIES = {
    "muscle injury": "Мышечная травма", "thigh injury": "Травма бедра",
    "hamstring injury": "Травма бедра", "achilles tendon injury": "Травма ахилла",
    "achilles injury": "Травма ахилла", "knee injury": "Травма колена",
    "ankle injury": "Травма голеностопа", "calf injury": "Травма икроножной мышцы",
    "groin injury": "Травма паха", "back injury": "Травма спины", "shoulder injury": "Травма плеча",
    "foot injury": "Травма стопы", "leg injury": "Травма ноги", "illness": "Болезнь",
    "suspension": "Дисквалификация", "suspended": "Дисквалификация",
    "red card suspension": "Дисквалификация после красной карточки",
    "not match fit": "Не набрал игровую форму", "unknown": "Причина не указана",
}
_LOCAL_KEYS = ("localizedName", "nameRu", "ruName", "russianName")
_TRANSLATIONS = ("translations", "nameTranslations", "localizedNames")


def _key(value):
    value = unicodedata.normalize("NFC", str(value or "")).strip().casefold()
    return re.sub(r"\s+", " ", value)


def sofascore_ru_translation(value, kind="name"):
    """Выбирает именно русское имя из исходного payload SofaScore."""
    if not isinstance(value, dict):
        return ""
    translations = value.get("fieldTranslations") or {}
    if isinstance(translations, dict):
        fields = ("shortNameTranslation", "nameTranslation") if kind == "short" else ("nameTranslation", "shortNameTranslation")
        for field in fields:
            item = translations.get(field)
            if isinstance(item, dict):
                candidate = item.get("ru") or item.get("ru-RU") or item.get("ru_RU")
                if candidate:
                    return str(candidate).strip()
            elif isinstance(item, str) and item.strip():
                return item.strip()
    for key in ("localizedName", "nameRu", "ruName", "russianName"):
        if value.get(key):
            return str(value[key]).strip()
    for field in ("translations", "nameTranslations", "localizedNames"):
        item = value.get(field)
        if isinstance(item, dict):
            for key in ("ru", "ru-RU", "ru_RU", "russian"):
                candidate = item.get(key)
                if isinstance(candidate, dict):
                    candidate = candidate.get("name") or candidate.get("shortName")
                if candidate:
                    return str(candidate).strip()
    return ""


def _from_localized(value):
    if not isinstance(value, dict):
        return value
    direct = sofascore_ru_translation(value)
    if direct:
        return direct
    for key in _LOCAL_KEYS:
        candidate = value.get(key)
        if candidate:
            return candidate
    for field in _TRANSLATIONS:
        translations = value.get(field)
        if isinstance(translations, dict):
            for key in ("ru", "ru-RU", "ru_RU", "russian"):
                if translations.get(key):
                    return translations[key]
    return value.get("name") or value.get("shortName") or value.get("nameCode") or ""


def ru_name(value, kind="name"):
    direct = sofascore_ru_translation(value)
    if direct:
        return direct
    raw = _from_localized(value)
    text = str(raw or "").strip()
    if not text or re.search(r"[А-Яа-яЁё]", text):
        return text
    key = _key(text)
    table = _COMPETITIONS if kind == "competition" else _PLAYER_NAMES if kind == "player" else _TEAM_NAMES
    resolved = table.get(key)
    if not resolved:
        # Keep the existing canonical source-name table as a precise fallback.
        for entry in CANONICAL_NAMES:
            if any(_key(source) == key for source in entry.get("source", [])):
                resolved = str(entry.get("ru") or text)
                break
    if not resolved:
        # Reuse exact corrections from the shared glossary where source spellings match.
        for entry in GLOSSARY:
            if _key(entry.get("bad")) == key:
                resolved = str(entry.get("good") or text)
                break
    # Do not publish a guessed transliteration: unknown source names remain intact
    # until the configured Gemini Free pool checks them.
    resolved = resolved or text
    _record_name_fallback(text, resolved)
    return resolved


_NAME_FALLBACK_AUDIT = []


def _record_name_fallback(source, candidate):
    entry = {"source": str(source or "").strip(), "candidate": str(candidate or "").strip()}
    if entry["source"] and entry["candidate"] and entry not in _NAME_FALLBACK_AUDIT:
        _NAME_FALLBACK_AUDIT.append(entry)
        if len(_NAME_FALLBACK_AUDIT) > 500:
            del _NAME_FALLBACK_AUDIT[:-500]


def take_name_fallbacks():
    """Returns and clears names that did not come from SofaScore Russian fields."""
    entries = list(_NAME_FALLBACK_AUDIT)
    _NAME_FALLBACK_AUDIT.clear()
    return entries



def ru_injury(value):
    text = str(_from_localized(value) or "").strip()
    if not text:
        return "Причина не указана"
    key = _key(text)
    if key == "injury":
        return "Травма"
    if key in _INJURIES:
        return _INJURIES[key]
    for english, russian in _INJURIES.items():
        if key.startswith(english + " "):
            return russian
    if "injury" in key:
        body = re.sub(r"\s+injury$", "", text, flags=re.I)
        return "Травма: " + ru_name(body, "player")
    if key in {"unknown", "not available", "n/a"}:
        return "Причина не указана"
    return ru_name(text, "player")

