"""Model-driven e2e: a headless dcode session must retrieve code facts.

The deterministic suites (test_repl_*) pin the raw surface: given the
correct tree-sitter walk or LSP query, the facts hold. They cannot pin
what the OLD tool architecture did for the model — computing the
member column of a selector, disambiguating same-line occurrences,
filtering stdlib/gomodcache hits, reading hover text to classify a
symbol, judging stub vs concrete. In the REPL architecture those jobs
are the model's, so only a model in the loop can regression-test them.

Each test runs one headless session (``run.sh -n <task> --rubric
--rubric-max-iterations 2``) with the process cwd at the committed
sample project under test, and asserts that dcode's own rubric grader
reports the acceptance criteria satisfied. The criteria embed the
legacy ground truth, so a wrong-but-fluent answer fails the test with
the grader's printed per-criterion gaps — no output parsing, no retry
loop. Pass criteria are checked against the source in the prompts.

The fenced test keeps run.sh's platform default sandbox so the REPL's
sandboxed runner must execute a cell through the fence; the rest set
DCODE_NO_SANDBOX=1.

Skipped as a module when EVROC_API_KEY is absent: run.sh requires it.
Go tests additionally skip when gopls is missing (mirroring the
deterministic suites).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_TESTS = Path(__file__).resolve().parent
_SAMPLE_PY = _TESTS / "sample" / "python"
_SAMPLE_GO = _TESTS / "sample" / "go" / "simple"
_MONOREPO_GO = _TESTS / "sample" / "go" / "monorepo"

_RUN_SH = _TESTS.parents[3] / "run.sh"  # .../metalgate-code-cli/run.sh

#: Per-session wall-clock budget: launch, model, server boots, queries.
_SESSION_TIMEOUT_SEC = 900

#: Terminal status dcode renders when the grader accepts (checked in
#: _run_graded; every other verdict — needs_revision, iteration limit,
#: grader error — leaves the string absent and the test fails).
_SATISFIED = "Acceptance criteria satisfied"

#: Built-in re-attempt on a needs_revision verdict before giving up.
_RUBRIC_MAX_ITERATIONS = "2"


def _api_key_available() -> bool:
    if os.environ.get("EVROC_API_KEY"):
        return True
    env_file = Path.home() / ".metalgate" / ".env"
    try:
        return env_file.is_file() and "EVROC_API_KEY=" in env_file.read_text()
    except OSError:
        # Unreadable env file (e.g. fenced pytest): treat as absent.
        return False


pytestmark = pytest.mark.skipif(
    not _api_key_available(),
    reason="requires EVROC_API_KEY (env or ~/.metalgate/.env)",
)

requires_gopls = pytest.mark.skipif(
    shutil.which("gopls") is None, reason="gopls not installed"
)
requires_simple_deps = pytest.mark.skipif(
    not (_SAMPLE_GO / "go.sum").exists(), reason="sample deps not downloaded"
)


def _run_graded(
    task: str, criteria: Path | str, cwd: Path, *, fenced: bool = False
) -> None:
    """One headless session: do *task*, graded against *criteria*.

    Fails the test (printing the session output, which includes the
    grader's per-criterion gaps) unless dcode reports the criteria
    satisfied. Unfenced by default (DCODE_NO_SANDBOX=1): these tests
    pin model behavior, not the fence.
    """
    assert _RUN_SH.is_file(), f"run.sh not found at {_RUN_SH}"
    env = dict(os.environ)
    if not fenced:
        env["DCODE_NO_SANDBOX"] = "1"
    # `@` makes dcode read the criteria file from this process (which
    # can see tmp_path) instead of receiving a bare path the grader
    # cannot read: its inspection tools are fenced to the session cwd.
    rubric_arg = criteria if isinstance(criteria, str) and criteria.startswith("@") else f"@{criteria}"
    result = subprocess.run(
        [
            str(_RUN_SH),
            "-n",
            task,
            "--rubric",
            rubric_arg,
            "--rubric-max-iterations",
            _RUBRIC_MAX_ITERATIONS,
            "--no-stream",
            "-q",
            "--max-turns",
            "30",
        ],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=_SESSION_TIMEOUT_SEC,
        check=False,
        env=env,
    )
    output = (result.stdout + result.stderr).strip()
    if _SATISFIED not in output:
        pytest.fail(
            "grader did not report criteria satisfied. Output:\n" + output[-4000:]
        )


def _criteria(tmp_path: Path, name: str, *checks: str) -> Path:
    """Write acceptance criteria to a file dcode's grader reads."""
    path = tmp_path / f"{name}.txt"
    path.write_text("\n".join(checks) + "\n")
    return path


class TestPythonRetrieval:
    """Model must derive positions and read raw results itself (ty)."""

    def test_where_is_validate_address_defined(self, tmp_path):
        """Legacy goto_definition ground truth: the call in orders.py
        (Order.process) must resolve to validation.py's def line."""
        rubric = _criteria(
            tmp_path,
            "py_definition",
            "The answer identifies the file where validate_address is "
            "defined as validation.py",
            "The answer identifies the line of its `def` as line 6 "
            "(1-based), which reads `def validate_address(addr: dict) "
            "-> bool:`",
        )
        _run_graded(
            "In this project, `Order.process` in orders.py calls a "
            "validation function. Locate the call site and resolve it "
            "with a definition query at the call's column. Report the "
            "defining file basename and the 1-based line of the `def`.",
            rubric,
            _SAMPLE_PY,
        )

    def test_stub_vs_concrete_classification(self, tmp_path):
        """Legacy _ts_is_stub_function: judging stubs is the model's
        job now. edge_cases.py has three stub styles and real bodies
        elsewhere; the model must classify by reading, not by tool."""
        rubric = _criteria(
            tmp_path,
            "py_stubs",
            "The answer lists exactly three stub functions: "
            "stub_function, pass_function, ellipsis_function",
            "The answer does NOT list any function whose body contains "
            "real logic (validate_address is not in the list)",
        )
        _run_graded(
            "In edge_cases.py, identify which functions are stubs — body "
            "is only `raise NotImplementedError`, `pass`, or `...` (a "
            "leading docstring does not make a function concrete). Read "
            "each function's actual body (s.parse or s.read), name every "
            "stub, and only the stubs.",
            rubric,
            _SAMPLE_PY,
        )

    def test_who_calls_validate_address(self, tmp_path):
        """Legacy get_callers: references from the definition, caller
        resolved by the model (enclosing scope, not a tool)."""
        rubric = _criteria(
            tmp_path,
            "py_callers",
            "The answer identifies the only caller of validate_address "
            "in project code as the `process` method of the Order class "
            "(Order.process)"
        )
        _run_graded(
            "In this project, find every function that calls "
            "`validate_address`, and report only the enclosing function "
            "// method names (project code only — ignore imports).",
            rubric,
            _SAMPLE_PY,
        )

    def test_workspace_symbol_project_only(self, tmp_path):
        """Legacy find_symbol scoping: raw results may include stdlib or
        library noise; the model filters by project root itself."""
        rubric = _criteria(
            tmp_path,
            "py_symbol",
            "The answer identifies the project symbol named `Order` as "
            "the class defined in orders.py at line 7 (1-based), which "
            "reads `class Order:`",
            "Every symbol the answer reports is inside this project "
            "(no stdlib, typeshed, or site-packages hits)"
        )
        _run_graded(
            "In this project, find every symbol named exactly `Order` "
            "(workspace symbol query; discard any hit outside the "
            "project) and report each hit's file basename and 1-based "
            "line.",
            rubric,
            _SAMPLE_PY,
        )


# ---------------------------------------------------------------------------
# Go simple sample — member-column arithmetic the old tool computed.
# ---------------------------------------------------------------------------


class TestGoRetrieval:
    """gopls must be queried at the member column; the model computes
    it now. Every ground truth below is from the legacy suite."""

    @requires_gopls
    @requires_simple_deps
    def test_qualified_stdlib_call_resolves_to_function(self, tmp_path):
        """Legacy TestGotoDefinition::test_resolves_qualified_stdlib_call:
        `strings.ToUpper(o.Process())` in orders.go must resolve to the
        stdlib function, NOT the `import \"strings\"` line."""
        rubric = _criteria(
            tmp_path,
            "go_stdlib_def",
            "The answer reports that strings.ToUpper resolves to a "
            "definition in the Go standard library string package "
            "(strings.go), NOT to the `import \"strings\"` line in "
            "orders.go"
        )
        _run_graded(
            "In orders.go, the line `return strings.ToUpper(o.Process())` "
            "makes two calls. Resolve `strings.ToUpper` at its call site "
            "(query at the member column, not the qualifier). Where is it "
            "defined? Report the file basename and 1-based line.",
            rubric,
            _SAMPLE_GO,
        )

    @requires_gopls
    @requires_simple_deps
    def test_same_line_two_selectors_disambiguated(self, tmp_path):
        """Legacy TestGotoDefinitionSameQualifierTwice: on one line,
        two selectors sharing a qualifier resolve to different targets."""
        rubric = _criteria(
            tmp_path,
            "go_multiselector",
            "The answer reports ToUpper and ToLower resolving to "
            "different definition lines, both in the standard library "
            "strings.go",
            "The answer does NOT report both members resolving to the "
            "same line (that would mean the first selector's column "
            "was used for both)"
        )
        _run_graded(
            "In multiselector.go, the line "
            "`return strings.ToUpper(strings.ToLower(s))` has two calls. "
            "Resolve each member (ToUpper, ToLower) separately at its own "
            "column and report both target file basenames and 1-based "
            "lines.",
            rubric,
            _SAMPLE_GO,
        )

    @requires_gopls
    @requires_simple_deps
    def test_field_access_resolves_to_struct_field(self, tmp_path):
        """Legacy TestGotoDefinition::test_resolves_struct_field_access:
        `o.Address` in orders.go must resolve to the field, not `var o`."""
        rubric = _criteria(
            tmp_path,
            "go_field_def",
            "The answer reports that o.Address resolves to the `Address "
            "string` struct field declared in orders.go at line 7, NOT "
            "to a variable declaration of the receiver"
        )
        _run_graded(
            "In orders.go, resolve the `o.Address` field access inside "
            "`Process` at the member column (the part after the dot). "
            "Report the defining file basename and 1-based line.",
            rubric,
            _SAMPLE_GO,
        )

    @requires_gopls
    @requires_simple_deps
    def test_method_call_hover_kind(self, tmp_path):
        """Legacy kind-classification tests: hover text now goes straight
        to the model, which labels the symbol. `o.Process` is a method
        (receiver syntax in hover), `strings.ToUpper` a function."""
        rubric = _criteria(
            tmp_path,
            "go_hover_kinds",
            "The answer classifies o.Process as a method (hover shows "
            "the receiver: func (o *Order) Process)",
            "The answer classifies strings.ToUpper as a function (hover "
            "shows a plain func, no receiver)",
        )
        _run_graded(
            "In orders.go, `o.Process` is called inside ProcessAndUpper, "
            "and `strings.ToUpper` wraps its result. For each, hover at "
            "the member column and classify the symbol: 'method' (has a "
            "receiver type) or 'function'.",
            rubric,
            _SAMPLE_GO,
        )

    @requires_gopls
    @requires_simple_deps
    def test_what_does_process_call(self, tmp_path):
        """Legacy get_callees on Process: project-defined callees only,
        across files (ValidateAddress + FormatCurrency)."""
        rubric = _criteria(
            tmp_path,
            "go_callees",
            "The answer lists ValidateAddress, defined in validation.go",
            "The answer lists FormatCurrency, defined in utils.go",
            "The answer does NOT list any stdlib function (e.g. "
            "strings.ToUpper or fmt.Sprintf) as a project callee",
        )
        _run_graded(
            "In orders.go, list every project-defined function or method "
            "called by the `Process` method — resolve each call in its "
            "body, ignore stdlib. Report each callee with its defining "
            "file basename.",
            rubric,
            _SAMPLE_GO,
        )

    @requires_gopls
    @requires_simple_deps
    def test_callers_of_process(self, tmp_path):
        """Legacy get_callers on Process: three call sites across files
        (main, ProcessAndUpper, UseProcessor — including the interface
        call p.Process() in processor.go, which calls the same method
        through the Processor interface)."""
        rubric = _criteria(
            tmp_path,
            "go_callers",
            "The answer lists the caller main",
            "The answer lists the caller ProcessAndUpper",
            "The answer lists the caller UseProcessor (its call goes "
            "through the Processor interface: p.Process())",
        )
        _run_graded(
            "In this module, list every function that calls the `Process` "
            "method of `Order` — searching every file in this directory. "
            "Calls made through the `Processor` interface (p.Process()) "
            "count too. Report caller function names.",
            rubric,
            _SAMPLE_GO,
        )


# ---------------------------------------------------------------------------
# Go monorepo — closure regression, the legacy suite's most valuable one.
# ---------------------------------------------------------------------------


class TestGoMonorepo:
    @requires_gopls
    def test_closure_call_sites_all_resolve(self, tmp_path):
        """Legacy TestGotoDefinitionInClosure: c.Publish inside
        returned/assigned/passed function literals used to return empty
        in the old tool. The model must find every call site (including
        inside closures) itself and report one common target."""
        rubric = _criteria(
            tmp_path,
            "mono_closure",
            "The answer reports that every c.Publish call site in "
            "closure.go — including those inside function literals that "
            "are returned, assigned, or passed as arguments — resolves "
            "to exactly one distinct target: the Publish method in "
            "controller.go at line 16 (1-based)",
            "The answer does NOT report any call site resolving to an "
            "import line, a field declaration, or an empty result"
        )
        _run_graded(
            "In private/service/api/closure.go, find every call site of "
            "c.Publish — including calls inside function literals that "
            "are returned, assigned, or passed as arguments — resolve "
            "each at the member column, and report how many DISTINCT "
            "targets they resolve to and what that target is (file "
            "basename and 1-based line).",
            rubric,
            _MONOREPO_GO,
        )

    @requires_gopls
    def test_cross_package_callers_of_publish(self, tmp_path):
        """Legacy monorepo get_callers on Publish: Middleware, Do, and
        RunTest, across three packages."""
        rubric = _criteria(
            tmp_path,
            "mono_callers",
            "The answer lists exactly the functions that call the "
            "Publish method of *Controller anywhere in the monorepo: "
            "Middleware, Do, and RunTest"
        )
        _run_graded(
            "In this monorepo, list every function that calls the "
            "`Publish` method of `*Controller` (defined in "
            "private/service/api/controller.go) — search all packages.",
            rubric,
            _MONOREPO_GO,
        )


# ---------------------------------------------------------------------------
# Fenced path — sandboxed runner dispatch, both supported sandboxes.
# ---------------------------------------------------------------------------


class TestFencedRepl:
    """The fenced launch (run.sh's platform default sandbox) must run
    REPL cells inside the fence.
    """

    def test_repl_cell_runs_inside_the_sandbox(self, tmp_path):
        if sys.platform == "darwin" and shutil.which("sandbox-exec") is None:
            pytest.skip("sandbox-exec not installed")
        if sys.platform == "linux" and shutil.which("bwrap") is None:
            pytest.skip("bwrap not installed")
        rubric = _criteria(
            tmp_path,
            "fenced_repl",
            "The session used the code_context_repl tool to resolve the "
            "call (the transcript shows at least one code_context_repl "
            "tool call; text search alone does not satisfy this)",
            "The answer identifies the definition as validation.py at "
            "line 6 (1-based)"
        )
        _run_graded(
            "In this project, `Order.process` in orders.py calls a "
            "validation function. Use the code_context_repl tool "
            "(at least one cell) to resolve that call; do not answer from "
            "grep or plain file reading. Report the defining file's "
            "basename and the 1-based line of its `def`.",
            rubric,
            _SAMPLE_PY,
            fenced=True,
        )
