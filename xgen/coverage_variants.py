"""Варианты XDTO и результат их проверки по нативной выгрузке."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from . import form_model, paths, variant_xml
from .errors import XgenError

VERDICTS = ("written", "default", "changed", "lost", "refused", "not in the source")
FIELDS = ("area", "type", "property", "value")


def _catalog(model, rules):
    fm = model.form_model
    if not fm:
        raise XgenError(model.form_model_error or "Нет модели форм платформы")
    profile = form_model.profile()["model"]
    removed = profile.get("removed_enum_values", {})
    extra = rules["extra_excluded_pairs"].get(fm.get("platform_version"), [])
    excluded = Counter(form=fm.get("ignored_count", 0))
    variants = set()

    def add(area, kind, prop, typ, enums):
        if prop in rules["extension_only"]:
            excluded["extension"] += 1
            return
        key = (area, kind, prop)
        if area == "md" and typ == "ExternalProperty":
            excluded["body"] += 1
        elif area == "md" and kind + "." + prop in extra:
            excluded["extra"] += 1
        else:
            variants.add((*key, ""))
        values = ("true", "false") if typ == "boolean" else enums.get(typ, ())
        for value in values:
            if value and value not in removed.get(typ, ()):
                variants.add((*key, value))

    for kind, props in model.kinds.items():
        if kind in rules["service_kinds"]:
            excluded["service"] += len(props)
            continue
        for prop in props:
            add("md", kind, prop.name, prop.type_name, model.enums)
    enums = {**model.enums, **fm["enums"]}
    kinds = {item["element"]: item["properties"] for item in fm["kinds"]}
    kinds["Form"] = fm["root_properties"]
    declared = set()
    for kind, props in kinds.items():
        for prop in props:
            add("form", kind, prop["name"], prop["type"], enums)
            if prop.get("default") and not prop.get("inferred_default"):
                declared.add(("form", kind, prop["name"], prop["default"]))
    return variants, excluded, set(kinds), declared


def _refusals(path, variants):
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f, delimiter=";", strict=True)
        if not set((*FIELDS, "message")).issubset(rows.fieldnames or ()):
            raise XgenError("Для отказов нужны столбцы area;type;property;value;message")
        for row in rows:
            key = tuple(row[k] for k in FIELDS)
            if key not in variants or not (row["message"] or "").strip() or None in row:
                raise XgenError("Ошибка в списке отказов, строка %d — %s" % (rows.line_num, key))
            result.setdefault(key, ("refused", path.name, row["message"]))
    return result


def _observe(variants, observations):
    # Сохраняем лучший пример, при равенстве выбираем файл по имени.
    seen = {}
    priority = ("written", "changed", "omitted", "lost")

    def record(key, verdict, place, reason):
        sample = (priority.index(verdict), place, reason)
        if key in variants and (key not in seen or sample < seen[key]):
            seen[key] = sample

    for area, kind, source, native, place in observations:
        for name, value in source.items():
            prop = (area, kind, name)
            pair = (*prop, "")
            key = (*prop, value)
            if native is None or name not in native:
                if native is None:
                    reason = "В выгрузке нет объекта или элемента"
                    status = "lost"
                else:
                    reason = "Элемент вернулся без свойства"
                    status = "omitted"
                record(pair, status, place, reason)
                if value:
                    record(key, status, place, reason)
                continue
            record(pair, "written", place, "")
            if value and key in variants:
                returned = native[name]
                if returned == value:
                    record(key, "written", place, "")
                else:
                    record(key, "changed", place, "В выгрузке — " + (returned or "пустое значение"))
    return {key: (priority[n], place, reason) for key, (n, place, reason) in seen.items()}


def _resolve(variants, seen, refused, declared):
    # Контроль может встретиться позже, в том числе в другой конфигурации.
    controls = {}
    missing = Counter()
    for key in sorted(seen):
        verdict, place, _ = seen[key]
        if key[-1] and verdict == "written":
            controls[key[:3]] = (key[-1], place)
        if key[-1] and verdict == "omitted":
            missing[key[:3]] += 1
    for key in sorted(variants):
        verdict, place, reason = refused.get(key, seen.get(
            key, ("not in the source", "", "В исходных XML нет примера")))
        if verdict == "omitted":
            verdict = "lost"
            if key[-1] and key[:3] in controls:
                if missing[key[:3]] == 1 or key in declared:
                    verdict = "default"
                    reason += ". Сохранилось значение %s в %s" % controls[key[:3]]
                    if missing[key[:3]] > 1:
                        reason += ". Из пропущенных значений это умолчание по схеме"
                else:
                    reason += ". Пропало несколько значений, умолчание не подтверждено"
            elif key[-1]:
                reason += ". Нет другого сохранённого значения"
        yield (*key, verdict, place, reason)


def _markdown(rows, excluded, version):
    lines = ["# Варианты XDTO " + version, "", "Всего вариантов — %d." % len(rows), "",
             "## Исключённые пары", "",
             "- Служебные виды — %d" % excluded["service"],
             "- Только для расширений — %d" % excluded["extension"],
             "- Свойства форм, которые платформа не выгружает — %d" % excluded["form"],
             "- Свойства-тела и дополнительные исключения — %d "
             "(ExternalProperty — %d, пары без примеров в исходном замере — %d)"
             % (excluded["body"] + excluded["extra"], excluded["body"], excluded["extra"])]
    for area, title in (("md", "Метаданные"), ("form", "Элементы форм")):
        counts = defaultdict(Counter)
        for section, kind, _, value, verdict, _, _ in rows:
            if section == area:
                counts[kind]["Значения" if value else "Пары"] += 1
                counts[kind][verdict] += 1
        lines += ["", "## " + title, "", "| Тип | Пары | Значения | " + " | ".join(VERDICTS) + " |",
                  "|---|" + "---:|" * (2 + len(VERDICTS))]
        total = sum(counts.values(), Counter())
        for name, group in [*sorted(counts.items()), ("Итого", total)]:
            numbers = [str(group[key]) for key in ("Пары", "Значения", *VERDICTS)]
            lines.append("| %s | %s |" % (name, " | ".join(numbers)))
    return "\n".join(lines) + "\n"


def report(model, pairs, dst: Path, refusals=None):
    """Записать оба отчёта и вернуть число вариантов по каждому вердикту."""
    for target in (dst / "variants.csv", dst / "summary.md"):
        if target.is_symlink() or (refusals and target.exists() and target.samefile(refusals)):
            raise XgenError("Небезопасный путь отчёта %s" % target)
    rules = json.loads((paths.DATA / "coverage_variants.json").read_text(encoding="utf-8"))
    variants, excluded, kinds, declared = _catalog(model, rules)
    refused = _refusals(refusals, variants) if refusals else {}
    observations = variant_xml.observations(pairs, rules["form_aliases"], kinds)
    seen = _observe(variants, observations)
    rows = list(_resolve(variants, seen, refused, declared))
    version = model.form_model.get("platform_version") or ""
    dst.mkdir(parents=True, exist_ok=True)
    with (dst / "variants.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow((*FIELDS, "verdict", "place", "reason"))
        writer.writerows(rows)
    (dst / "summary.md").write_text(_markdown(rows, excluded, version), encoding="utf-8")
    return Counter(row[4] for row in rows)
