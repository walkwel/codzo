"""Shared pieces of the per-language driver generators."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..types import Signature

RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"


@lru_cache(maxsize=None)
def runtime_source(name: str) -> str:
    return (RUNTIME_DIR / name).read_text(encoding="utf-8")


class UnsupportedLanguage(ValueError):
    """The problem's signature cannot be expressed in this language."""


class Generator:
    """Turns a language-neutral signature into starter code and a runnable program."""

    language: str = ""

    def unsupported_reason(self, sig: Signature) -> str | None:
        return None

    def starter(self, sig: Signature) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def build(self, sig: Signature, code: str) -> dict[str, str]:  # pragma: no cover - abstract
        """Return {filename: content} copied into the sandbox for the compile step."""
        raise NotImplementedError

    def identity(self, sig: Signature) -> str:  # pragma: no cover - abstract
        """A solution that returns its first argument unchanged (driver conformance tests)."""
        raise NotImplementedError

    def check(self, sig: Signature) -> None:
        reason = self.unsupported_reason(sig)
        if reason:
            raise UnsupportedLanguage(reason)


def indent(text: str, prefix: str) -> str:
    return "\n".join(prefix + line if line else line for line in text.splitlines())


def block_comment(lines: list[str], style: str = "c") -> str:
    """Render a definition comment like the ones LeetCode shows above starter code."""
    if not lines:
        return ""
    if style == "py":
        return "\n".join("# " + line if line else "#" for line in lines) + "\n"
    body = "\n".join(" * " + line if line else " *" for line in lines)
    return "/**\n" + body + "\n */\n"
