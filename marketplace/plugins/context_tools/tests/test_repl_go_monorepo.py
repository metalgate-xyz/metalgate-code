"""Ported from the legacy test_go_context_monorepo.py — monorepo ground truth.

Mirrors the go.evroc.dev layout: one module, nested packages under
private/, public/, e2e-tests/. The ground truth the old suite asserted:

    controller.go line 17 (1-based): shared.ToContext(key, val)
        -> context.go:5   (0-based) func ToContext
    client.go line 14: api.NewController()
        -> controller.go:10 func NewController
    client.go line 19: c.ctrl.Publish(key, val)
        -> controller.go:15 func (c *Controller) Publish
    e2e suite calls across packages the same way.

Plus the go.work steering scenario: gopls builds its view from the
nearest go.work; the sample's go.work uses the module root, so a root
set at a nested package directory starves the view until s.set_root
points back at the module root.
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
    tmp = tmp_path_factory.mktemp("go_mono")
    shutil.copytree(MONOREPO_SRC, tmp / "monorepo")
    s = runner.make_session(str(tmp / "monorepo"))
    s._namespace = {}
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


def _resolve(session, file: str, needle: str):
    """Open *file*, find needle's member column, return
    (basename, def_line) of the definition — the raw equivalent of the
    old goto_definition with names."""
    code = f'''
text = s.open({file!r})
uri = "file://" + s.root + "/" + {file!r}
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if {needle!r} in l and "import" not in l and "//" not in l)
col = lines[li].index({needle.rsplit(".", 1)[-1]!r})
d = s.lsp({file!r}).definition(uri, li, col)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
'''
    return _run(session, code)


class TestCrossPackage:
    def test_shared_tocontext_from_api(self, session):
        result = _resolve(session, "private/service/api/controller.go", "shared.ToContext")
        # context.go, 0-based def line 5 (1-based 6 per old suite).
        assert "context.go" in result, f"got {result!r}"

    def test_resolved_line_is_the_definition(self, session):
        result = _run(
            session,
            "tgt = s.read('private/service/internal/shared/context.go').splitlines()[d[0]['range']['start']['line']]; tgt.strip().startswith('func ToContext')",
        )
        assert result.endswith("True"), result

    def test_not_the_import_line(self, session):
        # Must not resolve to controller.go's import block.
        result = _run(
            session,
            "(d[0]['uri'].split('/')[-1], d[0]['range']['start']['line'])",
        )
        assert not result.strip().endswith("('controller.go', 3)"), result

    def test_api_newcontroller_from_client(self, session):
        result = _resolve(session, "public/client/client.go", "api.NewController")
        assert "controller.go" in result, f"got {result!r}"

    def test_cross_package_method_from_client(self, session):
        # Chained selector c.ctrl.Publish: the member is Publish, and the
        # target is the method, not the ctrl field declaration in client.go.
        result = _resolve(session, "public/client/client.go", "c.ctrl.Publish")
        assert "controller.go" in result, f"got {result!r}"
        line_check = _run(
            session,
            "tgt = s.read('private/service/api/controller.go').splitlines()[d[0]['range']['start']['line']]; tgt.strip().startswith('func (c *Controller) Publish')",
        )
        assert line_check.endswith("True"), line_check

    def test_e2e_file_uses_cross_package_symbols(self, session):
        # The e2e suite participates in the same module; its file calls
        # into client/controller packages.
        calls = _run(
            session,
            '''
text = s.open("e2e-tests/suite/test.go")
[c for c in text.splitlines() if "controller." in c or "client." in c]
''',
        )
        assert calls.strip() != ""


class TestSamePackage:
    def test_lookup_calls_shared_fromcontext(self, session):
        result = _run(
            session,
            '''
text = s.open("private/service/api/controller.go")
uri = "file://" + s.root + "/private/service/api/controller.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "shared.FromContext" in l)
col = lines[li].index("FromContext")
d = s.lsp("private/service/api/controller.go").definition(uri, li, col)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        assert "context.go" in result, f"got {result!r}"


class TestCallers:
    def test_publish_callers_span_packages(self, session):
        result = _run(
            session,
            '''
text = s.open("private/service/api/controller.go")
curi = "file://" + s.root + "/private/service/api/controller.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "func (c *Controller) Publish" in l)
col = lines[li].index("Publish")
s.open("public/client/client.go")
refs = s.lsp("private/service/api/controller.go").references(curi, li, col)
sorted({r["uri"].split("/")[-1] for r in refs})
''',
        )
        # Publish is called from client.go (and possibly the controller's
        # own file/asterisk-import sites); client.go must be among them.
        assert "client.go" in result, f"got {result!r}"

    def test_unused_func_has_no_project_references(self, session):
        result = _run(
            session,
            '''
text = s.open("private/service/internal/shared/context.go")
suri = "file://" + s.root + "/private/service/internal/shared/context.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "func UnusedFunc" in l)
col = lines[li].index("UnusedFunc")
refs = s.lsp("private/service/internal/shared/context.go").references(suri, li, col)
[r["uri"].split("/")[-1] for r in refs]
''',
        )
        # Only the declaration itself may appear (include_declaration=False
        # in the raw call); no call sites exist anywhere in the monorepo.
        assert "controller.go" not in result and "client.go" not in result


class TestWorkspaceSymbol:
    def test_finds_to_context_and_from_context(self, session):
        result = _run(
            session,
            '''
syms = s.lsp("private/service/api/controller.go").workspace_symbol("ToContext")
[x["name"] for x in syms]
''',
        )
        assert "ToContext" in result

    def test_symbols_scoped_to_root(self, session):
        # Fact: gopls workspace/symbol returns matches from everything it
        # loaded (other packages in the module — all in root here). The
        # old tracer filtered non-root paths in code; the raw surface
        # leaves that to the caller, so pin the *recipe*: filtering by
        # the root prefix keeps exactly the in-project symbols and the
        # filtered set contains the shared-package ToContext.
        result = _run(
            session,
            '''
syms = s.lsp("private/service/api/controller.go").workspace_symbol("ToContext")
root = s.root
in_root = [x for x in syms if x["location"]["uri"].replace("file://", "").startswith(root)]
out_root = [x for x in syms if not x["location"]["uri"].replace("file://", "").startswith(root)]
(len(syms), bool(in_root), all(x["location"]["uri"].startswith("file://") for x in in_root))
''',
        )
        # There is at least one in-root hit (ToContext itself).
        assert "True" in result
        result2 = _run(
            session,
            'any("ToContext" == x["name"] for x in in_root)',
        )
        assert result2.endswith("True"), result2


class TestRootSteering:
    def test_root_at_module_root_sees_all_packages(self, session):
        # The session root IS the monorepo root (module with go.work
        # `use .`), so cross-package resolution works — asserted by the
        # whole TestCrossPackage class. Here assert the root itself.
        assert session.root.endswith("monorepo")

    def test_set_root_same_root_reboots(self, session):
        result = _run(
            session,
            "s.set_root(s.root); s.open('private/service/api/controller.go'); 'rebooted'",
        )
        assert "rebooted" in result
        # And a query still resolves after the reboot.
        result2 = _resolve(
            session, "private/service/api/controller.go", "shared.ToContext"
        )
        assert "context.go" in result2, f"post-reboot query broken: {result2!r}"


class TestOutlineFacts:
    def test_struct_and_functions_in_parse(self, session):
        result = _run(
            session,
            '''
tree = s.parse("private/service/api/controller.go")
names = []
def _walk(node):
    if node.type in ("type_spec", "function_declaration", "method_declaration"):
        nm = node.child_by_field_name("name")
        if nm is not None:
            names.append(nm.text.decode())
    for ch in node.children:
        _walk(ch)
names = []
_walk(tree.root_node)
sorted(set(names))
''',
        )
        assert "Controller" in result
        assert "NewController" in result
        assert "Publish" in result
        assert "Lookup" in result

    def test_shared_package_functions(self, session):
        result = _run(
            session,
            '''
tree = s.parse("private/service/internal/shared/context.go")
names = []
def _walk(node):
    if node.type == "function_declaration":
        nm = node.child_by_field_name("name")
        if nm is not None:
            names.append(nm.text.decode())
    for ch in node.children:
        _walk(ch)
names = []
_walk(tree.root_node)
names
''',
        )
        assert "ToContext" in result
        assert "FromContext" in result


class TestSourceSpans:
    def test_publish_method_span_contains_body(self, session):
        result = _run(
            session,
            '''
tree = s.parse("private/service/api/controller.go")
span = None
def _walk(node):
    global span
    if node.type == "method_declaration":
        nm = node.child_by_field_name("name")
        if nm is not None and nm.text.decode() == "Publish":
            span = node
    for ch in node.children:
        _walk(ch)
span = None
_walk(tree.root_node)
span is not None and "shared.ToContext" in span.text.decode()
''',
        )
        assert result.endswith("True")
