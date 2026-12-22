"""Context Tools REPL — generic tree-sitter + LSP access for code agents.

Replaces the seven wrapped code-navigation tools (goto_definition,
get_file_outline, get_source, get_callers, get_callees, find_symbol,
set_language_server_root) with a single Python REPL exposing the
tree-sitter and Language Server Protocol interfaces as-is. The model
does the interpretation the old per-language tracers hardcoded
(stdlib filtering, hover parsing, stub dedup); a glance at raw results
replaces hundreds of lines of per-language code.

One tool, ``code_context_repl(code)``, runs a Python cell whose
namespace persists across calls. The cell sees one helper object ``s``:

- ``s.parse(file)``       tree-sitter tree for any registered language
- ``s.dump(node)``       generic node → readable dict rendering
- ``s.open(file)``        read + did_open (idempotent; servers reject reopens)
- ``s.lsp(file_or_lang)`` started LSP client for that file's language;
                         raw LSP requests, 0-based positions
- ``s.info()``            full docs and recipes
- ``s.set_root(path)``    retarget the language servers

Execution security matches the built-in ``execute`` tool exactly: with a
sandbox configured (seatbelt, bubblewrap, E2B, ...), cells run through
the same sandbox backend, inside the same fence and scrubbed
environment, via a runner uploaded with the sandbox's own file transfer
API; with no sandbox, cells run in-process, unfenced — identical to
``execute`` on a local ``LocalShellBackend`` launch.

Layout note: the modules in this package import each other by plain
sibling name (``import runner``), not package-relative. That is what
makes the same files work inside the sandbox, where they are uploaded
as a flat directory with no package structure on the interpreter's
path. In-tree, :func:`_install_flat_imports` below puts this directory
on ``sys.path`` at package import so the plain names resolve here too.
"""

from __future__ import annotations

import sys
from pathlib import Path


def _install_flat_imports() -> None:
    """Make sibling modules importable by plain name, in-tree.

    The sandbox bundle is a flat directory whose modules import each
    other as ``import session`` / ``import runner`` (see
    ``cell_runner_main.py``). For those exact files to work in both
    places, in-tree imports must use the same plain names, which
    requires this package's directory on ``sys.path``.
    """
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)


_install_flat_imports()

from .factory import extension  # after sys.path setup

__all__ = ["extension"]
