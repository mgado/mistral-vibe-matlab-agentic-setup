"""
Offline unit tests for setup_vibe_matlab.py.

These exercise the pure config-merge / dedupe / idempotency / round-trip /
asset-selection logic. NO network, NO Vibe, NO MATLAB required.

Run:  pytest tests/test_setup_vibe_matlab.py -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make the repo-root module importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import setup_vibe_matlab as svm  # noqa: E402

needs_writer = pytest.mark.skipif(
    svm._toml_write is None, reason="tomli-w not installed (pip install tomli-w)")


# --------------------------------------------------------------------------- #
# canonical paths / dedupe
# --------------------------------------------------------------------------- #

def test_canonical_collapses_separator_and_case(tmp_path):
    a = tmp_path / "Skills" / "matlab-core"
    a.mkdir(parents=True)
    forward = str(a).replace("\\", "/")
    back = str(a).replace("/", "\\")
    assert svm.canonical(forward) == svm.canonical(back)
    # trailing slash + relative-ish forms collapse too
    assert svm.canonical(str(a) + "/") == svm.canonical(str(a))


def test_add_skill_paths_dedupes_mixed_forms():
    base = "C:/tk/skills-catalog/matlab-core"
    cfg = {"skill_paths": [base]}
    # same dir, different separators/case -> no addition
    added = svm.add_skill_paths(cfg, [base.replace("/", "\\")])
    assert added == []
    assert len(cfg["skill_paths"]) == 1
    # a genuinely new dir is appended, stored forward-slashed
    new = "C:/tk/skills-catalog/model-based-design-core"
    added = svm.add_skill_paths(cfg, [new.replace("/", "\\")])
    assert added == [new.replace("/", "\\")]
    assert cfg["skill_paths"][-1] == new  # normalized to posix


# --------------------------------------------------------------------------- #
# mcp_servers upsert
# --------------------------------------------------------------------------- #

def _entry(command="srv.exe", mode="launch"):
    return svm.build_server_entry(mode, command, "tools.json", "C:/MATLAB", False)


def test_upsert_add_replace_unchanged():
    cfg = {"mcp_servers": []}
    assert svm.upsert_mcp_server(cfg, _entry(), force=False, assume_yes=True) == "added"
    assert len(cfg["mcp_servers"]) == 1
    # identical entry -> unchanged (idempotent)
    assert svm.upsert_mcp_server(cfg, _entry(), force=False, assume_yes=True) == "unchanged"
    # same name, different args -> replaced in place (still one entry)
    attach = _entry(mode="attach")
    assert svm.upsert_mcp_server(cfg, attach, force=False, assume_yes=True) == "replaced"
    assert len(cfg["mcp_servers"]) == 1
    assert cfg["mcp_servers"][0]["args"][0].startswith("--matlab-session-mode")


def test_upsert_preserves_other_servers():
    cfg = {"mcp_servers": [{"name": "other", "command": "x"}]}
    svm.upsert_mcp_server(cfg, _entry(), force=False, assume_yes=True)
    names = {s["name"] for s in cfg["mcp_servers"]}
    assert names == {"other", "matlab"}


def test_upsert_foreign_clobber_guard():
    cfg = {"mcp_servers": [{"name": "matlab", "transport": "stdio",
                            "command": "USER-OWNED-server", "args": []}]}
    # different command, no force, non-interactive -> refuse
    with pytest.raises(svm.CliError):
        svm.upsert_mcp_server(cfg, _entry(command="ours.exe"),
                              force=False, assume_yes=False)
    # with force -> replace
    assert svm.upsert_mcp_server(cfg, _entry(command="ours.exe"),
                                 force=True, assume_yes=False) == "replaced"
    assert cfg["mcp_servers"][0]["command"] == "ours.exe"


# --------------------------------------------------------------------------- #
# server entry shape
# --------------------------------------------------------------------------- #

def test_build_server_entry_launch():
    e = svm.build_server_entry("launch", "srv.exe", "t.json", "C:/MATLAB/R2025b", False)
    assert e["name"] == "matlab"
    assert e["transport"] == "stdio"
    assert e["args"] == ["--matlab-root", "C:/MATLAB/R2025b"]
    assert "env" not in e


def test_build_server_entry_attach_equals_form():
    e = svm.build_server_entry("attach", "srv.exe", "C:/tk/tools.json", None, False)
    assert e["args"] == ["--matlab-session-mode=existing",
                         "--extension-file=C:/tk/tools.json"]
    assert "env" not in e  # default: no env (matches proven config)


def test_build_server_entry_attach_win_env_optin():
    e = svm.build_server_entry("attach", "srv.exe", "t.json", None, True)
    assert "WINDIR" in e["env"]


# --------------------------------------------------------------------------- #
# uninstall (surgical removal)
# --------------------------------------------------------------------------- #

def test_remove_integration_is_surgical():
    cfg = {
        "mcp_servers": [{"name": "matlab", "command": "x"},
                        {"name": "keepme", "command": "y"}],
        "skill_paths": ["C:/tk/skills-catalog/matlab-core",
                        "C:/tk/skills-catalog/model-based-design-core",
                        "C:/mine/my-skills"],
    }
    groups = ["C:/tk/skills-catalog/matlab-core",
              "C:/tk/skills-catalog/model-based-design-core"]
    removed_server, removed_paths = svm.remove_integration(cfg, groups)
    assert removed_server is True
    assert removed_paths == 2
    assert [s["name"] for s in cfg["mcp_servers"]] == ["keepme"]
    assert cfg["skill_paths"] == ["C:/mine/my-skills"]


# --------------------------------------------------------------------------- #
# write / round-trip
# --------------------------------------------------------------------------- #

@needs_writer
def test_write_and_roundtrip(tmp_path):
    target = tmp_path / ".vibe" / "config.toml"
    cfg = {"active_model": "m", "mcp_servers": [], "skill_paths": []}
    svm.upsert_mcp_server(cfg, _entry(mode="attach"), force=False, assume_yes=True)
    svm.add_skill_paths(cfg, ["C:/tk/skills-catalog/matlab-core",
                              "C:/tk/skills-catalog/model-based-design-core"])
    backup = svm.write_config(target, cfg, dry_run=False)
    assert backup is None  # no prior file -> no backup
    again = svm.load_toml(target)
    entry = next(s for s in again["mcp_servers"] if s["name"] == "matlab")
    assert entry["transport"] == "stdio"
    assert entry["args"][0] == "--matlab-session-mode=existing"
    assert len(again["skill_paths"]) == 2


@needs_writer
def test_write_makes_backup_second_time(tmp_path):
    target = tmp_path / "config.toml"
    svm.write_config(target, {"a": 1}, dry_run=False)
    backup = svm.write_config(target, {"a": 2}, dry_run=False)
    assert backup is not None and backup.exists()
    assert ".bak." in backup.name


# --------------------------------------------------------------------------- #
# base-config loading / scope semantics
# --------------------------------------------------------------------------- #

@needs_writer
def test_project_scope_clones_user_config(tmp_path, monkeypatch):
    user = tmp_path / "user.toml"
    svm.write_config(user, {"providers": [{"name": "mistral"}], "mcp_servers": [],
                            "skill_paths": []}, dry_run=False)
    monkeypatch.setattr(svm, "user_config_path", lambda: user)
    target = tmp_path / "proj" / ".vibe" / "config.toml"
    cfg, existed = svm.load_base_config("project", target, bootstrap=False)
    assert existed is False
    # cloned -> carries the user's providers (self-contained)
    assert cfg["providers"][0]["name"] == "mistral"


def test_missing_config_raises_without_bootstrap(tmp_path, monkeypatch):
    monkeypatch.setattr(svm, "user_config_path", lambda: tmp_path / "nope.toml")
    target = tmp_path / "proj" / "config.toml"
    with pytest.raises(svm.CliError) as ei:
        svm.load_base_config("project", target, bootstrap=False)
    assert ei.value.code == svm.EXIT_MISSING_PREREQ


def test_missing_config_bootstrap_skeleton(tmp_path, monkeypatch):
    monkeypatch.setattr(svm, "user_config_path", lambda: tmp_path / "nope.toml")
    target = tmp_path / "config.toml"
    cfg, existed = svm.load_base_config("user", target, bootstrap=True)
    assert existed is False
    assert any(p["name"] == "mistral" for p in cfg["providers"])


# --------------------------------------------------------------------------- #
# release-asset selection (handles the v0.11 rename)
# --------------------------------------------------------------------------- #

def test_select_assets_old_naming():
    rel = {"tag_name": "v0.10.1", "assets": [
        {"name": "matlab-mcp-core-server-win64.exe", "browser_download_url": "u"},
        {"name": "matlab-mcp-core-server-glnxa64", "browser_download_url": "u"},
        {"name": "MATLABMCPCoreServerToolbox.mltbx", "browser_download_url": "u"},
    ]}
    server, mltbx = svm._select_release_assets(rel, "win64")
    assert server["name"] == "matlab-mcp-core-server-win64.exe"
    assert mltbx["name"].endswith(".mltbx")


def test_select_assets_new_naming_v011():
    rel = {"tag_name": "v0.11.0", "assets": [
        {"name": "matlab-mcp-server-windows-x64.exe", "browser_download_url": "u"},
        {"name": "matlab-mcp-server-linux-x64", "browser_download_url": "u"},
        {"name": "matlab-mcp-server-darwin-arm64", "browser_download_url": "u"},
        {"name": "MATLABMCPServerToolbox.mltbx", "browser_download_url": "u"},
    ]}
    assert svm._select_release_assets(rel, "win64")[0]["name"] == \
        "matlab-mcp-server-windows-x64.exe"
    assert svm._select_release_assets(rel, "maca64")[0]["name"] == \
        "matlab-mcp-server-darwin-arm64"


def test_select_assets_future_rename_loose_match():
    rel = {"tag_name": "v9", "assets": [
        {"name": "matlab-mcp-server-linux-amd64", "browser_download_url": "u"},
    ]}
    server, _ = svm._select_release_assets(rel, "glnxa64")
    assert server["name"] == "matlab-mcp-server-linux-amd64"


def test_select_assets_none_raises():
    rel = {"tag_name": "v9", "assets": [{"name": "readme.txt",
                                         "browser_download_url": "u"}]}
    with pytest.raises(svm.CliError):
        svm._select_release_assets(rel, "win64")


# --------------------------------------------------------------------------- #
# filesystem resolution helpers
# --------------------------------------------------------------------------- #

def test_find_server_binary_old_and_new(tmp_path):
    mcp = tmp_path / "mcp-server"
    mcp.mkdir()
    (mcp / "matlab-mcp-core-server-win64.exe").write_text("x")
    assert svm.find_server_binary(mcp, "win64").name == \
        "matlab-mcp-core-server-win64.exe"

    mcp2 = tmp_path / "mcp2"
    mcp2.mkdir()
    (mcp2 / "matlab-mcp-server-windows-x64.exe").write_text("x")
    assert svm.find_server_binary(mcp2, "win64").name == \
        "matlab-mcp-server-windows-x64.exe"


def test_find_server_binary_ignores_mltbx(tmp_path):
    mcp = tmp_path / "mcp"
    mcp.mkdir()
    (mcp / "MATLABMCPCoreServerToolbox.mltbx").write_text("x")
    assert svm.find_server_binary(mcp, "win64") is None


def test_count_skills(tmp_path):
    group = tmp_path / "matlab-core"
    for name in ("matlab-debugging", "matlab-testing", "matlab-review-code"):
        (group / name).mkdir(parents=True)
        (group / name / "SKILL.md").write_text("---\nname: x\n---\n")
    # a directory without SKILL.md should NOT count
    (group / "not-a-skill").mkdir()
    assert svm.count_skills(group) == 3


# --------------------------------------------------------------------------- #
# CLI parsing smoke
# --------------------------------------------------------------------------- #

def test_parser_defaults():
    args = svm.build_parser().parse_args([])
    assert args.mode == "launch"
    assert args.scope is None
    assert args.verify == "offline"
    assert args.toolkit_version == svm.DEFAULT_SERVER_VERSION


def test_parser_attach_project():
    args = svm.build_parser().parse_args(
        ["--mode", "attach", "--scope", "project", "--yes"])
    assert args.mode == "attach" and args.scope == "project" and args.yes


def test_parser_new_flags():
    args = svm.build_parser().parse_args(
        ["--offline", "--bundled-root", "X", "--emit-resolved", "r.json"])
    assert args.offline and args.bundled_root == "X" and args.emit_resolved == "r.json"
    # --reuse is an alias for --offline
    assert svm.build_parser().parse_args(["--reuse"]).offline is True


# --------------------------------------------------------------------------- #
# built-in TOML writer (used when tomli-w is absent -> bundle needs no pip)
# --------------------------------------------------------------------------- #

import tomllib  # noqa: E402  (3.11+ stdlib; this repo targets 3.11+)


def test_builtin_toml_writer_roundtrip(monkeypatch):
    monkeypatch.setattr(svm, "_toml_write", None)  # force the built-in writer
    cfg = {
        "active_model": "mistral-medium-3.5",
        "api_timeout": 720.0,
        "enable_telemetry": True,
        "auto_compact_threshold": 200000,
        "tool_paths": [],
        "skill_paths": ["C:/a/matlab-core", "C:/b/model-based-design-core"],
        "applied_migrations": ["bash_read_only_defaults_v1"],
        "mcp_servers": [
            {"name": "matlab", "transport": "stdio", "command": "C:/s.exe",
             "args": ["--matlab-session-mode=existing", "--extension-file=C:/t.json"],
             "env": {"WINDIR": "C:\\Windows"}},
            {"name": "other", "transport": "stdio", "command": "o", "args": []},
        ],
        "experiment_overrides": {},
        "providers": [{"name": "mistral", "api_base": "https://x",
                       "extra_headers": {}}],
        "tools": {"bash": {"permission": "ask", "allowlist": ["cd", "dir"]},
                  "grep": {"permission": "always",
                           "sensitive_patterns": ["**/.env"]}},
        "session_logging": {"save_dir": "C:\\Users\\x\\.vibe\\logs",
                            "enabled": True},
    }
    out = svm.dumps_toml(cfg)
    assert tomllib.loads(out) == cfg  # lossless round-trip without tomli-w


def test_builtin_writer_roundtrips_the_real_config(monkeypatch):
    real = Path(__file__).resolve().parent.parent / ".vibe" / "config.toml"
    if not real.is_file():
        pytest.skip("no project .vibe/config.toml to round-trip")
    data = tomllib.loads(real.read_text(encoding="utf-8"))
    monkeypatch.setattr(svm, "_toml_write", None)
    assert tomllib.loads(svm.dumps_toml(data)) == data


# --------------------------------------------------------------------------- #
# completeness sentinel + resolution precedence
# --------------------------------------------------------------------------- #

def _make_args(**over):
    args = svm.build_parser().parse_args([])
    for k, v in over.items():
        setattr(args, k, v)
    return args


def test_toolkit_is_present_requires_tools_tree(tmp_path):
    root = tmp_path / "tk"
    (root / "mcp-server").mkdir(parents=True)
    (root / "mcp-server" / "matlab-mcp-core-server-win64.exe").write_text("x")
    tools = root / "simulink-agentic-toolkit" / "tools"
    tools.mkdir(parents=True)
    (tools / "tools.json").write_text("{}")
    for g, _ in svm.SKILL_GROUPS:
        (root / g).mkdir(parents=True)
    # tools.json alone is NOT enough -> would false-green the broken offline bundle
    assert svm.toolkit_is_present(root, "win64") is False
    (tools / "registry.json").write_text("{}")  # the +sage tree sentinel
    assert svm.toolkit_is_present(root, "win64") is True


def test_resolve_offline_prefers_existing_then_bundled(tmp_path, monkeypatch):
    existing, bundled = tmp_path / "existing", tmp_path / "bundled"
    present = set()
    monkeypatch.setattr(svm, "default_toolkit_root", lambda: existing)
    monkeypatch.setattr(svm, "toolkit_is_present",
                        lambda root, pk: svm.canonical(root) in present)
    args = _make_args(offline=True, bundled_root=str(bundled))
    with pytest.raises(svm.CliError):           # neither present
        svm.resolve_toolkit(args, "win64", True)
    present.add(svm.canonical(existing))         # existing wins
    assert svm.resolve_toolkit(args, "win64", True)[1] == "existing"
    present.clear()
    present.add(svm.canonical(bundled))          # only bundled
    assert svm.resolve_toolkit(args, "win64", True)[1] == "bundled"


def test_resolve_explicit_requires_complete(tmp_path, monkeypatch):
    args = _make_args(toolkit_root=str(tmp_path / "tk"))
    monkeypatch.setattr(svm, "toolkit_is_present", lambda root, pk: False)
    with pytest.raises(svm.CliError):
        svm.resolve_toolkit(args, "win64", True)
    monkeypatch.setattr(svm, "toolkit_is_present", lambda root, pk: True)
    assert svm.resolve_toolkit(args, "win64", True)[1] == "explicit"


def test_resolve_auto_download_then_fallback(tmp_path, monkeypatch):
    default, bundled = tmp_path / "dl", tmp_path / "bundled"
    monkeypatch.setattr(svm, "default_toolkit_root", lambda: default)
    state = {"present": {svm.canonical(bundled)}}
    monkeypatch.setattr(svm, "toolkit_is_present",
                        lambda root, pk: svm.canonical(root) in state["present"])
    args = _make_args(bundled_root=str(bundled))
    # download fails -> falls back to bundled
    monkeypatch.setattr(svm, "_ensure_latest",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no net")))
    assert svm.resolve_toolkit(args, "win64", True)[1] == "bundled"
    # download succeeds -> default becomes present -> "downloaded"
    monkeypatch.setattr(svm, "_ensure_latest", lambda *a, **k: None)
    state["present"].add(svm.canonical(default))
    assert svm.resolve_toolkit(args, "win64", True)[1] == "downloaded"


def test_fetch_release_tries_new_repo_first(monkeypatch):
    calls = []

    def fake(url):
        calls.append(url)
        if "matlab-mcp-server/" in url:        # new repo name
            return {"tag_name": "v0.11.0"}
        raise RuntimeError("404")

    monkeypatch.setattr(svm, "_http_get_json", fake)
    assert svm._fetch_release("latest")["tag_name"] == "v0.11.0"
    assert "matlab-mcp-server/releases/latest" in calls[0]


def test_fetch_release_falls_back_to_old_repo(monkeypatch):
    def fake(url):
        if "core-server" in url:               # old repo name
            return {"tag_name": "v0.10.1"}
        raise RuntimeError("404 on new repo")

    monkeypatch.setattr(svm, "_http_get_json", fake)
    assert svm._fetch_release("latest")["tag_name"] == "v0.10.1"


def test_builtin_toml_writer_escapes_control_chars(monkeypatch):
    # Raw C0 control chars / DEL are illegal in TOML -> must be \-escaped.
    monkeypatch.setattr(svm, "_toml_write", None)
    cfg = {"k": "a\bb\fc\x00d\x1fe\x7ff", "path": "C:\\X\\Y\\", "skill_paths": ["a"]}
    assert tomllib.loads(svm.dumps_toml(cfg)) == cfg


def test_resolve_toolkit_absolutizes_relative_root(monkeypatch):
    # A relative --toolkit-root must resolve to an absolute path so the written
    # config works regardless of Vibe's working directory.
    monkeypatch.setattr(svm, "toolkit_is_present", lambda root, pk: True)
    args = _make_args(toolkit_root="external-toolkits-latest")
    root, src = svm.resolve_toolkit(args, "win64", True)
    assert src == "explicit" and Path(root).is_absolute()
