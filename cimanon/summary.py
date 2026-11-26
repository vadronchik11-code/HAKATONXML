from __future__ import annotations

CHECK_TITLES = {
    "element_counts_equal": "XML корректен, число элементов каждого тега совпадает",
    "class_counts_equal": "число объектов каждого CIM-класса совпадает (ПС/ТП/ЛЭП/РП, абоненты…)",
    "graph_isomorphic_by_id_mapping": "граф связей идентичен с точностью до переименования вершин",
    "no_dangling_references": "нет ссылок на несуществующие объекты",
    "technical_values_unchanged": "технические значения (нагрузки, длины, типы абонентов…) не изменены",
    "name_uniqueness_preserved": "уникальность наименований сохранена (нет склеек и коллизий)",
    "no_original_name_values_in_output": "ни один объект не сохранил исходное наименование",
    "no_original_proper_words_in_output": "ни одно исходное имя собственное не встречается в результате",
}

FIELD_TITLES = {
    "name": "наименования объектов и юрлиц",
    "person": "ФИО (физлица, сотрудники)",
    "street": "улицы",
    "digits": "номера (инв., заводские, л/с, ТП/ПС, коды…)",
    "inn": "ИНН", "snils": "СНИЛС", "ogrn": "ОГРН",
    "phone": "телефоны", "email": "email",
    "text": "свободный текст (описания, комментарии, адреса)",
    "auto": "поля с неизвестными именами (проверены на ПДн)",
    "id": "идентификаторы mRID",
    "coord": "координаты", "birth": "даты рождения",
    "binary": "вложения",
}

ACTION_TITLES = {
    "text-anonymized": "текст обезличен",
    "office-text-anonymized": "текст и подписи внутри обезличены",
    "replaced-with-placeholder": "заменено заглушкой того же типа",
}

def _short_mt(mt: str) -> str:
    return {"application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
            "application/vnd.oasis.opendocument": "odt/ods",
            "application/zip": "zip (схемы и др.)"}.get(mt, mt)

def _mb(b: float) -> str:
    return f"{b / 1e6:,.1f} МБ".replace(",", " ")

def _n(x) -> str:
    return f"{x:,}".replace(",", " ")

def _t(sec: float) -> str:
    if sec < 60:
        return f"{sec:.1f} с"
    m, s = divmod(sec, 60)
    return f"{int(m)} мин {s:04.1f} с" if m < 60 else f"{int(m // 60)} ч {int(m % 60)} мин"

def build(report: dict) -> str:
    L: list[str] = []
    a = L.append
    mi = report.get("machine", {})
    a("=" * 72)
    a("ИТОГ ОБЕЗЛИЧИВАНИЯ")
    a("=" * 72)
    a(f"Вход:      {report.get('input')}  ({_mb(report['input_bytes'])})")
    a(f"Результат: {report.get('output')}  ({_mb(report['output_bytes'])})")
    a(f"Компьютер: {mi.get('os')}, {mi.get('cpu')}, {mi.get('logical_cpus')} лог. ядер, "
      f"ОЗУ {mi.get('ram_gb')} ГБ, Python {mi.get('python')}")
    a("")

    a("1. КАЧЕСТВО ОБЕЗЛИЧИВАНИЯ")
    v = report.get("verification")
    if v:
        d = v["details"]
        for key, ok in v["checks"].items():
            a(f"   [{'OK' if ok else '!!'}] {CHECK_TITLES.get(key, key)}")
        a(f"   Проверено: элементов {_n(d['elements'])}, объектов {_n(d['objects'])}, "
          f"связей {_n(d['edges'])}, технических значений {_n(d['technical_values_compared'])}")
        a(f"   Висячих ссылок: в исходнике {d['dangling_in_source']}, в результате {d['dangling_in_output']}")
        a(f"   ИТОГ: {'ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ' if v['ok'] else 'ЕСТЬ ЗАМЕЧАНИЯ — см. verification в .report.json'}")
        if not v["ok"]:
            for ex in d.get("leak_examples", [])[:10]:
                a(f"      пример: {ex}")
    else:
        a("   Проверка не выполнялась — запустите с ключом --verify.")
    a("   Заменено значений:")
    for k, c in sorted(report.get("replaced_values", {}).items(), key=lambda kv: -kv[1]):
        a(f"     {FIELD_TITLES.get(k, k):<52} {_n(c):>12}")
    att = report.get("attachments") or {}
    if att:
        a("   Вложения (тип: действие):")
        for k, c in sorted(att.items(), key=lambda kv: -kv[1]):
            mt, _, act = k.partition(": ")
            a(f"     {_short_mt(mt):<22} {ACTION_TITLES.get(act, act):<44} {_n(c):>7}")
    a(f"   Ссылки: локальных переписано {_n(report.get('references_local_rewritten', 0))}, "
      f"внешних обезличено {_n(report.get('references_external_anonymized', 0))}, "
      f"на словари CIM оставлено {_n(report.get('references_vocabulary_kept', 0))}")
    a("")

    a("2. СКОРОСТЬ")
    el = report["elapsed_seconds"]
    a(f"   Обезличивание:  {_t(el)}  ({report.get('throughput_mb_s')} МБ/с, процессов: {report.get('workers')})")
    if "phase_collect_seconds" in report:
        a(f"     фаза сбора словаря замен: {_t(report['phase_collect_seconds'])}; "
          f"переписывание: {_t(report.get('phase_rewrite_seconds', 0))}")
    if v:
        a(f"   Проверка --verify: {_t(v.get('seconds', 0))}")
    if report.get("sqlite"):
        a(f"   Загрузка в SQLite: {_t(report['sqlite'].get('seconds', 0))}")
    total = report.get("total_seconds", el)
    a(f"   Всего:           {_t(total)}")
    speed = report.get("throughput_mb_s") or 0
    if speed:
        a(f"   Оценка для 10 ГБ на этом компьютере: ~{_t(10_000 / speed)} (без проверки)")
    a("")

    a("3. РЕСУРСОЁМКОСТЬ")
    r = report.get("resources", {})
    a(f"   Процессорное время: {_t(r.get('cpu_seconds_total', 0))} "
      f"(средняя загрузка {r.get('avg_cores_busy', 0):.2f} ядра из {mi.get('logical_cpus')})")
    a(f"   Пиковая память: главный процесс {r.get('main_peak_mb')} МБ; "
      f"процесс-обработчик до {r.get('worker_peak_mb_max')} МБ")
    a(f"   Одновременно в пике не более ~{r.get('peak_total_mb_upper')} МБ "
      f"({r.get('peak_share_of_ram', '—')} ОЗУ); от размера модели не зависит (потоковая обработка)")
    a(f"   Диск: результат {_mb(report['output_bytes'])} + временные части того же объёма во время работы")
    a("=" * 72)
    return "\n".join(L)

def resources_block(report: dict, main_peak_mb: float, main_cpu_s: float, wall_s: float, ram_gb) -> dict:
    ws = report.get("worker_processes", [])
    by_phase: dict[str, list] = {}
    for w in ws:
        by_phase.setdefault(w["phase"], []).append(w)
    worker_cpu = sum(w["cpu_s"] for w in ws)
    worker_peak = max((w["peak_mb"] for w in ws), default=0.0)
    concurrent = max((sum(w["peak_mb"] for w in lst) for lst in by_phase.values()), default=0.0)
    upper = round(main_peak_mb + concurrent, 1)
    cpu_total = round(main_cpu_s + worker_cpu, 1)
    return {
        "cpu_seconds_total": cpu_total,
        "cpu_seconds_main": round(main_cpu_s, 1),
        "cpu_seconds_workers": round(worker_cpu, 1),
        "avg_cores_busy": round(cpu_total / wall_s, 2) if wall_s else 0,
        "main_peak_mb": main_peak_mb,
        "worker_peak_mb_max": worker_peak,
        "peak_total_mb_upper": upper,
        "peak_share_of_ram": f"{100 * upper / (ram_gb * 1024):.1f} %" if ram_gb else None,
    }
