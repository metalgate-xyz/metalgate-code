# Context Tools

One tool, `code_context_repl(code)`: a Python REPL that exposes
tree-sitter and the language servers (ty for Python, gopls for Go) as-is.
The model parses files, reads/walks AST nodes, and issues raw LSP requests
(definition, references, hover, workspace/symbol) through a pre-bound
session object `s`. No wrapped tools, no per-language interpretation:
filtering stdlib noise, parsing hover text, deduplicating stubs — the jobs
the previous seven-tool architecture hardcoded per language — are done by
the model reading raw results.

## The `s` object

- `s.parse(file)` — tree-sitter tree for any registered language (0-based points)
- `s.dump(node)` — generic node → dict rendering (type, text, points, children)
- `s.open(file)` — read + idempotent `did_open` (servers reject reopens)
- `s.lsp(file_or_lang)` — started LSP client; raw requests, 0-based positions
- `s.read(file)`, `s.set_root(path)`, `s.info()` — file text, server retarget, docs

`print(s.info())` in the first cell returns the full API and recipes
(callers of a symbol, cross-file definitions, project-wide symbol search).

## Security model

Identical to the built-in `execute` tool, by the same mechanism it uses:

- **No sandbox configured**: cells run in-process in the dcode server,
  unfenced — exactly what `execute` on a local-shell launch does.
- **Sandbox configured** (seatbelt, bubblewrap, E2B, ...): the runner
  bundle is uploaded into the session's own sandbox (by the sandbox id
  passed to the server process) and each cell executes through that
  backend's `execute()`: the same kernel fence, the same scrubbed
  environment, the same per-command process lifetime as `execute`.
  There is no unfenced fallback in sandbox mode — a failed reconnect
  fails the cell.

Under local sandboxes each cell is a fresh process inside the fence:
no cross-cell variables, and ty/gopls boot per cell that needs LSP.
Batch related queries into one cell; tree-sitter-only cells pay nothing.

## Adding a language

One entry in `extension/ts_registry.py` (name, LSP languageId, file
suffixes, tree-sitter grammar package, server launcher). No tracer, no
per-language code — the REPL surface is generic.

## Prerequisites

- Python: `ty` (auto-installed into the running venv on first use if absent)
- Go: `gopls` on PATH; the module graph resolved (`go mod download`)
  before the first query — gopls needs it to index the workspace.
  Per-file queries returning empty while `workspace/symbol` still works
  means the target module is outside gopls' view (nearest `go.work`);
  fix the `go.work` `use` block, then `s.set_root(<same root>)` to
  reboot gopls and rebuild the view.

## Tests

- `tests/test_repl_machinery.py` — cell semantics, persistence, dump,
  language routing, lifecycle (deterministic, no servers).
- `tests/test_repl_lsp_integration.py` + the sample suites (python, go
  simple, monorepo, closure, callees/callers walks) — retrieval ground
  truth (definitions, references, hover, symbols) against the committed
  samples, through the raw surface with live servers.
- `tests/test_language_gating.py` — registration and execution-mode
  selection (local in-process vs fenced dispatch).
- `tests/test_e2e_model.py` — live-model tests: headless dcode sessions
  must answer retrieval questions (the same facts the deterministic
  suites pin) using the REPL. Asserted on machine-readable answer lines
  in the model's output; a wrong answer fails the test, a missing
  answer retries once. Includes one fenced-path test that runs the
  canonical launch (seatbelt on macOS, bubblewrap on Linux) and requires
  a REPL cell to execute inside the fence. Skipped without
  `EVROC_API_KEY`.
- `tests/legacy/` — the pre-REPL seven-tool suites, kept verbatim as
  the ground-truth record for the port (they import deleted modules
  and are excluded from collection; see `tests/legacy/README.md`).
