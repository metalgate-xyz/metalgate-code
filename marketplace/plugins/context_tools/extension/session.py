"""The ``s`` object a REPL cell sees: tree-sitter and LSP, as-is.

Design rule: nothing on this class interprets results for the model. It
resolves language by file suffix, parses with the registered grammar,
opens documents idempotently (LSP servers error on double did_open), and
hands the raw LSP client over. Filtering stdlib, parsing hover
text, deduplicating stubs — the model's call, done by *reading* the
raw results.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

from tree_sitter import Language, Parser
from ts_registry import LANGUAGES, spec_for_file, spec_for_language


class ContextSession:
    """Helper for REPL cells. One fresh instance per cell.

    Attributes:
        root: Language-server root (the session's cwd by default).
        python_path: Interpreter to hand ty when it starts; also the
            interpreter whose venv ``venv_bin`` points into.
        venv_bin: Bin dir of the running interpreter's venv, or None.
            uv-created venvs are not auto-activated, so ``ty`` is not on
            PATH even though it lives next to ``sys.executable``; the ty
            client needs this to find and, if absent, install it there.
    """

    def __init__(
        self,
        root: str,
        *,
        python_path: str | None = None,
        venv_bin: str | None = None,
    ) -> None:
        # Do NOT resolve symlinks — exact string matching of raw paths is
        # required throughout (symlink resolution breaks on macOS where
        # /tmp → /private/tmp; see lsp_base._path_to_uri).
        self.root = root
        self.python_path = python_path or sys.executable
        self.venv_bin = venv_bin
        self._parsers: dict[str, Language] = {}
        self._parser_lock = threading.Lock()
        self._lsp_clients: dict[str, Any] = {}
        self._lsp_lock = threading.Lock()
        self._open_docs: set[str] = set()

    # -- lifecycle ---------------------------------------------------------

    def stop(self) -> None:
        """Shut down every started language server. Safe to call twice.

        Clears all per-server bookkeeping (opened documents, grammar
        cache, client registry) so the next request rebuilds from
        scratch against a fresh server.
        """
        with self._lsp_lock:
            for client in self._lsp_clients.values():
                try:
                    client.stop()
                except Exception:  # noqa: BLE001, S110 - teardown best-effort
                    pass
            self._lsp_clients.clear()
            self._open_docs.clear()
        with self._parser_lock:
            self._parsers.clear()

    def set_root(self, new_root: str) -> dict:
        """Retarget language servers at an absolute *new_root* path.

        Stops running servers and clears opened documents; the next request
        lazily boots a server against the new root. Use when the real root
        of the module you are navigating differs from the session's cwd —
        servers only index files under their root, so workspace-wide
        queries (workspace/symbol) miss anything outside it. For a Python
        package the root is the directory containing the topmost
        ``__init__.py``; for a Go module, the directory with ``go.mod``.

        Re-setting to the same root is the documented way to force gopls
        to re-read an updated ``go.work``: the reboot rebuilds the view.

        Raises:
            ValueError: If *new_root* is not an absolute path.
        """
        import os

        if not os.path.isabs(new_root):
            raise ValueError(
                f"set_root: absolute path required, got {new_root!r}"
            )
        previous = self.root
        # Even when re-setting to the same root: the reboot is the
        # refresh mechanism (forces gopls to re-read an edited go.work).
        self.stop()
        self.root = new_root
        return {"root": self.root, "previous": previous}

    # -- language resolution -------------------------------------------------

    def lang(self, file: str) -> str:
        """Language name for *file* by suffix, or a ValueError listing
        supported languages and their file types."""
        spec = spec_for_file(file)
        if spec is None:
            suffix = Path(file).suffix or "(no extension)"
            supported = "; ".join(
                f"{s.name} ({', '.join(s.file_suffixes)})"
                for s in LANGUAGES.values()
            )
            raise ValueError(
                f"{file}: unsupported file type {suffix!r}; this project's "
                f"code REPL handles {supported}"
            )
        return spec.name

    # -- tree-sitter ---------------------------------------------------------

    def grammar(self, language: str) -> Language:
        """Tree-sitter ``Language`` for a registered language name.

        Lazy: an uninstalled grammar fails only when a file of that
        language is parsed, not at session start.
        """
        spec = spec_for_language(language)
        module = __import__(spec.ts_module)
        return Language(module.language())

    def parse(self, file: str):
        """Parse *file* with tree-sitter and return the tree.

        Node positions are 0-based ``(row, col)`` points (tree-sitter
        convention), unlike the 1-based lines LSP uses. Use
        ``s.dump(node)`` to inspect a node's structure.

        Relative paths resolve against ``s.root``.
        """
        path = self._resolve(file)
        spec = spec_for_file(path)
        if spec is None:
            raise ValueError(self.lang(path))
        text = Path(path).read_bytes()
        return self._parser_for(spec.name).parse(text)

    def _parser_for(self, language: str) -> Parser:
        """Thread-safe fresh-Parser factory (Parser is not thread-safe)."""
        return Parser(self.grammar(language))

    def dump(self, node, *, max_depth: int = 6, max_text: int = 120) -> Any:
        """Render any tree-sitter node as a plain dict, generically.

        No per-language semantics: every node becomes ``type``, ``text``
        (truncated), 0-based ``start_point``/``end_point``, and
        ``children`` (recursive, up to *max_depth*; one node's worth of
        ``…`` marks truncation). Works for every grammar in the registry.
        A tree-sitter ``Tree`` (what ``s.parse`` returns) renders its
        root node.
        """
        if node is None:
            return None
        node = getattr(node, "root_node", node)

        def render(n, depth: int):
            text = n.text.decode("utf-8", errors="replace") if n.text else ""
            if len(text) > max_text:
                text = text[: max_text - 1] + "…"
            out = {
                "type": n.type,
                "text": text,
                "start_point": list(n.start_point),
                "end_point": list(n.end_point),
            }
            if depth < max_depth:
                out["children"] = [render(c, depth + 1) for c in n.children]
            elif n.children:
                out["children"] = "…"
            return out

        return render(node, 0)

    # -- files ----------------------------------------------------------------

    def read(self, file: str) -> str:
        """Read *file* as text. Relative paths resolve against ``s.root``."""
        path = self._resolve(file)
        return Path(path).read_text(encoding="utf-8", errors="replace")

    def open(self, file: str) -> str:
        """Read *file*, give its language server a did_open, return the text.

        Idempotent: the server is told about a document once (repeat
        did_open triggers server errors). Call this before querying a
        file you parsed or edited host-side during this session.

        Relative paths resolve against ``s.root``.
        """
        path = self._resolve(file)
        spec = spec_for_file(path)
        if spec is None:
            raise ValueError(self.lang(path))
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        uri = "file://" + path
        if uri not in self._open_docs:
            lsp = self.lsp(path)
            lsp.did_open(uri, text, language_id=spec.language_id)
            self._open_docs.add(uri)
        return text

    # -- LSP ----------------------------------------------------------------

    def lsp(self, file_or_language: str):
        """The started LSP client for a file (by suffix) or language name.

        Lazy and per-language: the server boots on first access and stays
        up for the session. The client exposes raw LSP with **0-based**
        positions and unmodified results:

        - ``definition(uri, line, col)``
        - ``references(uri, line, col, include_declaration=False)``
        - ``hover(uri, line, col)``
        - ``workspace_symbol(query)``
        - ``document_symbol(uri)``
        - ``request(method, params)`` — anything else, as-is
        - ``did_open(uri, text)`` — prefer ``s.open(file)`` (idempotent)

        URIs are ``"file://" + absolute_path``. Workspace-wide queries
        (workspace/symbol) see only files under ``s.root``; see
        ``s.set_root``.
        """
        spec = spec_for_file(file_or_language)
        if spec is None:
            spec = spec_for_language(file_or_language)
        with self._lsp_lock:
            client = self._lsp_clients.get(spec.name)
            if client is None:
                client = spec.make_lsp("file://" + self.root, self)
                client.start()
                self._lsp_clients[spec.name] = client
            elif not getattr(client, "_started", True):
                # Reader loop tore the client down after a crash; restart
                # transparently, mirroring LspBaseClient's own recovery.
                client.start()
            return client

    # -- misc ----------------------------------------------------------------

    def info(self) -> str:
        """Concise docs for everything on ``s``, plus common recipes."""
        return _INFO

    def _resolve(self, file: str) -> str:
        """Absolute, lexically-normalized path. Relative anchors to root.

        Symlinks are deliberately not resolved: exact string matching of
        the raw path is required for URI equality with LSP servers, and
        resolving breaks on macOS where /tmp → /private/tmp.
        """
        import os

        return os.path.normpath(os.path.join(self.root, file))


#: help() text reachable via ``s.info()``. Written for the model in the
#: cell, not for a human reader of this file.
_INFO = """\
Code context REPL. tree-sitter + LSP, raw. One `s` object, no wrapped tools.

FILE & LANGUAGE
  s.read(file)              → file text (relative paths anchor to s.root)
  s.lang(file)              → language name for a file, or ValueError
  s.open(file)              → read + did_open (idempotent) → file text.
                              Call once before LSP queries on a file.

TREE-SITTER (fast, always available; 0-based row/col points)
  s.parse(file)             → tree; root_node.children, named_children
  s.dump(node, max_depth=6) → generic dict: type/text/points/children
  s.grammar(lang)           → tree-sitter Language object
  node helpers: node.type, node.text (bytes), node.start_point, node.end_point,
  node.child_by_field_name(field), node.children, node.named_children

LSP (raw; 0-based positions — pass line, col as 0-based; lines in the
  returned locations are 0-based too. Responses are unmodified JSON.)
  s.lsp(file_or_lang)       → started client for that file's language
    .definition(uri, line, col)       → location dict(s) or []
    .references(uri, line, col)      → location dicts
    .hover(uri, line, col)            → hover dict or None
    .workspace_symbol(query)         → symbol info dicts
    .document_symbol(uri)            → document outline dicts
    .request(method, params)         → any other LSP method, as-is
  uri = "file://" + absolute_path

LIFECYCLE
  s.root                    → current language-server root
  s.set_root(path)          → retarget servers (stops them; next use reboots).
                              Absolute path; a relative one raises ValueError.
                              Needed when the module you navigate lives
                              outside s.root; re-set to same root to force
                              gopls to re-read an edited go.work.
  s.info() → this text

RECIPES (do these in ONE cell — every cell is isolated, so variables
  and LSP state do not carry into the next one; batch related queries
  and keep intermediate results in named variables within the cell)

  Caller sites of a symbol:
    text = s.open("orders.py")          # did_open EVERY file you query
    uri = "file://" + s.root + "/orders.py"
    refs = s.lsp("orders.py").references(uri, line, col)
    # note: a file must be s.open-ed before you query it — LSP rejects
    # requests for documents it was never told about ("not open in the
    # session"). s.open is idempotent, so call it once per file.

  Where a symbol is defined (third-party too):
    defs = s.lsp("orders.py").definition(uri, line, col)
    # to then query the DEFINITION file (references, document symbols),
    # s.open that file first — same did_open rule as above.

  Symbol by name, project-wide:
    syms = s.lsp("orders.py").workspace_symbol("validate_address")
    (interpreters/indexes first-party files under s.root only; for
     third-party symbols use definition() from a usage site)

  Enclosing function of a reference: parse the referencing file, walk
    scopes by start_point/end_point containment (0-based), or read the
    lines around the reference.

  What a function calls: parse it, walk call nodes
    (python: node.type == "call"; go: "call_expression"), then for each
    callable name ask .definition() at that position.

NOTES
  - ty indexes first-party files only; gopls may fuzzy-match across the
    module cache — filter workspace_symbol results by path prefix s.root.
  - Hover text contains signatures as the server formats them, possibly
    with links (gopls appends pkg.go.dev) — strip what you don't need.
"""
