from __future__ import annotations

import re

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

def translit(text: str) -> str:
    out = []
    for ch in text:
        low = ch.lower()
        t = _TRANSLIT.get(low)
        if t is None:
            out.append(ch)
        elif ch != low and t:
            out.append(t[0].upper() + t[1:])
        else:
            out.append(t)
    return "".join(out)

def email_part(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", translit(text).lower()) or "user"

_SIBILANT = set("жшщчц")

def fruit_adjective_stem(noun: str) -> str:
    w = noun.strip()
    low = w.lower()
    if low.endswith("ко"):
        return w[:-2] + "чн"
    if low.endswith("ика"):
        return w[:-3] + "ичн"
    if low.endswith("ква"):
        return w[:-1] + "енн"
    if low.endswith("ня"):
        return w[:-1] + "ев"
    if low.endswith("я"):
        return w[:-1] + "ев"
    if low.endswith("а"):
        return w[:-1] + ("ев" if low[-2] in _SIBILANT else "ов")
    if low.endswith("ль"):
        return w + "н"
    if low.endswith("ь"):
        return w[:-1] + "н"
    if low.endswith("ец"):
        return w[:-2] + "ечн"
    if low.endswith("чок"):
        return w[:-2] + "ков"
    if low.endswith("ей"):
        return w[:-1] + "ев"
    if low[-1] in _SIBILANT:
        return w + "ев"
    return w + "ов"

ADJ_ENDINGS = ("ый", "ий", "ой", "ая", "яя", "ое", "ее", "ые", "ие")
_HARD = {"ий": "ый", "ой": "ый", "яя": "ая", "ее": "ое", "ие": "ые"}

def hard_ending(ending: str) -> str:
    return _HARD.get(ending, ending)

def split_adjective(word_low: str) -> tuple[str, str] | None:
    if len(word_low) < 5:
        return None
    for end in ADJ_ENDINGS:
        if word_low.endswith(end):
            stem = word_low[: -len(end)]
            if len(stem) < 3:
                return None

            if stem.endswith(("ск", "цк")):
                return stem[:-2], end
            if stem.endswith(("н", "ов", "ев", "ин", "ьев", "к", "ч", "ш", "ж", "т", "л", "р", "в", "д", "г", "х")):
                return stem, end
            return None
    return None

_SURNAME_EXC = {
    "дмитрий": "Дмитриев", "павел": "Павлов", "лев": "Львов", "пётр": "Петров",
    "петр": "Петров", "михаил": "Михайлов", "яков": "Яковлев", "гавриил": "Гаврилов",
    "даниил": "Данилов", "илья": "Ильин", "кузьма": "Кузьмин", "фома": "Фомин",
    "лука": "Лукин", "никита": "Никитин", "савва": "Саввин", "игорь": "Игорев",
}
_PATR_EXC = {
    "дмитрий": ("Дмитриевич", "Дмитриевна"), "павел": ("Павлович", "Павловна"),
    "лев": ("Львович", "Львовна"), "пётр": ("Петрович", "Петровна"),
    "петр": ("Петрович", "Петровна"), "михаил": ("Михайлович", "Михайловна"),
    "яков": ("Яковлевич", "Яковлевна"), "гавриил": ("Гаврилович", "Гавриловна"),
    "илья": ("Ильич", "Ильинична"), "фома": ("Фомич", "Фоминична"),
    "кузьма": ("Кузьмич", "Кузьминична"), "лука": ("Лукич", "Лукинична"),
    "никита": ("Никитич", "Никитична"), "савва": ("Саввич", "Саввична"),
}

def surname_from_name(name: str) -> str:
    low = name.lower()
    if low in _SURNAME_EXC:
        return _SURNAME_EXC[low]
    if low.endswith("ий"):
        return name[:-2] + "ьев"
    if low.endswith("й"):
        return name[:-1] + "ев"
    if low.endswith("ь"):
        return name[:-1] + "ев"
    if low.endswith(("а", "я")):
        return name[:-1] + "ин"
    return name + "ов"

def patronymic_from_name(name: str) -> tuple[str, str]:
    low = name.lower()
    if low in _PATR_EXC:
        return _PATR_EXC[low]
    if low.endswith("ий"):
        b = name[:-2] + "ье"
        return b + "вич", b + "вна"
    if low.endswith("й") or low.endswith("ь"):
        b = name[:-1] + "е"
        return b + "вич", b + "вна"
    if low.endswith(("а", "я")):
        b = name[:-1]
        return b + "ич", b + "ична"
    return name + "ович", name + "овна"

def feminine_surname(masc: str) -> str:
    low = masc.lower()
    if low.endswith(("ов", "ев", "ёв", "ин", "ын")):
        return masc + "а"
    if low.endswith(("ский", "цкий")):
        return masc[:-2] + "ая"
    if low.endswith("ой"):
        return masc[:-2] + "ая"
    return masc

def street_from_name(name: str) -> str:
    return surname_from_name(name) + "ская"

class Morphology:

    def __init__(self, dictionary: dict) -> None:
        self.mode = dictionary.get("morphology", "ru")
        self.surname_suffix = dictionary.get("surname_suffix", "son")
        self.street_template = dictionary.get("street_template", "{name} Street")
        self.overrides = dictionary.get("name_overrides", {})

    def fruit_forms(self, noun: str, override: str | None = None) -> tuple[str, str]:
        if self.mode == "ru":
            stem = override if override else fruit_adjective_stem(noun)
            return noun, stem
        return noun, override or noun

    def adjective(self, stem: str, ending: str) -> str:
        if self.mode == "ru":
            return stem + hard_ending(ending)
        return stem

    def combining(self, stem: str) -> str:
        if self.mode == "ru":
            return stem + "о"
        return stem

    def surname(self, name: str, female: bool) -> str:
        ov = self.overrides.get(name, {})
        if self.mode == "ru":
            masc = ov.get("surname") or surname_from_name(name)
            return feminine_surname(masc) if female else masc
        return ov.get("surname") or name + self.surname_suffix

    def patronymic(self, name: str, female: bool) -> str:
        ov = self.overrides.get(name, {})
        if self.mode == "ru":
            if ov.get("patronymic_m"):
                return ov["patronymic_f"] if female else ov["patronymic_m"]
            m, f = patronymic_from_name(name)
            return f if female else m
        return name

    def street(self, name: str) -> str:
        ov = self.overrides.get(name, {})
        if self.mode == "ru":
            return ov.get("street") or street_from_name(name)
        return self.street_template.format(name=name)
