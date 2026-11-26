from __future__ import annotations

import multiprocessing as mp
from xml.parsers import expat
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from .engine import Anonymizer
from .resources import worker_stats

_OBJ_START = re.compile(rb"\n[ \t]*<[A-Za-z_][\w.\-]*:?[\w.\-]*\s+rdf:(?:about|ID)\s*=")
_ROOT = re.compile(rb"<(?![?!])([A-Za-z_][\w.\-]*(?::[\w.\-]+)?)[^>]*>", re.S)

def split_points(path: Path, parts: int) -> tuple[bytes, str, list[tuple[int, int]]] | None:
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(1 << 20)
        m = _ROOT.search(head)
        if not m or head[m.end() - 2:m.end()] == b"/>":
            return None
        header, root = head[:m.end()], m.group(1).decode("ascii")
        f.seek(max(0, size - 4096))
        tail = f.read()
        close = tail.rfind(f"</{root}>".encode("ascii"))
        if close < 0:
            return None
        body_end = max(0, size - 4096) + close
        bounds = [m.end()]
        for k in range(1, parts):
            pos = m.end() + (body_end - m.end()) * k // parts
            f.seek(pos)
            window = f.read(1 << 22)
            mm = _OBJ_START.search(window)
            if not mm:
                continue
            cut = pos + mm.start() + 1
            if cut > bounds[-1] and cut < body_end:
                bounds.append(cut)
        bounds.append(body_end)
    ranges = [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]
    return header, root, ranges

def _collect(args):
    cfg, src, rng, header, root = args
    an = Anonymizer(cfg, collect=True)
    an.collect_keys(Path(src), byte_range=rng, header=header, root_qname=root)
    res = {name: list(reg.assigned) for name, reg in an.p.registries().items()}
    res["_lower"] = list(an.lower_words)
    res["_stats"] = worker_stats()
    return res

_FROZEN = None

def _init_worker(cfg, keys):
    global _FROZEN
    an = Anonymizer(cfg)
    an.p.add_common(keys.get("_lower", ()))
    for name, reg in an.p.registries().items():
        reg.preload(keys.get(name, ()))
    _FROZEN = an

def _rewrite(args):
    src, rng, header, root, part = args
    an = _FROZEN
    rep = an.run(Path(src), Path(part), byte_range=rng, header=header, root_qname=root)
    late = sum(r.late for r in an.p.registries().values())
    rep["late_keys"] = late - getattr(an, "_late_seen", 0)
    an._late_seen = late
    rep["_stats"] = worker_stats()
    return rep

def _merge_counts(dst: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, dict):
            _merge_counts(dst.setdefault(k, {}), v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            dst[k] = dst.get(k, 0) + v

def run_parallel(cfg: dict, src: Path, dst: Path, workers: int, progress=None) -> dict:
    t0 = time.perf_counter()
    sp = split_points(src, workers * 4)
    if sp is None or len(sp[2]) < 2:
        return _sequential(cfg, src, dst, progress, t0, "файл не делится на части")
    header, root, ranges = sp
    try:
        return _parallel(cfg, src, dst, workers, progress, t0, header, root, ranges)
    except Exception as exc:

        return _sequential(cfg, src, dst, progress, t0, f"разбиение невозможно ({exc})")

def _sequential(cfg, src, dst, progress, t0, reason):
    col = Anonymizer(cfg, collect=True)
    col.collect_keys(src)
    keys = {name: set(reg.assigned) for name, reg in col.p.registries().items()}
    keys["_lower"] = col.lower_words
    _init_worker(cfg, keys)
    t1 = time.perf_counter()
    rep = _FROZEN.run(src, dst, progress)
    rep["late_keys"] = sum(r.late for r in _FROZEN.p.registries().values())
    rep.update({"workers": 1, "parts": 1, "sequential_reason": reason,
                "phase_collect_seconds": round(t1 - t0, 2),
                "phase_rewrite_seconds": round(time.perf_counter() - t1, 2),
                "elapsed_seconds": round(time.perf_counter() - t0, 2), "worker_processes": [],
                "dictionary": {name: len(v) for name, v in keys.items()}})
    rep["throughput_mb_s"] = round(rep["input_bytes"] / 1e6 / max(rep["elapsed_seconds"], 1e-9), 1)
    return rep

def _parallel(cfg, src, dst, workers, progress, t0, header, root, ranges):
    ctx = mp.get_context("spawn")
    tmpdir = Path(tempfile.mkdtemp(prefix="cimanon-", dir=str(dst.parent)))
    try:
        with ctx.Pool(workers) as pool:
            keys: dict[str, set] = {}
            wstats: dict[tuple, dict] = {}
            for res in pool.imap_unordered(_collect, [(cfg, str(src), r, header, root) for r in ranges]):
                st = res.pop("_stats")
                prev = wstats.get(("collect", st["pid"]))
                if prev is None or st["cpu_s"] >= prev["cpu_s"]:
                    wstats[("collect", st["pid"])] = st
                for name, lst in res.items():
                    keys.setdefault(name, set()).update(lst)
        t_collect = time.perf_counter() - t0
        parts = [tmpdir / f"part{i:05d}.xml" for i in range(len(ranges))]
        reports = []
        with ctx.Pool(workers, initializer=_init_worker, initargs=(cfg, keys)) as pool:
            jobs = [(str(src), r, header, root, str(p)) for r, p in zip(ranges, parts)]
            for i, rep in enumerate(pool.imap(_rewrite, jobs)):
                st = rep.pop("_stats")
                prev = wstats.get(("rewrite", st["pid"]))
                if prev is None or st["cpu_s"] >= prev["cpu_s"]:
                    wstats[("rewrite", st["pid"])] = st
                reports.append(rep)
                if progress:
                    progress(ranges[i][1], os.path.getsize(src), time.perf_counter() - t0)

        head_an = Anonymizer(cfg)
        head_tmp = tmpdir / "head.xml"
        head_src = tmpdir / "head_src.xml"
        head_src.write_bytes(header + f"</{root}>".encode("ascii"))
        head_an.run(head_src, head_tmp)
        head_text = head_tmp.read_text(encoding="utf-8").rstrip()
        if head_text.endswith("/>"):
            head_text = head_text[:-2] + ">"
        else:
            head_text = head_text[: head_text.rfind("</")]
        with open(dst, "wb") as out:
            out.write(head_text.encode("utf-8"))
            for p in parts:
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, out, 1 << 22)
            out.write(f"</{root}>\n".encode("ascii"))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    total: dict = {}
    for r in reports:
        _merge_counts(total, {k: v for k, v in r.items() if k in (
            "object_classes", "replaced_values", "references_local_rewritten", "references_external_anonymized",
            "references_external_kept", "references_vocabulary_kept", "unknown_fields_scanned",
            "unknown_fields_changed", "attachments", "xml_comments", "late_keys")})
    elapsed = time.perf_counter() - t0
    size = os.path.getsize(src)
    total.update({
        "input_bytes": size,
        "output_bytes": os.path.getsize(dst),
        "elapsed_seconds": round(elapsed, 2),
        "throughput_mb_s": round(size / 1e6 / elapsed, 1),
        "workers": workers,
        "parts": len(ranges),
        "phase_collect_seconds": round(t_collect, 2),
        "phase_rewrite_seconds": round(elapsed - t_collect, 2),
        "worker_processes": [dict(phase=ph, **st) for (ph, _), st in sorted(wstats.items())],
        "objects_total": sum(total.get("object_classes", {}).values()),
        "dictionary": {name: len(v) for name, v in keys.items()},
    })
    total["object_classes"] = dict(sorted(total.get("object_classes", {}).items(), key=lambda kv: -kv[1]))
    return total
