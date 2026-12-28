"""Monorepo callee facts, via the walk + resolve recipe (s.info()).

- Publish (controller.go, package api) calls shared.ToContext, whose
  definition lives in context.go (package shared) — a callee that
  resolves across package AND directory boundaries. The same walk
  typed purely from tree-sitter (no LSP) finds exactly
  shared.ToContext as the call target.
- Middleware (middleware.go, package api) calls c.Publish, defined in
  controller.go — same package, sibling file.

gopls ground truth at the member columns (0-based):
    controller.go:16 shared.ToContext  -> context.go:5
    middleware.go:8  c.Publish         -> controller.go:15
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
    tmp = tmp_path_factory.mktemp("go_mono_callees")
    shutil.copytree(MONOREPO_SRC, tmp / "monorepo")
    s = runner.make_session(str(tmp / "monorepo"))
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


_WALKER = '''
def _member_col(fn_node):
    """0-based (line, col) of the function part's LAST identifier — the
    member of a selector, not the qualifier/dot."""
    text = fn_node.text.decode()
    member = text.rsplit(".", 1)[-1]
    return (fn_node.start_point[0], fn_node.start_point[1] + text.rindex(member))

def walk_callees(file, def_name, def_types):
    """Resolved callees of the function/method *def_name* in *file*:
    find its span, walk call_expression nodes, resolve each call's
    function part at the member column."""
    text = s.open(file)
    uri = "file://" + s.root + "/" + file
    tree = s.parse(file)
    span = None
    def _find(node):
        nonlocal span
        if node.type in def_types:
            n = node.child_by_field_name("name")
            if n is not None and n.text.decode() == def_name:
                span = node
        for ch in node.children:
            _find(ch)
    _find(tree.root_node)
    callees = []
    def _walk(node):
        if node.type == "call_expression":
            f = node.child_by_field_name("function")
            if f is not None:
                pt = _member_col(f)
                d = s.lsp(file).definition(uri, pt[0], pt[1])
                target = (
                    d[0]["uri"].replace("file://", ""),
                    d[0]["range"]["start"]["line"],
                ) if d else None
                callees.append((f.text.decode(), target))
        for ch in node.children:
            _walk(ch)
    _walk(span)
    return callees
'''

_CONTROLLER = "private/service/api/controller.go"
_MIDDLEWARE = "private/service/api/middleware.go"


# Publish -> shared.ToContext resolves into the shared package.
@requires_gopls
def test_publish_calls_shared_to_context(session):
    result = _run(
        session,
        _WALKER
        + f'''
callees = walk_callees({_CONTROLLER!r}, "Publish", ("function_declaration", "method_declaration"))
[(nm, (t[0].split("/")[-1], t[1]) if t else None) for (nm, t) in callees]
''',
    )
    assert "ToContext" in result, result

@requires_gopls
def test_to_context_resolves_to_context_go(session):
    # The definition, not controller.go's import line, and the line
    # inside context.go is the `func ToContext` def.
    result = _run(
        session,
        _WALKER
        + f'''
callees = walk_callees({_CONTROLLER!r}, "Publish", ("function_declaration", "method_declaration"))
tc = [t for (nm, t) in callees if nm.endswith("ToContext")][0]
(tc[0].endswith("context.go"), tc[1])
''',
    )
    assert result.strip().endswith("(True, 5)"), result
    check = _run(
        session,
        _WALKER
        + f'''
callees = walk_callees({_CONTROLLER!r}, "Publish", ("function_declaration", "method_declaration"))
tc = [t for (nm, t) in callees if nm.endswith("ToContext")][0]
tgt = s.read("private/service/internal/shared/context.go").splitlines()[tc[1]]
tgt.strip().startswith("func ToContext")
''',
    )
    assert check.endswith("True"), check

@requires_gopls
def test_not_the_import_line(session):
    result = _run(
        session,
        _WALKER
        + f'''
callees = walk_callees({_CONTROLLER!r}, "Publish", ("function_declaration", "method_declaration"))
tc = [t for (nm, t) in callees if nm.endswith("ToContext")][0]
not (tc[0].endswith("controller.go") and tc[1] == 3)
''',
    )
    assert result.endswith("True"), result



# Middleware -> c.Publish resolves to the sibling file in-package.
@requires_gopls
def test_middleware_calls_publish(session):
    result = _run(
        session,
        _WALKER
        + f'''
mw_callees = walk_callees({_MIDDLEWARE!r}, "Middleware", ("function_declaration",))
[(nm, (t[0].split("/")[-1], t[1]) if t else None) for (nm, t) in mw_callees]
''',
    )
    assert "Publish" in result, result

@requires_gopls
def test_publish_resolves_to_controller_go(session):
    result = _run(
        session,
        _WALKER
        + f'''
mw_callees = walk_callees({_MIDDLEWARE!r}, "Middleware", ("function_declaration",))
pub = [t for (nm, t) in mw_callees if nm.endswith("Publish")][0]
pub[0].endswith("controller.go") and pub[1] == 15
''',
    )
    assert result.endswith("True"), result
    check = _run(
        session,
        _WALKER
        + f'''
mw_callees = walk_callees({_MIDDLEWARE!r}, "Middleware", ("function_declaration",))
pub = [t for (nm, t) in mw_callees if nm.endswith("Publish")][0]
tgt = s.read("private/service/api/controller.go").splitlines()[pub[1]]
tgt.strip().startswith("func (c *Controller) Publish")
''',
    )
    assert check.endswith("True"), check
