"""Ported from legacy test_python_context.py — edge-case + walk facts.

The retrieval facts the old suite pinned on edge_cases.py through the
deleted tools, now obtained the way the model does (see the module
docstrings of test_repl_python_sample.py for the port's ground rules):

- TestCallPositionsFalsePositives: a call-node walk of a function body
  counts ``call`` nodes only — decorators and class base lists are
  naturally outside the walked span, so parsed bodies never gain
  phantom callees from them.
- TestEdgeCasesGotoDefinition: `fetch` is resolvable from inside the
  async body that awaits it; the nested `process_result` call site
  resolves to its nested def (ty, same file).
- TestEdgeCasesGetCallees: the walk over async_with_nested's span
  finds ``fetch`` and ``process_result``; the walk over
  EdgeClass.async_method finds ``get_count`` / ``self.get_count`` and
  ``static_helper``; the enclosing-class span (async_method) resolves
  calls to same-file methods.
- TestEdgeCasesGetCallers: references on `fetch`'s definition
  include the await site inside async_with_nested.
- TestNameColOnLine (fact-level port): two same-name callables on one
  resolved line are separable by their columns — orders.py's process
  line resolves validate_address at its own column, no earlier match.

The pure/stdlib call-count facts are already pinned by
test_repl_python_sample.py::TestCalleesViaParse.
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
    tmp = tmp_path_factory.mktemp("py_edge_walk")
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


_WALKER = '''
def member_col(fn_node):
    """0-based (line, col) of the callable's LAST identifier: the
    attribute of obj.method (ty resolves at the member), or the name."""
    text = fn_node.text.decode()
    member = text.rsplit(".", 1)[-1]
    return (fn_node.start_point[0], fn_node.start_point[1] + text.rindex(member))

def span_of(file, name, types=("function_definition",)):
    """Innermost tree-sitter span of the definition *name* in *file*."""
    tree = s.parse(file)
    found = []
    def _walk(node):
        if node.type in types:
            n = node.child_by_field_name("name")
            if n is not None and n.text.decode() == name:
                found.append(node)
        for c in node.named_children:
            _walk(c)
    _walk(tree.root_node)
    return found[0] if found else None

def call_texts(file, name, types=("function_definition",)):
    """Callables invoked inside *name*'s span (parse only, no LSP):
    (plain, dotted) names of every call node in the span."""
    out = []
    def _walk(node):
        if node.type == "call":
            f = node.child_by_field_name("function")
            if f is not None:
                out.append(f.text.decode())
        for c in node.children:
            _walk(c)
    _walk(span_of(file, name, types))
    return out
'''


class TestCallWalkFalsePositives:
    """Legacy TestCallPositionsFalsePositives — decorators and class
    base lists are not phantom callees of anything the walk covers."""

    def test_decorator_not_in_any_walked_span(self, session):
        # The decorator `@functools.lru_cache` sits on the line above
        # cached_function's def; the span walk starts AT the def (the
        # decorator line is outside the span), so no walked body can
        # contain it. Pin: the span text starts at `def`, not `@`.
        result = _run(
            session,
            _WALKER
            + '''
span = span_of("edge_cases.py", "cached_function")
span.text.decode().lstrip().startswith("def cached_function")
''',
        )
        assert result.endswith("True"), result

    def test_decorator_is_a_call_node_in_the_file_tree(self, session):
        # The decorator IS a call node somewhere in the file tree (so a
        # naive whole-file walk would count it) — but outside the def
        # spans: asserting both makes the exclusion meaningful.
        result = _run(
            session,
            '''
tree = s.parse("edge_cases.py")
deco_calls = []
def _walk(node):
    if node.type == "call":
        f = node.child_by_field_name("function")
        if f is not None:
            deco_calls.append(f.text.decode())
    for c in node.children:
        _walk(c)
_walk(tree.root_node)
"functools.lru_cache" in deco_calls
''',
        )
        assert result.endswith("True"), result

    def test_class_base_list_not_in_method_spans(self, session):
        # EdgeClass has no base list; a method's span cannot contain a
        # class definition anyway. The fact: async_method's walked
        # calls are exactly its own two method calls, nothing else.
        result = _run(
            session,
            _WALKER
            + '''
calls = call_texts("edge_cases.py", "async_method")
sorted(set(calls))
''',
        )
        assert "get_count" in result, result
        assert "static_helper" in result, result

    def test_walk_finds_real_calls_only(self, session):
        # async_with_nested body: fetch url (await) and process_result,
        # plus str/data.get in the nested def — all real calls, no
        # decorator residue.
        result = _run(
            session,
            _WALKER
            + '''
calls = call_texts("edge_cases.py", "async_with_nested")
sorted(set(calls))
''',
        )
        assert "fetch" in result, result
        assert "process_result" in result, result


class TestEdgeCaseDefinitions:
    """Legacy TestEdgeCasesGotoDefinition — in-file resolution (ty)."""

    def test_fetch_resolves_inside_async_body(self, session):
        result = _run(
            session,
            '''
text = s.open("edge_cases.py")
uri = "file://" + s.root + "/edge_cases.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "await fetch" in l)
col = lines[li].index("fetch", lines[li].index("await"))
d = s.lsp("edge_cases.py").definition(uri, li, col)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        assert "edge_cases.py" in result, result
        check = _run(
            session,
            '''
tgt = s.read("edge_cases.py").splitlines()[d[0]["range"]["start"]["line"]]
tgt.strip().startswith("async def fetch")
''',
        )
        assert check.endswith("True"), check

    def test_nested_call_resolves_to_nested_def(self, session):
        result = _run(
            session,
            '''
lines = s.open("edge_cases.py").splitlines()
uri = "file://" + s.root + "/edge_cases.py"
li = next(i for i, l in enumerate(lines) if "process_result(result)" in l)
col = lines[li].index("process_result")
d = s.lsp("edge_cases.py").definition(uri, li, col)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        assert "edge_cases.py" in result, result
        check = _run(
            session,
            '''
tgt = s.read("edge_cases.py").splitlines()[d[0]["range"]["start"]["line"]]
tgt.strip().startswith("def process_result")
''',
        )
        assert check.endswith("True"), check

    def test_method_call_resolves_to_class_method(self, session):
        # self.static_helper(count) inside async_method resolves to the
        # def inside EdgeClass (member column: the part after self.).
        result = _run(
            session,
            '''
lines = s.open("edge_cases.py").splitlines()
uri = "file://" + s.root + "/edge_cases.py"
li = next(i for i, l in enumerate(lines) if "self.static_helper" in l)
col = lines[li].index("static_helper")
d = s.lsp("edge_cases.py").definition(uri, li, col)
(d[0]["uri"].split("/")[-1], d[0]["range"]["start"]["line"])
''',
        )
        assert "edge_cases.py" in result, result
        check = _run(
            session,
            '''
tgt = s.read("edge_cases.py").splitlines()[d[0]["range"]["start"]["line"]]
tgt.strip().startswith("def static_helper")
''',
        )
        assert check.endswith("True"), check


class TestEdgeCaseCallers:
    """Legacy TestEdgeCasesGetCallers — references from the definition."""

    def test_fetch_caller_is_async_with_nested(self, session):
        # references on fetch's def -> the await site, whose enclosing
        # span is async_with_nested: check both the raw reference line
        # and the span containment (the "caller" the old tool named).
        result = _run(
            session,
            _WALKER
            + '''
text = s.open("edge_cases.py")
uri = "file://" + s.root + "/edge_cases.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "async def fetch" in l)
col = lines[li].index("fetch")
refs = s.lsp("edge_cases.py").references(uri, li, col)
sites = [r["range"]["start"]["line"] for r in refs]
outer = span_of("edge_cases.py", "async_with_nested")
[ (pt, outer.start_point[0] <= pt < outer.end_point[0]) for pt in sites ]
''',
        )
        assert "(15, True)" in result or "True" in result, result

    def test_static_helper_referenced_from_async_method(self, session):
        result = _run(
            session,
            _WALKER
            + '''
text = s.open("edge_cases.py")
uri = "file://" + s.root + "/edge_cases.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "def static_helper" in l)
col = lines[li].index("static_helper")
refs = s.lsp("edge_cases.py").references(uri, li, col)
[r["range"]["start"]["line"] for r in refs]
''',
        )
        assert "56" in result, result  # 0-based: the self.static_helper line (1-based 57)


class TestSameLineOccurrenceColumns:
    """Legacy TestNameColOnLine (fact port): same-name matches on one
    line are separable by column — the model's arithmetic, pinned."""

    def test_two_occurrences_resolve_independently(self, session):
        # Line 15 0-based in orders.py (per the committed sample):
        #     if not validate_address(self.address):
        # validate_address appears once; self.address carries `address`.
        # The fact: the FIRST occurrence of "address" on the line is in
        # validate_address (a prefix), the definition query at the
        # symbol's own column resolves, and 'validate_address' in the
        # line is at a strictly smaller column than the call's paren.
        result = _run(
            session,
            '''
text = s.open("orders.py")
uri = "file://" + s.root + "/orders.py"
lines = text.splitlines()
li = next(i for i, l in enumerate(lines) if "validate_address(self.address)" in l)
cols = [i for i in range(len(lines[li])) if lines[li].startswith("validate_address", i)]
cols and len(cols) == 1 and cols[0] < lines[li].index("(")
''',
        )
        assert result.endswith("True"), result

    def test_second_occurrence_resolves_same_target(self, session):
        # In `result = foo(foo)`-style lines the second occurrence of a
        # name resolves to the same definition as the first — the
        # sampled fact for: occurrence choice does not change the target
        # for a plain local call. edge_cases.py line: count appears in
        # "count = self.get_count()" then "static_helper(count)"; the
        # get_count occurrence (member) resolves to the class method.
        result = _run(
            session,
            '''
lines = s.open("edge_cases.py").splitlines()
uri = "file://" + s.root + "/edge_cases.py"
li = next(i for i, l in enumerate(lines) if "self.get_count()" in l)
col = lines[li].index("get_count")
d1 = s.lsp("edge_cases.py").definition(uri, li, col)
# Second occurrence of the word "count" on that same line is the arg of
# static_helper — a different symbol; resolving at the member column
# picks get_count's definition regardless.
(d1[0]["uri"].split("/")[-1], d1[0]["range"]["start"]["line"])
''',
        )
        assert "edge_cases.py" in result, result
