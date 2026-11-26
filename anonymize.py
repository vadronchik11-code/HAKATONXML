from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from cimanon.config import ConfigError, load_config
from cimanon import summary
from cimanon.parallel import run_parallel
from cimanon.resources import cpu_seconds, machine_info, peak_rss_mb
from cimanon.summary import resources_block

def rep_path_for(args, dst: Path) -> Path:
    return (args.report or dst.with_name(dst.name + ".report.json")).resolve()

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Детерминированное обезличивание CIM/RDF XML.")
    ap.add_argument("input", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--config", type=Path, help="JSON-конфигурация (см. config.example.json)")
    ap.add_argument("--seed", help="секретный ключ (перекрывает seed из конфигурации)")
    ap.add_argument("--language", help="язык синтетических значений: ru, en или свой dictionaries/<язык>.json")
    ap.add_argument("--force", action="store_true", help="перезаписать существующий результат")
    ap.add_argument("--verify", action="store_true", help="после обработки выполнить полную проверку (ещё 2 прохода)")
    ap.add_argument("--sqlite", type=Path, help="дополнительно загрузить результат в реляционную БД SQLite")
    ap.add_argument("--report", type=Path, help="путь отчёта (по умолчанию <output>.report.json)")
    ap.add_argument("--workers", type=int, default=0,
                    help="число процессов (по умолчанию — все ядра; 1 — без параллельности)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config, args.seed, args.language)
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2
    src, dst = args.input.resolve(), args.output.resolve()
    if not src.is_file():
        print(f"Нет входного файла: {src}", file=sys.stderr)
        return 2
    if src == dst:
        print("Входной и выходной файлы должны различаться.", file=sys.stderr)
        return 2
    if args.sqlite and args.sqlite.resolve() in (src, dst):
        print("--sqlite не может указывать на входной или выходной XML.", file=sys.stderr)
        return 2
    if dst.exists() and not args.force:
        print(f"{dst} уже существует (используйте --force).", file=sys.stderr)
        return 2
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")

    def progress(done: int, total: int, elapsed: float) -> None:
        if not args.quiet:
            pct = 100 * done / total if total else 100
            speed = done / 1e6 / elapsed if elapsed else 0
            eta = (total - done) / 1e6 / speed if speed else 0
            print(f"\r  {pct:5.1f}%  {speed:6.1f} МБ/с  осталось ~{eta:4.0f} с", end="", file=sys.stderr, flush=True)

    workers = args.workers or os.cpu_count() or 1
    t_start = time.perf_counter()
    try:
        report = run_parallel(cfg, src, tmp, workers, progress)
    except Exception as exc:
        if tmp.exists():
            tmp.unlink()
        print(f"\nОшибка обработки: {exc}", file=sys.stderr)
        return 1
    tmp.replace(dst)
    if not args.quiet:
        print(file=sys.stderr)
    report.update({"input": src.name, "output": dst.name, "language": cfg["language"],
                   "coordinates": cfg["coordinates"], "attachments_mode": cfg["attachments"],
                   "machine": machine_info()})

    if args.verify:
        from cimanon.verify import verify
        if not args.quiet:
            print("  Проверка результата (--verify)…", file=sys.stderr, flush=True)
        t = time.perf_counter()
        report["verification"] = verify(src, dst, cfg)
        report["verification"]["seconds"] = round(time.perf_counter() - t, 2)
    if args.sqlite:
        from cimanon.sqlite_export import export
        t = time.perf_counter()
        report["sqlite"] = export(dst, args.sqlite, protected=(src, dst, rep_path_for(args, dst)))
        report["sqlite"]["seconds"] = round(time.perf_counter() - t, 2)

    wall = time.perf_counter() - t_start
    report["total_seconds"] = round(wall, 2)
    report["resources"] = resources_block(report, peak_rss_mb(), cpu_seconds(), wall,
                                          report["machine"].get("ram_gb"))

    rep_path = args.report or dst.with_name(dst.name + ".report.json")
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    text = summary.build(report)
    sum_path = rep_path.with_name(dst.name + ".summary.txt")
    sum_path.write_text(text + "\n", encoding="utf-8")
    if not args.quiet:
        print(text)
        print(f"Сводка сохранена: {sum_path}\nПодробный отчёт: {rep_path}")
    if args.verify and not report["verification"]["ok"]:
        return 3
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
