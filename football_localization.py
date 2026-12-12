"""Russian display names for SofaScore data that is exposed in English."""
import re
import unicodedata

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
    "hamstring injury": "Травма задней поверхности бедра", "achilles tendon injury": "Травма ахиллова сухожилия",
    "achilles injury": "Травма ахиллова сухожилия", "knee injury": "Травма колена",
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


def _from_localized(value):
    if not isinstance(value, dict):
        return value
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


def _transliterate(value):
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    if not text or re.search(r"[А-Яа-яЁё]", text):
        return text
    lower = text.casefold()
    digraphs = {"tch": "ч", "sch": "ш", "sh": "ш", "ch": "ч", "zh": "ж", "kh": "х",
                "ts": "ц", "ya": "я", "yu": "ю", "yo": "ё", "jo": "ё", "ye": "е",
                "dj": "дж", "ph": "ф", "th": "т", "qu": "к", "ck": "к", "ll": "ль"}
    letters = {"a":"а","b":"б","c":"к","d":"д","e":"е","f":"ф","g":"г","h":"х",
               "i":"и","j":"дж","k":"к","l":"л","m":"м","n":"н","o":"о","p":"п",
               "q":"к","r":"р","s":"с","t":"т","u":"у","v":"в","w":"в","x":"кс",
               "y":"й","z":"з","á":"а","à":"а","â":"а","ä":"а","ã":"а","å":"о",
               "é":"е","è":"е","ê":"е","ë":"е","í":"и","ì":"и","î":"и","ï":"и",
               "ó":"о","ò":"о","ô":"о","ö":"о","õ":"о","ú":"у","ù":"у","û":"у","ü":"у",
               "ñ":"нь","ç":"с","ø":"ё","ł":"л","ć":"ч","š":"ш","ž":"ж","ý":"и"}
    result=[];i=0
    while i<len(lower):
        if lower[i].isspace(): result.append(text[i]);i+=1;continue
        matched=False
        for size in (3,2):
            part=lower[i:i+size]
            if part in digraphs:
                value_ru=digraphs[part]
                if text[i:i+1].isupper(): value_ru=value_ru.capitalize()
                result.append(value_ru);i+=size;matched=True;break
        if matched: continue
        char=lower[i]
        if char in letters:
            value_ru=letters[char]
            if text[i:i+1].isupper(): value_ru=value_ru.capitalize()
            result.append(value_ru)
        else:
            result.append(text[i])
        i+=1
    return "".join(result)


def ru_name(value, kind="name"):
    raw = _from_localized(value)
    text = str(raw or "").strip()
    if not text or re.search(r"[А-Яа-яЁё]", text):
        return text
    key = _key(text)
    table = _COMPETITIONS if kind == "competition" else _PLAYER_NAMES if kind == "player" else _TEAM_NAMES
    if key in table:
        return table[key]
    if kind == "competition" and key.startswith("round "):
        return "Тур " + text.split()[-1]
    return _transliterate(text)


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
