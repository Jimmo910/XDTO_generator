"""Сопоставление объектов и элементов в парах исходных и выгруженных XML."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from collections import defaultdict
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


def _normalize(root):
    """Убрать отступы между тегами. В тексте и при xml:space="preserve" пробелы значимы."""
    pending = [(root, "default")]
    while pending:
        node, inherited = pending.pop()
        space = node.get("{http://www.w3.org/XML/1998/namespace}space", inherited)
        if not len(node):
            continue
        pending.extend((child, space) for child in node)
        if space == "preserve" or (node.text or "").strip(" \t\r\n"):
            continue
        if not any((child.tail or "").strip(" \t\r\n") for child in node):
            node.text = None
            for child in node:
                child.tail = None


def _equal(left, right):
    return (left.tag == right.tag and left.attrib == right.attrib
            and left.text == right.text and len(left) == len(right)
            and all(a.tail == b.tail and _equal(a, b) for a, b in zip(left, right)))


def scalar(nodes):
    if len(nodes) == 1:
        node = nodes[0]
        if len(node):
            node = node.find("{*}Common")
        if node is not None and not len(node):
            return node.text or ""
    return None


def empty(nodes):
    return all(not (node.attrib or len(node) or node.text) for node in nodes)


def compare(source, native):
    """Вердикт и пример возвращённого значения. Повторные теги сравниваем по порядку."""
    if native is None:
        return "omitted", "Элемент вернулся без свойства"
    if len(source) == len(native) and all(_equal(a, b) for a, b in zip(source, native)):
        if empty(source):
            return "empty only", "Совпало только пустое значение"
        return "written", ""
    if empty(native):
        value = "пустое значение"
    else:
        value = "".join(ET.tostring(node, encoding="unicode") for node in native)
        if len(value) > 300:
            value = value[:300] + "…"
    return "changed", "В выгрузке — " + value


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
    values = defaultdict(list)
    for prop in props:
        if prop.tag == ns + _local(prop.tag):
            values[_local(prop.tag)].append(prop)
    yield ("md", kind, key), values
    for child in node.findall(ns + "ChildObjects/*"):
        yield from _metadata(child, ns, key)


def _form(node, ns, kinds):
    tag = _local(node.tag)
    # Числовой id при выгрузке может измениться. Имена уникальны в форме.
    identity = _identity(node, node.get("name"))
    if tag != "Form" and identity[1] is None:
        raise XgenError("У элемента формы %s нет имени или UUID" % tag)
    props = defaultdict(list)
    for child in node:
        name = _local(child.tag)
        if child.tag != ns + name:
            continue
        if name == "ChildItems":
            for item in child:
                if item.tag == ns + _local(item.tag):
                    yield from _form(item, ns, kinds)
        elif name in kinds and ("name" in child.attrib or child.get("uuid")):
            yield from _form(child, ns, kinds)
        else:
            props[name].append(child)
    yield ("form", tag, (tag, identity)), props


def _read(path, kinds):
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
    _normalize(root)
    if tag == "Form":
        items = _form(root, ns, kinds)
    else:
        items = (item for node in root for item in _metadata(node, ns))
    result = {}
    for key, properties in items:
        if key in result:
            raise XgenError("Неоднозначный элемент %s в %s" % (key, path))
        result[key] = properties
    return result


def observations(pairs, kinds):
    """В памяти только текущая пара файлов. None означает потерю всего объекта."""
    for number, (source, export) in enumerate(pairs, 1):
        for folder in (source, export):
            if not folder.is_dir():
                raise XgenError("Нет каталога %s" % folder)
        if source.samefile(export):
            raise XgenError("Исходный каталог и выгрузка совпадают")
        for path in _files(source):
            original = _read(path, kinds)
            if not original:
                continue
            relative = path.relative_to(source)
            target = export / relative
            try:
                native = _read(target, kinds)
            except FileNotFoundError:
                native = {}
            place = "%d/%s" % (number, relative.as_posix())
            for key, props in original.items():
                area, kind, _ = key
                yield area, kind, props, native.get(key), place
