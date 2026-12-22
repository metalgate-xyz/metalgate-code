"""Tree-sitter grammar registry and per-language server launchers.

One entry per language. Adding a language is one registry entry, not a
tracer subclass: the REPL surface (parse, dump, raw LSP) is identical for
every language, and only the grammar and the server launcher differ.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LanguageSpec:
    """Everything language-specific the REPL needs.

    Attributes:
        name: Language identifier ("python", "go", ...).
        language_id: LSP ``languageId`` string for textDocument/didOpen.
        file_suffixes: File extensions routed to this language, with dots.
        ts_module: Name of the tree-sitter grammar package (must expose
            ``language()``), e.g. ``tree_sitter_python``. Import is lazy so
            an uninstalled grammar only fails when actually used.
        make_lsp: Zero-argument callable ``(root_uri, session) -> LspBaseClient``
            building the language-server client for the current root.
            Receives the session to reach helpers like the venv bin dir.
    """

    name: str
    language_id: str
    file_suffixes: tuple[str, ...]
    ts_module: str
    make_lsp: Callable[..., Any]


def _make_ty_client(root_uri: str, session: Any):
    """Launcher for the ty language server (Python)."""
    from ty_lsp_client import TyLspClient

    return TyLspClient(
        root_uri,
        python_path=session.python_path,
        venv_bin=session.venv_bin,
    )


def _make_gopls_client(root_uri: str, session: Any):
    """Launcher for the gopls language server (Go)."""
    from gopls_lsp_client import GoplsLspClient

    return GoplsLspClient(root_uri, cwd=session.root)


#: All languages the REPL can serve. Keyed by name; file routing goes
#: through :func:`spec_for_file`. Tree-sitter grammar packages and
#: language-server binaries are resolved lazily on first use.
LANGUAGES: dict[str, LanguageSpec] = {
    spec.name: spec
    for spec in (
        LanguageSpec(
            name="python",
            language_id="python",
            file_suffixes=(".py", ".pyi"),
            ts_module="tree_sitter_python",
            make_lsp=_make_ty_client,
        ),
        LanguageSpec(
            name="go",
            language_id="go",
            file_suffixes=(".go",),
            ts_module="tree_sitter_go",
            make_lsp=_make_gopls_client,
        ),
    )
}


@functools.cache
def _suffix_index() -> dict[str, LanguageSpec]:
    """File suffix → spec, for O(1) routing. Rebuilt never (specs frozen)."""
    return {
        suffix: spec for spec in LANGUAGES.values() for suffix in spec.file_suffixes
    }


def spec_for_file(file: str) -> LanguageSpec | None:
    """Return the language spec for *file* by suffix, or None if unsupported."""
    suffix = "." + str(file).rsplit(".", 1)[-1] if "." in str(file) else ""
    spec = _suffix_index().get(suffix.lower())
    return spec if suffix else None


def spec_for_language(name: str) -> LanguageSpec:
    """Return the spec for a language *name*, or raise ValueError listing them."""
    spec = LANGUAGES.get(name)
    if spec is None:
        supported = ", ".join(sorted(LANGUAGES))
        raise ValueError(f"unsupported language {name!r}; supported: {supported}")
    return spec
