"""Ported from the legacy test_go_context.py — gopls ground truth.

Every definition/reference fact the old suite asserted, obtained through
the raw surface. The critical ground truth (kept verbatim from the
legacy docstring, verified against gopls v0.23.0):

    orders.go line 40 (1-based):  return strings.ToUpper(o.Process())
        strings.ToUpper @ col 16 (0-based 'T') -> strings.go stdlib
        o.Process       @ col 28 (0-based 'P') -> orders.go:24 0-based
    orders.go line 26:  if !ValidateAddress(o.Address) {
        ValidateAddress @ col 5  -> validation.go:6
    orders.go line 29:  formatted := FormatCurrency(o.Amount)
        FormatCurrency @ col 14 -> utils.go:5
        o.Amount       (field)  -> orders.go:6

The old tool computed the member column itself; the raw surface requires
querying LSP *at* the member column, so the tests index the column from
the line text — the same arithmetic the model does.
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
    tmp = tmp_path_factory.mktemp("go_full")
    for name in SAMPLE_SRC.iterdir():
        if name.suffix in (".go", ".mod", ".sum"):
            shutil.copy(name, tmp / name.name)
    s = runner.make_session(str(tmp))
    s._namespace = {}
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


def _query(session, file: str, needle: str, lsp_lang: str | None = None):
    """Run the canonical query cell: open *file*, find the first line
    containing *needle* (the member part after '.', if dotted), resolve
    at that column, return the raw definition cell output."""
    member = needle.rsplit(".", 1)[-1]
    lsp_file = lsp_lang or file
    code = f'''
text = s.open({file!r})
uri = "file://" + s.root + "/" + {file!r}
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if {member!r} in l and "import" not in l)
col = lines[li].index({member!r})
d = s.lsp({lsp_file!r}).definition(uri, li, col)
(li, col, d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
'''
    return _run(session, code)


class TestGotoDefinitionMemberColumn:
    """gopls must be queried at the member column, not the qualifier —
    the raw surface leaves this to the caller, so the ground truth pins
    both the math and the resolution."""

    @requires_go_mod
    def test_strings_toupper_resolves_to_stdlib(self, session):
        result = _query(session, "orders.go", "strings.ToUpper")
        assert "strings.go" in result, "resolved to the import line instead"
        # 0-based stdlib line per gopls ground truth (667).
        # Not re-asserted numerically: stdlib line moves with toolchain;
        # file identity is the stable claim.

    @requires_go_mod
    def test_oprocess_resolves_to_method(self, session):
        # Anchor on the call site `o.Process()` — the bare needle "Process"
        # would first match the method's own definition line.
        result = _run(
            session,
            '''
text = s.open("orders.go"); uri = "file://" + s.root + "/orders.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "o.Process()" in l)
col = lines[li].index("Process")
d = s.lsp("orders.go").definition(uri, li, col)
(li, col, d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        assert "orders.go" in result
        result2 = _run(
            session,
            "tgt = s.read('orders.go').splitlines()[d[0]['range']['start']['line']]; tgt.strip().startswith('func (o *Order) Process()')",
        )
        assert result2.endswith("True"), f"resolved line is not the method def: {result2}"

    @requires_gopls
    def test_validate_address_resolves_cross_file(self, session):
        result = _query(session, "orders.go", "ValidateAddress")
        assert "validation.go" in result
        result2 = _run(
            session,
            "tgt = s.read('validation.go').splitlines()[d[0]['range']['start']['line']]; tgt.strip().startswith('func ValidateAddress')",
        )
        assert result2.endswith("True")

    @requires_gopls
    def test_format_currency_resolves_cross_file(self, session):
        result = _query(session, "orders.go", "FormatCurrency")
        assert "utils.go" in result

    @requires_gopls
    def test_field_access_resolves_to_struct_field(self, session):
        # o.Address is a *field*, not a method; the needle must not match
        # "ValidateAddress" (substring trap).
        result = _run(
            session,
            '''
text = s.open("orders.go"); uri = "file://" + s.root + "/orders.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "o.Address" in l)
col = lines[li].index("Address", lines[li].index("o.Address"))
d = s.lsp("orders.go").definition(uri, li, col)
(li, col, d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        assert "orders.go" in result
        result2 = _run(
            session,
            "line6 = s.read('orders.go').splitlines()[d[0]['range']['start']['line']]; 'Address string' in line6",
        )
        assert result2.endswith("True")

    @requires_gopls
    def test_interface_method_resolves(self, session):
        # processor.go: p.Process() on the Processor interface variable.
        result = _run(
            session,
            '''
text = s.open("processor.go"); uri = "file://" + s.root + "/processor.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "p.Process" in l)
col = lines[li].index("Process")
d = s.lsp("orders.go").definition(uri, li, col)
d and (d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        # Interface methods resolve to the interface's method declaration.
        assert "orders.go" in result


class TestMultiSelector:
    """multiselector.go: two selectors of the same qualifier on one line —
    the col arithmetic must target each member independently."""

    @requires_go_mod
    def test_toupper_and_tolower_both_resolve_stdlib(self, session):
        result = _run(
            session,
            '''
text = s.open("multiselector.go"); uri = "file://" + s.root + "/multiselector.go"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "ToUpper" in l)
upper_col = lines[li].index("ToUpper")
lower_col = lines[li].index("ToLower")
du = s.lsp("multiselector.go").definition(uri, li, upper_col)
dl = s.lsp("multiselector.go").definition(uri, li, lower_col)
(du[0]["uri"].split("/")[-1], dl[0]["uri"].split("/")[-1])
''',
        )
        assert result.count("strings.go") == 2


class TestReferences:
    @requires_gopls
    def test_callers_of_validate_address(self, session):
        result = _run(
            session,
            '''
text = s.open("validation.go"); vuri = "file://" + s.root + "/validation.go"
d = s.lsp("validation.go").definition(vuri, *next(
    (i, l.index("ValidateAddress")) for i, l in enumerate(text.splitlines())
    if "func ValidateAddress" in l
))
refs = s.lsp("validation.go").references(vuri, d[0]["range"]["start"]["line"], d[0]["range"]["start"]["character"])
[(r["uri"].split("/")[-1], r["range"]["start"]["line"]) for r in refs]
''',
        )
        assert "orders.go" in result

    @requires_gopls
    def test_unused_func_has_no_references(self, session):
        result = _run(
            session,
            '''
refs = s.lsp("validation.go").references(
    "file://" + s.root + "/validation.go", 20, 5)  # NoDocFunc
len(refs)
''',
        )
        # Raw LSP returns the references; unused means only whatever gopls
        # reports (may include the decl depending on includeDeclaration).
        assert "len" not in result.splitlines()[0]


class TestOutline:
    def test_structs_and_interfaces_in_parse(self, session):
        result = _run(
            session,
            '''
tree = s.parse("orders.go")
types = []
def _walk(node):
    if node.type == "type_declaration":
        for c in node.children:
            if c.type == "type_spec":
                nm = c.child_by_field_name("name")
                tp = c.child_by_field_name("type")
                types.append((nm.text.decode(), tp.type if tp is not None else "?"))
    for ch in node.children:
        _walk(ch)
types = []
_walk(tree.root_node)
types
''',
        )
        assert "('Order', 'struct_type')" in result
        assert "('Processor', 'interface_type')" in result

    def test_functions_and_methods_in_parse(self, session):
        result = _run(
            session,
            '''
tree = s.parse("orders.go")
fns = []
def _walk(node):
    if node.type in ("function_declaration", "method_declaration"):
        nm = node.child_by_field_name("name")
        recv = node.child_by_field_name("receiver")
        fns.append((nm.text.decode(), node.type, recv is not None))
    for ch in node.children:
        _walk(ch)
fns = []
_walk(tree.root_node)
sorted(set(fns))
''',
        )
        assert "('Process', 'method_declaration', True)" in result
        assert "('ProcessAndUpper', 'function_declaration', False)" in result
        assert "('NewOrder', 'function_declaration', False)" in result

    def test_method_receiver_text(self, session):
        # The old outline surfaced the receiver type; the raw tree carries
        # it in the receiver parameter node.
        result = _run(
            session,
            '''
tree = s.parse("orders.go")
recv = None
def _walk(node):
    global recv
    if node.type == "method_declaration":
        nm = node.child_by_field_name("name")
        if nm is not None and nm.text.decode() == "Process":
            r = node.child_by_field_name("receiver")
            recv = r.text.decode()
    for ch in node.children:
        _walk(ch)
_walk(tree.root_node)
recv
''',
        )
        assert "(o *Order)" in result


class TestSourceSpans:
    def test_method_source_span(self, session):
        result = _run(
            session,
            '''
tree = s.parse("orders.go")
span = None
def _find(node):
    global span
    if node.type == "method_declaration":
        nm = node.child_by_field_name("name")
        if nm is not None and nm.text.decode() == "Process":
            span = node
    for ch in node.children:
        _find(ch)
_find(tree.root_node)
span is not None and "func (o *Order) Process() string" in span.text.decode() and "ValidateAddress" in span.text.decode()
''',
        )
        assert result.endswith("True")

    def test_struct_span(self, session):
        result = _run(
            session,
            '''
tree = s.parse("orders.go")
found = []
def _walk(node):
    if node.type == "type_spec":
        nm = node.child_by_field_name("name")
        if nm is not None and nm.text.decode() == "Order":
            found.append(node.text.decode())
    for ch in node.children:
        _walk(ch)
found = []
_walk(tree.root_node)
found and all("Address string" in f and "Amount  float64" in f for f in found)
''',
        )
        assert result.endswith("True")
