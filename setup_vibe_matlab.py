#!/usr/bin/env python3
"""
setup_vibe_matlab.py -- One-command setup of the MathWorks MATLAB MCP server +
MATLAB/Simulink Agentic Toolkit skills for the Mistral Vibe CLI.

This is the "Vibe target" that MathWorks' own `setupAgenticToolkit` installer is
missing (it supports Claude Code / Copilot / Codex / Gemini CLI / Amp, but not
Vibe). Run it once and Mistral Vibe can drive MATLAB and Simulink.

What it does
------------
1. Resolves the MATLAB MCP server binary + the two toolkit skill groups
   (downloads them into an isolated folder if you don't have them yet).
2. Registers, idempotently and additively, into your Vibe `config.toml`:
     * one `[[mcp_servers]]` entry named "matlab" (launch OR attach mode), and
     * the two skill `skill_paths` group dirs (Vibe auto-discovers each SKILL.md).
3. Verifies the result offline (and optionally with a live `vibe` smoke test).

Design guarantees
-----------------
* Idempotent       -- re-running is a no-op once the config already matches.
* Additive         -- never deletes your other MCP servers / skills / settings.
* Backed up        -- any config it rewrites is copied to `*.bak.<UTC>` first.
* Isolation-friendly -- downloads stay under an isolated folder; nothing in your
                        existing MATLAB / toolkit installs is touched.
* Honest about attach mode -- it cannot keep an interactive MATLAB alive, so it
  writes the config and hands off to `setupVibeAgenticToolkit.m` (see docs).

Requires Python 3.11+ (stdlib `tomllib`). Writing TOML uses `tomli-w` if it is
installed, else a small built-in writer -- so the bundle needs no third-party
packages at all. Full guide: VIBE_SETUP_GUIDE.md
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

# --- TOML read (stdlib on 3.11+, fall back to tomli) -------------------------
try:
    import tomllib as _toml_read  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - exercised only on <3.11
    try:
        import tomli as _toml_read  # type: ignore
    except ModuleNotFoundError:
        _toml_read = None

# --- TOML write (tomli-w; checked lazily so --help etc. still work) ----------
try:
    import tomli_w as _toml_write
except ModuleNotFoundError:
    _toml_write = None


# =============================================================================
# Constants
# =============================================================================

MCP_SERVER_NAME = "matlab"  # tools surface as matlab_<tool> in Vibe

# Pinned, proven release. The server is renamed matlab-mcp-core-server ->
# matlab-mcp-server on 2026-06-18 (v0.11.0) with a new binary-naming scheme;
# the asset/binary resolver below understands BOTH schemes.
DEFAULT_SERVER_VERSION = "latest"      # runtime default: fetch the newest release
BUNDLED_PIN_VERSION = "v0.10.1"        # what make_bundle.py freezes for offline fallback
MCP_SERVER_REPO = "matlab/matlab-mcp-core-server"   # pre-v0.11 repo (GitHub redirects)
MCP_SERVER_REPO_NEW = "matlab/matlab-mcp-server"    # v0.11.0+ repo
TOOLKIT_REPOS = {
    "matlab-agentic-toolkit": "https://github.com/matlab/matlab-agentic-toolkit",
    "simulink-agentic-toolkit": "https://github.com/matlab/simulink-agentic-toolkit",
}

# Toolkit layout (relative to --toolkit-root, default ./external-toolkits-latest)
MCP_SERVER_SUBDIR = "mcp-server"
TOOLS_JSON_RELPATH = "simulink-agentic-toolkit/tools/tools.json"
# Sentinel proving the FULL Simulink tools/ implementation tree is present (the
# +sage *.p packages satk_initialize puts on the path) -- not just tools.json.
TOOLS_TREE_SENTINEL = "simulink-agentic-toolkit/tools/registry.json"
SKILL_GROUPS = [
    # (group dir relative to toolkit root, expected skill count -- informational)
    ("matlab-agentic-toolkit/skills-catalog/matlab-core", 6),
    ("simulink-agentic-toolkit/skills-catalog/model-based-design-core", 10),
]
DEFAULT_TOOLKIT_DIRNAME = "external-toolkits-latest"

# Server binary filename per platform key, across BOTH naming schemes.
# Order matters: the first existing/available name wins.
SERVER_BINARY_NAMES = {
    "win64": ["matlab-mcp-core-server-win64.exe", "matlab-mcp-server-windows-x64.exe"],
    "glnxa64": ["matlab-mcp-core-server-glnxa64", "matlab-mcp-server-linux-x64"],
    "maca64": ["matlab-mcp-core-server-maca64", "matlab-mcp-server-darwin-arm64"],
    "maci64": ["matlab-mcp-core-server-maci64", "matlab-mcp-server-darwin-x64"],
}
# Loose tokens to future-proof asset matching if the names change again.
PLATFORM_TOKENS = {
    "win64": (("win",), (".exe",)),
    "glnxa64": (("glnxa64", "linux"), ("x64", "x86_64", "amd64", "glnxa64")),
    "maca64": (("maca64", "darwin", "macos", "osx"), ("arm64", "aarch64", "maca64")),
    "maci64": (("maci64", "darwin", "macos", "osx"), ("x64", "x86_64", "maci64")),
}

EXIT_OK = 0
EXIT_VERIFY_FAILED = 2
EXIT_BAD_INPUT = 3
EXIT_MISSING_PREREQ = 4


class CliError(Exception):
    """Fatal error carrying a process exit code."""

    def __init__(self, message: str, code: int = EXIT_BAD_INPUT):
        super().__init__(message)
        self.code = code


# =============================================================================
# Small I/O helpers
# =============================================================================

_QUIET = False
_VERBOSE = False


def info(msg: str = "") -> None:
    if not _QUIET:
        print(msg)


def detail(msg: str) -> None:
    if _VERBOSE and not _QUIET:
        print(msg)


def warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr)


def ok(msg: str) -> None:
    info(f"  [OK] {msg}")


def utc_stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def confirm(question: str, default: bool, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    suffix = " [Y/n] " if default else " [y/N] "
    try:
        ans = input(question + suffix).strip().lower()
    except (EOFError, OSError):
        # No readable stdin (piped/CI/non-TTY) -> use the conservative default.
        return default
    if not ans:
        return default
    return ans in ("y", "yes")


def canonical(p) -> str:
    """Canonical key for path comparison (case/sep/relative-insensitive)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(str(p))))


def as_posix(p) -> str:
    """Forward-slashed path string (Vibe accepts these and they avoid escaping)."""
    return Path(p).as_posix()


# =============================================================================
# TOML writing -- prefer tomli-w, else a small built-in writer (zero deps)
# =============================================================================

_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def dumps_toml(config: dict) -> str:
    """Serialize a config dict to TOML. Uses tomli-w when installed, else the
    built-in writer below so the bundle needs no third-party packages.
    Lossy round-trips are fine: Vibe re-normalizes config.toml on load."""
    if _toml_write is not None:
        return _toml_write.dumps(config)
    lines: list[str] = []
    _emit_table(config, [], lines)
    return "\n".join(lines).strip("\n") + "\n"


def _toml_key(k) -> str:
    k = str(k)
    return k if _BARE_KEY.match(k) else _toml_string(k)


def _toml_string(s) -> str:
    # Backslash + quote first, then named escapes, then a \uXXXX catch-all for any
    # remaining C0 control char / DEL (raw control chars are illegal in TOML).
    out = (str(s).replace("\\", "\\\\").replace('"', '\\"')
           .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
           .replace("\b", "\\b").replace("\f", "\\f"))
    out = re.sub(r"[\x00-\x1f\x7f]", lambda m: "\\u%04X" % ord(m.group()), out)
    return f'"{out}"'


def _toml_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        r = repr(v)
        return r if any(c in r for c in ".eEnf") else r + ".0"
    if isinstance(v, str):
        return _toml_string(v)
    if isinstance(v, dict):  # inline table, e.g. env = { WINDIR = "..." }
        inner = ", ".join(f"{_toml_key(k)} = {_toml_scalar(val)}"
                          for k, val in v.items())
        return "{" + inner + "}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_scalar(x) for x in v) + "]"
    raise TypeError(f"unsupported TOML value type: {type(v)!r}")


def _emit_table(table: dict, path: list, lines: list) -> None:
    """Emit a table: all scalar/array keys FIRST (before any [section] header,
    so nothing is mis-attributed), then nested tables, then arrays-of-tables."""
    simple, subtables, aots = [], [], []
    for k, v in table.items():
        if isinstance(v, dict):
            subtables.append(k)
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            aots.append(k)
        else:
            simple.append(k)
    for k in simple:
        lines.append(f"{_toml_key(k)} = {_toml_scalar(table[k])}")
    for k in subtables:
        p = path + [k]
        lines.append("")
        lines.append("[" + ".".join(_toml_key(x) for x in p) + "]")
        _emit_table(table[k], p, lines)
    for k in aots:
        p = path + [k]
        for elem in table[k]:
            lines.append("")
            lines.append("[[" + ".".join(_toml_key(x) for x in p) + "]]")
            _emit_table(elem, p, lines)


# =============================================================================
# Platform / MATLAB detection
# =============================================================================

def detect_platform_key() -> str:
    system = platform.system()
    if system == "Windows":
        return "win64"
    if system == "Linux":
        return "glnxa64"
    if system == "Darwin":
        machine = platform.machine().lower()
        if machine in ("arm64", "aarch64"):
            return "maca64"
        # Rosetta trap: an x86_64 Python on Apple Silicon reports x86_64.
        try:
            translated = subprocess.run(
                ["sysctl", "-n", "sysctl.proc_translated"],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
            if translated == "1":
                return "maca64"
        except Exception:
            pass
        return "maci64"
    raise CliError(f"Unsupported platform: {system}", EXIT_BAD_INPUT)


def find_matlab_roots() -> list[str]:
    system = platform.system()
    roots: list[str] = []
    if system == "Windows":
        for base in (r"C:\Program Files\MATLAB", r"C:\Program Files (x86)\MATLAB"):
            roots += glob.glob(os.path.join(base, "R20*"))
    elif system == "Darwin":
        roots += glob.glob("/Applications/MATLAB_R20*.app")
    else:
        for base in ("/usr/local/MATLAB", "/opt/MATLAB"):
            roots += glob.glob(os.path.join(base, "R20*"))
    roots = [r for r in roots if os.path.isdir(os.path.join(r, "bin"))]
    return sorted(set(roots), reverse=True)  # newest release first


def resolve_matlab_root(args, assume_yes: bool) -> str:
    if args.matlab_root:
        root = args.matlab_root
        if not os.path.isdir(os.path.join(root, "bin")):
            raise CliError(
                f"--matlab-root '{root}' does not look like a MATLAB install "
                "(no bin/ directory).", EXIT_BAD_INPUT)
        return root
    roots = find_matlab_roots()
    if not roots:
        raise CliError(
            "Could not auto-detect a MATLAB install. Pass --matlab-root "
            "<path> (the folder containing bin/), e.g. "
            "'C:/Program Files/MATLAB/R2025b'.", EXIT_BAD_INPUT)
    if len(roots) == 1 or assume_yes:
        info(f"Using MATLAB root: {roots[0]}")
        return roots[0]
    info("Multiple MATLAB installs found:")
    for i, r in enumerate(roots, 1):
        info(f"  {i}) {r}")
    try:
        choice = input(f"Choose [1-{len(roots)}] (default 1): ").strip()
    except (EOFError, OSError):
        choice = ""
    if not choice:
        return roots[0]
    try:
        return roots[int(choice) - 1]
    except (ValueError, IndexError):
        raise CliError("Invalid selection.", EXIT_BAD_INPUT)


# =============================================================================
# Toolkit resolution + download
# =============================================================================

def find_server_binary(mcp_dir: Path, platform_key: str) -> Path | None:
    if not mcp_dir.is_dir():
        return None
    # 1) exact known names (both schemes)
    for name in SERVER_BINARY_NAMES[platform_key]:
        cand = mcp_dir / name
        if cand.is_file():
            return cand
    # 2) loose token match (future renames)
    os_tokens, arch_tokens = PLATFORM_TOKENS[platform_key]
    for entry in sorted(mcp_dir.iterdir()):
        if not entry.is_file():
            continue
        low = entry.name.lower()
        if low.endswith((".mltbx", ".mcpb", ".json", ".txt", ".md")):
            continue
        if "server" not in low:
            continue
        if any(t in low for t in os_tokens) and any(t in low for t in arch_tokens):
            return entry
    return None


def find_mltbx(mcp_dir: Path) -> Path | None:
    if not mcp_dir.is_dir():
        return None
    matches = sorted(mcp_dir.glob("*.mltbx"))
    return matches[0] if matches else None


def default_toolkit_root() -> Path:
    return Path.cwd() / DEFAULT_TOOLKIT_DIRNAME


def toolkit_is_present(root: Path, platform_key: str) -> bool:
    """True only if the toolkit is COMPLETE: server binary + the full Simulink
    tools/ tree (registry.json sentinel, not just tools.json) + both skill groups.
    The sentinel guards against an incomplete offline bundle false-greening."""
    return (
        find_server_binary(root / MCP_SERVER_SUBDIR, platform_key) is not None
        and (root / TOOLS_JSON_RELPATH).is_file()
        and (root / TOOLS_TREE_SENTINEL).is_file()
        and all((root / g).is_dir() for g, _ in SKILL_GROUPS)
    )


def _http_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "setup-vibe-matlab"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 (trusted host)
        return json.load(resp)


def _download_file(url: str, dest: Path, expected_sha256: str | None) -> None:
    info(f"  downloading {dest.name} ...")
    req = urllib.request.Request(url, headers={"User-Agent": "setup-vibe-matlab"})
    tmp = dest.with_name(dest.name + ".part")
    sha = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as fh:  # noqa: S310
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            sha.update(chunk)
    digest = sha.hexdigest()
    if expected_sha256 and digest.lower() != expected_sha256.lower():
        tmp.unlink(missing_ok=True)
        raise CliError(
            f"Checksum mismatch for {dest.name}: expected {expected_sha256}, "
            f"got {digest}.", EXIT_VERIFY_FAILED)
    os.replace(tmp, dest)
    if expected_sha256:
        ok(f"{dest.name} (sha256 verified)")
    else:
        warn(f"{dest.name} downloaded WITHOUT a sha256 digest to verify against.")


def _select_release_assets(release: dict, platform_key: str) -> tuple[dict, dict | None]:
    """Return (server_asset, mltbx_asset) from a GitHub release JSON."""
    assets = release.get("assets", [])
    by_name = {a["name"]: a for a in assets}
    server = None
    for name in SERVER_BINARY_NAMES[platform_key]:
        if name in by_name:
            server = by_name[name]
            break
    if server is None:  # loose token match
        os_tokens, arch_tokens = PLATFORM_TOKENS[platform_key]
        for a in assets:
            low = a["name"].lower()
            if low.endswith((".mltbx", ".mcpb")) or "server" not in low:
                continue
            if any(t in low for t in os_tokens) and any(t in low for t in arch_tokens):
                server = a
                break
    if server is None:
        raise CliError(
            f"No server binary asset for platform '{platform_key}' in release "
            f"{release.get('tag_name')}.", EXIT_BAD_INPUT)
    mltbx = next((a for a in assets if a["name"].lower().endswith(".mltbx")), None)
    return server, mltbx


def _make_executable(path: Path) -> None:
    if platform.system() == "Windows":
        return
    try:
        mode = os.stat(path).st_mode
        os.chmod(path, mode | 0o111)
    except OSError as exc:  # pragma: no cover
        warn(f"Could not set executable bit on {path}: {exc}")


def _clear_quarantine(path: Path) -> None:
    """macOS only: best-effort removal of the Gatekeeper quarantine xattr."""
    if platform.system() != "Darwin":
        return
    try:
        subprocess.run(["xattr", "-d", "com.apple.quarantine", str(path)],
                       capture_output=True, text=True, timeout=10)
    except Exception:  # pragma: no cover - best effort
        pass


def make_binary_runnable(path: Path) -> None:
    """Ensure a resolved server binary is runnable no matter how it arrived --
    downloaded, reused from a checkout, or unzipped from the bundle (a zip drops
    the Unix +x bit; macOS adds a quarantine xattr)."""
    _make_executable(path)
    _clear_quarantine(path)


def _fetch_release(version: str) -> dict:
    """Fetch a release JSON, trying the new repo name first, then the old one
    (the server was renamed matlab-mcp-core-server -> matlab-mcp-server at v0.11)."""
    repos = (MCP_SERVER_REPO_NEW, MCP_SERVER_REPO)
    suffix = "releases/latest" if version == "latest" else f"releases/tags/{version}"
    last = None
    for repo in repos:
        try:
            return _http_get_json(f"https://api.github.com/repos/{repo}/{suffix}")
        except Exception as exc:  # try the next repo name
            last = exc
    raise CliError(f"could not fetch MCP server release '{version}': {last}",
                   EXIT_BAD_INPUT)


def _download_release_assets(release: dict, mcp_dir: Path, platform_key: str) -> None:
    server, mltbx = _select_release_assets(release, platform_key)
    mcp_dir.mkdir(parents=True, exist_ok=True)
    _download_file(server["browser_download_url"], mcp_dir / server["name"],
                   (server.get("digest") or "").removeprefix("sha256:") or None)
    make_binary_runnable(mcp_dir / server["name"])
    if mltbx is not None:
        _download_file(mltbx["browser_download_url"], mcp_dir / mltbx["name"],
                       (mltbx.get("digest") or "").removeprefix("sha256:") or None)
    else:
        warn("No .mltbx asset found in the release (needed for attach mode).")


def download_mcp_server(version: str, mcp_dir: Path, platform_key: str) -> dict:
    """Fetch a specific (or 'latest') server release into mcp_dir; return the
    release JSON so callers can record the tag."""
    info(f"Resolving MCP server release {version} ...")
    release = _fetch_release(version)
    info(f"  release: {release.get('tag_name')} ({release.get('name')})")
    _download_release_assets(release, mcp_dir, platform_key)
    return release


def _sync_toolkits(root: Path) -> None:
    """Clone the two toolkit repos, or `git pull --ff-only` if already checked out."""
    if shutil.which("git") is None:
        raise CliError("git is required to download/update the toolkits but was "
                       "not found on PATH.", EXIT_MISSING_PREREQ)
    root.mkdir(parents=True, exist_ok=True)
    for dirname, repo in TOOLKIT_REPOS.items():
        dest = root / dirname
        if (dest / ".git").is_dir():
            info(f"  updating {dirname} ...")
            r = subprocess.run(
                ["git", "-C", str(dest), "-c", "core.longpaths=true",
                 "pull", "--ff-only"], capture_output=True, text=True)
            if r.returncode != 0:
                warn(f"git pull failed for {dirname}: {r.stderr.strip()}")
        elif dest.is_dir():
            detail(f"  {dirname} present (not a git checkout); leaving as-is")
        else:
            info(f"  cloning {dirname} ...")
            r = subprocess.run(
                ["git", "-c", "core.longpaths=true", "clone", "--depth", "1",
                 repo, str(dest)], capture_output=True, text=True)
            if r.returncode != 0:
                raise CliError(f"git clone failed for {repo}:\n{r.stderr}",
                               EXIT_BAD_INPUT)
            ok(dirname)


def _ensure_latest(root: Path, platform_key: str, args) -> None:
    """Bring `root` up to date from GitHub: sync the toolkits + freshness-check
    the server binary (download only if the local tag differs or it's absent)."""
    _sync_toolkits(root)
    mcp_dir = root / MCP_SERVER_SUBDIR
    mcp_dir.mkdir(parents=True, exist_ok=True)
    verfile = mcp_dir / ".server-version"
    have = verfile.read_text(encoding="utf-8").strip() if verfile.is_file() else ""
    have_bin = find_server_binary(mcp_dir, platform_key) is not None
    version = args.toolkit_version or "latest"
    if version != "latest":
        if not args.download and have == version and have_bin:
            info(f"  MCP server already at pinned {version}; skipping download.")
        else:
            download_mcp_server(version, mcp_dir, platform_key)
            verfile.write_text(version, encoding="utf-8")
        return
    release = _fetch_release("latest")
    tag = release.get("tag_name", "")
    if args.download or not have_bin or have != tag:
        info(f"  fetching MCP server {tag} ...")
        _download_release_assets(release, mcp_dir, platform_key)
        verfile.write_text(tag, encoding="utf-8")
    else:
        info(f"  MCP server already current ({tag}); skipping download.")


def resolve_toolkit(args, platform_key: str, assume_yes: bool) -> tuple[Path, str]:
    """Resolve a COMPLETE toolkit root and report its source.

    Precedence (current-by-default):
      1. --toolkit-root        -> must be complete.
      2. --offline / --reuse   -> existing complete download, else bundled. No network.
      3. default (auto)        -> freshness-check + download/clone LATEST; on ANY
                                  network/git failure -> existing -> bundled offline.
    """
    # Absolutize so the written config/skill_paths work regardless of Vibe's cwd.
    bundled = Path(args.bundled_root).resolve() if args.bundled_root else None
    if args.toolkit_root:
        root = Path(args.toolkit_root).resolve()
        if not toolkit_is_present(root, platform_key):
            raise CliError(
                f"--toolkit-root '{root}' is incomplete (missing the server "
                "binary, the tools/ tree, or a skill group).", EXIT_BAD_INPUT)
        return root, "explicit"

    default = (Path(args.default_root) if args.default_root
               else default_toolkit_root()).resolve()

    if args.offline:
        if toolkit_is_present(default, platform_key):
            info(f"Offline: using existing download at {default}")
            return default, "existing"
        if bundled and toolkit_is_present(bundled, platform_key):
            info(f"Offline: using bundled offline toolkit at {bundled}")
            return bundled, "bundled"
        raise CliError("Offline, but no complete toolkit found (neither an "
                       "existing download nor a bundled copy).", EXIT_MISSING_PREREQ)

    # Default: try latest from GitHub, then gracefully fall back.
    try:
        info(f"Fetching the latest toolkit from GitHub into {default} ...")
        _ensure_latest(default, platform_key, args)
        if toolkit_is_present(default, platform_key):
            return default, "downloaded"
        warn("Downloaded toolkit looks incomplete; falling back.")
    except Exception as exc:  # network/git/other -> graceful fallback
        warn(f"Could not fetch latest ({exc}); falling back.")

    if toolkit_is_present(default, platform_key):
        info(f"Using existing download at {default} (no network update).")
        return default, "existing"
    if bundled and toolkit_is_present(bundled, platform_key):
        info(f"Using bundled offline toolkit at {bundled} (no network).")
        return bundled, "bundled"
    raise CliError(
        "No usable toolkit: latest download failed and no existing or bundled "
        "copy was found. Re-run with network access, or pass --toolkit-root / "
        "--bundled-root pointing at a complete toolkit.", EXIT_MISSING_PREREQ)


# =============================================================================
# Config (TOML) load / merge / write
# =============================================================================

def _require_toml_read() -> None:
    if _toml_read is None:
        raise CliError(
            "Reading TOML needs Python 3.11+ (stdlib tomllib) or the 'tomli' "
            "package. Install with: pip install tomli", EXIT_MISSING_PREREQ)


def load_toml(path: Path) -> dict:
    _require_toml_read()
    with open(path, "rb") as fh:
        return _toml_read.load(fh)


def user_config_path() -> Path:
    return Path.home() / ".vibe" / "config.toml"


def project_config_path(project_dir: Path) -> Path:
    return Path(project_dir) / ".vibe" / "config.toml"


def bootstrap_config() -> dict:
    """Minimal config Vibe will fill in on load. Best-effort (see --bootstrap)."""
    return {
        "active_model": "mistral-medium-3.5",
        "mcp_servers": [],
        "skill_paths": [],
        "providers": [{
            "name": "mistral",
            "api_base": "https://api.mistral.ai/v1",
            "api_key_env_var": "MISTRAL_API_KEY",
            "api_style": "openai",
            "backend": "mistral",
        }],
    }


def load_base_config(scope: str, target: Path, bootstrap: bool) -> tuple[dict, bool]:
    """
    Return (config_dict, target_exists).

    * user scope    -> the user config (or bootstrap/skeleton if absent).
    * project scope -> the existing project config if present; else a *clone* of
      the user config (because Vibe's project config REPLACES the user config,
      so it must be self-contained); else bootstrap/skeleton.
    """
    if target.exists():
        return load_toml(target), True

    if scope == "project":
        up = user_config_path()
        if up.exists():
            info(f"Cloning {up} as the self-contained base for the project config "
                 "(Vibe's project config replaces the user config).")
            return load_toml(up), False

    if bootstrap:
        warn("No existing Vibe config found; writing a minimal skeleton "
             "(--bootstrap). Run `vibe` once afterwards so it can fill defaults.")
        return bootstrap_config(), False

    raise CliError(
        f"No Vibe config found at {target}"
        + ("" if scope == "user" else f" and no user config at {user_config_path()}")
        + ".\nRun `vibe` once to generate a default config, then re-run this "
        "tool -- or pass --bootstrap to synthesize a minimal one.",
        EXIT_MISSING_PREREQ)


def build_server_entry(mode: str, command: str, tools_json: str | None,
                       matlab_root: str | None, win_env: bool) -> dict:
    """Build the [[mcp_servers]] entry, keys in the proven order."""
    if mode == "launch":
        args = ["--matlab-root", matlab_root]
    else:  # attach -- equals form is the proven/working shape
        args = ["--matlab-session-mode=existing", f"--extension-file={tools_json}"]
    entry: dict = {
        "name": MCP_SERVER_NAME,
        "transport": "stdio",
        "command": command,
        "args": args,
    }
    if mode == "attach" and win_env:
        # Defensive Windows workaround: some agents strip env from the MCP
        # subprocess, which breaks Simulink. Off by default (our test passed
        # without it); enabled via --win-env-workaround.
        entry["env"] = {"WINDIR": os.environ.get("WINDIR", r"C:\Windows")}
    return entry


def upsert_mcp_server(config: dict, entry: dict, force: bool,
                      assume_yes: bool) -> str:
    servers = config.setdefault("mcp_servers", [])
    for i, s in enumerate(servers):
        if isinstance(s, dict) and s.get("name") == entry["name"]:
            if s == entry:
                return "unchanged"
            if (not force and s.get("command") != entry["command"]
                    and not confirm(
                        f"An mcp_servers entry named '{entry['name']}' already "
                        f"exists with a different command:\n  {s.get('command')}\n"
                        "Replace it?", default=False, assume_yes=assume_yes)):
                raise CliError("Aborted: refusing to overwrite the existing "
                               f"'{entry['name']}' server (use --force).",
                               EXIT_BAD_INPUT)
            servers[i] = entry
            return "replaced"
    servers.append(entry)
    return "added"


def add_skill_paths(config: dict, group_dirs: list[str]) -> list[str]:
    existing = config.setdefault("skill_paths", [])
    seen = {canonical(p) for p in existing}
    added = []
    for d in group_dirs:
        key = canonical(d)
        if key not in seen:
            existing.append(as_posix(d))
            seen.add(key)
            added.append(d)
    return added


def remove_integration(config: dict, group_dirs: list[str]) -> tuple[bool, int]:
    """Surgically remove our matlab server + the skill groups we added."""
    servers = config.get("mcp_servers", [])
    kept = [s for s in servers
            if not (isinstance(s, dict) and s.get("name") == MCP_SERVER_NAME)]
    removed_server = len(kept) != len(servers)
    config["mcp_servers"] = kept

    rm_keys = {canonical(d) for d in group_dirs}
    sp = config.get("skill_paths", [])
    kept_sp = [p for p in sp if canonical(p) not in rm_keys]
    removed_paths = len(sp) - len(kept_sp)
    config["skill_paths"] = kept_sp
    return removed_server, removed_paths


def write_config(path: Path, config: dict, dry_run: bool) -> Path | None:
    text = dumps_toml(config)
    if dry_run:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if path.exists():
        backup = path.with_name(path.name + f".bak.{utc_stamp()}")
        shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return backup


# =============================================================================
# Verification
# =============================================================================

def count_skills(group_dir: Path) -> int:
    if not group_dir.is_dir():
        return 0
    return sum(1 for child in group_dir.iterdir()
               if child.is_dir() and (child / "SKILL.md").is_file())


def verify_offline(target: Path, mode: str, command: str, tools_json: str | None,
                   group_dirs: list[str]) -> bool:
    info("\nVerifying (offline) ...")
    failures = []

    if not Path(command).is_file():
        failures.append(f"server binary missing: {command}")
    else:
        ok(f"server binary: {Path(command).name}")

    if mode == "attach":
        tj = Path(tools_json)
        if not tj.is_file():
            failures.append(f"tools.json missing: {tools_json}")
        else:
            try:
                json.loads(tj.read_text(encoding="utf-8"))
                ok("tools.json parses")
            except (OSError, json.JSONDecodeError) as exc:
                failures.append(f"tools.json invalid: {exc}")
        if tj.with_name("registry.json").is_file():
            ok("Simulink tools/ implementation tree present")
        else:
            failures.append("Simulink tools/ tree incomplete (registry.json "
                            "missing) -- the model_* tools would fail at runtime")

    total = 0
    for d in group_dirs:
        n = count_skills(Path(d))
        total += n
        if n == 0:
            failures.append(f"no SKILL.md found under {d}")
        else:
            ok(f"{n} skills in {Path(d).name}")
    info(f"  => {total} toolkit skills will load in Vibe "
         "(invoke as /<skill-name>; there is no /skills command)")

    # Round-trip the written config.
    if target.exists():
        cfg = load_toml(target)
        servers = cfg.get("mcp_servers", [])
        entry = next((s for s in servers if isinstance(s, dict)
                      and s.get("name") == MCP_SERVER_NAME), None)
        if entry is None:
            failures.append("written config has no 'matlab' mcp_servers entry")
        else:
            ok("config has the 'matlab' MCP server entry")
            if entry.get("command") != command:
                failures.append("config command does not match resolved binary")
        sp_keys = {canonical(p) for p in cfg.get("skill_paths", [])}
        missing = [d for d in group_dirs if canonical(d) not in sp_keys]
        if missing:
            failures.append(f"skill_paths missing: {missing}")
        else:
            ok("both skill groups registered in skill_paths")

    if failures:
        for f in failures:
            warn(f)
        return False
    info("Offline verification PASSED.")
    return True


def verify_live(mode: str) -> bool:
    info("\nVerifying (live `vibe` smoke test) ...")
    if shutil.which("vibe") is None:
        warn("`vibe` not found on PATH; skipping live test.")
        return False
    if not os.environ.get("MISTRAL_API_KEY"):
        warn("MISTRAL_API_KEY is not set; skipping live test.")
        return False
    if mode == "attach":
        warn("Live attach-mode test needs a shared MATLAB session already "
             "running; skipping. Verify manually via `/mcp` in Vibe.")
        return False
    prompt = ("Use the matlab detect_matlab_toolboxes tool and report the "
              "MATLAB version.")
    info("  running: vibe -p \"...detect_matlab_toolboxes...\" --output text")
    try:
        result = subprocess.run(
            ["vibe", "-p", prompt, "--output", "text"],
            capture_output=True, text=True, timeout=300)
    except (subprocess.TimeoutExpired, OSError) as exc:
        warn(f"live test could not run: {exc}")
        return False
    out = (result.stdout or "") + (result.stderr or "")
    if "R20" in out or "MATLAB" in out:
        ok("live test produced a MATLAB response")
        return True
    warn("live test ran but no MATLAB version detected in output.")
    detail(out[:2000])
    return False


# =============================================================================
# Trust handling (project scope)
# =============================================================================

def trusted_folders_path() -> Path:
    return Path.home() / ".vibe" / "trusted_folders.toml"


def is_trusted(project_dir: Path) -> bool | None:
    tf = trusted_folders_path()
    if not tf.exists():
        return None
    try:
        text = tf.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    return canonical(project_dir).replace("\\", "/").lower() in text.lower() \
        or as_posix(project_dir).lower() in text.lower()


# =============================================================================
# Actions
# =============================================================================

def resolve_scope(args, assume_yes: bool) -> str:
    if args.scope:
        return args.scope
    if assume_yes:
        return "user"  # documented default
    info("Where should the Vibe config be written?")
    info("  [U] User-global   (~/.vibe/config.toml) -- works in any folder [default]")
    info("  [P] Project-local (./.vibe/config.toml) -- isolated to this project")
    try:
        ans = input("Choose [U/p]: ").strip().lower()
    except (EOFError, OSError):
        ans = ""
    return "project" if ans in ("p", "project") else "user"


def _emit_resolved(path: str, toolkit_root, command: str, tools_json: str,
                   group_dirs: list, source: str, mode: str) -> None:
    """Write resolved paths to JSON so setupVibeAgenticToolkit.m uses the SAME
    root for addpath/satk_initialize -- preventing the written config and the
    shared MATLAB session from pointing at different trees."""
    data = {
        "toolkit_root": as_posix(toolkit_root),
        "server": command,
        "tools_json": tools_json,
        "skill_paths": group_dirs,
        "simulink_toolkit": as_posix(Path(toolkit_root) / "simulink-agentic-toolkit"),
        "source": source,
        "mode": mode,
    }
    try:
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        ok(f"wrote resolved paths -> {path}")
    except OSError as exc:
        warn(f"could not write --emit-resolved file {path}: {exc}")


def do_install(args) -> int:
    assume_yes = args.yes
    platform_key = detect_platform_key()
    detail(f"platform key: {platform_key}")

    scope = resolve_scope(args, assume_yes)
    project_dir = Path(args.project_dir or Path.cwd())
    if args.config_path:
        target = Path(args.config_path)
    elif scope == "user":
        target = user_config_path()
    else:
        target = project_config_path(project_dir)
    info(f"Target config: {target}  (scope: {scope}, mode: {args.mode})")

    toolkit_root, source = resolve_toolkit(args, platform_key, assume_yes)
    info(f"Toolkit: {toolkit_root}  (source: {source})")
    server_bin = find_server_binary(toolkit_root / MCP_SERVER_SUBDIR, platform_key)
    if server_bin is None:
        raise CliError("Could not locate the MCP server binary in "
                       f"{toolkit_root / MCP_SERVER_SUBDIR}.", EXIT_BAD_INPUT)
    make_binary_runnable(server_bin)  # +x / de-quarantine reused/bundled/unzipped binaries
    command = as_posix(server_bin)
    tools_json = as_posix(toolkit_root / TOOLS_JSON_RELPATH)
    group_dirs = [as_posix(toolkit_root / g) for g, _ in SKILL_GROUPS]

    if args.emit_resolved:
        _emit_resolved(args.emit_resolved, toolkit_root, command, tools_json,
                       group_dirs, source, args.mode)

    matlab_root = None
    if args.mode == "launch":
        matlab_root = as_posix(resolve_matlab_root(args, assume_yes))

    entry = build_server_entry(args.mode, command, tools_json, matlab_root,
                               args.win_env_workaround)

    config, existed = load_base_config(scope, target, args.bootstrap)
    server_action = upsert_mcp_server(config, entry, args.force, assume_yes)
    added_paths = add_skill_paths(config, group_dirs)

    no_change = existed and server_action == "unchanged" and not added_paths
    if no_change:
        info("\nConfig already up to date -- nothing to do (idempotent no-op).")
        verify_offline(target, args.mode, command, tools_json, group_dirs)
        return EXIT_OK

    # Report the plan.
    info("\nPlanned changes:")
    info(f"  - MCP server 'matlab': {server_action}")
    if added_paths:
        for p in added_paths:
            info(f"  - skill_path += {p}")
    else:
        info("  - skill_paths: already present")
    if _VERBOSE or args.dry_run:
        info("\n--- [[mcp_servers]] entry to write ---")
        info(dumps_toml({"mcp_servers": [entry]}))

    if args.dry_run:
        info("\n--dry-run: no files written.")
        return EXIT_OK

    backup = write_config(target, config, dry_run=False)
    if backup:
        ok(f"backed up previous config -> {backup.name}")
    ok(f"wrote {target}")

    # Post-write guidance.
    _post_write_notes(scope, project_dir, target, args.mode)

    passed = verify_offline(target, args.mode, command, tools_json, group_dirs)
    if args.verify == "live":
        verify_live(args.mode)
    return EXIT_OK if passed else EXIT_VERIFY_FAILED


def _post_write_notes(scope: str, project_dir: Path, target: Path, mode: str) -> None:
    info("")
    if scope == "project":
        trusted = is_trusted(project_dir)
        if trusted is False or trusted is None:
            info("NOTE: Vibe ignores a project config until you TRUST the folder. "
                 "Start `vibe` here and accept the trust prompt.")
        warn("If your project is a git repo, <project>/.vibe/config.toml will be "
             "tracked unless you git-ignore it; it now contains a copy of your "
             "provider/model settings (never your API key). Consider ignoring it.")
    if mode == "attach":
        info("\nATTACH MODE -- one more step (only MATLAB can share a live session):")
        info("  1) Open MATLAB and KEEP IT OPEN.")
        info("  2) In MATLAB run:")
        info('       setupVibeAgenticToolkit("install", Mode="attach")')
        info("     (installs the MCP toolbox if needed -> restart MATLAB once -> "
             "re-run; then it shares the session).")
        info("  3) Leave MATLAB open, THEN start `vibe`.")
        info("  `/mcp` in Vibe should then show: matlab [stdio] 12 tools.")
    else:
        info("Next: run `vibe`" + (" (trust the folder)," if scope == "project"
             else ",") + " then ask e.g.:")
        info('  "Use the matlab detect_matlab_toolboxes tool to report the '
             'MATLAB version."')
    info("Toolkit skills are slash commands: type /matlab or /building to list "
         "them (there is no /skills command).")


def do_uninstall(args) -> int:
    scope = resolve_scope(args, args.yes)
    project_dir = Path(args.project_dir or Path.cwd())
    if args.config_path:
        target = Path(args.config_path)
    elif scope == "user":
        target = user_config_path()
    else:
        target = project_config_path(project_dir)
    if not target.exists():
        raise CliError(f"No config at {target}; nothing to uninstall.",
                       EXIT_BAD_INPUT)
    config = load_toml(target)

    # Remove our server + any skill_paths whose basename matches our groups,
    # regardless of where the toolkit lives.
    group_basenames = {Path(g).name for g, _ in SKILL_GROUPS}
    to_remove = [p for p in config.get("skill_paths", [])
                 if Path(p).name in group_basenames]
    removed_server, removed_paths = remove_integration(config, to_remove)

    if not removed_server and not removed_paths:
        info("Nothing to remove (the 'matlab' server and toolkit skill_paths "
             "are not present).")
        return EXIT_OK
    if args.dry_run:
        info(f"--dry-run: would remove server={removed_server}, "
             f"skill_paths={removed_paths} from {target}")
        return EXIT_OK
    backup = write_config(target, config, dry_run=False)
    if backup:
        ok(f"backed up -> {backup.name}")
    ok(f"removed matlab server ({removed_server}) and {removed_paths} skill_path(s) "
       f"from {target}")
    return EXIT_OK


# =============================================================================
# CLI
# =============================================================================

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="setup_vibe_matlab.py",
        description="Set up the MATLAB MCP server + Agentic Toolkit skills for "
                    "the Mistral Vibe CLI.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples:\n"
               "  python setup_vibe_matlab.py                 # launch mode, prompts for scope\n"
               "  python setup_vibe_matlab.py --mode attach   # Simulink live tools\n"
               "  python setup_vibe_matlab.py --scope project --dry-run\n"
               "  python setup_vibe_matlab.py --download --yes\n"
               "  python setup_vibe_matlab.py --uninstall\n",
    )
    p.add_argument("--mode", choices=["launch", "attach"], default="launch",
                   help="launch: server starts its own MATLAB (default; no MATLAB "
                        "setup). attach: connect to a shared MATLAB for live "
                        "Simulink model_* tools.")
    p.add_argument("--scope", choices=["user", "project"], default=None,
                   help="Where to write config. Default: prompt (user-global if "
                        "non-interactive).")
    p.add_argument("--project-dir", default=None,
                   help="Project folder for --scope project (default: cwd).")
    p.add_argument("--toolkit-root", default=None,
                   help="Force this exact toolkit folder (skips reuse/download/bundled).")
    p.add_argument("--default-root", default=None,
                   help="Reuse/download location (default: ./external-toolkits-latest). "
                        "Set by INSTALL.m so it's independent of the working dir.")
    p.add_argument("--matlab-root", default=None,
                   help="MATLAB install folder (launch mode); auto-detected if omitted.")
    p.add_argument("--download", action="store_true",
                   help="Force a fresh download of the latest server even if a "
                        "current copy already exists.")
    p.add_argument("--toolkit-version", default=DEFAULT_SERVER_VERSION,
                   help=f"MCP server release to fetch (default '{DEFAULT_SERVER_VERSION}'; "
                        "or a pinned tag like v0.10.1).")
    p.add_argument("--bundled-root", default=None,
                   help="Offline-fallback toolkit folder, used if fetching the "
                        "latest fails. Set automatically by INSTALL.m.")
    p.add_argument("--offline", "--reuse", dest="offline", action="store_true",
                   help="Do not touch the network: use an existing or bundled "
                        "toolkit only.")
    p.add_argument("--emit-resolved", default=None,
                   help="Write resolved toolkit paths to this JSON file "
                        "(consumed by setupVibeAgenticToolkit.m).")
    p.add_argument("--win-env-workaround", action="store_true",
                   help="Add env={WINDIR=...} to the server entry (Windows attach "
                        "mode; only if model_* tools fail).")
    p.add_argument("--bootstrap", action="store_true",
                   help="If no Vibe config exists, synthesize a minimal one.")
    p.add_argument("--verify", choices=["offline", "live"], default="offline",
                   help="Verification depth (offline always runs; 'live' adds a "
                        "vibe smoke test needing MISTRAL_API_KEY).")
    p.add_argument("--uninstall", action="store_true",
                   help="Remove the matlab server + toolkit skill_paths (surgical).")
    p.add_argument("--dry-run", action="store_true",
                   help="Show what would change; write nothing.")
    p.add_argument("-y", "--yes", action="store_true",
                   help="Assume defaults; do not prompt (non-interactive).")
    p.add_argument("--force", action="store_true",
                   help="Overwrite an existing 'matlab' server without asking.")
    p.add_argument("--config-path", default=None,
                   help="Write to this exact config.toml (overrides --scope).")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("-q", "--quiet", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    global _QUIET, _VERBOSE
    args = build_parser().parse_args(argv)
    _QUIET, _VERBOSE = args.quiet, args.verbose
    try:
        if args.uninstall:
            return do_uninstall(args)
        return do_install(args)
    except CliError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:  # pragma: no cover
        print("\nAborted.", file=sys.stderr)
        return EXIT_BAD_INPUT


if __name__ == "__main__":
    sys.exit(main())
