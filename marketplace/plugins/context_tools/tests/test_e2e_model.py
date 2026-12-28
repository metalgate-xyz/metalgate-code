"""Model-driven e2e: a headless dcode session must retrieve code facts.

The deterministic suites (test_*.py) pin the raw surface: given the
correct tree-sitter walk or LSP query, the facts hold. They cannot pin
what the model must do itself — computing the member column of a
selector, disambiguating same-line occurrences, filtering stdlib/
gomodcache hits, reading hover text to classify a symbol, judging stub
vs concrete. Those jobs can only be regression-tested with a model in
the loop.

Each test runs one headless session (``run.sh -n <task> --rubric
--rubric-max-iterations 2``) with the process cwd at a throwaway copy
of the committed sample project under test, and passes only when two
things hold: dcode's own rubric grader reports the acceptance criteria
satisfied, and the session output shows the model called the
code_context_repl tool at least once. The criteria embed ground truth
taken from the committed sample source, so a wrong-but-fluent answer
fails the test with the grader's printed per-criterion gaps — no
answer-parsing, no retry loop.
Prompts state only the question, never the tool: these tests exist to
measure whether the model chooses to reach the REPL instead of grepping
the source. The criteria are for the grader only; the prompt never sees
them, so the tool-use criterion does not name the tool to the model.
The copy keeps session residue (gopls/ty logs, the dcode profile
directory) out of the committed samples.

All sessions run through run.sh's default sandbox (seatbelt on macOS,
bubblewrap on Linux).

Skipped as a module when EVROC_API_KEY is absent: run.sh requires it.
Go tests additionally skip when gopls is missing (mirroring the
deterministic suites).
"""

from __future__ import annotations

import os
import shutil
import subprocess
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

#: Grader-only criterion appended to every rubric by _criteria. The
#: model never sees the criteria, so this does not steer it toward the
#: tool. `_coerce_text` in deepagents_code renders a tool call in the
#: grader's transcript as <tool_call name='code_context_repl' .../>, so
#: the criterion names that marker rather than a vague "used the tool".
_TOOL_USE_CHECK = (
    "The grader's transcript contains at least one "
    "<tool_call name='code_context_repl' entry"
)


def _api_key_available() -> bool:
    if os.environ.get("EVROC_API_KEY"):
        return True
    env_file = Path.home() / ".metalgate" / ".env"
    try:
        return env_file.is_file() and "EVROC_API_KEY=" in env_file.read_text()
    except OSError:
        # Unreadable env file (e.g. pytest under a sandbox): treat as absent.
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
    task: str, criteria: Path | str, sample: Path, tmp_path: Path,
) -> None:
    """One headless session: do *task*, graded against *criteria*.

    Fails the test (printing the session output, which includes the
    grader's per-criterion gaps) unless dcode reports the criteria
    satisfied and the output shows the code_context_repl tool was
    called. The session runs with the committed sample *sample*
    copied to *tmp_path* so repo-local session residue stays out of the
    sample. Sandboxed via run.sh's default sandbox.
    """
    assert _RUN_SH.is_file(), f"run.sh not found at {_RUN_SH}"
    project = tmp_path / "project"
    shutil.copytree(sample, project, ignore=shutil.ignore_patterns(".metalgate"))
    env = dict(os.environ)
    # `@` makes dcode read the criteria file from this process (which
    # can see tmp_path) instead of receiving a bare path the grader
    # cannot read: its inspection tools are confined to the session cwd.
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
            "--max-turns",
            "30",
        ],
        cwd=str(project),
        capture_output=True,
        text=True,
        timeout=_SESSION_TIMEOUT_SEC,
        check=False,
        env=env,
    )
    output = (result.stdout + result.stderr).strip()
    if "Calling tool: code_context_repl" not in output:
        pytest.fail(
            "session output shows no code_context_repl tool call. "
            "Output:\n" + output[-4000:]
        )
    if _SATISFIED not in output:
        pytest.fail(
            "grader did not report criteria satisfied. Output:\n" + output[-4000:]
        )


def _criteria(tmp_path: Path, name: str, *checks: str) -> Path:
    """Write acceptance criteria to a file passed with ``--rubric @``.

    One tool-use criterion is appended to every rubric; the rest are the
    per-fact ground truth. Criteria never reach the model.
    """
    path = tmp_path / f"{name}.txt"
    path.write_text("\n".join((*checks, _TOOL_USE_CHECK)) + "\n")
    return path


# Model must derive positions and read raw results itself (ty).
def test_where_is_validate_address_defined(tmp_path):
    """Ground truth: the call in orders.py (Order.process) must
    resolve to validation.py's def line."""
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
        "validation function. Locate the call site and resolve it. "
        "Report the defining file basename and the 1-based line of "
        "the `def`.",
        rubric,
        _SAMPLE_PY,
        tmp_path,
    )

def test_stub_vs_concrete_classification(tmp_path):
    """Stubs versus real bodies is the model's call to make:
        edge_cases.py has three stub styles and real bodies
    elsewhere, and the expected answer is the three stub names."""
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
        "each function's implementation to decide. Name every stub, "
        "and only the stubs.",
        rubric,
        _SAMPLE_PY,
        tmp_path,
    )

def test_who_calls_validate_address(tmp_path):
    """References from the definition: the sole caller of
    validate_address is Order.process."""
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
        tmp_path,
    )

def test_workspace_symbol_project_only(tmp_path):
    """The workspace-symbol query returns hits from outside the
        project; the expected answer reports only the project's `Order`
    class in orders.py."""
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
        "(ignore any hit outside the project) and report each hit's "
        "file basename and 1-based line.",
        rubric,
        _SAMPLE_PY,
        tmp_path,
    )



# ---------------------------------------------------------------------------
# Go simple sample — member-column arithmetic resolved at the call site.
# ---------------------------------------------------------------------------


# gopls must be queried at the member column; the model computes
# it at each call site. Ground truth below is checked against the
# committed sample.
@requires_gopls
@requires_simple_deps
def test_qualified_stdlib_call_resolves_to_function(tmp_path):
    """`strings.ToUpper(o.Process())` in orders.go must resolve
    to the stdlib function, NOT the `import \"strings\"` line."""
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
        "makes two calls. Resolve `strings.ToUpper` at its call site. "
        "Where is it defined? Report the file basename and 1-based line.",
        rubric,
        _SAMPLE_GO,
        tmp_path,
    )

@requires_gopls
@requires_simple_deps
def test_same_line_two_selectors_disambiguated(tmp_path):
    """On one line, two selectors sharing a qualifier resolve to
    different targets."""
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
        "Resolve each call (ToUpper, ToLower) separately and report "
        "both target file basenames and 1-based lines.",
        rubric,
        _SAMPLE_GO,
        tmp_path,
    )

@requires_gopls
@requires_simple_deps
def test_field_access_resolves_to_struct_field(tmp_path):
    """`o.Address` in orders.go must resolve to the field, not
    `var o`."""
    rubric = _criteria(
        tmp_path,
        "go_field_def",
        "The answer reports that o.Address resolves to the `Address "
        "string` struct field declared in orders.go at line 7, NOT "
        "to a variable declaration of the receiver"
    )
    _run_graded(
        "In orders.go, resolve the `o.Address` field access inside "
        "`Process`. Report the defining file basename and 1-based line.",
        rubric,
        _SAMPLE_GO,
        tmp_path,
    )

@requires_gopls
@requires_simple_deps
def test_method_call_hover_kind(tmp_path):
    """Hover text distinguishes the kinds: `o.Process` is a method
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
        "and `strings.ToUpper` wraps its result. For each, classify "
        "the symbol: 'method' (has a receiver type) or 'function'.",
        rubric,
        _SAMPLE_GO,
        tmp_path,
    )

@requires_gopls
@requires_simple_deps
def test_what_does_process_call(tmp_path):
    """Called functions of Process that live in this project:
    ValidateAddress + FormatCurrency."""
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
        tmp_path,
    )

@requires_gopls
@requires_simple_deps
def test_callers_of_process(tmp_path):
    """Three call sites across files: main, ProcessAndUpper,
        UseProcessor — including the interface call p.Process() in
        processor.go, which calls the same method through the Processor
    interface."""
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
        tmp_path,
    )



# ---------------------------------------------------------------------------
# Go monorepo — closure call sites inside function literals.
# ---------------------------------------------------------------------------


@requires_gopls
def test_closure_call_sites_all_resolve(tmp_path):
    """`c.Publish` inside returned, assigned, and passed function
        literals resolves to one target: the Publish method in
    controller.go."""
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
        "and report how many DISTINCT targets they resolve to and "
        "what that target is (file basename and 1-based line).",
        rubric,
        _MONOREPO_GO,
        tmp_path,
    )

@requires_gopls
def test_cross_package_callers_of_publish(tmp_path):
    """Every function whose body calls Publish counts, including
        the closure call sites: Middleware, Do, RunTest, and the five
    enclosing functions in closure.go."""
    rubric = _criteria(
        tmp_path,
        "mono_callers",
        "The answer lists exactly the functions whose bodies call "
        "the Publish method of *Controller anywhere in the monorepo: "
        "Middleware, Do, RunTest, ClosureReturned, ClosureAssigned, "
        "ClosurePassed, ClosureImmediateInvoke, and DirectCall"
    )
    _run_graded(
        "In this monorepo, list every function that calls the "
        "`Publish` method of `*Controller` (defined in "
        "private/service/api/controller.go) — search all packages.",
        rubric,
        _MONOREPO_GO,
        tmp_path,
    )
