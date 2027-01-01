"""Варианты XDTO и результат их проверки по нативной выгрузке."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from . import form_model, paths, variant_xml
from .errors import XgenError

VERDICTS = ("written", "empty only", "default", "changed", "lost", "refused", "not in the source")
FIELDS = ("area", "type", "property", "value")


def _catalog(model, rules):
    fm = model.form_model
    if not fm:
        raise XgenError(model.form_model_error or "Нет модели форм платформы")
    profile = form_model.profile()["model"]
    removed = profile.get("removed_enum_values", {})
    extra = rules["extra_excluded_pairs"].get(fm.get("platform_version"), [])
    excluded = Counter(fm.get("excluded", {}))
    excluded.setdefault("form", fm.get("ignored_count", 0))
    variants = set()
    declared = {}

    def add(area, kind, prop, typ, enums):
        values = ("true", "false") if typ == "boolean" else enums.get(typ, ())
        if area == "md" and kind in rules["service_kinds"]:
            excluded["service"] += 1
            excluded["service_values"] += len(values)
            return
        if prop in rules["extension_only"]:
            excluded["extension"] += 1
            excluded["extension_values"] += len(values)
            return
        key = (area, kind, prop)
        if area == "md" and typ == "ExternalProperty":
            excluded["body"] += 1
        elif area == "md" and kind + "." + prop in extra:
            excluded["extra"] += 1
        else:
            variants.add((*key, ""))
        for value in values:
            if not value:
                excluded["empty"] += 1
            elif value in removed.get(typ, ()):
                excluded["removed"] += 1
            else:
                variants.add((*key, value))

    for kind, props in model.kinds.items():
        for prop in props:
            add("md", kind, prop.name, prop.type_name, model.enums)
            if prop.default is not None:
                declared["md", kind, prop.name] = prop.default
    enums = {**model.enums, **fm["enums"]}
    kinds = {item["element"]: item["properties"] for item in fm["kinds"]}
    kinds["Form"] = fm["root_properties"]
    for kind, props in kinds.items():
        for prop in props:
            add("form", kind, prop["name"], prop["type"], enums)
            if prop.get("default") is not None and not prop.get("inferred_default"):
                declared["form", kind, prop["name"]] = prop["default"]
    return variants, excluded, set(kinds), declared


def _refusals(path, variants, version):
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f, delimiter=";", strict=True)
        if not set((*FIELDS, "message")).issubset(rows.fieldnames or ()):
            raise XgenError("Для отказов нужны столбцы area;type;property;value;message")
        for row in rows:
            if row.get("platform_version") and row["platform_version"] != version:
                continue
            key = tuple(row[k] for k in FIELDS)
            if key not in variants or not (row["message"] or "").strip() or None in row:
                raise XgenError("Ошибка в списке отказов, строка %d — %s" % (rows.line_num, key))
            result.setdefault(key, ("refused", path.name, row["message"]))
    return result


def _observe(variants, observations):
    # Сохраняем лучший пример, при равенстве выбираем файл по имени.
    seen = {}
    priority = ("written", "empty only", "changed", "omitted", "lost")
    proven = defaultdict(set)
    bare = {}
    omitted = defaultdict(set)
    domains = defaultdict(set)
    for area, kind, name, value in variants:
        if value:
            domains[area, kind].add(name)

    def record(key, verdict, place, reason, empty=False):
        # Пустой тег не должен скрывать потерю непустого значения.
        sample = (empty, priority.index(verdict), place, reason)
        if key in variants and (key not in seen or sample < seen[key]):
            seen[key] = sample

    for area, kind, source, native, place in observations:
        if native is not None:
            for name in domains[area, kind] - source.keys() - native.keys():
                prop = (area, kind, name)
                bare[prop] = min(place, bare.get(prop, place))
        for name, nodes in source.items():
            prop = (area, kind, name)
            pair = (*prop, "")
            if pair not in variants and name not in domains[area, kind]:
                continue
            if native is None:
                status, reason = "lost", "В выгрузке нет объекта или элемента"
            else:
                status, reason = variant_xml.compare(nodes, native.get(name))
            if status in ("written", "empty only"):
                proven[pair].add("empty" if status == "empty only" else "nonempty")
            record(pair, status, place, reason, variant_xml.empty(nodes))
            value = variant_xml.scalar(nodes)
            if value and (*prop, value) in variants:
                if status == "omitted":
                    omitted[prop].add(value)
                record((*prop, value), status, place, reason)
    samples = {key: (priority[n], place, reason)
               for key, (_, n, place, reason) in seen.items()}
    return samples, proven, bare, omitted


def _omission(key, declared, controls, omitted, bare):
    prop, value = key[:3], key[-1]
    reason = "Элемент вернулся без свойства. "
    if not value:
        return "lost", reason + "Нет сохранённого примера"
    if prop in declared and declared[prop] != value:
        return "lost", reason + "В модели другое умолчание — " + declared[prop]
    if prop not in declared and len(omitted[prop]) > 1:
        return "lost", reason + "Пропало несколько значений, умолчание неизвестно"
    if prop not in bare:
        return "lost", reason + "Нет примера без свойства и на входе, и в выгрузке"
    if prop not in controls:
        return "lost", reason + "Нет другого сохранённого значения"
    reason += "Свойство отсутствует в обоих XML в %s. " % bare[prop]
    reason += "Сохранилось значение %s в %s" % controls[prop]
    return "default", reason


def _resolve(variants, evidence, refused, declared):
    # Контроль может встретиться позже, в том числе в другой конфигурации.
    seen, proven, bare, omitted = evidence
    controls = {}
    for key in sorted(seen):
        verdict, place, _ = seen[key]
        if key[-1] and verdict == "written":
            controls[key[:3]] = (key[-1], place)
    for key in sorted(variants):
        verdict, place, reason = seen.get(
            key, ("not in the source", "", "В исходных XML нет примера"))
        if verdict == "omitted":
            verdict, reason = _omission(key, declared, controls, omitted, bare)
        if key in refused and verdict in ("lost", "not in the source"):
            verdict, place, reason = refused[key]
        matches = ",".join(sorted(proven.get(key, ())))
        if matches == "empty" and verdict != "empty only":
            reason += ". Совпало только пустое значение"
        yield (*key, verdict, place, reason, matches)


def _markdown(rows, excluded, version):
    empty = sum(row[7] == "empty" for row in rows)
    lines = ["# Варианты XDTO " + version, "", "Всего вариантов — %d." % len(rows),
             "Пар, у которых совпало только пустое значение, — %d." % empty, "",
             "## Исключения", "", "| Причина | Пары | Значения |", "|---|---:|---:|"]
    for group, reason in (
        ("service", "Служебные виды"),
        ("extension", "Только для расширений"),
        ("attribute", "XML-атрибуты и идентификаторы элементов форм"),
        ("complex", "Свойства форм без простого представления значения"),
        ("form", "Свойства форм, которые платформа не выгружает"),
        ("body", "Внешние тела (ExternalProperty)"),
        ("extra", "Пары без примеров в исходном замере, значения оставлены"),
    ):
        lines.append("| %s | %d | %d |" % (reason, excluded[group], excluded[group + "_values"]))
    lines.append("| Значения, которые платформа не принимает (профиль форм) | 0 | %d |"
                 % excluded["removed"])
    lines.append("| Пустые значения перечислений, поле value занято парой | 0 | %d |"
                 % excluded["empty"])
    for area, title in (("md", "Метаданные"), ("form", "Элементы форм")):
        counts = defaultdict(Counter)
        for section, kind, _, value, verdict, *_ in rows:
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
    version = model.form_model.get("platform_version") or ""
    refused = _refusals(refusals, variants, version) if refusals else {}
    evidence = _observe(variants, variant_xml.observations(pairs, kinds))
    rows = list(_resolve(variants, evidence, refused, declared))
    dst.mkdir(parents=True, exist_ok=True)
    with (dst / "variants.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow((*FIELDS, "verdict", "place", "reason", "proven", "platform_version"))
        writer.writerows((*row, version) for row in rows)
    (dst / "summary.md").write_text(_markdown(rows, excluded, version), encoding="utf-8")
    return Counter(row[4] for row in rows)
