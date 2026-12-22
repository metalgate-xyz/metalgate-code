"""Deterministic tests for the code context REPL machinery.

Covers cell execution semantics, cross-cell persistence, result
truncation, tree-sitter access, language routing, and session
lifecycle — everything that does not need a live language server.

The LSP-dependent retrieval facts (definition/references/hover against
the sample projects) live in test_repl_lsp_integration.py; scenario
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


def _session(tmp_path=None, persistent=True) -> ContextSession:
    session = runner.make_session(str(tmp_path or SAMPLE_PY))
    if persistent:
        session._namespace = {}
    return session


def session_contains(session: ContextSession, name: str) -> bool:
    return name in (session._namespace or {})


class TestRunCellSemantics:
    def test_stdout_captured(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "print('hello')")
        assert "hello" in result

    def test_last_expression_repr(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "1 + 1")
        assert "2" in result

    def test_last_statement_value_none_renders(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "x = 5; x")
        assert "5" in result

    def test_none_last_expression(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "None")
        assert "None" in result

    def test_error_returns_traceback_not_raise(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "1/0")
        assert "ZeroDivisionError" in result
        assert "[cell" in result

    def test_syntax_error_in_result(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "def broken(:")
        assert "SyntaxError" in result

    def test_hostile_repr_survives(self):
        s = _session(persistent=False)
        result = runner.run_cell(
            s,
            "class Evil:\n"
            "    def __repr__(self):\n"
            "        raise RuntimeError('no repr for you')\n"
            "Evil()",
        )
        assert "unrepresentable" in result

    def test_empty_cell(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "   \n  \n")
        assert "no output" in result or "empty" in result

    def test_truncation_marker(self):
        s = _session(persistent=False)
        result = runner.run_cell(s, "print('x' * 100_000)")
        assert len(result) <= 40_000
        assert "truncated" in result


class TestPersistence:
    def test_variables_survive_across_cells(self):
        s = _session()
        runner.run_cell(s, "marker = 'from-cell-one'")
        result = runner.run_cell(s, "marker.upper()")
        assert "FROM-CELL-ONE" in result

    def test_error_preserves_prior_definitions(self):
        s = _session()
        runner.run_cell(s, "keeper = 41")
        runner.run_cell(s, "boom = 1/0")
        result = runner.run_cell(s, "keeper + 1")
        assert "42" in result

    def test_s_not_persisted_as_user_var(self):
        s = _session()
        runner.run_cell(s, "marker_var = 'kept'")
        # The persistent namespace must contain user variables but not
        # the injected session object.
        assert session_contains(s, "marker_var")
        assert not session_contains(s, "s")

    def test_injected_s_visible_inside_cell(self):
        s = _session()
        result = runner.run_cell(s, "type(s).__name__")
        assert "ContextSession" in result

    def test_no_persistent_dict_means_fresh_namespace(self):
        # Sandbox mode passes no _namespace: cells cannot smuggle state.
        s = _session(persistent=False)
        runner.run_cell(s, "ghost = 1")
        result = runner.run_cell(s, "'ghost' in dir()")
        assert "False" in result


class TestSessionRouting:
    def test_lang_python(self):
        s = _session(persistent=False)
        assert s.lang("x/orders.py") == "python"
        assert s.lang("x/types.pyi") == "python"

    def test_lang_go(self):
        s = _session(persistent=False)
        assert s.lang("x/main.go") == "go"

    def test_lang_unsupported_message_lists_languages(self):
        s = _session(persistent=False)
        with pytest.raises(ValueError) as exc:
            s.lang("src/main.rs")
        msg = str(exc.value)
        assert ".rs" in msg
        assert "python" in msg and "go" in msg

    def test_lang_no_extension(self):
        s = _session(persistent=False)
        with pytest.raises(ValueError):
            s.lang("Makefile")

    def test_parse_orders_sample(self):
        s = _session(persistent=False)
        tree = s.parse(str(SAMPLE_PY / "orders.py"))
        fn_types = {
            c.child_by_field_name("name").text.decode()
            for c in tree.root_node.children
            if c.type == "class_definition"
        }
        assert fn_types == {"Order"}

    def test_parse_rejects_unsupported(self):
        s = _session(persistent=False)
        rust = SAMPLE_PY.parent / "go" / "simple" / "pyproject.toml"
        with pytest.raises(ValueError):
            s.parse(str(rust))

    def test_dump_generic_shape(self):
        s = _session(persistent=False)
        tree = s.parse(str(SAMPLE_PY / "utils.py"))
        dumped = s.dump(tree.root_node)
        assert dumped["type"] == "module"
        # utils.py: docstring expression first, then the function def.
        types = [c["type"] for c in dumped["children"]]
        assert "function_definition" in types
        fn = next(c for c in dumped["children"] if c["type"] == "function_definition")
        assert "format_currency" in fn["text"]
        assert fn["start_point"] == [3, 0]

    def test_dump_truncates_depth_and_text(self):
        s = _session(persistent=False)
        tree = s.parse(str(SAMPLE_PY / "orders.py"))
        # depth 0 has children; their children (depth 1) must collapse.
        dumped = s.dump(tree.root_node, max_depth=0, max_text=5)
        assert dumped["children"] == "…"
        assert len(dumped["text"]) <= 6

    def test_read_resolves_relative_to_root(self):
        s = _session(persistent=False)
        text = s.read("utils.py")
        assert "format_currency" in text

    def test_open_returns_text(self):
        # No live server in this suite; open() boots one, so use the
        # integration suite for it. Here only check the error path of
        # language resolution inside open via a fake suffix.
        s = _session(persistent=False)
        with pytest.raises(ValueError):
            s.open("Cargo.toml")

    def test_set_root_reboots(self):
        s = _session(persistent=False)
        s.set_root(str(SAMPLE_PY.parent))
        assert s.root == str(SAMPLE_PY.parent)

    def test_set_root_reboot_is_refresh(self):
        s = _session(persistent=False)
        result = s.set_root(s.root)
        assert result["previous"] == s.root
        assert result["root"] == s.root

    def test_info_documents_surface(self):
        s = _session(persistent=False)
        info = s.info()
        for needle in ("s.parse", "s.dump", "s.open", "s.lsp", "workspace_symbol"):
            assert needle in info, needle


class TestRegistry:
    def test_python_and_go_registered(self):
        assert set(LANGUAGES) == {"python", "go"}

    def test_spec_for_file_routing(self):
        assert spec_for_file("a.py").name == "python"
        assert spec_for_file("a.pyi").name == "python"
        assert spec_for_file("a.go").name == "go"
        assert spec_for_file("a.rs") is None
        assert spec_for_file("Makefile") is None

    def test_spec_for_language_error_lists_all(self):
        with pytest.raises(ValueError) as exc:
            spec_for_language("rust")
        assert "go" in str(exc.value) and "python" in str(exc.value)

    def test_grammar_round_trip(self):
        s = _session(persistent=False)
        lang = s.grammar("python")
        assert lang is not None

    def test_grammar_unknown_language(self):
        s = _session(persistent=False)
        with pytest.raises(ValueError):
            s.grammar("rust")


class TestLifecycle:
    def test_stop_is_idempotent(self):
        s = _session(persistent=False)
        s.stop()
        s.stop()  # must not raise

    def test_stop_without_started_lsp(self):
        s = _session(persistent=False)
        s.stop()  # no servers ever started; plain no-op
        assert s._lsp_clients == {}
