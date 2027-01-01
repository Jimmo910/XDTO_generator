"""Сопоставление объектов и элементов в парах исходных и выгруженных XML."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from pathlib import Path

from .errors import XgenError
from .model.xdto import MDCLASSES


def _files(folder: Path):
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                yield from _files(Path(entry.path))
            elif (entry.name.lower().endswith(".xml")
                  and entry.name != "ConfigDumpInfo.xml" and entry.is_file()):
                yield Path(entry.path)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _value(prop):
    # У видимости по ролям сравниваем общее значение, без настроек ролей.
    if len(prop):
        prop = prop.find("{*}Common")
        if prop is None:
            return ""
    return (prop.text or "").strip()


def _identity(node, name):
    uuid = node.get("uuid")
    return ("uuid", uuid.lower()) if uuid else ("name", name)


def _metadata(node, ns, parent=()):
    props = node.find(ns + "Properties")
    kind = _local(node.tag)
    if props is None or node.tag != ns + kind:
        return
    identity = _identity(node, props.findtext(ns + "Name", ""))
    key = parent + ((kind, identity),)
    yield ("md", kind, key), {_local(p.tag): _value(p) for p in props
                              if p.tag == ns + _local(p.tag)}
    for child in node.findall(ns + "ChildObjects/*"):
        yield from _metadata(child, ns, key)


def _form(node, ns, aliases, kinds):
    tag = _local(node.tag)
    kind = aliases.get(tag, tag)
    # Числовой id при выгрузке может измениться. Имена уникальны в форме.
    identity = _identity(node, node.get("name"))
    if tag != "Form" and identity[1] is None:
        raise XgenError("У элемента формы %s нет имени или UUID" % tag)
    props = {name: v for name, v in node.attrib.items() if name not in ("name", "id", "uuid")}
    for child in node:
        name = _local(child.tag)
        if child.tag != ns + name:
            continue
        if name == "ChildItems":
            for item in child:
                if item.tag == ns + _local(item.tag):
                    yield from _form(item, ns, aliases, kinds)
        elif (name in kinds or name in aliases) and ("name" in child.attrib or child.get("uuid")):
            yield from _form(child, ns, aliases, kinds)
        else:
            props[name] = _value(child)
    yield ("form", kind, (tag, identity)), props


def _read(path, aliases, kinds):
    """Чужие тела (например, большие макеты) отсекаем по корневому тегу."""
    try:
        with path.open("rb") as f:
            events = ET.iterparse(f, events=("start",))
            _, root = next(events)
            tag = _local(root.tag)
            ns = root.tag[:-len(tag)]
            if root.tag not in ("MetaDataObject", "{%s}MetaDataObject" % MDCLASSES,
                                "Form", "{http://v8.1c.ru/8.3/xcf/logform}Form"):
                return {}
            for _ in events:
                pass
    except ET.ParseError as error:
        raise XgenError("Ошибка XML в %s — %s" % (path, error)) from error
    if tag == "Form":
        items = _form(root, ns, aliases, kinds)
    else:
        items = (item for node in root for item in _metadata(node, ns))
    result = {}
    for key, properties in items:
        if key in result:
            raise XgenError("Неоднозначный элемент %s в %s" % (key, path))
        result[key] = properties
    return result


def observations(pairs, aliases, kinds):
    """В памяти только текущая пара файлов. None означает потерю всего объекта."""
    for number, (source, export) in enumerate(pairs, 1):
        for folder in (source, export):
            if not folder.is_dir():
                raise XgenError("Нет каталога %s" % folder)
        if source.samefile(export):
            raise XgenError("Исходный каталог и выгрузка совпадают")
        for path in _files(source):
            original = _read(path, aliases, kinds)
            if not original:
                continue
            relative = path.relative_to(source)
            target = export / relative
            try:
                native = _read(target, aliases, kinds)
            except FileNotFoundError:
                native = {}
            place = "%d/%s" % (number, relative.as_posix())
            for key, props in original.items():
                area, kind, _ = key
                yield area, kind, props, native.get(key), place
