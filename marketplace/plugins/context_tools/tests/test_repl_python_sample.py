"""Ported from the legacy test_python_context.py — full ground truth.

Every retrieval fact the old seven-tool suite asserted against the
sample python project, now obtained the way the model does: tree-sitter
parse + raw LSP through the session object. Assertions on deleted
orchestration (stub filtering, hover post-processing, cache internals,
kind inference) are intentionally not carried over — those behaviors
moved into the model's reading of raw results; the *facts* they encoded
about this sample remain asserted here.

The old suite's helper-function unit tests (TestUriToPathPercentDecoding,
TestNameColOnLineMultipleOccurrences, TestTsIsStubFunction,
TestTsFindFunctionAndCalls scope-walk details) tested deleted code; the
scope/call walking they covered is exercised below through s.parse
cells, which is the replacement surface.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extension"))

import runner

SAMPLE_SRC = Path(__file__).parent / "sample" / "python"


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("py_full")
    for name in (
        "orders.py",
        "validation.py",
        "utils.py",
        "edge_cases.py",
        "pyproject.toml",
    ):
        shutil.copy(SAMPLE_SRC / name, tmp / name)
    s = runner.make_session(str(tmp))
    s._namespace = {}
    yield s
    s.stop()


def _run(session, code: str) -> str:
    return runner.run_cell(session, code)


def _outline(session, file: str, kind: str) -> list[str]:
    """Names of tree-sitter definitions of *kind* in *file*, via a cell."""
    _run(
        session,
        f"""
tree = s.parse({file!r})
names = []
def _walk(node):
    if node.type == {kind!r}:
        n = node.child_by_field_name("name")
        if n is not None:
            names.append(n.text.decode())
    for c in node.named_children:
        _walk(c)
names = []
_walk(tree.root_node)
names
""",
    )
    return list(session._namespace["names"])


def _def_span(session, file: str, symbol: str):
    """(start_line0, end_line0, text) of the innermost definition of
    *symbol* (function or class) in *file*, found by walking the parse
    tree — the replacement for the old get_file_outline line fields."""
    _run(
        session,
        f"""
tree = s.parse({file!r})
target = {symbol!r}
span = None
def _walk(node):
    global span
    if node.type in ("function_definition", "class_definition"):
        n = node.child_by_field_name("name")
        if n is not None and n.text.decode() == target:
            span = (node.start_point[0], node.end_point[0], node.text.decode())
    for c in node.named_children:
        _walk(c)
span = None
_walk(tree.root_node)
span
""",
    )
    return session._namespace["span"]


class TestOutlineOrders:
    def test_finds_class(self, session):
        assert "Order" in _outline(session, "orders.py", "class_definition")

    def test_finds_methods(self, session):
        names = _outline(session, "orders.py", "function_definition")
        assert "__init__" in names
        assert "process" in names

    def test_finds_top_level_function(self, session):
        assert "validate_address" in _outline(
            session, "validation.py", "function_definition"
        )

    def test_lines_are_positive_and_ordered(self, session):
        _run(session, """
tree = s.parse("orders.py")
spans = []
def _walk(node):
    if node.type in ("function_definition", "class_definition"):
        spans.append((node.start_point[0], node.end_point[0]))
    for c in node.named_children:
        _walk(c)
spans = []
_walk(tree.root_node)
all(0 <= a <= b for a, b in spans)
""")
        assert _run(session, "all(0 <= a <= b for a, b in spans)").endswith("True")

    def test_method_span_contains_body(self, session):
        _start, end, text = _def_span(session, "orders.py", "process")
        assert "def process" in text
        assert "validate_address" in text  # body is inside the span
        assert end > 0

    def test_class_span_contains_methods(self, session):
        _start, _end, text = _def_span(session, "orders.py", "Order")
        assert "class Order" in text
        assert "__init__" in text
        assert "process" in text


class TestGotoDefinition:
    def test_validate_address_resolves_cross_file(self, session):
        result = _run(
            session,
            """
text = s.open("orders.py"); uri = "file://" + s.root + "/orders.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "validate_address" in l and "import" not in l)
co = lines[li].index("validate_address")
d = s.lsp("orders.py").definition(uri, li, co)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
""",
        )
        assert "validation.py" in result
        # 0-based def line: validation.py line 6 1-based -> 5 0-based.
        # Assert dynamically: re-query the resolved position in the
        # next test (test_resolved_target_is_the_definition).

    def test_resolved_target_is_the_definition(self, session):
        # The definition query must land on the `def validate_address` line:
        # re-open the target file and confirm the line starts with def.
        result = _run(
            session,
            """
tgt = s.read("validation.py").splitlines()[d[0]["range"]["start"]["line"]]
tgt.strip().startswith("def validate_address")
""",
        )
        assert result.endswith("True")

    def test_format_currency_resolves_cross_file(self, session):
        result = _run(
            session,
            """
text = s.open("orders.py"); uri = "file://" + s.root + "/orders.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "format_currency" in l and "import" not in l)
co = lines[li].index("format_currency")
d2 = s.lsp("orders.py").definition(uri, li, co)
(d2[0]["uri"].split("/")[-1], d2[0]["range"]["start"]["line"])
""",
        )
        assert "utils.py" in result

    def test_unknown_symbol_returns_empty(self, session):
        result = _run(
            session,
            """
text = s.open("orders.py"); uri = "file://" + s.root + "/orders.py"
zzz = s.lsp("orders.py").definition(uri, 0, 0)
zzz
""",
        )
        assert "[]" in result or "None" in result

    def test_hover_carries_docstring(self, session):
        result = _run(
            session,
            """
text = s.open("validation.py"); uri = "file://" + s.root + "/validation.py"
h = s.lsp("validation.py").hover(uri, 5, 4)
"Check address has all required keys." in h["contents"]["value"]
""",
        )
        assert result.endswith("True")

    def test_definition_is_deterministic(self, session):
        # Same raw query twice must return the same raw result (the old
        # cache-stability test, minus the deleted cache: LSP server
        # behavior pinned instead).
        first = _run(
            session,
            """
text = s.open("orders.py"); uri = "file://" + s.root + "/orders.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "validate_address" in l and "import" not in l)
co = lines[li].index("validate_address")
d_a = s.lsp("orders.py").definition(uri, li, co)
d_b = s.lsp("orders.py").definition(uri, li, co)
d_a == d_b
""",
        )
        assert first.endswith("True")


class TestReferences:
    def test_orders_is_a_caller_of_validate_address(self, session):
        result = _run(
            session,
            """
s.open("validation.py"); vuri = "file://" + s.root + "/validation.py"
refs = s.lsp("validation.py").references(vuri, 5, 4)
[(r["uri"].split("/")[-1], r["range"]["start"]["line"]) for r in refs]
""",
        )
        assert "orders.py" in result

    def test_definition_itself_is_excluded_by_default(self, session):
        result = _run(
            session,
            """
refs = s.lsp("validation.py").references(vuri, 5, 4)
any(r["uri"].endswith("validation.py") and r["range"]["start"]["line"] == 5 for r in refs)
""",
        )
        assert result.endswith("False")


class TestFindSymbol:
    def test_exact_match_finds_validate_address(self, session):
        result = _run(
            session,
            """
syms = s.lsp("orders.py").workspace_symbol("validate_address")
[x["name"] for x in syms]
""",
        )
        assert "validate_address" in result

    def test_finds_class_by_name(self, session):
        result = _run(
            session,
            """
syms = s.lsp("orders.py").workspace_symbol("Order")
[o["name"] for o in syms]
""",
        )
        assert "Order" in result

    def test_unknown_symbol_returns_no_project_hits(self, session):
        result = _run(
            session,
            """
syms = s.lsp("orders.py").workspace_symbol("zzz_does_not_exist_xyz")
len(syms)
""",
        )
        # Raw LSP: no project symbol -> empty list (the old tool added a
        # hint entry; the model reads absence the same way).
        assert result.strip().endswith("0")


class TestCalleesViaParse:
    """Call-position enumeration replaced get_callees; the model walks
    ``call`` nodes then resolves each via definition. The ground truth:
    process() calls validate_address and format_currency; pure functions
    call nothing; stdlib-only functions resolve to typeshed."""

    def test_process_calls_validate_and_format(self, session):
        result = _run(
            session,
            """
tree = s.parse("orders.py")
span = None
def _find(node):
    global span
    if node.type == "function_definition":
        n = node.child_by_field_name("name")
        if n is not None and n.text.decode() == "process":
            span = node
    for c in node.named_children:
        _find(c)
_find(tree.root_node)
calls = []
def _calls(node):
    if node.type == "call":
        f = node.child_by_field_name("function")
        if f is not None:
            calls.append(f.text.decode())
    for c in node.children:
        _calls(c)
calls = []
_calls(span)
sorted(set(calls))
""",
        )
        assert "validate_address" in result
        assert "format_currency" in result

    def test_pure_function_has_no_calls(self, session):
        result = _run(
            session,
            """
tree = s.parse("edge_cases.py")
span = None
def _find(node):
    global span
    if node.type == "function_definition":
        n = node.child_by_field_name("name")
        if n is not None and n.text.decode() == "pure_function":
            span = node
    for c in node.named_children:
        _find(c)
_find(tree.root_node)
calls = []
def _calls(node):
    if node.type == "call":
        calls.append("call")
    for c in node.children:
        _calls(c)
calls = []
_calls(span)
len(calls)
""",
        )
        assert result.strip().endswith("0")


class TestEdgeCasesOutline:
    def test_finds_decorator_async_and_stubs(self, session):
        names = _outline(session, "edge_cases.py", "function_definition")
        for expected in ("cached_function", "async_with_nested", "stub_function"):
            assert expected in names

    def test_decorated_function_span_is_def_not_decorator(self, session):
        _start, _end, text = _def_span(session, "edge_cases.py", "cached_function")
        # 0-based: line 11 is `def cached_function` (line 12 1-based per
        # the legacy suite); the decorator line 10 must not be the start.
        assert text.lstrip().startswith("def cached_function")

    def test_async_functions_found(self, session):
        names = _outline(session, "edge_cases.py", "function_definition")
        assert "async_with_nested" in names
        assert "fetch" in names

    def test_class_with_all_method_kinds(self, session):
        names = _outline(session, "edge_cases.py", "function_definition")
        for method in ("value", "get_count", "static_helper", "async_method"):
            assert method in names

    def test_nested_function_reachable_via_parse(self, session):
        # The old suite asserted nested functions were NOT top-level in the
        # outline. The raw surface has no outline filter: nested defs are
        # visible in the tree — assert they exist and are nested inside
        # async_with_nested's span.
        result = _run(
            session,
            """
tree = s.parse("edge_cases.py")
outer = None; nested = None
def _walk(node, parent):
    global outer, nested
    if node.type == "function_definition":
        n = node.child_by_field_name("name")
        if n is not None:
            nm = n.text.decode()
            if nm == "async_with_nested":
                outer = node
            if nm == "process_result" and parent is not None:
                nested = parent
    for c in node.named_children:
        _walk(c, node)
_walk(tree.root_node, None)
nested is not None and outer is not None and nested.start_point[0] >= outer.start_point[0] and nested.end_point[0] <= outer.end_point[0]
""",
        )
        assert result.endswith("True")

    def test_stub_functions_parse_with_expected_bodies(self, session):
        # The *fact*: the three stub styles exist; their bodies are
        # raise/pass/ellipsis. Stub-vs-concrete judgment is now the
        # model's, but the raw body text is asserted here so the parse
        # surface is pinned.
        result = _run(
            session,
            """
tree = s.parse("edge_cases.py")
bodies = {}
def _walk(node):
    if node.type == "function_definition":
        n = node.child_by_field_name("name")
        if n is not None and n.text.decode() in ("stub_function", "pass_function", "ellipsis_function", "cached_function"):
            bodies[n.text.decode()] = node.text.decode()
    for c in node.named_children:
        _walk(c)
bodies = {}
_walk(tree.root_node)
bodies.get("stub_function", "").endswith("raise NotImplementedError") \\
  and "pass" in bodies.get("pass_function", "") \\
  and "..." in bodies.get("ellipsis_function", "")
""",
        )
        assert result.endswith("True")


class TestSetRoot:
    def test_changes_root_and_rebuilds_server(self, session, tmp_path):
        sub = tmp_path / "pkg"
        sub.mkdir()
        shutil.copy(SAMPLE_SRC / "utils.py", sub / "utils.py")
        original_root = session.root
        result = _run(
            session,
            f"""
s.set_root({str(sub)!r})
s.open("utils.py")
uri = "file://" + s.root + "/utils.py"
syms = s.lsp("utils.py").workspace_symbol("format_currency")
any("utils.py" in x["location"]["uri"] for x in syms)
""",
        )
        assert "True" in result
        # Restore for later tests in this module-scoped session.
        _run(session, f"s.set_root({original_root!r})")


class TestRelativePathResolution:
    def test_relative_paths_anchor_to_root(self, session):
        result = _run(session, "s.read('utils.py').count('def format_currency')")
        assert "1" in result
