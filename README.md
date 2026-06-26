# Mistral Vibe ↔ MATLAB — One-Step Setup

Configure the **Mistral Vibe CLI** to drive **MATLAB and Simulink** through MathWorks'
MATLAB MCP server + the MATLAB/Simulink Agentic Toolkit skills. You install it **from MATLAB**.

## Install

1. Clone this repo and **open MATLAB** in the folder (the one containing `INSTALL.m`).
2. Run:
   ```matlab
   INSTALL
   ```
   It checks prerequisites, then asks two questions:
   - **Mode** — `launch` (MATLAB tools + skills) or `attach` (also live Simulink `model_*` tools).
   - **Scope** — `user` (`~/.vibe/config.toml`, works anywhere) or `project` (`./.vibe/config.toml`).
3. Start Vibe and try it:
   ```bash
   vibe
   # then ask:  "Use the matlab detect_matlab_toolboxes tool to report the MATLAB version."
   ```

That's it for **launch mode**. For **attach mode**, keep the MATLAB session that ran `INSTALL`
**open** (it shares the session); then start `vibe` — `/mcp` should show `matlab [stdio] 12 tools`.

> On first run the installer **downloads** the MATLAB MCP server + toolkit files from their
> official GitHub sources (network required). They are not bundled in this repository.

## Prerequisites

- **MATLAB** (R2025b / R2026a tested) — you run `INSTALL` from here.
- **Mistral Vibe CLI** + a **`MISTRAL_API_KEY`** in your environment.
  Install Vibe: `curl -LsSf https://mistral.ai/vibe/install.sh | sh` (or `uv tool install mistral-vibe`).
- **Python 3.11+** (recommended) — writes Vibe's config. If missing, `INSTALL` prints the exact
  config block to paste. No `pip install` required (built-in TOML-writer fallback).
- **git + network** — for the first-run download of the toolkit.

## What's inside

| Item | Purpose |
|------|---------|
| `INSTALL.m` | The entry point you run from MATLAB. |
| `setupVibeAgenticToolkit.m` | Writes the Vibe config + shares the session for attach mode. |
| `setup_vibe_matlab.py` | Cross-platform config writer / toolkit resolver (the engine). |
| `make_bundle.py` | Maintainer-only: builds an offline, all-platform bundle (`vibe-matlab-setup.zip`). |
| `tests/` | Offline unit tests. |
| `VIBE_SETUP_GUIDE.md` | Full reference: how skills appear in Vibe, config, troubleshooting. |

## Good to know

- **Skills** appear in Vibe as **slash commands** — type `/matlab` or `/building` to list them.
  There is **no `/skills`** command.
- Your existing Vibe config is **backed up** before any change; nothing in your MATLAB install
  is modified.
- **Windows:** if you hit path-length errors, clone to a short path. If Defender/SmartScreen flags
  the downloaded server `.exe`, Unblock it (Properties → Unblock) or allow it.
- **macOS:** the installer clears the Gatekeeper quarantine flag on the downloaded binary; if needed,
  `xattr -d com.apple.quarantine <binary>`.

## Develop / test

```bash
pip install -r requirements.txt    # tomli-w (optional) + pytest
pytest tests/ -v                    # offline; no MATLAB / Vibe / network needed
```

## License

Copyright 2026 The MathWorks, Inc. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

MATLAB, Simulink, and the MATLAB/Simulink Agentic Toolkit are trademarks of The MathWorks, Inc.
Mistral, Vibe, and Devstral are trademarks of Mistral AI; this project is not a Mistral product and
is not endorsed by or affiliated with Mistral AI. The MATLAB MCP server and toolkit files are
downloaded from their official sources and are not redistributed here.

Full guide: **[`VIBE_SETUP_GUIDE.md`](VIBE_SETUP_GUIDE.md)**.
