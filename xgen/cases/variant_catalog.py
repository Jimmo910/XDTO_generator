"""Каталог кейсов режима `gen variants`: дельта поверх базовой идентичности.

Модуль не рендерит XML и не пишет файлы: он собирает нормализованные
описания кейсов (key, family, property, value, overrides) из существующих
продюсеров (`cases/variants.py` и далее по семействам). Фактическая дельта и
её совпадение с заявленной проверяются сборщиком `xgen/variants/build.py`.
"""

from __future__ import annotations

import re

from .. import children as child_nodes
from .. import identity, values
from ..errors import XgenError
from . import children as child_cases
from . import variants

_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _normalize_children(value, name: str):
    """Сравнить структуру детей независимо от имени и uuid владельца."""
    if isinstance(value, str):
        return _UUID.sub("@", value.replace(name, "@"))
    if isinstance(value, tuple):
        return tuple(_normalize_children(item, name) for item in value)
    if isinstance(value, list):
        return [_normalize_children(item, name) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_children(item, name)
                for key, item in value.items()}
    return value


class VariantCatalogError(XgenError):
    """Каталог вариантов вида не собрался."""


def base_identity(kind: str) -> dict:
    return identity.base_identity(kind)


def _described(spec: dict) -> str:
    synonym = spec.get("synonym") or {}
    if synonym.get("value") is not None:
        return str(synonym["value"])
    return values.describe(spec.get("value"))


def _family(spec: dict) -> str:
    prop = str(spec.get("property") or "")
    if spec.get("predefined"):
        return "predefined"
    if prop.startswith(("StandardAttributes.", "StandardTabularSections.")):
        return "standard"
    if spec.get("recalculation"):
        return "child"
    if prop.startswith(("Chain.", "Recalculation.", "TabularSection.", "EDS.")):
        return "child"
    return "property"


def _overrides(spec: dict) -> list[dict]:
    result = []
    for item in spec.get("overrides") or []:
        if isinstance(item, dict):
            entry = dict(item)
        elif len(item) >= 2:
            entry = {"property": item[0], "value": item[1]}
        else:
            continue
        result.append(entry)
    return result


def _excluded(property_name: str | None, family: str, reason: str,
              value: str | None = None) -> dict:
    key = "%s:%s" % (family, property_name or "base")
    if value is not None:
        key += "=" + value
    return {"key": key, "family": family, "property": property_name,
            "value": value, "reason": reason}


def property_cases(model, kind: str, base_name: str, *,
                   rules: dict | None = None,
                   limit: int | None = None,
                   all_values: bool = False,
                   base_children: dict | None = None):
    """Кейсы свойств объекта (и стандартных реквизитов) из `variants.specs`."""
    rules = rules or variants.load_rules()
    specs = variants.specs(model, kind, base_name, rules, limit,
                           all_values=all_values)
    normalized_base = _normalize_children(base_children, base_name)
    cases, excluded = [], []
    for spec in specs[1:]:
        prop = spec.get("property")
        if not prop:
            continue
        family = _family(spec)
        described = _described(spec)
        if family not in ("property", "standard"):
            excluded.append(_excluded(
                prop, family,
                "семейство %s подключается отдельным этапом" % family,
                described))
            continue
        if spec.get("same_as_default"):
            excluded.append(_excluded(
                prop, family, "значение совпадает с базовым", described))
            continue
        overrides = _overrides(spec)
        if not overrides:
            excluded.append(_excluded(
                prop, family, "нет XML-правки для кейса", described))
            continue
        if family == "property" and any(item.get("owner")
                                       for item in overrides):
            excluded.append(_excluded(
                prop, family, "вложенная правка подключается отдельным этапом",
                described))
            continue
        children = spec.get("children")
        if children:
            normalized = _normalize_children(children, spec["name"])
            if normalized != normalized_base:
                excluded.append(_excluded(
                    prop, family, "кейс меняет состав детей", described))
                continue
        if spec.get("self_template"):
            excluded.append(_excluded(
                prop, family, "selfPath подключается отдельным этапом",
                described))
            continue
        cases.append({
            "key": "%s:%s=%s" % (family, prop, described),
            "family": family,
            "property": prop,
            "value": described,
            "mode": "",
            "baseline": "base",
            "overrides": overrides,
            "expected_status": "stored",
        })
    return cases, excluded


def _overrides_from_parent(raw) -> list[dict]:
    result = []
    for item in raw or []:
        if isinstance(item, dict):
            result.append(dict(item))
        elif len(item) >= 2:
            result.append({"property": item[0], "value": item[1]})
    return result


def child_property_cases(model, kind: str, base: dict,
                         base_children: dict | None, *,
                         rules: dict, limit: int | None = None):
    """Свойства inline-детей: baseline-профиль с тем же ребёнком."""
    order = getattr(model, "child_object_order", lambda name: [])(kind)
    cases, excluded, profiles = [], [], {}
    for child_kind in order:
        if child_kind not in child_nodes.LISTS:
            continue
        if child_kind in ("Form", "Template"):
            excluded.append(_excluded(
                child_kind, "child",
                "внешний ребёнок подключается отдельным этапом"))
            continue
        try:
            specs = child_cases.specs(
                model, kind, child_kind, parent_name=base["name"],
                rules=rules, limit=limit)
        except (KeyError, ValueError, XgenError) as error:
            excluded.append(_excluded(child_kind, "child", str(error)))
            continue
        if len(specs) < 2:
            continue
        base_child = specs[0]
        child_name = base_child["name"]
        data = child_nodes.child_data(
            child_kind, child_name, kind, base["name"])
        data["uuid"] = base_child["uuid"]
        mapping = {key: list(value)
                   for key, value in (base_children or {}).items()}
        list_key = child_nodes.LISTS[child_kind]
        entries = list(mapping.get(list_key) or [])
        if not any(item.get("name") == child_name for item in entries):
            entries.append(data)
        mapping[list_key] = entries
        profile_path = "b/%02d" % (len(profiles) + 1)
        local_cases = []
        local_excluded = []
        for spec in specs[1:]:
            prop = spec.get("property")
            if not prop:
                continue
            described = str((spec.get("synonym") or {}).get("value")
                            or values.describe(spec.get("value")))
            if spec.get("standard_attributes") is not None:
                local_excluded.append(_excluded(
                    "%s.%s" % (child_kind, prop), "child",
                    "меняет стандартные реквизиты", described))
                continue
            overrides = _overrides_from_parent(spec.get("parent_overrides"))
            overrides.append({
                "owner": [{"tag": child_kind, "name": child_name}],
                "property": prop,
                "value": spec["value"],
            })
            local_cases.append({
                "key": "child:%s.%s=%s" % (child_kind, prop, described),
                "family": "child",
                "property": "%s.%s" % (child_kind, prop),
                "value": described,
                "mode": "",
                "baseline": profile_path,
                "overrides": overrides,
                "expected_status": "stored",
            })
        if local_cases:
            profiles[profile_path] = {"children": mapping}
            cases.extend(local_cases)
        excluded.extend(local_excluded)
    return cases, excluded, profiles


def collect(model, kind: str, *, rules: dict | None = None,
            limit: int | None = None,
            all_values: bool = False) -> dict:
    """Полный (до фильтров) каталог кандидатов одного вида."""
    from .. import generate

    rules = rules or variants.load_rules()
    if not generate.has_template(kind):
        raise VariantCatalogError("нет шаблона вида: %s" % kind)
    base = base_identity(kind)
    base_children = variants._minimal_children(kind, base["name"], rules)
    cases, excluded = property_cases(
        model, kind, base["name"], rules=rules, limit=limit,
        all_values=all_values, base_children=base_children or None)
    child_cases_list, child_excluded, profiles = child_property_cases(
        model, kind, base, base_children or None, rules=rules, limit=limit)
    cases.extend(child_cases_list)
    excluded.extend(child_excluded)
    return {
        "kind": kind,
        "collection": generate.collection_of(kind),
        "identity": {"name": base["name"], "uuid": base["uuid"],
                     "marker": base["marker"]},
        "base_children": base_children or None,
        "baselines": profiles,
        "cases": cases,
        "excluded": excluded,
    }


def match_property(prop: str | None, wanted: str | None) -> bool:
    if not wanted:
        return True
    if not prop:
        return False
    return prop == wanted or prop.startswith(wanted)


def select(cases: list[dict], *, property_filter: str | None = None,
           family_filter: str | None = None) -> list[dict]:
    """Отфильтровать уже пронумерованный каталог, сохраняя номера."""
    families = None
    if family_filter:
        families = {item.strip() for item in str(family_filter).split(",")
                    if item.strip()}
    result = []
    for item in cases:
        if families is not None and item["family"] not in families:
            continue
        if not match_property(item["property"], property_filter):
            continue
        result.append(item)
    return result
