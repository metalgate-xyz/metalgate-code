"""Tool functions exposed to the agent — closures over a Tracer instance.

Each is a plain Python function with type hints and a docstring.
They are created as closures over a Tracer instance so the agent
never needs to know about the underlying engine.
"""

from __future__ import annotations

from .tracer_base import Tracer


def make_tools(tracer: Tracer) -> list:
    """Return the code-navigation tool functions bound to `tracer`.

    File-taking tools reject files whose suffix is not in
    `tracer.file_suffixes`, returning an ``{"error": ...}`` result.
    """

    def goto_definition(
        file: str,
        line: int,
        name: str | None = None,
    ) -> dict:
        """
        Resolve a symbol to its definition, crossing file and package
        boundaries — including symbols inside third-party site-packages.

        Start here whenever you encounter a call or import you want to
        understand. Cheap: result is cached after the first call.

        When the language server can't resolve a symbol directly (e.g.
        conditional imports, type annotations), falls back to a workspace
        symbol search by name.

        Args:
            file: Absolute or project-relative path to the source file.
            line: 1-indexed line number where the symbol appears.
            name: Symbol name to resolve (e.g. "validate_address").
                  If omitted, resolves the first resolvable name on the line.

        Returns a dict with keys:
            name, kind, file, line, col, signature, docstring
        Returns {} if the symbol cannot be resolved.

        Example:
            # Line 88 of orders.py contains: validate_address(order)
            goto_definition("src/orders.py", 88, "validate_address")
            # → {"file": "src/validation.py", "line": 34,
            #    "signature": "def validate_address(addr) -> bool",
            #    "docstring": "Check address has all required keys...", ...}
        """
        error = tracer.check_file_suffix(file)
        if error:
            return {"error": error}
        result = tracer.goto_definition(file, line, name)
        return result or {}

    def get_file_outline(file: str) -> list[dict]:
        """
        Return every class, function and method defined in `file` with
        its line number and signature — without any bodies.

        Use this to map a file before deciding which symbol to drill into.
        Extremely fast after the first call (cached by file mtime).

        Args:
            file: Absolute or project-relative path to the source file.

        Returns a list of dicts with keys:
            name, kind ("class"|"function"|"method"), class (parent or null),
            line, end_line, signature, file

        Example:
            get_file_outline("src/orders.py")
            # → [
            #     {"name": "Order", "kind": "class", "line": 12, ...},
            #     {"name": "process", "kind": "method", "class": "Order",
            #      "line": 45, "end_line": 61, ...},
            #   ]
        """
        error = tracer.check_file_suffix(file)
        if error:
            return [{"error": error}]
        return tracer.get_file_outline(file)

    def get_source(file: str, line: int, context: int = 60) -> dict:
        """
        Return the full source of the function or class whose definition
        starts on `line`.  If no scope node is found at `line`, returns
        `context` lines centred around it instead.

        Use after goto_definition or get_file_outline to read the actual
        implementation of a symbol — including library code in site-packages.

        The returned dict includes a ``fallback`` boolean: ``False`` when a
        precise scope was found, ``True`` when only a context window was used.

        Args:
            file:    Path to the file.
            line:    1-indexed line of the `def` or `class` statement.
            context: Fallback window size in lines (default 60).

        Returns a dict with keys:
            file, start_line, end_line, source, fallback

        Example:
            # validate_address lives at src/validation.py:34
            get_source("src/validation.py", 34)
            # → {"start_line": 34, "end_line": 41, "fallback": false,
            #    "source": "def validate_address(addr: dict) -> bool:\n ..."}
        """
        error = tracer.check_file_suffix(file)
        if error:
            return {"error": error}
        return tracer.get_source(file, line, context)

    def get_callers(file: str, line: int) -> list[dict]:
        """
        Find every place in the project that calls or references the symbol
        defined on `line` of `file`.

        Useful for understanding the blast radius of a change or tracing
        where a function is invoked from.  Capped at 50 results; times out
        gracefully on very large repos.

        When no static callers are found, returns a single entry with a
        ``note`` field explaining that the symbol may be called via dynamic
        dispatch, framework callbacks, or from site-packages.

        Args:
            file: Path to the file containing the definition.
            line: 1-indexed line of the `def` or `class` statement.

        Returns a list of dicts with keys:
            file, line, name, caller, context
        May include a ``note`` key when no callers were found.

        ``name`` is the symbol being referenced; ``caller`` is the
        innermost function or class that contains the reference.

        Example:
            # validate_address is defined at src/validation.py:34
            get_callers("src/validation.py", 34)
            # → [
            #     {"file": "src/orders.py",   "line": 88,
            #      "name": "validate_address", "caller": "place_order", ...},
            #     {"file": "tests/test_val.py","line": 12,
            #      "name": "validate_address", "caller": "test_address", ...},
            #   ]
        """
        error = tracer.check_file_suffix(file)
        if error:
            return [{"error": error}]
        return tracer.get_callers(file, line)

    def get_callees(file: str, line: int) -> list[dict]:
        """
        List every symbol called by the function defined on `line` of `file`,
        resolved to their own definition locations — including site-packages.

        This is the primary tool for following a call trail deeper into the
        codebase.  Pair with get_source to read the body of each callee.
        Expensive on the first call (one LSP round-trip per call site);
        cached after that, keyed by file mtime.

        Results are deduplicated by name: when the same method appears via
        both an abstract declaration and a concrete implementation, only the
        concrete one is kept.

        Args:
            file: Path to the file containing the function definition.
            line: 1-indexed line of the `def` statement.

        Returns a list of dicts with keys:
            name, kind, file, line, signature

        Typical workflow:
            callees = get_callees("src/orders.py", 45)
            for c in callees:
                src = get_source(c["file"], c["line"])  # read its body
        """
        error = tracer.check_file_suffix(file)
        if error:
            return [{"error": error}]
        return tracer.get_callees(file, line)

    def find_symbol(name: str) -> list[dict]:
        """
        Search for a symbol by exact name across the project.

        Use when you know a function or class name but not which file it lives
        in.  If you need the signature, call ``get_file_outline`` on the
        returned file afterwards.

        This searches project files only (via the language server's workspace
        symbol index).  For symbols in installed packages, use
        ``goto_definition`` from a usage site instead — it resolves directly
        to the definition in site-packages.

        When no project symbols are found, returns a single entry with a
        ``note`` field suggesting ``goto_definition`` as an alternative.

        Args:
            name: Exact symbol name (e.g. "validate_address", "MyClass").

        Returns a list of dicts with keys:
            name, kind, file, line
        May include a ``note`` key when no symbols were found.

        Example:
            find_symbol("validate_address")
            # → [{"name": "validate_address", "kind": "function",
            #      "file": "src/validation.py", "line": 34}]
        """
        return tracer.find_symbol(name)

    def set_language_server_root(root: str) -> dict:
        """
        Point the language server at a different project root directory.

        The language server only indexes source files under its root for
        workspace-wide queries like ``find_symbol``.  When the symbols you
        need live in a module, package, or library whose root differs from
        the session's working directory, call this first to steer the
        server at the correct directory, then re-run ``find_symbol``.

        Re-setting the root — even to the same value — tears down and reboots
        the language server, forcing it to re-read workspace configuration
        (e.g. a Go ``go.work`` file).  This is how to pick up external
        ``go.work`` or module changes without manually killing the server
        process.  If per-file queries return ``no views`` after such a
        change, re-set the root (or the correct module root) to rebuild the
        view.

        This stops the running language server and clears its open-document
        state; the server is rebuilt against *root* on the next request.
        Per-file operations (``goto_definition``, ``get_file_outline``) are
        unaffected and keep working immediately.

        Determine the real root yourself before calling: for a Python
        package, it is the directory containing the topmost ``__init__.py``
        (or the dir above it, the one that makes the import path resolve);
        for a Go module, the directory containing ``go.mod``; for a single
        script, the script's own directory.

        Args:
            root: Absolute path to the directory to use as the language
                  server's project root.

        Returns a dict with keys:
            root: the new root path
            previous: the root path that was in effect before

        Example:
            set_language_server_root("/Users/me/code/metalgate/marketplace/plugins/context_tools/extension")
            # → {"root": "/Users/me/code/.../extension",
            #    "previous": "/Users/me/code/metalgate"}
        """
        previous = str(tracer.root)
        tracer.set_root(root)
        return {"root": str(tracer.root), "previous": previous}

    return [
        goto_definition,
        get_file_outline,
        get_source,
        get_callers,
        get_callees,
        find_symbol,
        set_language_server_root,
    ]
