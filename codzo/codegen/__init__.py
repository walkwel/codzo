"""Per-language starter code and driver generation from a language-neutral signature."""

from __future__ import annotations

from ..types import Signature
from .base import Generator, UnsupportedLanguage
from .c import CGenerator
from .cpp import CppGenerator
from .java import JavaGenerator
from .python import PythonGenerator

GENERATORS: dict[str, Generator] = {g.language: g for g in (CGenerator(), CppGenerator(), JavaGenerator(), PythonGenerator())}


def generator(lang_id: str) -> Generator:
    try:
        return GENERATORS[lang_id]
    except KeyError:
        raise UnsupportedLanguage(f"no driver generator for language {lang_id!r}") from None


def unsupported_reason(sig: Signature, lang_id: str) -> str | None:
    return generator(lang_id).unsupported_reason(sig)


def starter_code(sig: Signature, lang_id: str) -> str:
    gen = generator(lang_id)
    gen.check(sig)
    return gen.starter(sig)


def build_program(sig: Signature, lang_id: str, code: str) -> dict[str, str]:
    gen = generator(lang_id)
    gen.check(sig)
    return gen.build(sig, code)


def identity_solution(sig: Signature, lang_id: str) -> str:
    gen = generator(lang_id)
    gen.check(sig)
    return gen.identity(sig)


__all__ = ["GENERATORS", "UnsupportedLanguage", "build_program", "generator", "identity_solution", "starter_code", "unsupported_reason"]
