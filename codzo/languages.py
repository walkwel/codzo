"""Supported languages: how to compile and run them inside the go-judge sandbox.

Every submission is compiled once; the files listed in ``artifacts`` are cached in
go-judge (``copyOutCached``) and copied into a fresh sandbox for every test case.
Time limits in problem definitions are for C/C++; other languages are scaled with
``time_factor``/``time_extra_ms`` unless a problem overrides them per language.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    id: str
    name: str  # display name, e.g. shown in the language picker
    extension: str  # file extension of solution files (used by the CLI/self-test)
    compile_cmd: tuple[str, ...]
    run_cmd: tuple[str, ...]  # "{memory_mb}" is replaced with the problem's memory limit
    artifacts: tuple[str, ...]
    time_factor: float = 1.0
    time_extra_ms: int = 0
    memory_extra_mb: int = 32  # sandbox headroom on top of the problem limit (runtime, buffers)
    proc_limit: int = 16

    def run_args(self, memory_mb: int) -> list[str]:
        return [a.replace("{memory_mb}", str(memory_mb)) for a in self.run_cmd]


# Keep the C++ flags in sync with the precompiled-header step in sandbox/Dockerfile.
# -Werror=return-type: a function that can end without returning a value is a compile
# error (as in Java). Left as a warning, -O2 treats that end as unreachable and the program
# runs on into the driver's code, which then reports a judge error instead of the mistake.
CPP_FLAGS = ("-O2", "-std=gnu++20", "-pipe", "-DONLINE_JUDGE", "-Werror=return-type")

LANGUAGES: dict[str, Language] = {
    lang.id: lang
    for lang in (
        Language(
            id="c",
            name="C (GCC 14, C17)",
            extension="c",
            compile_cmd=("/usr/bin/gcc", "-O2", "-std=gnu17", "-pipe", "-DONLINE_JUDGE", "-o", "main", "main.c", "-lm"),
            run_cmd=("./main",),
            artifacts=("main",),
        ),
        Language(
            id="cpp",
            name="C++ (GCC 14, C++20)",
            extension="cpp",
            compile_cmd=("/usr/bin/g++", *CPP_FLAGS, "-o", "main", "main.cpp"),
            run_cmd=("./main",),
            artifacts=("main",),
        ),
        Language(
            id="java",
            name="Java (OpenJDK 21)",
            extension="java",
            # A jar is just a zip: packing the classes with Python's zipfile is ~10x faster
            # than starting a second JVM for `jar`, and keeps nested classes intact.
            compile_cmd=(
                "/bin/sh",
                "-c",
                "javac -encoding UTF-8 -nowarn -J-Xms32m -J-Xmx512m -J-XX:+UseSerialGC *.java"
                " && /usr/bin/python3 -m zipfile -c app.jar *.class",
            ),
            run_cmd=(
                "/usr/bin/java",
                "-XX:+UseSerialGC",
                "-XX:-UsePerfData",
                "-Xms32m",
                "-Xmx{memory_mb}m",
                "-cp",
                "app.jar",
                "Main",
            ),
            artifacts=("app.jar",),
            time_factor=2.0,
            time_extra_ms=500,
            memory_extra_mb=256,  # heap is capped by -Xmx; this covers metaspace, JIT, thread stacks
            proc_limit=128,  # JVM threads count as processes
        ),
        Language(
            id="python",
            name="Python 3.13",
            extension="py",
            compile_cmd=("/usr/bin/python3", "-B", "main.py", "--check"),
            run_cmd=("/usr/bin/python3", "-B", "main.py"),
            artifacts=("main.py", "solution.py", "cz_runtime.py"),
            time_factor=4.0,
            time_extra_ms=200,
            memory_extra_mb=64,
        ),
    )
}

EXTENSIONS = {lang.extension: lang.id for lang in LANGUAGES.values()}

# Sandbox environment for every step.
ENV = (
    "PATH=/usr/local/bin:/usr/bin:/bin",
    "HOME=/w",
    "LANG=C.UTF-8",
    "LC_ALL=C.UTF-8",
    "PYTHONUTF8=1",
    "PYTHONDONTWRITEBYTECODE=1",
)


def get_language(lang_id: str) -> Language:
    try:
        return LANGUAGES[lang_id]
    except KeyError:
        raise KeyError(f"unknown language {lang_id!r}; expected one of {sorted(LANGUAGES)}") from None
