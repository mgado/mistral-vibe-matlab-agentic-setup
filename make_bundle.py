#!/usr/bin/env python3
"""
make_bundle.py -- assemble (and zip) the self-contained Vibe<->MATLAB setup bundle.

Produces `vibe-matlab-setup/` (and `vibe-matlab-setup.zip`): a folder you can hand
to an end user who then has EVERYTHING needed to wire Mistral Vibe to MATLAB --
they just open MATLAB and run `INSTALL`.

Layout produced:
    vibe-matlab-setup/
      INSTALL.m, setup_vibe_matlab.py, setupVibeAgenticToolkit.m, requirements.txt
      README.md, VIBE_SETUP_GUIDE.md
      bundled-toolkits/                 <- OFFLINE FALLBACK (used only if download fails)
        mcp-server/   win64.exe + glnxa64 + maca64 + maci64 + .mltbx (sha256-verified)
        matlab-agentic-toolkit/ ...     (full checkout, minus .git)
        simulink-agentic-toolkit/ ...   (full tools/ tree, minus .git)

Offline binaries are pinned to BUNDLED_PIN_VERSION and verified against the sha256
digests in the committed release-latest.json. At RUNTIME the installer still tries
to fetch the latest from GitHub first; the bundle is the no-network safety net.

Usage:
    python make_bundle.py                 # build + zip
    python make_bundle.py --no-zip        # build the folder only
    python make_bundle.py --force         # re-download even if binaries verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path

import setup_vibe_matlab as svm

REPO = Path(__file__).resolve().parent
PLATFORMS = ["win64", "glnxa64", "maca64", "maci64"]

SCRIPTS = ["setup_vibe_matlab.py", "setupVibeAgenticToolkit.m", "INSTALL.m",
           "requirements.txt"]
DOC_COPIES = [  # (candidate sources, name in bundle) -- first existing wins
    (["README.md"], "README.md"),
    (["VIBE_SETUP_GUIDE.md"], "VIBE_SETUP_GUIDE.md"),
]


def _long(p) -> str:
    """Windows long-path (\\\\?\\) prefix so deep +sage paths don't hit MAX_PATH."""
    ap = os.path.abspath(str(p))
    if os.name == "nt" and not ap.startswith("\\\\?\\"):
        return "\\\\?\\" + ap
    return ap


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(_long(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copyfile(src, dst) -> None:
    os.makedirs(_long(Path(dst).parent), exist_ok=True)
    shutil.copyfile(_long(src), _long(dst))


def _copytree_no_git(src, dst) -> int:
    src, dst = Path(src), Path(dst)
    if Path(_long(dst)).exists():
        shutil.rmtree(_long(dst), ignore_errors=True)
    count = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != ".git"]
        target = dst / Path(root).relative_to(src)
        os.makedirs(_long(target), exist_ok=True)
        for fn in files:
            _copyfile(Path(root) / fn, target / fn)
            count += 1
    return count


def _read_manifest(mcp_src: Path):
    """Return ({asset_name: (url, sha256)}, tag) from the committed release JSON."""
    manifest = mcp_src / "release-latest.json"
    if not manifest.is_file():
        raise SystemExit(
            f"missing {manifest}.\nmake_bundle.py is a MAINTAINER tool: it needs a "
            "populated toolkit (with the release manifest) at --toolkit-src. Run "
            "`python setup_vibe_matlab.py --download` first, or pass --toolkit-src.")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    out = {}
    for a in data.get("assets", []):
        digest = (a.get("digest") or "").removeprefix("sha256:")
        out[a["name"]] = (a.get("browser_download_url"), digest)
    return out, data.get("tag_name", svm.BUNDLED_PIN_VERSION)


def populate_mcp(bundle_mcp: Path, src_mcp: Path, force: bool) -> None:
    manifest, tag = _read_manifest(src_mcp)
    bundle_mcp.mkdir(parents=True, exist_ok=True)
    # The pinned offline set uses the v0.10.x ("core-server") asset names.
    wanted = [svm.SERVER_BINARY_NAMES[p][0] for p in PLATFORMS]
    wanted += [n for n in manifest if n.lower().endswith(".mltbx")]
    for name in wanted:
        if name not in manifest:
            print(f"  WARNING: {name} not in manifest; skipping")
            continue
        url, digest = manifest[name]
        dest = bundle_mcp / name
        if dest.is_file() and not force and digest and _sha256(dest) == digest:
            print(f"  [skip] {name} (present, sha256 verified)")
            continue
        src_file = src_mcp / name
        if src_file.is_file() and digest and _sha256(src_file) == digest:
            _copyfile(src_file, dest)
            print(f"  [copy] {name} (sha256 verified)")
        elif url:
            svm._download_file(url, dest, digest or None)
        else:
            print(f"  WARNING: no source or URL for {name}")
            continue
        if not name.lower().endswith((".exe", ".mltbx")):
            svm.make_binary_runnable(dest)  # no-op on Windows; runtime re-applies
    (bundle_mcp / ".server-version").write_text(tag, encoding="utf-8")
    print(f"  pinned offline server version: {tag}")


def populate_toolkits(bundled: Path, src: Path) -> None:
    for name in ("matlab-agentic-toolkit", "simulink-agentic-toolkit"):
        s = src / name
        if not s.is_dir():
            raise SystemExit(
                f"missing {s}. Fetch the toolkits first, e.g.:\n"
                f"  python setup_vibe_matlab.py --download --toolkit-version "
                f"{svm.BUNDLED_PIN_VERSION} --offline-after  (or git clone them)")
        n = _copytree_no_git(s, bundled / name)
        print(f"  copied {name} ({n} files, minus .git)")


def verify_bundle(bundled: Path) -> bool:
    okay = True
    for p in PLATFORMS:
        b = svm.find_server_binary(bundled / svm.MCP_SERVER_SUBDIR, p)
        print(f"  binary[{p}]: {('OK ' + b.name) if b else 'MISSING'}")
        okay = okay and b is not None
    sentinel = bundled / svm.TOOLS_TREE_SENTINEL
    print(f"  tools/ tree sentinel (registry.json): {'OK' if sentinel.is_file() else 'MISSING'}")
    okay = okay and sentinel.is_file()
    mltbx = list((bundled / svm.MCP_SERVER_SUBDIR).glob("*.mltbx"))
    print(f"  MATLAB toolbox (.mltbx): {'OK' if mltbx else 'MISSING'}")
    okay = okay and bool(mltbx)
    for g, n in svm.SKILL_GROUPS:
        d = bundled / g
        cnt = svm.count_skills(d)
        print(f"  skills {Path(g).name}: {cnt} (expected {n})")
        okay = okay and d.is_dir() and cnt > 0
    return okay


def zip_dir(folder: Path, zip_path: Path) -> Path:
    base = Path(folder).name
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(folder):
            for fn in files:
                full = Path(root) / fn
                arc = base / full.relative_to(folder)
                z.write(_long(full), str(arc))
    return zip_path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build the Vibe<->MATLAB setup bundle.")
    ap.add_argument("--out", default=str(REPO / "vibe-matlab-setup"))
    ap.add_argument("--toolkit-src", default=str(REPO / svm.DEFAULT_TOOLKIT_DIRNAME))
    ap.add_argument("--force", action="store_true",
                    help="re-download binaries even if they verify")
    ap.add_argument("--no-zip", action="store_true")
    a = ap.parse_args(argv)

    bundle, src = Path(a.out), Path(a.toolkit_src)
    print(f"Assembling bundle in {bundle}")
    bundle.mkdir(parents=True, exist_ok=True)

    for s in SCRIPTS:
        if not (REPO / s).is_file():
            raise SystemExit(f"missing required file {s} (create it before bundling).")
        _copyfile(REPO / s, bundle / Path(s).name)
        print(f"  [script] {s}")
    for candidates, dst_name in DOC_COPIES:
        src = next((REPO / c for c in candidates if (REPO / c).is_file()), None)
        if src is not None:
            _copyfile(src, bundle / dst_name)
            print(f"  [doc] {dst_name}")
        else:
            print(f"  WARNING: no source doc for {dst_name}; skipping")

    bundled = bundle / "bundled-toolkits"
    print("Populating offline server binaries (pinned, sha256-verified) ...")
    populate_mcp(bundled / svm.MCP_SERVER_SUBDIR, src / svm.MCP_SERVER_SUBDIR, a.force)
    print("Copying full toolkit trees (minus .git) ...")
    populate_toolkits(bundled, src)

    print("Verifying bundle completeness ...")
    if not verify_bundle(bundled):
        raise SystemExit("Bundle verification FAILED -- see MISSING items above.")
    print("Bundle verification PASSED.")

    if not a.no_zip:
        zip_path = Path(str(bundle) + ".zip")
        if zip_path.exists():
            zip_path.unlink()
        zip_dir(bundle, zip_path)
        print(f"Wrote {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)")
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
