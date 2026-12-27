"""Режим `gen variants`: отдельная конфигурация на каждый вариант объекта."""

from .build import VariantsBuildError, VariantsCheckError, cache_key

__all__ = ["VariantsBuildError", "VariantsCheckError", "cache_key"]
