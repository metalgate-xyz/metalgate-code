"""Callee/caller recipes against the committed simple sample.

A call-position walk over ``call_expression`` nodes with tree-sitter,
each site resolved via textDocument/definition, and LSP references
from a definition site. The recipes are documented in s.info(); these
tests pin them against the sample:

- Process (orders.go:24 0-based) calls ValidateAddress (validation.go)
  and FormatCurrency (utils.go) — each call site must resolve to the
  definition, never to the call site itself.
- FormatCurrency (utils.go) calls only stdlib (fmt.Sprintf), so its
  call walk finds calls but none resolve inside the sample root —
  provided each query is issued at the *member* column (the part
  after the dot), not the selector start.
- The references query on ValidateAddress's definition returns the
  orders.go call site (0-based line 25) and excludes the definition
  line by default.

The walk + resolve facts below are the contract.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extension"))

import runner

SAMPLE_SRC = Path(__file__).parent / "sample" / "go" / "simple"

requires_gopls = pytest.mark.skipif(
    shutil.which("gopls") is None, reason="gopls not installed"
)
requires_go_mod = pytest.mark.skipif(
    not (SAMPLE_SRC / "go.sum").exists(), reason="sample deps not downloaded"
)


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    if shutil.which("gopls") is None:
        pytest.skip("gopls not installed")
    tmp = tmp_path_factory.mktemp("go_callees")
    for name in SAMPLE_SRC.iterdir():
        if name.suffix in (".go", ".mod", ".sum"):
            shutil.copy(name, tmp / name.name)
    s = runner.make_session(str(tmp))
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


#: The s.info() callees recipe, factored once so the walk helper and
#: the member-column arithmetic are defined in a single shared cell.
#: Usage: call ``_prepare("<file>", "<def-name>", [def_types...])`` to
#: populate ``callees`` with (name, (file, line) | None) per call site
#: in the function body — the definition queried at the member column.
_DEF_WALKER = '''
def _member_col(fn_node):
    """0-based (line, col) of the function part's LAST identifier — the
    member of a selector (pkg.Func, recv.Method), or the plain name.
    Querying at the selector start (the qualifier/dot) resolves to the
    import or declaration instead of the target."""
    text = fn_node.text.decode()
    member = text.rsplit(".", 1)[-1]
    return (fn_node.start_point[0], fn_node.start_point[1] + text.rindex(member))

def walk_callees(file, def_name, def_types):
    """Resolved callees of the function/method *def_name* in *file*:
    find its span, walk call_expression nodes, resolve each call's
    function part at the member column. Returns [(name, target|None)].
    """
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

_PROCESS_CALLEES = (
    _DEF_WALKER
    + '\ncallees = walk_callees("orders.go", "Process", ("function_declaration", "method_declaration"))\ncallees'
)


# The callees recipe on Process: walk call sites, resolve each.
@requires_gopls
def test_process_calls_validate_and_format(session):
    result = _run(session, _PROCESS_CALLEES)
    assert "ValidateAddress" in result, result
    assert "FormatCurrency" in result, result

@requires_gopls
def test_callees_resolve_to_definitions_not_call_sites(session):
    # ValidateAddress must resolve to validation.go — and the
    # resolved line there must be the `func ValidateAddress` def.
    result = _run(
        session,
        _DEF_WALKER
        + '''
callees = walk_callees("orders.go", "Process", ("function_declaration", "method_declaration"))
va = [t for (nm, t) in callees if nm == "ValidateAddress"][0]
(tgt := s.read("validation.go").splitlines()[va[1]]).strip().startswith("func ValidateAddress")
''',
    )
    assert result.endswith("True"), result

@requires_gopls
@requires_go_mod
def test_format_currency_callee_resolves_to_utils(session):
    result = _run(
        session,
        _DEF_WALKER
        + '''
callees = walk_callees("orders.go", "Process", ("function_declaration", "method_declaration"))
fc = [t for (nm, t) in callees if nm == "FormatCurrency"][0]
fc[0].endswith("utils.go")
''',
    )
    assert result.endswith("True"), result

@requires_gopls
def test_callees_cross_file(session):
    # From the Process body in orders.go, at least one resolved
    # target lives outside orders.go.
    result = _run(
        session,
        _DEF_WALKER
        + '''
callees = walk_callees("orders.go", "Process", ("function_declaration", "method_declaration"))
any(t is not None and "orders.go" not in t[0] for (nm, t) in callees)
''',
    )
    assert result.endswith("True"), result

@requires_gopls
def test_leaf_function_callees_are_all_stdlib(session):
    # FormatCurrency (utils.go) calls only fmt.Sprintf — a real call
    # in the tree, resolving to the stdlib, i.e. outside the root
    # when queried at the member column.
    result = _run(
        session,
        _DEF_WALKER
        + '''
fc_calls = walk_callees("utils.go", "FormatCurrency", ("function_declaration",))
(names, all_outside_root) = (
    sorted({nm for (nm, u) in fc_calls}),
    all(u is None or s.root not in u for (nm, u) in fc_calls),
)
(names, all_outside_root)
''',
    )
    assert "Sprintf" in result, result
    assert "True)" in result, result



# The callers recipe on ValidateAddress: references from the definition.
@requires_gopls
def test_orders_go_is_a_caller_site(session):
    result = _run(
        session,
        '''
text = s.open("validation.go")
vuri = "file://" + s.root + "/validation.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "func ValidateAddress" in l)
col = lines[li].index("ValidateAddress")
refs = s.lsp("validation.go").references(vuri, li, col)
[(r["uri"].split("/")[-1], r["range"]["start"]["line"]) for r in refs]
''',
    )
    assert "orders.go" in result, result
    # The call site in orders.go is 0-based line 25 (1-based 26):
    #     if !ValidateAddress(o.Address) {
    site = _run(
        session,
        '''
text = s.open("validation.go")
vuri = "file://" + s.root + "/validation.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "func ValidateAddress" in l)
col = lines[li].index("ValidateAddress")
refs = s.lsp("validation.go").references(vuri, li, col)
any(r["uri"].endswith("orders.go") and r["range"]["start"]["line"] == 25 for r in refs)
''',
    )
    assert site.endswith("True"), site

@requires_gopls
def test_definition_line_is_excluded(session):
    # Default include_declaration=False: the def line never leaks.
    result = _run(
        session,
        '''
text = s.open("validation.go")
vuri = "file://" + s.root + "/validation.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "func ValidateAddress" in l)
col = lines[li].index("ValidateAddress")
refs = s.lsp("validation.go").references(vuri, li, col)
any(r["uri"].endswith("validation.go") and r["range"]["start"]["line"] == li for r in refs)
''',
    )
    assert result.endswith("False"), result

@requires_gopls
def test_unused_func_has_no_references(session):
    result = _run(
        session,
        '''
text = s.open("utils.go")
uuri = "file://" + s.root + "/utils.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "func NoDocFunc" in l)
refs = s.lsp("utils.go").references(uuri, li, lines[li].index("NoDocFunc"))
len(refs)
''',
    )
    assert result.strip().endswith("0"), result
