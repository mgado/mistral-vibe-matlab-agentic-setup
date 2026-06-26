# Setup Guide — Mistral Vibe ↔ MATLAB MCP Server + Agentic Toolkit

**Audience:** anyone who wants the **Mistral Vibe CLI** to drive **MATLAB and Simulink**
through MathWorks' official **MATLAB MCP server** and the **MATLAB/Simulink Agentic
Toolkit** skills.

**What ships with this guide (the "mechanism"):**

| File | What it is |
|------|------------|
| `setup_vibe_matlab.py` | Cross-platform **installer CLI** (the primary tool an end user runs). |
| `setupVibeAgenticToolkit.m` | **MATLAB-native** companion that mirrors MathWorks' `setupAgenticToolkit` and adds the missing **Vibe** target; owns the attach-mode shared session. |
| `tests/test_setup_vibe_matlab.py` | Offline tests for the installer logic. |

> **Why this exists.** MathWorks' own `setupAgenticToolkit` installer configures Claude
> Code, GitHub Copilot, OpenAI Codex, Gemini CLI, and Amp — but **not** Mistral Vibe.
> This mechanism fills that gap with the exact same end result: one command, then Vibe
> can use MATLAB/Simulink. See [Relationship to setupAgenticToolkit](#relationship-to-setupagentictoolkit)
> for how it maps onto MathWorks' installer.

---

## Install from a clone (the normal path)

Clone the repo, open **MATLAB** in it, and run:

```matlab
INSTALL          % prompts for mode (launch/attach) + scope (user/project)
```

`INSTALL.m` checks prerequisites (a Python 3.11+ interpreter, Vibe, `MISTRAL_API_KEY`),
then delegates to `setupVibeAgenticToolkit` / `setup_vibe_matlab.py`. **Toolkit resolution
is current-by-default:** it downloads/clones the latest MATLAB MCP server + toolkits from
GitHub on first run (network required), and reuses them afterwards. Your existing Vibe
config is backed up before any change, and nothing in your MATLAB install is modified.

It needs **no `pip install`**: when `tomli-w` is absent, the config writer uses a small
built-in TOML writer.

### Maintainer: build an offline bundle

To produce a self-contained, zippable folder (server binaries for all platforms + the
toolkits, for offline/air-gapped installs):

```bash
python setup_vibe_matlab.py --download   # fetch the toolkit into ./external-toolkits-latest
python make_bundle.py                     # -> vibe-matlab-setup/ + vibe-matlab-setup.zip
```

`make_bundle.py` is **maintainer-only** and is not needed for a normal clone-and-`INSTALL`.

---

## Quick Start (under 5 minutes)

### Prerequisites
- **Mistral Vibe** installed (`vibe --version`) and a `MISTRAL_API_KEY` set.
  Install: `curl -LsSf https://mistral.ai/vibe/install.sh | sh` (or `uv tool install mistral-vibe`).
- **Python 3.11+** (for `setup_vibe_matlab.py`) and the one dependency:
  `pip install tomli-w` (or `pip install -r requirements.txt`).
- **MATLAB** installed (R2025b/R2026a tested).
- The **toolkit bundle** in `./external-toolkits-latest/` (the installer can download it for you — see [Toolkit source](#toolkit-source--downloading)).

### Launch mode — MATLAB tools + skills (fully automatic)

```bash
python setup_vibe_matlab.py            # prompts: User-global or Project-local?
vibe                                   # (trust the folder if you chose project scope)
# then ask Vibe:
#   "Use the matlab detect_matlab_toolboxes tool to report the MATLAB version."
```

That's it. The server launches its own MATLAB on the first tool call — **no MATLAB-side
setup**. You get the 5 MATLAB core tools and all 16 toolkit skills.

### Attach mode — add the live Simulink `model_*` tools

Attach mode connects to a **running, shared** MATLAB, which only MATLAB can set up, so it
is a short two-step handshake:

```bash
python setup_vibe_matlab.py --mode attach     # writes the attach-mode config
```
```matlab
% In MATLAB (KEEP THIS SESSION OPEN):
setupVibeAgenticToolkit("install", Mode="attach")
% First run may install the MCP toolbox and ask you to restart MATLAB once, then re-run.
% It shares this session so the MCP server can attach to it.
```
```bash
# Leave MATLAB open, THEN:
vibe
# /mcp should now show:  matlab [stdio] 12 tools   (5 core + 7 model_*)
# ask: "Use model_overview to describe the structure of the f14 model."
```

### Preview / undo
```bash
python setup_vibe_matlab.py --dry-run         # show changes, write nothing
python setup_vibe_matlab.py --uninstall       # surgically remove the matlab server + our skill_paths
```

---

## The mechanism, in one picture

```
  Mistral Vibe CLI  ──MCP / stdio──▶  matlab-mcp-core-server(.exe)  ──▶  MATLAB / Simulink
  (Mistral model)                       │  launch mode: starts its own MATLAB
        │ reads skill_paths             │  attach mode: connects to a shared session
        ▼                               │                (satk_initialize)
  Agent Skills (SKILL.md)  ◀────────────┘
  matlab-core (6) + model-based-design-core (10) = 16 skills
```

- **`setup_vibe_matlab.py`** writes the Vibe `config.toml` (one `[[mcp_servers]]` entry +
  two `skill_paths`) and verifies the result. It can fully own **launch mode**.
- **`setupVibeAgenticToolkit.m`** does the same config write (by delegating to the Python
  tool — one source of truth) **and** performs the **attach-mode** live-session work that
  only MATLAB can do.

---

## How the toolkit skills appear in Mistral Vibe

This is the part people most often get stuck on, so here is exactly how it works.

### 1. Skills are folders following the open `SKILL.md` standard
Each skill is a directory containing a `SKILL.md` file: YAML frontmatter
(`name`, `description`, `user-invocable`, `allowed-tools`) plus a Markdown body. This is
the **Agent Skills** open standard — the *same* format used by Claude Code, Codex, Gemini,
Cursor, Amp, and others — which is why the MathWorks skills work in Vibe unchanged.

### 2. Vibe discovers them via `skill_paths` (group directories)
Vibe's `config.toml` has a `skill_paths` list. Each entry is a **group directory**, and
Vibe registers **every child `<skill>/SKILL.md`** under it. The installer adds these two:

```toml
skill_paths = [
  ".../external-toolkits-latest/matlab-agentic-toolkit/skills-catalog/matlab-core",
  ".../external-toolkits-latest/simulink-agentic-toolkit/skills-catalog/model-based-design-core",
]
```

> Vibe also auto-discovers skills placed in `~/.vibe/skills/` and `.vibe/skills/`. We use
> `skill_paths` instead so the toolkit stays in its isolated folder (nothing is copied or
> symlinked into your home dir).

### 3. The 16 skills you get

| Group (`skill_paths` entry) | Skills |
|---|---|
| `matlab-core` (6) | `matlab-create-live-script`, `matlab-debugging`, `matlab-install-products`, `matlab-list-products`, `matlab-review-code`, `matlab-testing` |
| `model-based-design-core` (10) | `building-simulink-models`, `configuring-block-policy`, `curating-library-kg`, `filing-bug-reports`, `generate-requirement-drafts`, `managing-simulink-projects`, `simulating-simulink-models`, `specifying-mbd-algorithms`, `specifying-plant-models`, `testing-simulink-models` |

### 4. How to invoke them — there is **no `/skills` command**
Vibe has no "list skills" command. Each skill **is** a slash command named after its
folder. In the Vibe prompt:
- Type `/matlab` to filter to the MATLAB skills (`/matlab-testing`, `/matlab-debugging`, …).
- Type `/building`, `/simulating`, `/testing`, `/specifying` to find the Simulink ones.
- Invoke explicitly, e.g. `/matlab-testing write tests for movingAverage.m`.

### 5. MCP tools vs skills (two different things)
- **Tools** come from the MCP server and are namespaced `matlab_<tool>` — e.g.
  `matlab_detect_matlab_toolboxes`, `matlab_run_matlab_file`, and (attach mode) the
  Simulink `model_*` tools. `/mcp` in Vibe lists them: **5** in launch mode, **12** in
  attach mode.
- **Skills** are the `SKILL.md` playbooks above; they tell the model *how* to use the
  tools well.

### 6. How to confirm skills loaded
- The installer's offline verifier prints `=> 16 toolkit skills will load in Vibe`.
- In Vibe, open the slash menu and type `/matlab` / `/building`.
- Internally Vibe's `SkillManager` loads each group's `SKILL.md` (0 issues in our tests).

### 7. Auto-trigger caveat (model-dependent)
Whether the model *spontaneously* reaches for a skill scales with model capability. In
testing, `mistral-medium-3.5` under-triggered (it wrote code from its own knowledge); the
toolkit docs warn that smaller models do this. Fixes: invoke the skill explicitly with
`/<skill>`, or set a stronger coding model (e.g. **Devstral**) as `active_model`. Tool
calls (MCP) are unaffected — those fire whenever the task needs them.

---

## Launch mode vs Attach mode

| | **Launch** (default) | **Attach** |
|---|---|---|
| MATLAB-side setup | none | install MCP toolbox + `satk_initialize` (shares session) |
| Who starts MATLAB | the server | you (keep it open) |
| Tools exposed | 5 MATLAB core | 12 (5 core + 7 Simulink `model_*`) |
| First call latency | ~30–60 s (boots MATLAB) | fast (reuses your session) |
| Config `args` | `["--matlab-root","<root>"]` | `["--matlab-session-mode=existing","--extension-file=<tools.json>"]` |
| Set up with | `setup_vibe_matlab.py` alone | `setup_vibe_matlab.py --mode attach` **+** `setupVibeAgenticToolkit("install",Mode="attach")` |

Why the handshake for attach mode: a MATLAB session shared via `matlab -batch` dies the
instant the batch exits, so the Python tool **cannot** keep a live session alive. It writes
the config and hands off to the MATLAB function, which runs *inside* the session you keep
open. The tool will never pretend the live connection succeeded when it can't.

---

## Command reference

### `setup_vibe_matlab.py`

| Flag | Default | Meaning |
|------|---------|---------|
| `--mode launch\|attach` | `launch` | Launch (own MATLAB) or attach (shared session, adds `model_*`). |
| `--scope user\|project` | *prompt* (→ `user`) | Write `~/.vibe/config.toml` or `<project>/.vibe/config.toml`. Prompts unless given (or `--yes`). |
| `--project-dir PATH` | cwd | Target project for `--scope project`. |
| `--toolkit-root PATH` | — | Force this exact toolkit folder (skips resolution). |
| `--default-root PATH` | `./external-toolkits-latest` | Reuse/download location (set by INSTALL.m so it's cwd-independent). |
| `--bundled-root PATH` | — | Offline-fallback toolkit folder, used if fetching latest fails. |
| `--offline` / `--reuse` | off | Don't touch the network; use an existing or bundled toolkit only. |
| `--emit-resolved PATH` | — | Write the resolved toolkit paths to JSON (consumed by `setupVibeAgenticToolkit.m`). |
| `--matlab-root PATH` | auto-detect | MATLAB install (launch mode); prompts if several are found. |
| `--download` | off | Force a fresh download of the latest, even if a current copy exists. |
| `--toolkit-version vX.Y.Z\|latest` | `latest` | Which MCP server release to fetch (default: newest). |
| `--win-env-workaround` | off | Add `env={WINDIR=…}` (Windows attach; only if `model_*` tools fail). |
| `--bootstrap` | off | If no Vibe config exists, synthesize a minimal one. |
| `--verify offline\|live` | `offline` | `live` adds a `vibe -p` smoke test (needs `MISTRAL_API_KEY`). |
| `--uninstall` | — | Remove the `matlab` server + our two `skill_paths` (surgical). |
| `--dry-run` | off | Show planned changes; write nothing. |
| `-y, --yes` | off | Non-interactive; assume defaults. |
| `--force` | off | Replace an existing `matlab` server without asking. |
| `--config-path PATH` | — | Write to this exact file (overrides `--scope`). |

**Exit codes:** `0` success / no-op · `2` verification failed · `3` bad input · `4` missing prerequisite.

### `setupVibeAgenticToolkit.m` (MATLAB)

```matlab
setupVibeAgenticToolkit("install")                       % launch mode, user scope
setupVibeAgenticToolkit("install", Mode="attach")        % Simulink live tools (shares session)
setupVibeAgenticToolkit("configure", Scope="project")    % alias for install, project scope
setupVibeAgenticToolkit("update")                         % refresh downloads, then install
setupVibeAgenticToolkit("status")                         % toolbox / session / config report
setupVibeAgenticToolkit("uninstall", Scope="user")       % remove from the Vibe config
```
Name-value options: `Mode`, `Scope`, `Toolkit`, `Prompt`, `MatlabRoot`, `ToolkitRoot`,
`DefaultRoot`, `BundledRoot`, `Offline`, `ProjectDir`, `ConfigPath`, `Download`. It calls `setup_vibe_matlab.py` for the config
write (single source of truth); if Python 3.11+ is unavailable it still does the MATLAB
attach work and prints the exact config block to paste.

---

## Configuration reference (what gets written)

The installer adds, idempotently and additively, to your chosen `config.toml`:

```toml
# launch mode
[[mcp_servers]]
name = "matlab"
transport = "stdio"
command = "<toolkit>/mcp-server/matlab-mcp-core-server-<platform>"
args = ["--matlab-root", "<MATLAB root>"]

# attach mode (args differ; equals-form is the proven shape)
# args = ["--matlab-session-mode=existing", "--extension-file=<toolkit>/simulink-agentic-toolkit/tools/tools.json"]

skill_paths = [
  "<toolkit>/matlab-agentic-toolkit/skills-catalog/matlab-core",
  "<toolkit>/simulink-agentic-toolkit/skills-catalog/model-based-design-core",
]
```

- **Scopes.** `user` writes `~/.vibe/config.toml` (works in any folder). `project` writes
  `<project>/.vibe/config.toml`; because Vibe's **project config replaces the user config**
  (no merge), the installer makes the project file *self-contained* by cloning your user
  config first. Vibe ignores a project config until you **trust** the folder.
- **Paths** are written forward-slashed (`C:/Users/...`) — Vibe accepts this and it avoids
  backslash-escaping issues.
- **API key** is referenced by env-var name (`MISTRAL_API_KEY`); the key itself is never
  written.
- **Vibe rewrites `config.toml` on load** (normalizes inline tables, sorts allowlists,
  strips comments). That's expected — the installer edits *values*, not formatting, and is
  a clean no-op on re-run.

### Safety & isolation (by design)
- **Idempotent** — re-running makes no changes once the config matches.
- **Additive** — your other MCP servers, skills, providers, and settings are never removed.
- **Backed up** — any file it rewrites is copied to `config.toml.bak.<UTC>` first
  (these `.bak` files are git-ignored).
- **Isolated** — downloads go only into `external-toolkits-latest/` (git-ignored); your
  existing MATLAB/toolkit installs are untouched.
- **Note (project scope):** if your project is a git repo, `<project>/.vibe/config.toml` will be
  tracked unless you git-ignore it, and it contains a copy of your provider/model settings (never
  your API key). Git-ignore it if that matters to you.

### Toolkit source / downloading
By default the installer downloads/clones the **latest** from GitHub; if that isn't
possible it reuses an existing `./external-toolkits-latest/`, then the bundled offline
copy (`--offline` / `INSTALL(Offline=true)` forces offline). When it downloads, it
fetches into the isolated folder:
- the MCP server binary for your platform + the `.mltbx`, from
  `github.com/matlab/matlab-mcp-core-server` (**latest** by default; the offline bundle is
  pinned to `v0.10.1`), **sha256-verified**;
- the two toolkits, shallow-cloned from `github.com/matlab/matlab-agentic-toolkit` and
  `…/simulink-agentic-toolkit` (long-path guard applied per-clone, never globally).

> **Heads-up — the server is being renamed.** From **v0.11.0 (2026-06-18)** the project is
> `matlab/matlab-mcp-server` with binaries named `matlab-mcp-server-<os>-<arch>` (e.g.
> `matlab-mcp-server-windows-x64.exe`). The installer recognizes **both** the old
> (`…-core-server-win64.exe`) and new names automatically. The proven pin here is `v0.10.1`.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `tomli-w` not installed | Optional — a built-in TOML writer is the fallback | No action needed; `pip install tomli-w` only if you prefer it. |
| "No Vibe config found …" | First run, no `~/.vibe/config.toml` yet | Run `vibe` once to generate a default, then re-run; or pass `--bootstrap`. |
| No `/skills` command in Vibe | Vibe has none | Skills are slash commands: type `/matlab` or `/building` to list them. |
| Model writes code but ignores a skill | Auto-trigger scales with model size; `mistral-medium-3.5` under-triggers | Invoke `/skill` explicitly, or set `active_model` to a stronger model (Devstral). |
| Project `.vibe/config.toml` ignored | Folder not trusted | Start `vibe` in the folder and accept the trust prompt. |
| First MATLAB call is slow (~30–60 s) | Launch mode boots a fresh MATLAB | Expected; it persists. Use attach mode to reuse an open MATLAB. |
| `/mcp` shows only 5 tools (wanted 12) | You're in launch mode, or the session isn't shared | Use `--mode attach` **and** run `setupVibeAgenticToolkit("install",Mode="attach")` in an open MATLAB *before* starting Vibe. |
| Simulink `model_*` tools fail on Windows | MCP subprocess missing `WINDIR` | Re-run with `--win-env-workaround` (adds `env={WINDIR=…}`). Not needed in our tests. |
| "refusing to overwrite the existing 'matlab' server" | A different `matlab` MCP entry already exists | Confirm at the prompt, or pass `--force`. |
| macOS: server won't run / "cannot be opened" | Gatekeeper quarantine | The installer clears the quarantine xattr automatically (on download and when resolving a bundled binary); if needed: `xattr -d com.apple.quarantine <server-binary>`. |
| Windows: server `.exe` blocked / SmartScreen warning | Unsigned binary, mark-of-the-web on the downloaded file | Unblock the downloaded server binary (Properties → **Unblock**), or allow it in Defender. |
| Windows: copy/unzip errors on deep `+sage` paths | MAX_PATH (260 chars) | Extract the bundle to a short path like `C:\vibe-matlab-setup`. |
| INSTALL printed a config block instead of writing it | No Python 3.11+ found | Install Python 3.11+ and re-run, or paste the printed `[[mcp_servers]]` + `skill_paths` into your Vibe config. |
| Offline / locked-down machine | No network or git | The installer falls back to the bundled toolkit automatically; force it with `INSTALL(Offline=true)` / `--offline`. |
| Edited config, changes vanished | Vibe rewrites/normalizes on load | Edit `mcp_servers`/`skill_paths` *values* only; re-run the installer rather than hand-editing. |
| Large `model_read` output stops mid-task | Mistral API rate limit (account tier) | Pace/retry, or use a higher tier; this is a Mistral-account limit, not an integration failure. |

---

## Relationship to setupAgenticToolkit

MathWorks' `setupAgenticToolkit` installer configures Claude Code, GitHub Copilot, Codex,
Gemini CLI, and Amp. This tool performs the equivalent setup for **Mistral Vibe**, mirroring
the same verbs and end result:

| `setupAgenticToolkit` does for Codex/Gemini | This tool does for Vibe |
|---|---|
| Writes `~/.codex/config.toml` / `~/.gemini/settings.json` with the `matlab` MCP server | Writes `~/.vibe/config.toml` `[[mcp_servers]]` `name="matlab"` (launch or attach args) |
| Registers skills (symlinks into `~/.agents/skills/`) | Adds the two group dirs to Vibe's `skill_paths` (native discovery) |
| Installs the `.mltbx`, shares the session for attach mode | `setupVibeAgenticToolkit.m` installs the `.mltbx` + `satk_initialize` |
| `install/configure/update/uninstall/status` verbs | Same verbs in `setupVibeAgenticToolkit.m` |
| Per-agent quirks (`tool_timeout_sec`, `env_vars=['WINDIR']` on Windows) | `--win-env-workaround` mirrors the Windows `WINDIR` handling |

---

## File inventory

| Path | Role |
|------|------|
| `INSTALL.m` | End-user entry point (run from MATLAB) |
| `setup_vibe_matlab.py` | Primary cross-platform installer CLI / config writer |
| `setupVibeAgenticToolkit.m` | MATLAB companion (attach-mode session owner; installer mirror) |
| `make_bundle.py` | Maintainer-only: regenerates the offline bundle (needs the toolkit fetched first) |
| `tests/test_setup_vibe_matlab.py` | Offline unit tests (`pytest -v`) |
| `requirements.txt` | Optional `tomli-w` + `pytest` |
| `LICENSE` / `NOTICE` | License + third-party trademark notice |
| `external-toolkits-latest/` | Toolkit downloaded at runtime (git-ignored; not committed) |
