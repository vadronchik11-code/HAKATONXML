from __future__ import annotations

import hashlib
import os
import re
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from xml.parsers import expat

from .attachments import anonymize_base64
from .names import CYR, UUID_RE, Pseudonymizer

CHUNK = 4 << 20
FLUSH_ITEMS = 20000

PERSON_CLASSES = {
    "person", "oldperson", "erpperson", "employee", "worker", "staff", "operator", "crewmember",
    "contactperson", "dispatcher", "engineer", "inspector", "technician", "personrole", "user",
}
PERSON_PART = {
    "firstname": "F", "givenname": "F", "lastname": "S", "surname": "S", "familyname": "S",
    "mname": "P", "middlename": "P", "patronymic": "P", "secondname": "P",
}
FREE_TEXT = (
    "description", "comment", "remark", "note", "log", "message", "text", "annotation",
    "details", "reason", "summary", "content", "subject", "title", "explanation", "info",
    "additionalinfo", "specialneed", "siteaccessproblem", "accessmethod", "instruction",
)
ID_FIELDS = (
    "account", "contract", "inventory", "serial", "passport", "personnel", "tabel", "tablenumber",
    "assetnumber", "lotnumber", "utcnumber", "pucnumber", "meterid", "accountnumber", "agreement",
    "licence", "license", "cadastr", "bankaccount", "bik", "kpp", "okpo", "okved", "oktmo", "okato",
    "documentnumber", "docnumber", "certificate", "employeeid", "badge", "registration", "vin",
    "platenumber", "polenumber", "objectnumber", "dispatchnumber",
)
BINARY_FIELDS = ("attachment", "binary", "filedata", "filecontent", "documentcontent", "embedded",
                 "imagecontent", "image", "picture", "photo", "scan", "blob", "base64", "mimecontent")
COORD_AXIS = {
    "xposition": "x", "yposition": "y", "zposition": "z", "x": "x", "y": "y", "z": "z",
    "longitude": "x", "lon": "x", "lng": "x", "latitude": "y", "lat": "y",
}
VOCAB_HINTS = ("iec.ch/tc57", "/cim", "www.w3.org", "purl.org", "entsoe.eu", "ucaiug", "cim-schema")

LOWER_WORD_RE = re.compile(r"(?<![\w\-.])(?:[а-яё]{4,}|[a-z]{3,})(?![\w\-])")

COLLECT_ACTIONS = {"name", "person", "street", "text", "auto", "binary", "email"}
_NORM_RE = re.compile(r"[^a-z0-9]")

def _norm(s: str) -> str:
    return _NORM_RE.sub("", s.lower())

def _local(q: str) -> str:
    return q.rsplit(":", 1)[-1]

def _esc_text(s: str) -> str:
    if "&" in s:
        s = s.replace("&", "&amp;")
    if "<" in s:
        s = s.replace("<", "&lt;")
    if ">" in s:
        s = s.replace(">", "&gt;")
    return s

def _esc_attr(s: str) -> str:
    s = _esc_text(s)
    if '"' in s:
        s = s.replace('"', "&quot;")
    if "\n" in s or "\t" in s or "\r" in s:
        s = s.replace("\n", "&#10;").replace("\t", "&#9;").replace("\r", "&#13;")
    return s

class Anonymizer:
    def __init__(self, cfg: dict, collect: bool = False) -> None:
        self.cfg = cfg
        self.collect = collect
        self.lower_words: set[str] = set()
        d = cfg["dictionary"]
        self.p = Pseudonymizer(d, cfg["seed"], cfg)
        keep_cls = cfg.get("keep_name_classes")
        if keep_cls is None:
            keep_cls = d.get("keep_name_classes", [])
        self.keep_name_classes = {_norm(c) for c in keep_cls}
        self.scan_unknown = bool(cfg.get("scan_unknown_fields", True))
        self.coord_policy = cfg.get("coordinates", "shift")
        self.attach_mode = cfg.get("attachments", "anonymize")
        self.url_policy = cfg.get("external_urls", "anonymize")
        self.comment_policy = cfg.get("comments", "anonymize")
        key = self.p.key
        h = lambda label: int.from_bytes(hashlib.blake2b(label.encode(), key=key, digest_size=8).digest(), "big")
        self._coord_off = {
            "deg_x": 10 + h("lon") % 2000 / 100, "deg_y": 3 + h("lat") % 600 / 100,
            "m_x": 100_000 + h("mx") % 800_000, "m_y": -(100_000 + h("my") % 800_000), "m_z": 0,
        }
        self._birth_shift = timedelta(days=365 + h("birth") % 1460)
        self.classify = lru_cache(maxsize=8192)(self._classify)
        self.map_id = lru_cache(maxsize=1 << 14)(self._map_id)
        self.reset_stats()

    def reset_stats(self) -> None:
        self.stats: dict = {
            "objects": {}, "fields": {}, "references_local": 0, "references_external_anonymized": 0,
            "references_vocabulary_kept": 0, "references_external_kept": 0, "attachments": {},
            "comments": 0, "unknown_fields_scanned": 0, "unknown_fields_changed": 0,
        }

    def _classify(self, qname: str, cls: str) -> tuple[str, str]:
        loc = _local(qname)
        field = loc.rsplit(".", 1)[-1]
        fk = _norm(field)
        ck = _norm(cls)
        if fk == "mrid":
            return "id", ""
        if fk.startswith("mrid") or fk in ("code", "ccscode", "dispatchcode"):
            return "digits", ""
        if "fias" in fk or "guid" in fk:
            return "text", ""
        if any(fk.endswith(m) for m in BINARY_FIELDS) and "name" not in fk and "type" not in fk:
            return "binary", ""
        if fk in COORD_AXIS and (ck in ("positionpoint", "coordinate", "location", "gpspoint", "point")
                                 or fk in ("xposition", "yposition", "zposition", "latitude", "longitude")):
            return ("keep", "") if self.coord_policy == "keep" else ("coord", COORD_AXIS[fk])
        if "birth" in fk:
            return "birth", ""
        if "email" in fk or (ck == "electronicaddress" and fk in ("userid", "email1", "email2")):
            return "email", ""
        if ck == "electronicaddress" and fk in ("web", "lan", "radio"):
            return "text", ""
        if any(m in fk for m in ("phone", "telephone", "mobile", "fax")) or (
                ck == "telephonenumber" and fk in ("localnumber", "areacode", "citycode", "countrycode",
                                                   "extension", "dialout", "internationalprefix", "itunumber")):
            return "phone", ""
        if fk in ("inn", "taxpayerid", "taxid", "tin", "innumber", "taxnumber", "taxpayernumber"):
            return "inn", ""
        if "snils" in fk:
            return "snils", ""
        if "ogrn" in fk:
            return "ogrn", ""
        if "name" in fk:
            if fk in ("nameplate", "nameplaterating") or ck in self.keep_name_classes:
                return "keep", ""
            if fk in PERSON_PART:
                return "person", PERSON_PART[fk]
            if ck in PERSON_CLASSES:
                return "person", ""
            if ck == "streetdetail" or fk == "streetname":
                return ("street", "") if fk in ("name", "streetname") else ("name", "object")
            if ck == "towndetail" or fk in ("townname", "cityname"):
                return "name", "place"
            return "name", "object"
        if ck == "streetdetail":
            if fk in ("number", "suitenumber", "flooridentification", "code", "buildingnumber"):
                return "digits", ""
            if fk in ("type", "prefix", "suffix", "withintownlimits"):
                return "keep", ""
            return "text", ""
        if ck == "towndetail":
            if fk in ("code", "section"):
                return "digits", ""
            if fk == "stateorprovince":
                return "name", "place"
            return "keep", ""
        if ck in ("streetaddress", "postaladdress") and fk in ("postalcode", "pobox", "zip"):
            return "digits", ""
        if any(m in fk for m in ("address", "street", "postalcode", "zipcode", "location") if m != "location")\
                or fk == "location":
            return "text", ""
        if any(m in fk for m in ID_FIELDS):
            return "digits", ""
        if any(fk == m or fk.endswith(m) or fk.startswith(m) for m in FREE_TEXT):
            return "text", ""
        return ("auto", "") if self.scan_unknown else ("keep", "")

    def _map_id(self, value: str) -> str:
        prefix = ""
        core = value
        if core.startswith("#"):
            prefix, core = "#", core[1:]
        if core.lower().startswith("urn:uuid:"):
            prefix, core = prefix + core[:9], core[9:]
        if core.startswith("_"):
            prefix, core = prefix + "_", core[1:]
        if not core:
            return value
        canon = core.lower()
        new = self.p.uuid_like(canon)
        if core.isupper():
            new = new.upper()
        return prefix + new

    def map_resource(self, value: str) -> str:
        v = value.strip()
        if v.startswith("#") or v.startswith("_") or v.lower().startswith("urn:uuid:"):
            self.stats["references_local"] += 1
            return self.map_id(v)
        if "://" in v:
            low = v.lower()
            if any(hint in low for hint in VOCAB_HINTS) and not UUID_RE.search(v.split("#")[-1]):
                self.stats["references_vocabulary_kept"] += 1
                return value
            if self.url_policy == "keep":
                self.stats["references_external_kept"] += 1
                return value
            base, sep, frag = v.partition("#")
            if sep and (frag.startswith("_") or UUID_RE.fullmatch(frag)):

                self.stats["references_external_anonymized"] += 1
                return self.p.url(base) + "#" + self.map_id(frag)
            new = self.p.url(v)
            if new != v:
                self.stats["references_external_anonymized"] += 1
            else:
                self.stats["references_external_kept"] += 1
            return new
        if ":" in v:
            self.stats["references_vocabulary_kept"] += 1
            return value
        self.stats["references_local"] += 1
        return self.map_id(v)

    def transform(self, action: str, arg: str, value: str) -> str:
        if not value.strip():
            return value
        if self.collect and action not in COLLECT_ACTIONS:
            return value
        lead = value[: len(value) - len(value.lstrip())]
        trail = value[len(value.rstrip()):]
        core = value.strip()
        p = self.p
        if action == "name":
            out = p.name(core, arg)
        elif action == "person":
            out = p.person(core, arg or None)
        elif action == "street":
            out = p.name(core, "street")
        elif action == "id":
            out = self.map_id(core)
        elif action == "text":
            out = p.text(core) if len(core) < 4096 else p._text(core)
        elif action == "email":
            out = p.email(core)
        elif action == "phone":
            out = p.phone(core)
        elif action in ("inn", "snils", "ogrn"):
            out = p.digits(core, action)
        elif action == "digits":
            out = p.digits(core)
        elif action == "coord":
            out = self._coord(core, arg)
        elif action == "birth":
            out = self._birth(core)
        elif action == "binary":
            out, mt, act = anonymize_base64(core, p.text, self.attach_mode)
            key = f"{mt}: {act}"
            self.stats["attachments"][key] = self.stats["attachments"].get(key, 0) + 1
        elif action == "auto":
            self.stats["unknown_fields_scanned"] += 1
            if CYR.search(core) or "@" in core or "://" in core:
                out = p.text(core)
                if out != core:
                    self.stats["unknown_fields_changed"] += 1
            else:
                return value
        else:
            return value
        f = self.stats["fields"]
        f[action] = f.get(action, 0) + 1
        return lead + out + trail

    def _coord(self, value: str, axis: str) -> str:
        if self.coord_policy == "zero":
            return "0"
        try:
            v = float(value)
        except ValueError:
            return self.p.text(value)
        decimals = len(value.split(".", 1)[1].lower().split("e")[0]) if "." in value else 0
        if axis in ("x", "y") and abs(v) <= 180:
            if axis == "y":
                r = ((v + self._coord_off["deg_y"] + 90) % 180) - 90
            else:
                r = ((v + self._coord_off["deg_x"] + 180) % 360) - 180
        else:
            r = v + self._coord_off.get("m_" + axis, 0)
        return f"{r:.{min(decimals, 12)}f}"

    def _birth(self, value: str) -> str:
        try:
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                return (date.fromisoformat(value) - self._birth_shift).isoformat()
            if re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}", value):
                return (datetime.strptime(value, "%d.%m.%Y") - self._birth_shift).strftime("%d.%m.%Y")
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            out = (dt - self._birth_shift).isoformat()
            return out.replace("+00:00", "Z") if value.endswith("Z") else out
        except ValueError:
            return self.p.text(value)

    def collect_keys(self, src: Path, byte_range=None, header: bytes = b"", root_qname: str = "") -> None:
        stack: list[list] = []
        classify = self.classify
        transform = self.transform
        cache: dict = {}

        def start(name, attrs):
            if stack:
                parent = stack[-1]
                cls = parent[1]
                parent[2] = None
            else:
                parent, cls = None, ""
            key = (name, cls, bool(attrs))
            info = cache.get(key)
            if info is None:
                loc = _local(name)
                is_obj = any(a in ("rdf:about", "rdf:ID") for a in attrs[::2])
                if is_obj or ("." not in loc and parent is not None):
                    info = (None, "", loc)
                elif "." in loc:
                    act, arg = classify(name, cls)
                    info = (act if act in COLLECT_ACTIONS else None, arg, cls)
                else:
                    info = (None, "", cls)
                cache[key] = info
            act, arg, cls2 = info
            stack.append([act, cls2, [] if act else None, arg])

        lower = self.lower_words
        find_lower = LOWER_WORD_RE.findall

        def end(name):
            fr = stack.pop()
            if fr[2]:
                value = "".join(fr[2])
                lower.update(find_lower(value))
                if fr[0] != "harvest":
                    transform(fr[0], fr[3], value)

        def chars(data):
            if stack:
                c = stack[-1][2]
                if c is not None:
                    c.append(data)

        p = expat.ParserCreate()
        p.buffer_text = True
        p.buffer_size = 1 << 20
        p.ordered_attributes = True
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
        with open(src, "rb") as f:
            if byte_range:
                f.seek(byte_range[0])
                remaining = byte_range[1] - byte_range[0]
                p.Parse(header, False)
            else:
                remaining = None
            while True:
                block = f.read(CHUNK if remaining is None else min(CHUNK, remaining))
                if not block:
                    break
                if remaining is not None:
                    remaining -= len(block)
                p.Parse(block, False)
            p.Parse(f"</{root_qname}>".encode("ascii") if byte_range else b"", True)

    def run(self, src: Path, dst: Path | None, progress=None, byte_range: tuple[int, int] | None = None,
            header: bytes = b"", root_qname: str = "") -> dict:
        t0 = time.perf_counter()
        self.reset_stats()
        fragment = byte_range is not None
        with open(src, "rb") as _f:
            has_bom = _f.read(3) == b"\xef\xbb\xbf"
        out_f = open(dst, "w", encoding="utf-8", newline="", buffering=1 << 22) if dst else None
        buf: list[str] = []
        w = buf.append
        root_depth = [0]
        stack: list[list] = []
        stats = self.stats
        objects = stats["objects"]
        classify = self.classify
        map_resource = self.map_resource
        map_id = self.map_id
        transform = self.transform

        def flush() -> None:
            if out_f is not None:
                out_f.write("".join(buf))
            buf.clear()

        def xmldecl(version, encoding, standalone):
            if fragment:
                return
            if has_bom:
                w("\ufeff")
            s = f'<?xml version="{version or "1.0"}" encoding="utf-8"'
            if standalone != -1:
                s += f' standalone="{"yes" if standalone else "no"}"'
            w(s + "?>\n")

        elem_cache: dict = {}
        pending = False

        def start(name, attrs):
            nonlocal pending
            if pending:
                w(">")
            if stack:
                parent = stack[-1]
                cls = parent[3]
                if parent[4] is not None:

                    w(_esc_text("".join(parent[4])))
                    parent[4] = None
                    parent[1] = None
            else:
                parent = None
                cls = ""
            if not attrs:

                key = (name, cls)
                info = elem_cache.get(key)
                if info is None:
                    loc = _local(name)
                    if "." in loc:
                        act, arg = classify(name, cls)
                        info = (None if act == "keep" else act, arg, cls)
                    else:
                        info = (None, "", loc if parent is not None else cls)
                    if len(elem_cache) < 100000:
                        elem_cache[key] = info
                action, arg, cls = info
                w("<" + name)
                pending = True
                stack.append([name, action, arg, cls, [] if action else None])
                return
            loc = _local(name)
            action = None
            arg = ""
            parts = ["<", name]
            is_obj = False
            for i in range(0, len(attrs), 2):
                an, av = attrs[i], attrs[i + 1]
                if an == "rdf:resource":
                    av = map_resource(av)
                elif an == "rdf:about" or an == "rdf:ID" or an == "rdf:nodeID":
                    is_obj = True
                    av = map_resource(av) if "://" in av else map_id(av)
                elif an.startswith("xmlns") or an in ("rdf:datatype", "xml:lang", "rdf:parseType"):
                    pass
                else:
                    a_act, a_arg = classify(an, loc)
                    if a_act not in ("keep", "binary"):
                        av = transform(a_act, a_arg, av)
                parts.append(' %s="%s"' % (an, _esc_attr(av)))
            if is_obj or ("." not in loc and parent is not None):
                cls = loc
                if is_obj:
                    objects[loc] = objects.get(loc, 0) + 1
            elif "." in loc:
                action, arg = classify(name, cls)
                if action == "keep":
                    action = None
                for i in range(0, len(attrs), 2):
                    if attrs[i] == "rdf:datatype" and "base64" in attrs[i + 1].lower():
                        action, arg = "binary", ""
            w("".join(parts))
            pending = True
            stack.append([name, action, arg, cls, [] if action else None])
            if len(buf) > FLUSH_ITEMS:
                flush()

        def end(name):
            nonlocal pending
            fr = stack.pop()
            chunks = fr[4]
            if pending:
                pending = False
                if chunks:
                    w(">")
                else:
                    w("/>")
                    return
            if chunks:
                w(_esc_text(transform(fr[1], fr[2], "".join(chunks))))
            w("</" + name + ">")
            if len(buf) > FLUSH_ITEMS:
                flush()

        def chars(data):
            nonlocal pending
            if pending:
                w(">")
                pending = False
            if stack:
                c = stack[-1][4]
                if c is not None:
                    c.append(data)
                    return
            w(_esc_text(data))

        def close_pending():
            nonlocal pending
            if pending:
                w(">")
                pending = False

        def comment(data):
            if fragment and root_depth[0] == 0:
                return
            close_pending()
            stats["comments"] += 1
            if self.comment_policy == "remove":
                return
            text = data if self.comment_policy == "keep" else self.p.text(data)
            w("<!--" + text.replace("--", "- -") + "-->" + ("" if stack else "\n"))

        def pi(target, data):
            if fragment and root_depth[0] == 0:
                return
            close_pending()
            w((f"<?{target} {data}?>" if data else f"<?{target}?>") + ("" if stack else "\n"))

        def doctype(*_a):
            raise ValueError("DTD/DOCTYPE во входном XML не поддерживается (защита от XXE и «billion laughs»).")

        if fragment:
            inner_start, inner_end = start, end

            def start(name, attrs):
                if root_depth[0] == 0:
                    root_depth[0] = 1
                    stack.append([name, None, "", "", None])
                    return
                inner_start(name, attrs)

            def end(name):
                nonlocal pending
                if len(stack) == 1:
                    stack.pop()
                    if pending:
                        w(">")
                        pending = False
                    return
                inner_end(name)

        parser = expat.ParserCreate()
        parser.buffer_text = True
        parser.buffer_size = 1 << 20
        parser.ordered_attributes = True
        parser.XmlDeclHandler = xmldecl
        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.CharacterDataHandler = chars
        parser.CommentHandler = comment
        parser.ProcessingInstructionHandler = pi
        parser.StartDoctypeDeclHandler = doctype
        parser.EntityDeclHandler = doctype
        try:
            parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        except AttributeError:
            pass

        try:
            self._feed(parser, src, byte_range, header, root_qname, progress, t0, w)
        finally:
            if out_f is not None and not out_f.closed:
                flush()
                out_f.close()
        elapsed = time.perf_counter() - t0
        return self._report(src, dst, elapsed)

    def _feed(self, parser, src, byte_range, header, root_qname, progress, t0, w) -> None:
        fragment = byte_range is not None
        size = os.path.getsize(src)
        done = 0
        last_report = t0
        tail = b""
        with open(src, "rb") as f:
            remaining = None
            if fragment:
                f.seek(byte_range[0])
                remaining = byte_range[1] - byte_range[0]
                parser.Parse(header, False)
            while True:
                block = f.read(CHUNK if remaining is None else min(CHUNK, remaining))
                if not block:
                    break
                if remaining is not None:
                    remaining -= len(block)
                tail = block[-2:]
                parser.Parse(block, False)
                done += len(block)
                if progress and time.perf_counter() - last_report > 2:
                    last_report = time.perf_counter()
                    progress(done, size, last_report - t0)
            if fragment:
                parser.Parse(f"</{root_qname}>".encode("ascii"), True)
            else:
                parser.Parse(b"", True)
        if tail.endswith(b"\n") and not fragment:
            w("\r\n" if tail.endswith(b"\r\n") else "\n")

    def _report(self, src, dst, elapsed: float) -> dict:
        stats = self.stats
        objects = stats["objects"]
        size = os.path.getsize(src)
        p = self.p
        return {
            "input_bytes": size,
            "output_bytes": os.path.getsize(dst) if dst else 0,
            "elapsed_seconds": round(elapsed, 2),
            "throughput_mb_s": round(size / 1e6 / elapsed, 1) if elapsed else None,
            "objects_total": sum(objects.values()),
            "object_classes": dict(sorted(objects.items(), key=lambda kv: -kv[1])),
            "replaced_values": stats["fields"],
            "references_local_rewritten": stats["references_local"],
            "references_external_anonymized": stats["references_external_anonymized"],
            "references_external_kept": stats["references_external_kept"],
            "references_vocabulary_kept": stats["references_vocabulary_kept"],
            "unknown_fields_scanned": stats["unknown_fields_scanned"],
            "unknown_fields_changed": stats["unknown_fields_changed"],
            "attachments": stats["attachments"],
            "xml_comments": stats["comments"],
            "dictionary": {
                "distinct_proper_words": len(p.words.assigned),
                "distinct_surnames": len(p.surnames.assigned),
                "distinct_streets": len(p.streets.assigned),
                "unique_names_registered": p.uniq.size,
                "name_collisions_resolved": p.stats["name_collisions_resolved"],
            },
        }
