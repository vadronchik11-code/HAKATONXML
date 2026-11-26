from __future__ import annotations

import sqlite3
from pathlib import Path
from xml.parsers import expat

from .engine import _local

def export(xml_path: Path, db_path: Path, protected=()) -> dict:
    db_path = Path(db_path).resolve()
    if db_path in {Path(p).resolve() for p in (xml_path, *protected)}:
        raise ValueError(f"--sqlite указывает на входной или выходной XML: {db_path}")
    if db_path.exists():
        with open(db_path, "rb") as f:
            if f.read(16) != b"SQLite format 3\x00":
                raise ValueError(f"{db_path} существует и не является базой SQLite — не перезаписываю")
    tmp = db_path.with_name(db_path.name + ".part")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(str(tmp))
    con.executescript(
        "PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;"
        "CREATE TABLE objects(id TEXT PRIMARY KEY, class TEXT NOT NULL);"
        "CREATE TABLE literals(id TEXT, property TEXT, value TEXT);"
        "CREATE TABLE links(id TEXT, property TEXT, target TEXT);"
    )
    objs, lits, links = [], [], []
    stack: list[list] = []
    counts = {"objects": 0, "literals": 0, "links": 0}

    def flush():
        con.executemany("INSERT OR IGNORE INTO objects VALUES (?,?)", objs)
        con.executemany("INSERT INTO literals VALUES (?,?,?)", lits)
        con.executemany("INSERT INTO links VALUES (?,?,?)", links)
        for k, lst in (("objects", objs), ("literals", lits), ("links", links)):
            counts[k] += len(lst)
            lst.clear()

    def start(name, attrs):
        parent = stack[-1] if stack else None
        subj = parent[0] if parent else ""
        for i in range(0, len(attrs), 2):
            if attrs[i] in ("rdf:about", "rdf:ID"):
                subj = attrs[i + 1].lstrip("#").lstrip("_")
                objs.append((subj, _local(name)))
            elif attrs[i] == "rdf:resource":
                v = attrs[i + 1]
                prop = _local(name)
                if v.startswith("#"):
                    links.append((subj, prop, v.lstrip("#").lstrip("_")))
                else:
                    lits.append((subj, prop, v))
        stack.append([subj, []])
        if len(lits) + len(links) > 50000:
            flush()

    def end(name):
        subj, chunks = stack.pop()
        text = "".join(chunks).strip()
        if text and "." in _local(name):
            lits.append((subj, _local(name), text))

    def chars(d):
        if stack:
            stack[-1][1].append(d)

    p = expat.ParserCreate()
    p.buffer_text = True
    p.ordered_attributes = True
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
    with open(xml_path, "rb") as f:
        while b := f.read(4 << 20):
            p.Parse(b, False)
        p.Parse(b"", True)
    flush()
    con.executescript("CREATE INDEX ix_lit ON literals(id); CREATE INDEX ix_links ON links(id);"
                      "CREATE INDEX ix_links_t ON links(target);")
    con.commit()
    con.close()
    tmp.replace(db_path)
    return {"database": str(db_path.name), **counts}
