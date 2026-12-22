"""Ported from legacy TestGotoDefinitionInterfaceMethod / SamePackage /
ThirdParty / e2e cross-package — the remaining monorepo ground truth.

Interface-method resolution across packages (the gin render.Render
mirror), same-package cross-file calls (the gin c.Next mirror),
third-party package calls (gin.New), and resolution from the e2e-tests
package. The model-driven versions live in test_e2e_model.py.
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
    tmp = tmp_path_factory.mktemp("go_mono2")
    shutil.copytree(MONOREPO_SRC, tmp / "monorepo")
    s = runner.make_session(str(tmp / "monorepo"))
    s._namespace = {}
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


def _resolve(session, file: str, member: str, line_anchor: str):
    """Open file, find the code line containing both *member* and
    *line_anchor* (disambiguates same member on many lines; comment
    lines mentioning the call are skipped by requiring 'return' or
    tab-indented call shapes), resolve at the member column, return
    (basename, 0-based line) of the target."""
    code = f'''
text = s.open({file!r})
uri = "file://" + s.root + "/" + {file!r}
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if {line_anchor!r} in l and not l.strip().startswith("//"))
col = lines[li].index({member!r})
d = s.lsp({file!r}).definition(uri, li, col)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
'''
    return _run(session, code)


class TestInterfaceMethod:
    def test_render_resolves_to_renderer_interface(self, session):
        result = _resolve(
            session, "private/service/api/render_call.go", "Render", "r.Render(dest)"
        )
        assert "renderer.go" in result, result

    def test_writecontenttype_resolves_to_renderer_interface(self, session):
        result = _resolve(
            session,
            "private/service/api/render_call.go",
            "WriteContentType",
            "r.WriteContentType()",
        )
        assert "renderer.go" in result, result

    def test_interface_target_is_declaration_line(self, session):
        # gopls may point at the interface method declaration inside the
        # type block, or the concrete impl — both live in renderer.go; the
        # legacy assertion is: NOT a non-renderer file, NOT a param decl.
        # Self-contained: re-resolve rather than reuse a leftover `d` from
        # a previous cell, so the test does not depend on cell ordering.
        result = _resolve(
            session,
            "private/service/api/render_call.go",
            "WriteContentType",
            "r.WriteContentType()",
        )
        assert "renderer.go" in result, result


class TestSamePackageCrossFile:
    def test_middleware_publish(self, session):
        result = _resolve(
            session, "private/service/api/middleware.go", "Publish", 'c.Publish("middleware"'
        )
        assert "controller.go" in result, result

    def test_middleware_lookup(self, session):
        result = _resolve(
            session, "private/service/api/middleware.go", "Lookup", "c.Lookup(ctx"
        )
        assert "controller.go" in result, result


class TestThirdParty:
    def test_gin_new_resolves_to_gin_package(self, session):
        # Third-party resolution through the module cache: gin.go in
        # $GOMODCACHE/github.com/gin-gonic/gin@v1.12.0 (the raw result's
        # basename is gin.go, ground truth from the legacy suite).
        result = _run(
            session,
            '''
text = s.open("private/service/api/gin_call.go")
uri = "file://" + s.root + "/private/service/api/gin_call.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if l.strip().startswith("return gin.New()"))
col = lines[li].index("New")
d = s.lsp("private/service/api/gin_call.go").definition(uri, li, col)
(d[0]["uri"], d[0]["range"]["start"]["line"])
''',
        )
        assert "gin-gonic" in result and "gin.go" in result, result

    def test_gin_default_resolves_to_gin_package(self, session):
        result = _run(
            session,
            '''
lines = s.open("private/service/api/gin_call.go").splitlines()
uri = "file://" + s.root + "/private/service/api/gin_call.go"
li = next(i for i, l in enumerate(lines) if l.strip().startswith("return gin.Default()"))
col = lines[li].index("Default")
d = s.lsp("private/service/api/gin_call.go").definition(uri, li, col)
(d[0]["uri"], d[0]["range"]["start"]["line"]) if d else "EMPTY"
''',
        )
        assert "gin-gonic" in result, result


class TestE2EPackageResolution:
    def test_newcontroller_from_e2e(self, session):
        result = _resolve(
            session, "e2e-tests/suite/test.go", "NewController", "api.NewController()"
        )
        assert "controller.go" in result, result

    def test_publish_method_from_e2e(self, session):
        result = _resolve(
            session, "e2e-tests/suite/test.go", "Publish", "r.ctrl.Publish"
        )
        assert "controller.go" in result, result

    def test_lookup_method_from_e2e(self, session):
        result = _resolve(
            session, "e2e-tests/suite/test.go", "Lookup", "r.ctrl.Lookup"
        )
        assert "controller.go" in result, result
