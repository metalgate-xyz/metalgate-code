"""Entry point executed *inside* the sandbox.

Uploaded (with the rest of the runner bundle) into
``.metalgate/code_repl/`` by :mod:`.sandbox_dispatch`, then invoked as

    python cell_runner_main.py <session-root>

The bundle is a flat directory: this file's parent is on ``sys.path``,
so the sibling modules import each other by plain name (``import
session``). A fresh :class:`~.session.ContextSession` is built rooted
at the given project root, the uploaded ``cell.py`` is run, and the
captured result is printed to stdout — the sandbox's combined
stdout/stderr travels back through the backend's ``execute()`` to the
host-side tool.

No state persists between invocations (no daemon, no pickle): each cell
is a fresh process inside the fence. Batch related queries into one
cell; that is the documented usage pattern.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import runner  # flat bundle layout; _HERE is on sys.path


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(f"usage: {Path(argv[0]).name} <session-root>", file=sys.stderr)
        return 2
    root = argv[1]

    session = runner.make_session(root)
    # Local mode keeps a persistent cross-cell namespace on the session;
    # under the fence each cell is a fresh process, so this starts empty.
    # run_cell only *adds* a persistent dict when one is wired in.
    session._namespace = {}

    code = (_HERE / "cell.py").read_text(encoding="utf-8")
    result = runner.run_cell(session, code)
    print(result)
    session.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
