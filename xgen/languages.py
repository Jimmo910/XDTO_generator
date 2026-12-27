"""Активный набор языков конфигурации на время сборки.

Таблица языков хранится в `data/languages.json`. По умолчанию активен
только `ru`, поэтому существующие наборы и эталоны не меняются.
Контекст передаётся через `contextvars` — так же, как формат выгрузки
в `xgen/versioning.py`.
"""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Iterable, Sequence
from xml.sax.saxutils import escape

from . import paths
from .errors import XgenError

DEFAULT: tuple[str, ...] = ("ru",)

_CURRENT: ContextVar[tuple[str, ...]] = ContextVar(
    "xgen_languages", default=DEFAULT)


@lru_cache(maxsize=None)
def load() -> dict:
    return json.loads((paths.DATA / "languages.json").read_text(
        encoding="utf-8"))


def available() -> dict[str, dict]:
    return load()["languages"]


def parse(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """Разобрать и проверить список кодов языков (первый — основной)."""
    if raw is None:
        return DEFAULT
    if isinstance(raw, str):
        parts = [item.strip().lower() for item in raw.split(",")
                 if item.strip()]
    else:
        parts = [str(item).strip().lower() for item in raw
                 if str(item).strip()]
    if not parts:
        return DEFAULT
    known = available()
    result: list[str] = []
    for code in parts:
        if code not in known:
            raise XgenError(
                "неизвестный язык %r (доступны: %s)"
                % (code, ", ".join(sorted(known))))
        if code not in result:
            result.append(code)
    return tuple(result)


def current() -> tuple[str, ...]:
    return _CURRENT.get() or DEFAULT


def is_default(codes: Sequence[str] | None = None) -> bool:
    return tuple(codes if codes is not None else current()) == DEFAULT


def info(code: str) -> dict:
    known = available()
    if code not in known:
        raise XgenError("неизвестный язык %r" % code)
    return known[code]


def default_name(codes: Sequence[str] | None = None) -> str:
    active = tuple(codes if codes is not None else current())
    return info(active[0])["name"]


@contextmanager
def use(raw: str | Iterable[str] | None):
    """Активировать языки на время сборки с восстановлением на выходе."""
    token = _CURRENT.set(parse(raw))
    try:
        yield
    finally:
        _CURRENT.reset(token)


def items(content: str | dict[str, str],
          codes: Sequence[str] | None = None) -> list[dict]:
    """Список словарей `{lang, content}` для шаблонов `{{#each *.synonym}}`."""
    active = tuple(codes if codes is not None else current())
    if isinstance(content, dict):
        fallback = content.get(active[0], next(iter(content.values()), ""))
        return [{"lang": code, "content": content.get(code, fallback)}
                for code in active]
    return [{"lang": code, "content": str(content)} for code in active]


def expand_items(synonym: list[dict],
                 codes: Sequence[str] | None = None) -> list[dict]:
    """Развернуть одноэлементный синоним на все активные языки."""
    active = tuple(codes if codes is not None else current())
    if is_default(active) or len(synonym) != 1:
        return list(synonym)
    return items(synonym[0].get("content", ""), active)


def language_synonym(code: str,
                     codes: Sequence[str] | None = None) -> list[dict]:
    """Локализованные представления объекта `Language`."""
    entry = info(code)
    return items(entry.get("synonyms") or entry["name"], codes)


def items_xml(content: str | dict[str, str],
              codes: Sequence[str] | None = None) -> str:
    """XML-блок из одного или нескольких `<v8:item>`."""
    return "\n".join(
        "<v8:item>\n\t<v8:lang>%s</v8:lang>\n\t<v8:content>%s</v8:content>\n"
        "</v8:item>" % (entry["lang"], escape(str(entry["content"])))
        for entry in items(content, codes))


_V8_RU_ITEM = re.compile(
    r"(?P<indent>[ \t]*)<v8:item>\s*<v8:lang>ru</v8:lang>\s*"
    r"<v8:content>(?P<text>[^<]*)</v8:content>\s*</v8:item>")


def localize_xml_items(fragment: str,
                       codes: Sequence[str] | None = None) -> str:
    """Развернуть одиночные `<v8:item>ru</v8:item>` на активные языки."""
    active = tuple(codes if codes is not None else current())
    if is_default(active):
        return fragment

    def _expand(match: re.Match) -> str:
        indent = match.group("indent")
        text = match.group("text")
        return "\n".join(
            "%s<v8:item>\n%s\t<v8:lang>%s</v8:lang>\n"
            "%s\t<v8:content>%s</v8:content>\n%s</v8:item>"
            % (indent, indent, code, indent, text, indent)
            for code in active)

    return _V8_RU_ITEM.sub(_expand, fragment)
