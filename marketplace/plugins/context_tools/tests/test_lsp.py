"""Integration tests: the retrieval facts asserted against the raw
REPL surface with a live language server.

Which symbol lives where, which calls reference which definition, what
hover returns — obtained the way the model obtains them: tree-sitter
parse + raw LSP queries through the session object. If these pass,
the raw surface is sufficient to retrieve the facts.

Python (ty) runs against the committed sample; Go (gopls) runs only
when gopls is installed. Both copy the sample to a temp dir so no
server state or scratch lands in the committed tree.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extension"))

import runner

SAMPLE_PY_SRC = Path(__file__).parent / "sample" / "python"
SAMPLE_GO_SRC = Path(__file__).parent / "sample" / "go" / "simple"


@pytest.fixture(scope="module")
def py_session(tmp_path_factory) -> runner.ContextSession:
    tmp = tmp_path_factory.mktemp("py_sample")
    for name in ("orders.py", "validation.py", "utils.py", "edge_cases.py"):
        shutil.copy(SAMPLE_PY_SRC / name, tmp / name)
    (tmp / "pyproject.toml").write_text('[project]\nname = "p"\n')
    session = runner.make_session(str(tmp))
    yield session
    session.stop()


@pytest.fixture(scope="module")
def go_session(tmp_path_factory):
    if shutil.which("gopls") is None:
        pytest.skip("gopls not installed")
    tmp = tmp_path_factory.mktemp("go_sample")
    for name in SAMPLE_GO_SRC.iterdir():
        if name.suffix in (".go", ".mod", ".sum"):
            shutil.copy(name, tmp / name.name)
    session = runner.make_session(str(tmp))
    yield session
    session.stop()


def _outline_defs(session, file_rel: str, fn_type: str, name_field: str = "name"):
    """Walk a parsed file for definitions of *fn_type*, returning names."""
    code = f'''
tree = s.parse({file_rel!r})
found = []
def _walk(node):
    if node.type == {fn_type!r}:
        n = node.child_by_field_name({name_field!r})
        if n is not None:
            found.append(n.text.decode())
    for c in node.children:
        _walk(c)
_walk(tree.root_node)
found
'''
    result = runner.run_cell(session, code)
    import ast

    return ast.literal_eval(result.splitlines()[-1])


def test_outline_finds_class_and_methods(py_session):
    names = _outline_defs(py_session, "orders.py", "class_definition")
    assert "Order" in names

def test_definition_cross_file(py_session):
    # orders.py 0-based line 15: `if not validate_address(self.address):`
    # — the column of the name is derived from the text, not hardcoded.
    code = '''
text = s.open("orders.py")
uri = "file://" + s.root + "/orders.py"
line = text.splitlines()[15]
col = line.index("validate_address")
d = s.lsp("orders.py").definition(uri, 15, col)
[d[0]["uri"].replace("file://","").endswith("validation.py"),
 d[0]["range"]["start"]["line"]]
'''
    result = runner.run_cell(py_session, code)
    # [True, 5]: resolved to validation.py, 0-based def line 5.
    assert result.endswith("[True, 5]")

def test_hover_has_signature_and_docstring(py_session):
    code = '''
text = s.open("validation.py")
uri = "file://" + s.root + "/validation.py"
h = s.lsp("validation.py").hover(uri, 5, 4)
h is not None and "Check address" in h["contents"]["value"]
'''
    result = runner.run_cell(py_session, code)
    assert "True" in result

def test_references_finds_call_site(py_session):
    # validate_address defined in validation.py at 0-based (5, 4).
    code = '''
text = s.open("validation.py")
uri = "file://" + s.root + "/validation.py"
refs = s.lsp("validation.py").references(uri, 5, 4)
[r["uri"].replace("file://","").split("/")[-1] + ":" + str(r["range"]["start"]["line"]) for r in refs]
'''
    result = runner.run_cell(py_session, code)
    assert "orders.py:15" in result

def test_workspace_symbol_finds_project_symbol(py_session):
    code = '''
syms = s.lsp("orders.py").workspace_symbol("format_currency")
syms and ["utils.py" in s["location"]["uri"] for s in syms]
'''
    result = runner.run_cell(py_session, code)
    assert "True" in result

def test_edge_cases_parse(py_session):
    names = _outline_defs(py_session, "edge_cases.py", "function_definition")
    for expected in (
        "cached_function",
        "async_with_nested",
        "stub_function",
        "pass_function",
        "ellipsis_function",
    ):
        assert expected in names



def test_go_file_routes(go_session):
    code = "s.lang('main.go')"
    result = runner.run_cell(go_session, code)
    assert "'go'" in result

@pytest.mark.skipif(
    shutil.which("gopls") is None, reason="gopls not installed"
)
def test_go_definition_member_column(go_session):
    # orders.go 0-based line 25
    # `if !ValidateAddress(o.Address) {` — ValidateAddress at col 5.
    code = '''
text = s.open("orders.go")
uri = "file://" + s.root + "/orders.go"
d = s.lsp("orders.go").definition(uri, 25, 5)
d[0]["uri"].replace("file://","").split("/")[-1] + ":" + str(d[0]["range"]["start"]["line"])
'''
    result = runner.run_cell(go_session, code)
    assert "validation.go" in result



def test_set_root_same_root_reopens_documents(py_session):
    code = '''
text = s.open("orders.py")
u = "file://" + s.root + "/orders.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "validate_address" in l and not l.strip().startswith("from"))
h1 = s.lsp("orders.py").hover(u, li, lines[li].index("validate_address"))
s.set_root(s.root)
s.open("orders.py")
try:
    h3 = s.lsp("orders.py").hover(u, li, lines[li].index("validate_address"))
    print("after-reopen", repr(h3)[:80])
except RuntimeError as e:
    print("reopen-failed:", str(e)[:80])
'''
    result = runner.run_cell(py_session, code)
    assert "after-reopen" in result, result
    assert "reopen-failed" not in result, result

def test_set_root_and_query(py_session, tmp_path):
    sub = tmp_path / "pkg"
    sub.mkdir()
    shutil.copy(SAMPLE_PY_SRC / "utils.py", sub / "utils.py")
    code = f'''
s.set_root({str(sub)!r})
uri = "file://" + s.root + "/utils.py"
text = s.open("utils.py")
s.lsp("utils.py").workspace_symbol("format_currency") and "retarget-ok"
'''
    result = runner.run_cell(py_session, code)
    assert "retarget-ok" in result
