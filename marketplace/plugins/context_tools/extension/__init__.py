"""Context Tools REPL — generic tree-sitter + LSP access for code agents.

One Python REPL tool exposing the tree-sitter and Language Server
Protocol interfaces as-is. The model does the interpretation itself
(stdlib filtering, hover parsing, stub dedup).

One tool, ``code_context_repl(code)``, runs a Python cell. Each cell is
isolated: variables and LSP state do not carry across calls. The cell
sees one helper object ``s``:

- ``s.parse(file)``       tree-sitter tree for any registered language
- ``s.dump(node)``       generic node → readable dict rendering
- ``s.open(file)``        read + did_open (idempotent; servers reject reopens)
- ``s.lsp(file_or_lang)`` started LSP client for that file's language;
                         raw LSP requests, 0-based positions
- ``s.info()``            full docs and recipes
- ``s.set_root(path)``    retarget the language servers

Execution security matches the built-in ``execute`` tool exactly: with a
sandbox configured (seatbelt, bubblewrap, remote), cells run through the same
sandbox backend, inside the same sandbox and scrubbed environment; with no
sandbox, cells run in-process — identical to ``execute`` on a
local ``LocalShellBackend`` launch. The runner modules and the cell
source reach the sandbox inside the ``execute()`` command line (exec'd
in memory, nothing written for the REPL machinery).

The modules in this package import each other by plain sibling name
(``import runner``), which works when exec'd inside the sandbox bootstrap
(each module registers itself in ``sys.modules`` before being exec'd) and
in-tree (the tests and the extension loader run with this directory on
``sys.path``).
"""

from __future__ import annotations

import sys
from pathlib import Path

_here = str(Path(__file__).resolve().parent)
if _here not in sys.path:
    sys.path.insert(0, _here)

from .factory import extension  # after sys.path setup

__all__ = ["extension"]
