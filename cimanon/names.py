from __future__ import annotations

import hashlib
import re

def _isdig(s: str) -> bool:
    return s.isascii() and s.isdigit()
from array import array
from functools import lru_cache
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from .fpe import NumberMapper, map_digits_in
from .morph import Morphology, email_part, feminine_surname, hard_ending, split_adjective, translit

HV_VOLTAGES = {"35", "110", "150", "220", "330", "500", "750", "1150"}
STD_VOLTAGES = {"6", "10", "15", "20", "35", "110", "150", "220", "330", "400", "500", "750", "1150"}
TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+|[0-9]+|\s+|.", re.S)
CYR = re.compile(r"[А-Яа-яЁё]")
LAT_UP = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
CYR_UP = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
INITIAL_LETTERS = "АБВГДЕЖЗИКЛМНОПРСТУФЭЮЯ"

EXTRA_MALE = {
    "владислав", "ростислав", "рустам", "ринат", "марат", "альберт", "артур", "тимур",
    "вениамин", "эмиль", "ильдар", "айдар", "азат", "радик", "рамиль", "эльдар", "анатолий",
    "герман", "иннокентий", "ярослав", "кузьма", "лука", "савва", "данила", "семен", "петр",
    "федор", "артем", "виль", "наиль", "фарид", "шамиль",
}
EXTRA_FEMALE = {
    "татьяна", "александра", "наталия", "нелли", "эльвира", "гульнара", "алёна", "алена",
    "клавдия", "мария", "марья", "дина", "лилия", "розалия", "эльмира", "гузель", "венера",
    "фаина", "эмма", "лиана", "снежана", "олеся", "яна", "майя", "нонна", "ника", "любовь",
}
SURNAME_FEM_END = ("ова", "ева", "ёва", "ина", "ына", "ская", "цкая")
SURNAME_END = ("ов", "ев", "ёв", "ин", "ын", "ский", "цкий", "ой", "их", "ых", "ко", "ук",
               "юк", "ич", "ян", "дзе", "швили", "ова", "ева", "ина", "ская", "цкая", "ёва", "ына")
PATR_END_M = ("ович", "евич", "ьич", "ич")
PATR_END_F = ("овна", "евна", "ична", "инична")

SAFE_URL_HOSTS_DEFAULT = (
    "iec.ch", "www.iec.ch", "www.w3.org", "w3.org", "purl.org", "ucaiug.org",
    "cim.ucaiug.io", "entsoe.eu", "www.entsoe.eu", "xmlns.com", "schemas.xmlsoap.org",
)

def _norm(s: str) -> str:
    return s.lower().replace("ё", "е")

def keep_case(src: str, out: str) -> str:
    if len(src) > 1 and src.isupper():
        return out.upper()
    if src.islower():
        return out.lower()
    return out

class FingerprintTable:

    def __init__(self, capacity: int = 1 << 16) -> None:
        self.cap = capacity
        self.keys = array("Q", bytes(8 * capacity))
        self.vals = array("Q", bytes(8 * capacity))
        self.size = 0

    def _grow(self) -> None:
        old_k, old_v = self.keys, self.vals
        self.cap *= 2
        self.keys = array("Q", bytes(8 * self.cap))
        self.vals = array("Q", bytes(8 * self.cap))
        self.size = 0
        for k, v in zip(old_k, old_v):
            if k:
                self.put_new(k, v)

    def put_new(self, k: int, v: int) -> None:
        mask = self.cap - 1
        i = k & mask
        keys = self.keys
        while keys[i]:
            i = (i + 1) & mask
        keys[i] = k
        self.vals[i] = v
        self.size += 1

    def get(self, k: int) -> int:
        mask = self.cap - 1
        i = k & mask
        keys = self.keys
        while True:
            kk = keys[i]
            if kk == 0:
                return 0
            if kk == k:
                return self.vals[i]
            i = (i + 1) & mask

    def claim(self, k: int, v: int) -> bool:
        got = self.get(k)
        if got == 0:
            if self.size * 3 >= self.cap * 2:
                self._grow()
            self.put_new(k, v)
            return True
        return got == v

class InjectiveRegistry:

    def __init__(self, hasher, label: str, singles: list[str], pair_fn) -> None:
        self.h = hasher
        self.label = label
        self.singles = singles
        self.pair_fn = pair_fn
        self.n = len(singles)
        self.assigned: dict[str, str] = {}
        self.used: set[int] = set()
        self.overflow = 0

        self.frozen = False
        self.late = 0

    def preload(self, keys) -> None:
        for k in sorted(set(keys)):
            self.get(k)
        self.frozen = True
        self.frozen_keys = frozenset(self.assigned)

    def known(self, key: str) -> bool:
        return key in (self.frozen_keys if self.frozen else self.assigned)

    def get(self, key: str) -> str:
        v = self.assigned.get(key)
        if v is not None:
            return v
        n = self.n
        pairs = n * (n - 1)
        if self.frozen:

            self.late += 1
            for attempt in range(64):
                hv = self.h(self.label + "-late", key, attempt)
                idx = hv % n if attempt < 4 else n + hv % pairs
                if idx not in self.used and not _norm(self._cand(idx)).startswith(key):
                    break
            out = self._cand(idx)
            self.used.add(idx)
            self.assigned[key] = out
            return out
        for attempt in range(64):
            hv = self.h(self.label, key, attempt)
            if attempt < 4 and len(self.used) < n:
                idx = hv % n
            else:
                idx = n + hv % pairs

            if idx not in self.used and not _norm(self._cand(idx)).startswith(key):
                break
        else:
            idx = next(i for i in range(n + pairs) if i not in self.used) if len(self.used) < n + pairs else -1
        if idx < 0:
            self.overflow += 1
            idx = n + self.h(self.label, key, 999) % pairs
            out = self._cand(idx) + str(self.overflow)
        else:
            self.used.add(idx)
            out = self._cand(idx)
        self.assigned[key] = out
        return out

    def _cand(self, idx: int) -> str:
        if idx < self.n:
            return self.singles[idx]
        p = idx - self.n
        a, b = divmod(p, self.n - 1)
        if b >= a:
            b += 1
        return self.pair_fn(self.singles[a], self.singles[b])

class Pseudonymizer:
    def __init__(self, dictionary: dict, seed: str, options: dict | None = None) -> None:
        options = options or {}
        self.d = dictionary
        self.key = hashlib.blake2b(seed.encode("utf-8"), digest_size=32).digest()
        self.morph = Morphology(dictionary)
        self.simple = self.morph.mode != "ru"
        self.numbers = NumberMapper(self.key, int(options.get("inn_keep_region_digits", 0)))
        self.translate = dictionary.get("translate", {}) or {}
        self.translate_low = {_norm(k): v for k, v in self.translate.items()}

        overrides = dictionary.get("fruit_adjective_overrides", {})
        fruit_stems = [self.morph.fruit_forms(f, overrides.get(f))[1] for f in dictionary["fruits"]]
        self.male = list(dictionary["male_names"])
        self.female = list(dictionary["female_names"])

        def fruit_pair(a: str, b: str) -> str:
            return self.morph.combining(a) + "-" + (b if self.simple else b.lower())

        self.words = InjectiveRegistry(self._h, "word", fruit_stems, fruit_pair)
        self.surnames = InjectiveRegistry(
            self._h, "surname", [self.morph.surname(n, False) for n in self.male],
            lambda a, b: a + "-" + b,
        )
        dash = lambda a, b: a + "-" + b

        self.first_m_reg = InjectiveRegistry(self._h, "first-m", self.male, dash)
        self.first_f_reg = InjectiveRegistry(self._h, "first-f", self.female, dash)
        self.father_reg = InjectiveRegistry(self._h, "father", self.male, dash)
        street_names = [self.morph.street(n) for n in self.male + self.female]
        self.streets = InjectiveRegistry(self._h, "street", street_names, lambda a, b: a + "-" + b)

        lowset = lambda key: {_norm(x) for x in dictionary.get(key, [])}
        self.object_types = {_norm(x) for x in dictionary.get("object_types", [])} | lowset("legal_forms")
        self.units = lowset("units")
        self.street_types = lowset("street_types")
        self.place_types = lowset("place_types")
        self.common = lowset("common_words") | {_norm(x) for x in options.get("keep_words", [])}
        self.keep_after = lowset("keep_number_after")
        self.keep_before = lowset("keep_number_before")
        self.fem_types = lowset("feminine_types")
        self.masc_types = lowset("masculine_types")
        self.neut_types = lowset("neuter_types")
        self.line_types = lowset("line_types")
        self.substation_types = {"пс", "ps", "ss", "sub", "substation", "ору", "зру", "кру", "ру"}
        self.always_keep = self.object_types | self.units | self.street_types | self.place_types
        male_low = {_norm(x) for x in self.male} | EXTRA_MALE | lowset("male_names_ending_a")
        female_low = {_norm(x) for x in self.female} | EXTRA_FEMALE
        self.first_m = male_low
        self.first_f = female_low - male_low
        self.first_all = male_low | female_low
        self.public_domains = lowset("public_email_domains")
        self.email_domain = dictionary.get("synthetic_email_domain", "example.ru")
        self.safe_hosts = set(SAFE_URL_HOSTS_DEFAULT) | set(options.get("safe_url_hosts", []))
        self.uniq = FingerprintTable()
        self.uniq_exceptions: dict[int, str] = {}
        self.stats = {"name_collisions_resolved": 0}

        perm = lambda alphabet, label: dict(zip(alphabet, sorted(alphabet, key=lambda c: self._h(label, c))))
        self._acr = {**perm(CYR_UP.replace("Ъ", "").replace("Ь", "").replace("Ы", "").replace("Й", ""), "acr-c"),
                     **perm(LAT_UP, "acr-l")}
        self._initial = perm(INITIAL_LETTERS, "initial")

        self.name = lru_cache(maxsize=1 << 15)(self._name)
        self.text = lru_cache(maxsize=1 << 12)(self._text)
        self.person = lru_cache(maxsize=1 << 15)(self._person_value)

    def add_common(self, words) -> None:
        self.common |= {_norm(w) for w in words}
        self.name.cache_clear()
        self.text.cache_clear()
        self.person.cache_clear()

    def registries(self) -> dict:
        return {"words": self.words, "surnames": self.surnames, "first_m": self.first_m_reg,
                "first_f": self.first_f_reg, "father": self.father_reg, "streets": self.streets}

    def _h(self, label: str, value: str, n: int = 0) -> int:
        d = hashlib.blake2b(f"{label}|{n}|{value}".encode("utf-8"), key=self.key, digest_size=8).digest()
        return int.from_bytes(d, "big")

    def _fp(self, label: str, value: str) -> int:
        return self._h(label, value) | 1

    def _tr(self, word: str) -> str:
        t = self.translate.get(word)
        if t is None:
            t = self.translate_low.get(_norm(word))
        return word if t is None else t

    def proper_word(self, word: str, default_ending: str = "ая") -> str:
        low = _norm(word)
        latin = not CYR.search(word)
        if self.simple:
            out = self.words.get("n:" + low)
        else:
            split = None if latin else split_adjective(low)
            if split:
                stem, ending = split
                out = self.words.get("a:" + stem) + hard_ending(ending)
            else:
                out = self.words.get("n:" + low) + hard_ending(default_ending)
            if latin:
                out = translit(out)
        return keep_case(word, out) if word.isupper() else out

    def acronym(self, word: str) -> str:
        return "".join(self._acr.get(c, c) for c in word)

    def _gender_first(self, low: str) -> bool:
        if low in self.first_f:
            return True
        if low in self.first_m:
            return False
        return low.endswith(("а", "я"))

    def is_first_name(self, w: str) -> bool:
        return _norm(w) in self.first_all

    @staticmethod
    def is_patronymic(w: str) -> bool:
        low = _norm(w)
        return len(low) > 5 and low.endswith(PATR_END_M + PATR_END_F)

    @staticmethod
    def looks_like_surname(w: str) -> bool:
        return len(w) > 2 and _norm(w).endswith(SURNAME_END)

    def _first(self, w: str) -> str:
        low = _norm(w)
        reg = self.first_f_reg if self._gender_first(low) else self.first_m_reg
        return keep_case(w, reg.get(low))

    def _surname(self, w: str, female: bool) -> str:
        low = _norm(w)
        base = low
        for fem, masc in (("ская", "ский"), ("цкая", "цкий"), ("ова", "ов"), ("ева", "ев"),
                          ("ина", "ин"), ("ына", "ын")):
            if low.endswith(fem) and len(low) > len(fem) + 1:
                base = low[: -len(fem)] + masc
                break
        masc_out = self.surnames.get(base)
        out = masc_out
        if female and not self.simple:
            out = "-".join(feminine_surname(p) for p in masc_out.split("-"))
        return keep_case(w, out)

    def _patronymic(self, w: str, female: bool) -> str:
        low = _norm(w)
        base = low
        for end in ("ьевич", "ьевна", "евич", "евна", "ович", "овна", "инична", "ична", "ич"):
            if low.endswith(end):
                base = low[: -len(end)]
                break
        father = self.father_reg.get(base)
        return keep_case(w, "-".join(self.morph.patronymic(f, female) for f in father.split("-")))

    def _initial_map(self, letter: str) -> str:
        return self._initial.get(letter.upper(), letter)

    def person_gender(self, words: list[str], roles: list[str]) -> bool:
        for w, r in zip(words, roles):
            if r == "P":
                return _norm(w).endswith(PATR_END_F)
        for w, r in zip(words, roles):
            if r == "S" and _norm(w).endswith(SURNAME_FEM_END):
                return True
        for w, r in zip(words, roles):
            if r == "F":
                return self._gender_first(_norm(w))
        return False

    def assign_roles(self, words: list[str], initials: int) -> list[str]:
        n = len(words)
        if n >= 3:
            if self.is_patronymic(words[2]):
                return ["S", "F", "P"] + ["S"] * (n - 3)
            if self.is_patronymic(words[1]) and self.is_first_name(words[0]):
                return ["F", "P", "S"] + ["S"] * (n - 3)
            return ["S", "F", "P"] + ["S"] * (n - 3)
        if n == 2:
            if self.is_first_name(words[0]) and self.is_patronymic(words[1]):
                return ["F", "P"]
            if self.is_first_name(words[0]) and not self.is_first_name(words[1]):
                return ["F", "S"]
            return ["S", "F"]
        if n == 1:
            w = words[0]
            if initials:
                return ["S"]
            if self.is_patronymic(w):
                return ["P"]
            if self.is_first_name(w):
                return ["F"]
            return ["S"]
        return []

    def looks_like_person(self, words: list[str], initials: int) -> bool:
        n = len(words)
        if n == 1 and initials in (1, 2):
            return self.looks_like_surname(words[0]) or not self.is_first_name(words[0])
        if n == 3:
            return any(self.is_patronymic(w) for w in words[1:])
        if n == 2:
            a, b = words
            return (self.is_first_name(a) and (self.is_patronymic(b) or self.looks_like_surname(b))) or (
                self.looks_like_surname(a) and self.is_first_name(b))
        return False

    def _map_person_tokens(self, toks: list[str], hint: str | None = None) -> list[str]:
        word_idx = [i for i, t in enumerate(toks) if t[:1].isalpha() and len(t) > 1]
        words = [toks[i] for i in word_idx]
        initials = sum(1 for i, t in enumerate(toks) if len(t) == 1 and t.isalpha())
        if hint in ("F", "S", "P") and len(words) == 1:
            roles = [hint]
        else:
            roles = self.assign_roles(words, initials)
        female = self.person_gender(words, roles)
        out = list(toks)
        for i, r in zip(word_idx, roles):
            w = toks[i]
            if r == "F":
                out[i] = self._first(w)
            elif r == "P":
                out[i] = self._patronymic(w, female)
            else:
                out[i] = self._surname(w, female)
        for i, t in enumerate(toks):
            if len(t) == 1 and t.isalpha():
                out[i] = self._initial_map(t)
        return out

    def _person_value(self, value: str, hint: str | None = None) -> str:
        toks = TOKEN_RE.findall(value)
        if any(_isdig(t) for t in toks):
            return self.digits(value) if not CYR.search(value) else self.name(value, "object")
        return "".join(self._map_person_tokens(toks, hint))

    def _person_spans(self, toks: list[str]) -> list[tuple[int, int]]:
        spans = []
        i, n = 0, len(toks)
        while i < n:
            t = toks[i]
            if not (t[:1].isupper() and t.isalpha()):
                i += 1
                continue
            j = i
            words: list[str] = []
            initials = 0
            end = i
            while j < n:
                t = toks[j]
                if t.isalpha() and t[:1].isupper() and (len(t) == 1 or not t.isupper()):
                    if len(t) == 1:
                        if j + 1 < n and toks[j + 1] == ".":
                            initials += 1
                            j += 2
                            end = j
                            continue
                        break
                    if _norm(t) in self.always_keep:
                        break
                    words.append(t)
                    j += 1
                    end = j
                    if len(words) == 3:
                        break
                    continue
                if t == " " or (t.isspace() and "\n" not in t and len(t) <= 2):
                    j += 1
                    continue
                break
            if (words or initials) and self.looks_like_person(words, initials):
                spans.append((i, end))
                i = end
            else:
                i += 1
        return spans

    def _default_ending(self, toks: list[str]) -> str:
        for t in toks:
            low = _norm(t)
            if low in self.fem_types:
                return "ая"
            if low in self.masc_types:
                return "ый"
            if low in self.neut_types:
                return "ое"
        return "ая"

    @staticmethod
    def _next_word(toks: list[str], i: int, skip: str = " .,-/") -> tuple[int, str]:
        j = i + 1
        while j < len(toks) and (toks[j].isspace() or toks[j] in skip or _isdig(toks[j])):
            if _isdig(toks[j]) and not (j > 0 and toks[j - 1] in ".,/"):
                return -1, ""
            j += 1
        return (j, toks[j]) if j < len(toks) else (-1, "")

    @staticmethod
    def _prev_word(toks: list[str], i: int, skip: str = " .-№#") -> str:
        j = i - 1
        while j >= 0 and (toks[j].isspace() or toks[j] in skip):
            j -= 1
        return toks[j] if j >= 0 and toks[j][:1].isalpha() else ""

    def _number(self, toks: list[str], i: int, mode: str) -> str:
        d = toks[i]
        _, nxt = self._next_word(toks, i)

        if nxt and _norm(nxt) in self.units and (len(nxt) > 1 or len(d) <= 4):
            return d
        if i >= 2 and toks[i - 1] in ".," and _isdig(toks[i - 2]):
            j, nxt2 = self._next_word(toks, i)
            if nxt2 and _norm(nxt2) in self.units:
                return d
        prev = self._prev_word(toks, i)

        if prev and _norm(prev) in self.line_types:

            if d in (HV_VOLTAGES if _norm(prev) in self.substation_types else STD_VOLTAGES):
                return d

        if (d in HV_VOLTAGES and mode == "object" and i >= 2 and toks[i - 1] == "-"
                and toks[i - 2][:1].isalpha() and _norm(toks[i - 2]) not in self.object_types):
            return d
        if len(d) <= 2 and prev and _norm(prev) in self.keep_after:
            return d
        if len(d) <= 2 and nxt and _norm(nxt) in self.keep_before:
            return d
        if mode == "text":
            if len(d) >= 6:
                return self.numbers.number(d)
            if prev and (_norm(prev) in self.object_types or _norm(prev) in ("ф", "фидер", "оп", "опора", "инв", "№")):
                return self.numbers.number(d)
            if i >= 1 and toks[i - 1] in "№#":
                return self.numbers.number(d)
            return d
        return self.numbers.number(d)

    def _sentence_start(self, toks: list[str], i: int) -> bool:
        j = i - 1
        while j >= 0 and toks[j].isspace() and "\n" not in toks[j]:
            j -= 1
        if j < 0 or "\n" in toks[j] or toks[j] in "!?:;\"«(":
            return True
        if toks[j] == ".":
            k = j - 1
            if k >= 0 and toks[k][:1].isalpha():
                lowk = _norm(toks[k])
                if lowk in self.street_types or lowk in self.place_types or len(toks[k]) == 1 or lowk in self.object_types:
                    return False
            return True
        return False

    def _tokens(self, value: str, mode: str) -> str:
        toks = TOKEN_RE.findall(value)
        out = list(toks)
        spans = self._person_spans(toks) if mode in ("object", "text") else []
        in_person = set()
        for a, b in spans:
            out[a:b] = self._map_person_tokens(toks[a:b])
            in_person.update(range(a, b))
        ending = self._default_ending(toks)
        first_word = next((k for k, t in enumerate(toks) if t[:1].isalpha()), -1)
        street_ctx = False
        i = 0
        n = len(toks)
        while i < n:
            if i in in_person:
                i += 1
                continue
            t = toks[i]
            c = t[:1]
            if _isdig(t):
                out[i] = self._number(toks, i, mode)
            elif c.isalpha():
                low = _norm(t)
                if low in self.always_keep:
                    out[i] = self._tr(t)
                    street_ctx = low in self.street_types
                elif len(t) == 1:
                    out[i] = self._tr(t)
                elif low in self.common:
                    out[i] = self._tr(t)
                elif t.isupper() and len(t) <= 2 and not CYR.search(t):
                    out[i] = t
                elif t.isupper():
                    out[i] = self.acronym(t) if mode != "text" or self.words.known("n:" + low) else t
                elif t.islower():
                    if self.words.known("n:" + low) or (
                            mode == "object" and len(t) >= 4 and low not in self.common and (
                                not CYR.search(t) or (i + 1 < n and _isdig(toks[i + 1])))):

                        out[i] = self.proper_word(t, ending).lower()
                    else:
                        out[i] = self._tr(t)
                elif street_ctx or mode == "street":

                    j = i
                    parts = []
                    while j < n and (toks[j][:1].isupper() and toks[j].isalpha() and not toks[j].isupper()
                                     or (toks[j] == " " and j + 1 < n and toks[j + 1][:1].isupper()
                                         and toks[j + 1].isalpha() and _norm(toks[j + 1]) not in self.always_keep)):
                        parts.append(toks[j])
                        j += 1
                    sname = self.streets.get(_norm("".join(parts)))
                    if not CYR.search("".join(parts)):
                        sname = translit(sname)
                    out[i] = sname
                    for k in range(i + 1, j):
                        out[k] = ""
                    street_ctx = False
                    i = j
                    continue
                elif mode == "text" and self._sentence_start(toks, i) and not self.words.known("n:" + low)\
                        and not (split_adjective(low) and self.words.known("a:" + split_adjective(low)[0])):
                    out[i] = t
                else:
                    out[i] = self.proper_word(t, ending)
            i += 1
        return "".join(out)

    def _name(self, value: str, mode: str = "object") -> str:
        if not value.strip():
            return value
        result = self._tokens(value, mode)
        if result == value and not CYR.search(value) and not any(_isdig(ch) for ch in value):
            return result

        fin = self._fp("in", value)
        exc = self.uniq_exceptions.get(fin)
        if exc is not None:
            return exc
        candidate = result
        k = 1
        while not self.uniq.claim(self._fp("out", candidate), fin):
            k += 1
            candidate = f"{result} ({k})"
        if k > 1:
            self.uniq_exceptions[fin] = candidate
            self.stats["name_collisions_resolved"] += 1
        return candidate

    def email(self, value: str) -> str:
        m = EMAIL_RE.search(value)
        if not m:
            return self.text(value)
        return value[: m.start()] + self._email(m.group(0)) + value[m.end():]

    def _email(self, addr: str) -> str:
        local, _, domain = addr.partition("@")
        h = self._h("email", _norm(addr))
        female = not (h >> 20) & 1
        first = self.female[h % len(self.female)] if female else self.male[h % len(self.male)]
        sur = self.morph.surname(self.male[(h >> 8) % len(self.male)], female)
        new_local = f"{email_part(first)}.{email_part(sur)}{(h >> 32) % 1000}"
        dom = _norm(domain)
        new_dom = domain if dom in self.public_domains else self.email_domain
        return new_local + "@" + new_dom

    def phone(self, value: str) -> str:
        return map_digits_in(value, self.numbers.phone_digits)

    def digits(self, value: str, kind: str = "number") -> str:
        if kind == "inn":
            raw = "".join(c for c in value if _isdig(c))
            if len(raw) in (10, 12):
                return map_digits_in(value, self.numbers.inn_digits)
        if kind == "snils":
            raw = "".join(c for c in value if _isdig(c))
            if len(raw) == 11:
                return map_digits_in(value, self.numbers.snils_digits)
        if kind == "ogrn":
            raw = "".join(c for c in value if _isdig(c))
            if len(raw) in (13, 15):
                return map_digits_in(value, self._ogrn)
        if not any(_isdig(c) for c in value):
            return self.name(value, "object") if CYR.search(value) else self.acronym(value) if value.isupper() else value

        def repl(m: re.Match) -> str:
            d = m.group(0)
            pre = re.search(r"([A-Za-zА-Яа-яЁё]+)[\s\-]*$", value[:m.start()])
            if d in STD_VOLTAGES and pre and _norm(pre.group(1)) in self.line_types:
                return d
            return self.numbers.number(d)
        return re.sub(r"[0-9]+", repl, value)

    def _ogrn(self, d: str) -> str:
        body = d[0] + self.numbers.number(d[1:-1]) if len(d) > 2 else d
        mod = 11 if len(d) == 13 else 13
        return body + str(int(body) % mod % 10)

    def url(self, value: str) -> str:
        try:
            parts = urlsplit(value)
        except ValueError:
            return self.text(value)
        host = (parts.hostname or "").lower()
        if host in self.safe_hosts or any(host.endswith("." + s) for s in self.safe_hosts):
            return value
        if not parts.scheme:
            return value
        new_host = host
        if host:
            labels = host.split(".")
            tld = labels[-1] if len(labels) > 1 else ""
            slug = email_part(self.words.get("host:" + host)) if not self.simple else\
                email_part(self.words.get("host:" + host))
            new_host = f"{slug}.example" + (f".{tld}" if tld and tld.isalpha() else "")
        netloc = new_host + (f":{parts.port}" if parts.port else "")
        path = "/".join(self._url_seg(s) for s in parts.path.split("/"))
        query = "&".join(
            (kv.partition("=")[0] + "=" + self._url_seg(kv.partition("=")[2])) if "=" in kv else self._url_seg(kv)
            for kv in parts.query.split("&")) if parts.query else ""
        frag = self._url_seg(parts.fragment) if parts.fragment else ""
        return urlunsplit((parts.scheme, netloc, path, query, frag))

    def _url_seg(self, seg: str) -> str:
        if not seg:
            return seg
        raw = unquote(seg)
        if UUID_RE.search(raw):
            raw = UUID_RE.sub(lambda m: self.uuid_like(m.group(0)), raw)
            return quote(raw, safe="_-.~!$'()*+,;=:@")
        out = self._tokens(raw.replace("_", " "), "object").replace(" ", "_") if "_" in raw and " " not in raw\
            else self._tokens(raw, "object")
        if out == raw:
            return seg
        return quote(out, safe="_-.~!$'()*+,;=:@") if "%" in seg else out

    def uuid_like(self, u: str) -> str:
        d = bytearray(hashlib.blake2b(u.lower().encode(), key=self.key, digest_size=16, person=b"uuid").digest())
        d[6] = (d[6] & 0x0F) | 0x40
        d[8] = (d[8] & 0x3F) | 0x80
        h = d.hex()
        out = f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
        return out.upper() if u.isupper() else out

    def _text(self, value: str) -> str:
        if not value.strip():
            return value
        out = []
        pos = 0
        for m in TEXT_SPECIAL_RE.finditer(value):
            if m.start() > pos:
                out.append(self._tokens(value[pos:m.start()], "text"))
            g = m.lastgroup
            s = m.group(0)
            if g == "email":
                out.append(self._email(s))
            elif g == "url":
                out.append(self.url(s))
            elif g == "labeled":
                label = m.group("label")
                num = m.group("num")
                kind = _label_kind(label)
                mapped = self.phone(num) if kind == "phone" else self.digits(num, kind)
                out.append(s[: m.start("num") - m.start()] + mapped)
            elif g == "phone":
                out.append(self.phone(s))
            elif g == "uuid":
                out.append(self.uuid_like(s))
            else:
                out.append(s)
            pos = m.end()
        if pos < len(value):
            out.append(self._tokens(value[pos:], "text"))
        return "".join(out)

def _label_kind(label: str) -> str:
    low = _norm(label)
    if low.startswith("инн"):
        return "inn"
    if low.startswith("снилс"):
        return "snils"
    if low.startswith("огрн"):
        return "ogrn"
    if low.startswith(("тел", "моб", "факс")):
        return "phone"
    return "number"

EMAIL_RE = re.compile(r"[\w.%+\-]+@[\w\-]+(?:\.[\w\-]+)*\.[A-Za-zА-Яа-я]{2,}")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
TEXT_SPECIAL_RE = re.compile(
    r"(?P<email>[\w.%+\-]+@[\w\-]+(?:\.[\w\-]+)*\.[A-Za-zА-Яа-я]{2,})"
    r"|(?P<url>(?:https?|ftp|file)://[^\s<>\"']+)"
    r"|(?P<uuid>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"|(?P<labeled>(?P<label>(?i:ИНН|КПП|ОГРНИП|ОГРН|СНИЛС|паспорт\w*|серия|л/с|лиц\.?\s*сч\w*|лицев\w*\s+сч\w*"
    r"|договор\w*|дог\.|таб\.?|табельн\w*\s*(?:номер|№)?|инв\.?|инвентарн\w*\s*(?:номер|№)?|тел\.?|телефон\w*"
    r"|моб\.?|факс|сч[её]тчик\w*|зав\.?\s*№|заводск\w*\s*(?:номер|№)?|кадастров\w*\s*(?:номер|№)?|р/с|к/с|БИК))"
    r"[\s:.]*(?:№|N|#)?[\s:.]*(?P<num>\+?[0-9][0-9\s\-/()]{0,30}[0-9]|[0-9]))"
    r"|(?P<phone>(?<![0-9])(?:\+7|8)[\s\-(]*[0-9]{3}[\s\-)]*[0-9]{3}[\s\-]*[0-9]{2}[\s\-]*[0-9]{2}(?![0-9]))"
)
