# deepagents-code-cli

A uv project that launches the [deepagents code](https://docs.langchain.com/oss/deepagents/code/overview) (`dcode`) CLI with:

- **`evroc-dcode`** — a pip-installed model provider package (`ChatOpenAI` subclass) wired through `config.toml` as an arbitrary provider via `class_path`.
- **Marketplace plugins** — `dynamic_tools`, `context_tools`, and `lazy-mcp` are installed on every launch; sandbox plugins are added when running sandboxed (see below).

## Setup

```bash
uv python install 3.14
uv sync
```

`run.sh` auto-loads `~/.metalgate/.env` if present; the environment takes precedence over the file.

## Usage

```bash
# Set the required API key, then launch
EVROC_API_KEY=sk-... ./run.sh

# Pass dcode arguments through
EVROC_API_KEY=sk-... ./run.sh --model evroc:zai-org/GLM-5.3
```

## Configuration

`run.sh` generates `.metalgate/config.toml` on **every launch**; hand edits to that file are lost. The supported way to configure the launch is environment variables (see the table below). The generated file registers the evroc provider for dcode with `class_path = "evroc_dcode:ChatModel"`, `use_responses_api = false` (evroc implements Chat Completions, not Responses), and `tool_calling = true`. The default model comes from `EVROC_MODEL`.

`ChatModel` defaults `stream_usage=True` so dcode's token/context counter receives usage chunks; set `EVROC_STREAM_USAGE=0` (or `false`/`no`) to opt out.

### Environment variables

| Variable             | Required | Default                              | Description                                                     |
| -------------------- | -------- | ------------------------------------ | --------------------------------------------------------------- |
| `EVROC_API_KEY`      | yes      | —                                    | API key for the evroc platform.                                 |
| `EVROC_MODEL`        | no       | `zai-org/GLM-5.3`                    | Model identifier; used for the default model.                   |
| `EVROC_BASE_URL`     | no       | `https://models.think.evroc.com/v1`  | Override the evroc base URL.                                    |
| `EVROC_STREAM_USAGE` | no       | on                                   | Set to `0`/`false`/`no` to stop sending `stream_options`; dcode's token/context counter will read 0. |
| `DCODE_NO_SANDBOX`   | no       | unset                                | Set to any non-empty value to launch unsandboxed.               |

`run.sh` also exports `EVROC_DATA_DIR=<repo>/.evroc` (absolute path so model discovery works regardless of cwd), `DEEPAGENTS_HOME=<repo>/.metalgate`, and `DEEPAGENTS_CODE_EXPERIMENTAL=1`.

## What `run.sh` does at launch

1. Generates `.metalgate/config.toml` for the evroc provider.
2. Refreshes `.evroc/models.json` from the evroc API; on failure the previous list is used.
3. Installs the marketplace plugins and launches dcode under seatbelt (macOS) or bubblewrap (Linux).

## Dynamic tools

`.metalgate/tools` holds agent-authored tool files. Callables are registered as model tools at startup. The extension exposes `write_tool_file`, `reload_dynamic_tools`, and `list_dynamic_tools` to the agent. A tool whose code changed after first registration keeps the old definition until dcode restarts; only new function names are picked up by a reload.

## Marketplace plugins installed by `run.sh`

| Plugin | When | Purpose |
| ------ | ---- | ------- |
| `dynamic_tools` | always | Register `.py` tools from `.metalgate/tools` as model tools. |
| `context_tools` | always | Symbol search for Go and Python. |
| `lazy-mcp` | always | Spawn the lazy-mcp MCP server from the project root. |
| `seatbelt_sandbox_awareness` / `bubblewrap_sandbox_awareness` | sandboxed | Sandbox guidance for the current platform. |
| `local_sandbox_support` | sandboxed | Keep dcode offload storage inside `DEEPAGENTS_HOME`. |

## Project structure

```
pyproject.toml                              # uv project: deepagents-code + evroc-dcode (path dep), requires-python >=3.14
run.sh                                      # fetches models, generates config.toml, installs plugins, launches dcode
scripts/fetch_models.py                     # fetch evroc /models -> .evroc/models.json (failure is non-fatal)
evroc-dcode/                                # pip-installable provider package
├── pyproject.toml                          # hatchling build, deps: langchain-openai, requests
└── evroc_dcode/
    ├── __init__.py                         # exports ChatModel, fetch_model_records, fetch_models, load_model_ids, save_models
    ├── chat_model.py                       # ChatModel(ChatOpenAI) — class_path = "evroc_dcode:ChatModel"
    ├── models.py                           # fetch/save/load model records for .evroc/models.json
    └── data/
        ├── __init__.py
        └── _profiles.py                    # builds _PROFILES from models.json at import time
marketplace/
├── .claude-plugin/marketplace.json         # marketplace catalog (name + plugins[])
└── plugins/                                # dynamic_tools, context_tools, lazy-mcp, sandbox awareness, local_sandbox_support
seatbelt-sandbox/                           # dcode-seatbelt-sandbox (macOS)
bubblewrap-sandbox/                         # dcode-bubblewrap-sandbox (Linux)
```

## Contributing

```bash
uv sync
uv run pytest
```

The full suite includes the platform-dependent sandbox package tests — the seatbelt tests expect macOS, the bubblewrap tests expect Linux. `config.toml` is generated by `run.sh`; change `run.sh` (or `evroc-dcode/`) rather than that file.

## Publishing the marketplace

Push `marketplace/` to a Git repository, then users add it:

```bash
dcode plugin marketplace add owner/marketplace-repo
dcode plugin install dynamic_tools@metalgate-extensions
```
