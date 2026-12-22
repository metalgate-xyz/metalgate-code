"""Ported from legacy TestGotoDefinitionInClosure — the gin recovery.go bug.

The old suite's most valuable regression: goto_definition returned empty
for method calls inside function literals (returned/assigned/passed, but
not immediately invoked). In the old architecture the column computation
lived in the tool and the bug lived in tree-sitter column targeting; in
the raw surface the model computes the column from the file text, and the
regression to guard is: does a query issued at a call site inside a
closure resolve at all, to controller.go's Publish method?

The model-driven version (model must find the columns itself) lives in
test_e2e_model.py; this file pins the raw query mechanics.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extension"))

import runner

MONOREPO_SRC = Path(__file__).parent / "sample" / "go" / "monorepo"

requires_gopls = pytest.mark.skipif(
    shutil.which("gopls") is None, reason="gopls not installed"
)


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    if shutil.which("gopls") is None:
        pytest.skip("gopls not installed")
    tmp = tmp_path_factory.mktemp("go_closure")
    shutil.copytree(MONOREPO_SRC, tmp / "monorepo")
    s = runner.make_session(str(tmp / "monorepo"))
    s._namespace = {}
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


def _resolve_publish_in(session, anchor: str):
    """Find the c.Publish *call* whose line contains *anchor* (doc
    comments mention c.Publish too, so code lines only: the call is
    either `return c.Publish(...)` or `_ = c.Publish(...)`), resolve at
    the member column, return (basename, 0-based line) of the target."""
    code = f'''
text = s.open("private/service/api/closure.go")
uri = "file://" + s.root + "/private/service/api/closure.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "c.Publish(" in l and {anchor!r} in l)
col = lines[li].index("Publish")
d = s.lsp("private/service/api/closure.go").definition(uri, li, col)
(li, d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
'''
    return _run(session, code)


class TestClosureResolution:
    def test_returned_closure(self, session):
        result = _resolve_publish_in(session, "returned")
        assert "controller.go" in result, result

    def test_assigned_closure(self, session):
        result = _resolve_publish_in(session, "assigned")
        assert "controller.go" in result, result

    def test_passed_closure(self, session):
        result = _resolve_publish_in(session, "passed")
        assert "controller.go" in result, result

    def test_immediate_invoke_closure(self, session):
        result = _resolve_publish_in(session, "immediate")
        assert "controller.go" in result, result

    def test_direct_call_control(self, session):
        result = _resolve_publish_in(session, "direct")
        assert "controller.go" in result, result

    def test_all_patterns_resolve_to_same_target(self, session):
        result = _run(
            session,
            '''
targets = set()
text = s.open("private/service/api/closure.go")
uri = "file://" + s.root + "/private/service/api/closure.go"
lines = text.splitlines()
for i, l in enumerate(lines):
    if "c.Publish(" in l:
        d = s.lsp("private/service/api/closure.go").definition(uri, i, l.index("Publish"))
        if d:
            targets.add((d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"]))
len(targets)
''',
        )
        # Every closure pattern resolves to exactly the one method def.
        assert result.strip().endswith("1"), result


class TestPublishIsTheMethodNotAField:
    def test_target_line_is_the_method_def(self, session):
        result = _run(
            session,
            '''
tgt = s.read("private/service/api/controller.go").splitlines()[d[0]["range"]["start"]["line"]]
tgt.strip().startswith("func (c *Controller) Publish")
''',
        )
        assert result.endswith("True"), result
