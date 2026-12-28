"""Deterministic tests for the code context REPL machinery.

Covers cell execution semantics, cell isolation, tree-sitter access,
language routing, and session lifecycle — everything that does not need
a live language server.

The LSP-dependent retrieval facts (definition/references/hover against
the sample projects) live in test_lsp.py; scenario
evals with a model in the loop live outside pytest.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extension"))

import runner
from session import ContextSession
from ts_registry import LANGUAGES, spec_for_file, spec_for_language

SAMPLE_PY = Path(__file__).parent / "sample" / "python"


def _session(tmp_path=None) -> ContextSession:
    return runner.make_session(str(tmp_path or SAMPLE_PY))


def test_stdout_captured():
    s = _session()
    result = runner.run_cell(s, "print('hello')")
    assert "hello" in result

def test_last_expression_repr():
    s = _session()
    result = runner.run_cell(s, "1 + 1")
    assert "2" in result

def test_last_statement_value_none_renders():
    s = _session()
    result = runner.run_cell(s, "x = 5; x")
    assert "5" in result

def test_none_last_expression():
    s = _session()
    result = runner.run_cell(s, "None")
    assert "None" in result

def test_error_returns_traceback_not_raise():
    s = _session()
    result = runner.run_cell(s, "1/0")
    assert "ZeroDivisionError" in result
    assert "[cell" in result

def test_syntax_error_in_result():
    s = _session()
    result = runner.run_cell(s, "def broken(:")
    assert "SyntaxError" in result

def test_hostile_repr_survives():
    s = _session()
    result = runner.run_cell(
        s,
        "class Evil:\n"
        "    def __repr__(self):\n"
        "        raise RuntimeError('no repr for you')\n"
        "Evil()",
    )
    assert "unrepresentable" in result

def test_empty_cell():
    s = _session()
    result = runner.run_cell(s, "   \n  \n")
    assert "no output" in result or "empty" in result

def test_large_output_passes_through():
    s = _session()
    result = runner.run_cell(s, "print('x' * 100_000)")
    assert result.count("x") == 100_000


def test_variables_do_not_survive_across_cells():
    s = _session()
    runner.run_cell(s, "marker = 'from-cell-one'")
    result = runner.run_cell(s, "'marker' in dir()")
    assert "False" in result

def test_injection_s_visible_inside_cell():
    s = _session()
    result = runner.run_cell(s, "type(s).__name__")
    assert "ContextSession" in result

def test_s_not_persisted_as_user_var():
    s = _session()
    runner.run_cell(s, "marker_var = 'kept'")
    result = runner.run_cell(s, "'marker_var' in dir()")
    assert "False" in result



def test_lang_python():
    s = _session()
    assert s.lang("x/orders.py") == "python"
    assert s.lang("x/types.pyi") == "python"

def test_lang_go():
    s = _session()
    assert s.lang("x/main.go") == "go"

def test_lang_unsupported_message_lists_languages():
    s = _session()
    with pytest.raises(ValueError) as exc:
        s.lang("src/main.rs")
    msg = str(exc.value)
    assert ".rs" in msg
    assert "python" in msg and "go" in msg

def test_lang_no_extension():
    s = _session()
    with pytest.raises(ValueError):
        s.lang("Makefile")

def test_parse_orders_sample():
    s = _session()
    tree = s.parse(str(SAMPLE_PY / "orders.py"))
    fn_types = {
        c.child_by_field_name("name").text.decode()
        for c in tree.root_node.children
        if c.type == "class_definition"
    }
    assert fn_types == {"Order"}

def test_parse_rejects_unsupported():
    s = _session()
    rust = SAMPLE_PY.parent / "go" / "simple" / "pyproject.toml"
    with pytest.raises(ValueError):
        s.parse(str(rust))

def test_dump_accepts_tree():
    # s.parse returns a tree-sitter Tree, so models pass the whole
    # tree to dump; it must render the root node, not crash.
    s = _session()
    tree = s.parse(str(SAMPLE_PY / "utils.py"))
    dumped = s.dump(tree)
    assert dumped["type"] == "module"

def test_dump_generic_shape():
    s = _session()
    tree = s.parse(str(SAMPLE_PY / "utils.py"))
    dumped = s.dump(tree.root_node)
    assert dumped["type"] == "module"
    # utils.py: docstring expression first, then the function def.
    types = [c["type"] for c in dumped["children"]]
    assert "function_definition" in types
    fn = next(c for c in dumped["children"] if c["type"] == "function_definition")
    assert "format_currency" in fn["text"]
    assert fn["start_point"] == [3, 0]

def test_dump_truncates_depth_and_text():
    s = _session()
    tree = s.parse(str(SAMPLE_PY / "orders.py"))
    # depth 0 has children; their children (depth 1) must collapse.
    dumped = s.dump(tree.root_node, max_depth=0, max_text=5)
    assert dumped["children"] == "…"
    assert len(dumped["text"]) <= 6

def test_read_resolves_relative_to_root():
    s = _session()
    text = s.read("utils.py")
    assert "format_currency" in text

def test_open_returns_text():
    # No live server in this suite; open() boots one, so use the
    # integration suite for it. Here only check the error path of
    # language resolution inside open via a fake suffix.
    s = _session()
    with pytest.raises(ValueError):
        s.open("Cargo.toml")

def test_set_root_reboots():
    s = _session()
    s.set_root(str(SAMPLE_PY.parent))
    assert s.root == str(SAMPLE_PY.parent)

def test_set_root_reboot_is_refresh():
    s = _session()
    result = s.set_root(s.root)
    assert result["previous"] == s.root
    assert result["root"] == s.root

def test_info_documents_surface():
    s = _session()
    info = s.info()
    for needle in ("s.parse", "s.dump", "s.open", "s.lsp", "workspace_symbol"):
        assert needle in info, needle



def test_python_and_go_registered():
    assert set(LANGUAGES) == {"python", "go"}

def test_spec_for_file_routing():
    assert spec_for_file("a.py").name == "python"
    assert spec_for_file("a.pyi").name == "python"
    assert spec_for_file("a.go").name == "go"
    assert spec_for_file("a.rs") is None
    assert spec_for_file("Makefile") is None

def test_spec_for_language_error_lists_all():
    with pytest.raises(ValueError) as exc:
        spec_for_language("rust")
    assert "go" in str(exc.value) and "python" in str(exc.value)

def test_grammar_round_trip():
    s = _session()
    lang = s.grammar("python")
    assert lang is not None

def test_grammar_unknown_language():
    s = _session()
    with pytest.raises(ValueError):
        s.grammar("rust")



def test_stop_is_idempotent():
    s = _session()
    s.stop()
    s.stop()  # must not raise

def test_stop_without_started_lsp():
    s = _session()
    s.stop()  # no servers ever started; plain no-op
    assert s._lsp_clients == {}
