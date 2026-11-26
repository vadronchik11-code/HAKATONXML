from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path
from xml.parsers import expat

from .engine import LOWER_WORD_RE, VOCAB_HINTS, Anonymizer, _local, _norm
from .names import UUID_RE
from .morph import translit

_WORD = re.compile(r"[А-Яа-яЁёA-Za-z]{4,}")
_NUM = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?$")
_VOLT = re.compile(r"(?i)[0-9]+(?:[.,/][0-9]+)*\s*(?:kv|кв|kva|ква|mva|мва|v|в|a|а)\b"
                   r"|(?:ohl|ohcl|cl|вл|кл|пс|лэп|ps|sub)[\s-]*[0-9]+"
                   r"|[A-Za-zА-Яа-яЁё]{1,5}-?(?:35|110|150|220|330|500|750|1150)\b")
M64 = (1 << 64) - 1

def _is_vocab(v: str) -> bool:
    low = v.lower()
    return any(h in low for h in VOCAB_HINTS) and not UUID_RE.search(v.split("#")[-1])

def _h(*parts: str) -> int:
    return int.from_bytes(hashlib.blake2b("\x1f".join(parts).encode(), digest_size=8).digest(), "big")

class Collector:
    def __init__(self, anon: Anonymizer | None, map_ids: bool, collect_words: bool) -> None:
        self.anon = anon
        self.map_ids = map_ids and anon is not None
        self.collect_words = collect_words
        self.tags: Counter = Counter()
        self.classes: Counter = Counter()
        self.edge_sum = 0
        self.edge_count = 0
        self.tech_sum = 0
        self.tech_count = 0
        self.subjects: set[int] = set()
        self.targets: set[int] = set()
        self.names_by_class: dict[str, set[int]] = {}
        self.name_values: dict[int, tuple] = {}
        self.proper_words: set[str] = set()
        self.text_values: list[str] = []
        self.lower_words: set[str] = set()

    def mid(self, v: str) -> str:
        v = v.strip()
        if self.map_ids:
            v = self.anon.map_resource(v) if "://" in v else self.anon.map_id(v)
        v = v.lstrip("#")
        if v.lower().startswith("urn:uuid:"):
            v = v[9:]
        return v.lstrip("_").lower()

    def run(self, path: Path, scan_words: set[str] | None = None, scan_values: set[int] | None = None) -> dict:
        stack: list[list] = []
        leaks_words: Counter = Counter()
        leaks_values = 0
        examples: list[str] = []
        anon = self.anon

        def start(name, attrs):
            self.tags[name] += 1
            loc = _local(name)
            parent = stack[-1] if stack else None
            subj = parent[1] if parent else ""
            cls = parent[2] if parent else ""
            for i in range(0, len(attrs), 2):
                an, av = attrs[i], attrs[i + 1]
                if an in ("rdf:about", "rdf:ID"):
                    subj = self.mid(av)
                    cls = loc
                    self.classes[loc] += 1
                    self.subjects.add(_h(subj))
            for i in range(0, len(attrs), 2):
                an, av = attrs[i], attrs[i + 1]
                if an == "rdf:resource":
                    v = av.strip()
                    if v.startswith(("#", "_")) or v.lower().startswith("urn:uuid:") or (
                            "://" in v and not _is_vocab(v)):
                        t = self.mid(v)
                        self.targets.add(_h(t))
                        self.edge_sum = (self.edge_sum + _h(subj, name, t)) & M64
                        self.edge_count += 1
                    elif ":" in v and "://" not in v or any(x in v.lower() for x in ("iec.ch", "/cim")):
                        self.tech_sum = (self.tech_sum + _h(subj, name, v)) & M64
                        self.tech_count += 1
            if "." not in loc and parent is not None and not any(a in ("rdf:about", "rdf:ID") for a in attrs[::2]):
                cls = loc
            stack.append([name, subj, cls, []])

        def end(name):
            fr = stack.pop()
            text = "".join(fr[3]).strip()
            if not text:
                return
            loc = _local(name)
            subj, cls = fr[1], fr[2]
            action = anon.classify(name, cls)[0] if anon else "keep"
            if action == "id":
                return
            if self.collect_words and action in ("name", "text", "auto", "person", "street"):
                self.lower_words.update(LOWER_WORD_RE.findall(text))
            if _NUM.match(text) and action in ("keep", "auto"):
                self.tech_sum = (self.tech_sum + _h(subj, name, text)) & M64
                self.tech_count += 1
            if action in ("name", "person", "street"):
                self.names_by_class.setdefault(cls, set()).add(_h(text))
                if self.collect_words:
                    has_num = bool(re.search(r"[0-9]{3,}", _VOLT.sub("", text)))
                    words_here = []
                    for wd in _WORD.findall(text):
                        if wd[0].isupper() and not wd.isupper() and anon:
                            low = wd.lower().replace("ё", "е")
                            if low not in anon.p.common and low not in anon.p.always_keep:
                                self.proper_words.add(low)
                                words_here.append(low)

                    if has_num or words_here:
                        self.name_values[_h(subj, text)] = (has_num, tuple(words_here))

            if scan_words is not None and action in ("name", "person", "street", "text"):
                if action in ("name", "person", "street") and _h(subj, text) in scan_values and not all(
                        wd.lower().replace("ё", "е") in self.synthetic for wd in _WORD.findall(text)):
                    nonlocal leaks_values
                    leaks_values += 1
                    if len(examples) < 20:
                        examples.append(f"{loc}: {text}")
                for wd in _WORD.findall(text):
                    low = wd.lower().replace("ё", "е")
                    if low in scan_words:
                        leaks_words[low] += 1
                        if len(examples) < 20:
                            examples.append(f"{loc}: …{wd}… в «{text[:80]}»")

        def chars(data):
            if stack:
                stack[-1][3].append(data)

        p = expat.ParserCreate()
        p.buffer_text = True
        p.buffer_size = 1 << 20
        p.ordered_attributes = True
        p.StartElementHandler = start
        p.EndElementHandler = end
        p.CharacterDataHandler = chars
        with open(path, "rb") as f:
            while True:
                b = f.read(4 << 20)
                if not b:
                    break
                p.Parse(b, False)
            p.Parse(b"", True)
        return {"leak_words": leaks_words, "leak_values": leaks_values, "examples": examples}

def frozen_anonymizer(cfg: dict, src: Path) -> Anonymizer:
    col = Anonymizer(cfg, collect=True)
    col.collect_keys(src)
    anon = Anonymizer(cfg)
    anon.p.add_common(col.lower_words)
    for name, reg in anon.p.registries().items():
        reg.preload(getattr(col.p, "registries")()[name].assigned)
    return anon

def verify(src: Path, dst: Path, cfg: dict, anon: Anonymizer | None = None) -> dict:
    anon = anon or frozen_anonymizer(cfg, src)
    a = Collector(anon, map_ids=True, collect_words=True)
    a.run(src)
    b = Collector(anon, map_ids=False, collect_words=False)

    m = anon.p.morph
    synthetic = set()
    for w in anon.p.words.singles + anon.p.male + anon.p.female + anon.p.surnames.singles + anon.p.streets.singles:
        synthetic.add(w.lower().replace("ё", "е"))
    for n in anon.p.male:
        for fem in (False, True):
            synthetic.add(m.surname(n, fem).lower().replace("ё", "е"))
            synthetic.add(m.patronymic(n, fem).lower().replace("ё", "е"))

    for stem in anon.p.words.singles:
        for end in ("ая", "ый", "ое", "ые", "о", "ой", "ий", "ое"):
            synthetic.add((stem + end).lower().replace("ё", "е"))
    for w in list(synthetic):
        synthetic.add(translit(w).lower())
    lower = {w.replace("ё", "е") for w in getattr(a, "lower_words", ())}
    words = {w for w in a.proper_words if w not in synthetic and w not in lower}
    b.synthetic = synthetic
    values = {h for h, (num, ws) in a.name_values.items() if num or any(w in words for w in ws)}
    leaks = b.run(dst, scan_words=words, scan_values=values)

    uniq_in = {c: len(s) for c, s in a.names_by_class.items()}
    uniq_out = {c: len(s) for c, s in b.names_by_class.items()}
    checks = {
        "element_counts_equal": a.tags == b.tags,
        "class_counts_equal": a.classes == b.classes,
        "graph_isomorphic_by_id_mapping": a.edge_sum == b.edge_sum and a.edge_count == b.edge_count,
        "no_dangling_references": len(b.targets - b.subjects) == len(a.targets - a.subjects),
        "technical_values_unchanged": a.tech_sum == b.tech_sum and a.tech_count == b.tech_count,
        "name_uniqueness_preserved": uniq_in == uniq_out,
        "no_original_name_values_in_output": leaks["leak_values"] == 0,
        "no_original_proper_words_in_output": not leaks["leak_words"],
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "details": {
            "elements": sum(a.tags.values()),
            "objects": sum(a.classes.values()),
            "edges": a.edge_count,
            "technical_values_compared": a.tech_count,
            "dangling_in_source": len(a.targets - a.subjects),
            "dangling_in_output": len(b.targets - b.subjects),
            "distinct_names_by_class_source": uniq_in,
            "distinct_names_by_class_output": uniq_out,
            "proper_words_tracked": len(words),
            "leaked_words": dict(leaks["leak_words"].most_common(30)),
            "leak_examples": leaks["examples"],
            "class_diff": {k: (a.classes.get(k, 0), b.classes.get(k, 0))
                           for k in set(a.classes) | set(b.classes) if a.classes.get(k) != b.classes.get(k)},
        },
    }
