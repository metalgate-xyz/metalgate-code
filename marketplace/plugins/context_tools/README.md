# Context Tools

One tool, `code_context_repl(code)`: a Python REPL that exposes
tree-sitter and the language servers (ty for Python, gopls for Go) as-is.
The model parses files, reads/walks AST nodes, and issues raw LSP requests
(definition, references, hover, workspace/symbol) through a pre-bound
session object `s`. No wrapped tools, no per-language interpretation:
filtering stdlib noise, parsing hover text, deduplicating stubs — the
model's call, done by reading raw results.

## The `s` object

- `s.parse(file)` — tree-sitter tree for any registered language (0-based points)
- `s.dump(node)` — generic node → dict rendering (type, text, points, children)
- `s.open(file)` — read + idempotent `did_open` (servers reject reopens)
- `s.lsp(file_or_lang)` — started LSP client; raw requests, 0-based positions
- `s.read(file)`, `s.set_root(path)`, `s.info()` — file text, server retarget, docs

`print(s.info())` returns the full API and recipes (callers of a
symbol, cross-file definitions, project-wide symbol search).

## Security model

Identical to the built-in `execute` tool, by the same mechanism it uses:

- **No sandbox configured**: cells run in-process in the dcode server,
  without sandboxing — exactly what `execute` on a local-shell launch does.
- **Sandbox configured** (seatbelt, bubblewrap, remote providers): every
  cell runs through the session's own sandbox backend (reconnected by the
  sandbox id passed to the server process), inside the same kernel sandbox
  and scrubbed environment as `execute`. The runner modules and the cell
  source are carried in the command line that `execute()` runs — nothing
  for the REPL is written into the project or uploaded as files.
  There is no unsandboxed fallback in sandbox mode — a failed reconnect
  fails the cell.

Every cell is isolated. Under a local sandbox each cell is a fresh
process there; without one, the local cell runs against a fresh session
inside the dcode server. Python variables and language servers do not
survive the call, and ty/gopls boot per cell that needs LSP. Batch
related queries into one cell; tree-sitter-only cells pay nothing.

## Adding a language

One entry in `extension/ts_registry.py` (name, LSP languageId, file
suffixes, tree-sitter grammar package, server launcher). No per-language
code — the REPL surface is generic.

## Prerequisites

- Python: `ty` (auto-installed into the running venv on first use if absent)
- Go: `gopls` on PATH; the module graph resolved (`go mod download`)
  before the first query — gopls needs it to index the workspace.
  Per-file queries returning empty while `workspace/symbol` still works
  means the target module is outside gopls' view (nearest `go.work`);
  fix the `go.work` `use` block, then `s.set_root(<same root>)` to
  reboot gopls and rebuild the view.

## Tests

- `tests/test_engine.py` — cell semantics, isolation, dump,
  language routing, lifecycle (deterministic, no servers).
- `tests/test_lsp.py` + the sample suites (python, go
  simple, monorepo, closure, callees/callers walks) — retrieval ground
  truth (definitions, references, hover, symbols) against the committed
  samples, through the raw surface with live servers.
- `tests/test_tool_registration.py` — registration and execution-mode
  selection (local in-process vs sandboxed dispatch, and the error
  contract: a cell exception is ordinary output, a runner failure is an
  error message).
- `tests/test_e2e_model.py` — live-model tests of tool effectiveness:
  headless dcode sessions get a retrieval question and no hint of which
  tool to use; each test passes only when dcode prints
  `Calling tool: code_context_repl` and dcode's own rubric grader
  reports the given acceptance criteria satisfied. The criteria embed the
  ground truth and are appended with a grader-only tool-use criterion;
  prompts never name the tool. The grader's per-criterion gaps are
  printed on failure. Skipped without `EVROC_API_KEY`.
