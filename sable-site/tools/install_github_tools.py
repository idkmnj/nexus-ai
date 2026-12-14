#!/usr/bin/env python3
"""Sable GitHub tools installer (batches 1-7, 2026-12-14).

Downloads pinned, permissively-licensed, medium/light release binaries from
GitHub only (plus the Piper female voice model from its official HF repo,
disclosed in the manifest), verifies SHA-256 against the committed manifest
when hashes are known, extracts only the named binaries, and keeps upstream
license texts. No API keys, no accounts, no auto-allow: installing a tool
never grants it permission to run -- every run still needs explicit
per-call approval in Sable.

Usage:
  python3 tools/install_github_tools.py              # all batches
  python3 tools/install_github_tools.py --batch 1
  python3 tools/install_github_tools.py --check      # verify only
  python3 tools/install_github_tools.py --record     # (re)write manifest hashes
"""
import argparse, bz2, gzip, hashlib, io, json, os, shutil, sys, tarfile, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = {"User-Agent": "sable-github-tools-installer"}

# name: repo, tag, asset, binary-in-archive (basename), out-name, license
SPECS = {
 "github-batch1": {
  "uv":       ("astral-sh/uv", "0.13.15", "uv-x86_64-unknown-linux-gnu.tar.gz", "uv", "uv", "MIT OR Apache-2.0"),
  "just":     ("casey/just", "1.59.0", "just-1.59.0-x86_64-unknown-linux-musl.tar.gz", "just", "just", "CC0-1.0"),
  "hyperfine":("sharkdp/hyperfine", "v2.0.0", "hyperfine-v2.0.0-x86_64-unknown-linux-gnu.tar.gz", "hyperfine", "hyperfine", "MIT OR Apache-2.0"),
  "duckdb":   ("duckdb/duckdb", "v2.0.1", "duckdb-cli-linux-amd64.tar.gz", "duckdb", "duckdb", "MIT"),
  "miller":   ("johnkerl/miller", "v6.24.0", "miller-6.24.0-linux-amd64.tar.gz", "mlr", "mlr", "BSD-2-Clause"),
  "yq":       ("mikefarah/yq", "v4.55.1", "yq_linux_amd64.tar.gz", "yq_linux_amd64", "yq", "MIT"),
  "zizmor":   ("zizmorcore/zizmor", "v1.33.1", "zizmor-x86_64-unknown-linux-gnu.tar.gz", "zizmor", "zizmor", "MIT"),
  "age":      ("FiloSottile/age", "v1.4.0", "age-v1.4.0-linux-amd64.tar.gz", "age", "age", "BSD-3-Clause"),
  "gitleaks": ("gitleaks/gitleaks", "v8.30.1", "gitleaks_8.30.1_linux_x64.tar.gz", "gitleaks", "gitleaks", "MIT"),
 },
 "github-batch2": {
  "ruff":     ("astral-sh/ruff", "0.17.7", "ruff-x86_64-unknown-linux-gnu.tar.gz", "ruff", "ruff", "MIT"),
  "ripgrep":  ("BurntSushi/ripgrep", "16.0.0", "ripgrep-16.0.0-x86_64-unknown-linux-musl.tar.gz", "rg", "rg", "MIT OR Unlicense"),
  "jq":       ("jqlang/jq", "jq-1.8.2", "jq-linux-amd64", "jq-linux-amd64", "jq", "MIT"),
  "typst":    ("typst/typst", "v0.15.1", "typst-x86_64-unknown-linux-musl.tar.xz", "typst", "typst", "Apache-2.0"),
  "pastel":   ("sharkdp/pastel", "v0.12.0", "pastel-v0.12.0-x86_64-unknown-linux-gnu.tar.gz", "pastel", "pastel", "MIT OR Apache-2.0"),
  "oxipng":   ("oxipng/oxipng", "v10.2.1", "oxipng-10.2.1-x86_64-unknown-linux-gnu.tar.gz", "oxipng", "oxipng", "MIT"),
  "resvg":    ("linebender/resvg", "v0.51.0", "resvg-linux-x86_64.tar.gz", "resvg", "resvg", "MIT OR Apache-2.0"),
  "zola":     ("getzola/zola", "v0.23.6", "zola-v0.23.6-x86_64-unknown-linux-gnu.tar.gz", "zola", "zola", "MIT"),
  "vale":     ("errata-ai/vale", "v3.31.0", "vale_3.31.0_Linux_64-bit.tar.gz", "vale", "vale", "MIT"),
  "minisign": ("jedisct1/minisign", "2.0.1", "minisign-2.0.1-linux.tar.gz", "minisign", "minisign", "ISC"),
  "restic":   ("restic/restic", "v0.20.0", "restic_0.20.0_linux_amd64.bz2", "restic_0.20.0_linux_amd64", "restic", "BSD-2-Clause"),
  "d2":       ("terrastruct/d2", "v0.11.0", "d2-v0.11.0-linux-amd64.tar.gz", "d2", "d2", "MPL-2.0"),
  "xh":       ("ducaale/xh", "v0.26.3", "xh-v0.26.3-x86_64-unknown-linux-musl.tar.gz", "xh", "xh", "MIT"),
  "syft":     ("anchore/syft", "v1.57.2", "syft_1.57.2_linux_amd64.tar.gz", "syft", "syft", "Apache-2.0"),
  "piper":    ("rhasspy/piper", "2023.11.14-2", "piper_linux_x86_64.tar.gz", "piper", "piper", "MIT"),
  "godot":    ("godotengine/godot", "4.8-stable", "Godot_v4.8-stable_linux.x86_64.zip", "Godot_v4.8-stable_linux.x86_64", "godot", "MIT"),
 },
 "github-batch3": {
  "delta":    ("dandavison/delta", "0.23.0", "delta-0.23.0-x86_64-unknown-linux-gnu.tar.gz", "delta", "delta", "MIT"),
  "fd":       ("sharkdp/fd", "v10.5.2", "fd-v10.5.2-x86_64-unknown-linux-gnu.tar.gz", "fd", "fd", "MIT OR Apache-2.0"),
  "lychee":   ("lycheeverse/lychee", "lychee-v0.24.2", "lychee-x86_64-unknown-linux-gnu.tar.gz", "lychee", "lychee", "MIT OR Apache-2.0"),
  "pdfcpu":   ("pdfcpu/pdfcpu", "v0.16.4", "pdfcpu_0.16.4_Linux_x86_64.tar.xz", "pdfcpu", "pdfcpu", "Apache-2.0"),
  "scc":      ("boyter/scc", "v4.1.0", "scc_Linux_x86_64.tar.gz", "scc", "scc", "MIT"),
  "gron":     ("tomnomnom/gron", "v0.7.1", "gron-linux-amd64-0.7.1.tgz", "gron", "gron", "MIT"),
  "sd":       ("chmln/sd", "v1.1.0", "sd-v1.1.0-x86_64-unknown-linux-gnu.tar.gz", "sd", "sd", "MIT"),
  "htmlq":    ("mgdm/htmlq", "v0.4.0", "htmlq-x86_64-linux.tar.gz", "htmlq", "htmlq", "MIT"),
 },

 "github-batch4": {
  "bat":      ("sharkdp/bat", "v0.27.0", "bat-v0.27.0-x86_64-unknown-linux-gnu.tar.gz", "bat", "bat", "MIT OR Apache-2.0"),
  "shfmt":    ("mvdan/sh", "v3.12.0", "shfmt_v3.12.0_linux_amd64", "shfmt_v3.12.0_linux_amd64", "shfmt", "BSD-3-Clause"),
  "taplo":    ("tamasfe/taplo", "0.10.0", "taplo-linux-x86_64.gz", "taplo", "taplo", "MIT"),
  "actionlint":("rhysd/actionlint", "v1.7.7", "actionlint_1.7.7_linux_amd64.tar.gz", "actionlint", "actionlint", "MIT"),
  "cue":      ("cue-lang/cue", "v0.14.1", "cue_v0.14.1_linux_amd64.tar.gz", "cue", "cue", "Apache-2.0"),
  "dasel":    ("TomWright/dasel", "v2.8.1", "dasel_linux_amd64", "dasel_linux_amd64", "dasel", "MIT"),
 },
 "github-batch5": {
  "minify":   ("tdewolff/minify", "v2.24.3", "minify_linux_amd64.tar.gz", "minify", "minify", "MIT"),
  "glow":     ("charmbracelet/glow", "v2.1.1", "glow_2.1.1_Linux_x86_64.tar.gz", "glow", "glow", "MIT"),
  "marp":     ("marp-team/marp-cli", "v4.2.3", "marp-cli-v4.2.3-linux.tar.gz", "marp", "marp", "MIT"),
  "caddy":    ("caddyserver/caddy", "v2.10.2", "caddy_2.10.2_linux_amd64.tar.gz", "caddy", "caddy", "Apache-2.0"),
  "ouch":     ("ouch-org/ouch", "0.6.1", "ouch-x86_64-unknown-linux-gnu.tar.gz", "ouch", "ouch", "MIT OR Apache-2.0"),
  "eza":      ("eza-community/eza", "v0.23.4", "eza_x86_64-unknown-linux-gnu.tar.gz", "eza", "eza", "MIT"),
 },
 "github-batch6": {
  "fend":     ("printfn/fend", "v1.5.6", "fend-1.5.6-linux-x86_64-gnu.zip", "fend", "fend", "MIT"),
  "gltfpack": ("zeux/meshoptimizer", "v0.24", "gltfpack-ubuntu.zip", "gltfpack", "gltfpack", "MIT"),
  "pmtiles":  ("protomaps/go-pmtiles", "v1.28.2", "go-pmtiles_1.28.2_Linux_x86_64.tar.gz", "pmtiles", "pmtiles", "BSD-3-Clause"),
  "typos":    ("crate-ci/typos", "v1.40.0", "typos-v1.40.0-x86_64-unknown-linux-musl.tar.gz", "typos", "typos", "MIT OR Apache-2.0"),
  "biome":    ("biomejs/biome", "@biomejs/biome@2.3.0", "biome-linux-x64", "biome-linux-x64", "biome", "MIT OR Apache-2.0"),
  "avifenc":  ("AOMediaCodec/libavif", "v1.3.0", "linux-artifacts.zip", "avifenc", "avifenc", "BSD-2-Clause"),
 },
 "github-batch7": {
  "cyclonedx":("CycloneDX/cyclonedx-cli", "v0.30.0", "cyclonedx-linux-x64", "cyclonedx-linux-x64", "cyclonedx", "Apache-2.0"),
  "tfsec":    ("aquasecurity/tfsec", "v1.28.14", "tfsec-linux-amd64", "tfsec-linux-amd64", "tfsec", "MIT"),
  "revive":   ("mgechev/revive", "v1.7.0", "revive_linux_amd64.tar.gz", "revive", "revive", "MIT"),
  "tofu":     ("opentofu/opentofu", "v1.10.6", "tofu_1.10.6_linux_amd64.zip", "tofu", "tofu", "MPL-2.0"),
  "kustomize":("kubernetes-sigs/kustomize", "kustomize/v5.7.1", "kustomize_v5.7.1_linux_amd64.tar.gz", "kustomize", "kustomize", "Apache-2.0"),
  "litestream":("benbjohnson/litestream", "v0.3.13", "litestream-v0.3.13-linux-amd64.tar.gz", "litestream", "litestream", "Apache-2.0"),
 },
}
EXTRA_BINARIES = {"age": ["age-keygen"]}  # same archive, second binary
# Piper needs its runtime folder (onnxruntime + espeak-ng-data) and a voice.
PIPER_VOICE = {
 "name": "en_US-lessac-medium (female)",
 "source": "https://huggingface.co/rhasspy/piper-voices (official Piper voices; LibriTTS-derived, CC BY 4.0)",
 "files": {
  "en_US-lessac-medium.onnx": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
  "en_US-lessac-medium.onnx.json": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
 },
}
LICENSE_CANDIDATES = ["LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE-MIT",
                      "LICENSE-APACHE", "COPYING", "LICENSE.rst", "LICENCE",
                      "LICENCE.md", "LICENSE-MIT.md"]
# Tags containing slashes/@ break raw-URL ref parsing; fetch license from a
# stable branch path instead (text only, recorded by hash in the manifest).
LICENSE_URL_OVERRIDES = {
 "biome": "https://raw.githubusercontent.com/biomejs/biome/main/LICENSE-MIT",
 "kustomize": "https://raw.githubusercontent.com/kubernetes-sigs/kustomize/master/LICENSE",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def extract_binary(asset: str, data: bytes, want: str) -> bytes:
    if asset.endswith(".gz") and ".tar" not in asset:
        return gzip.decompress(data)
    if asset.endswith(".bz2"):
        return bz2.decompress(data)
    if asset.endswith(".zip"):
        z = zipfile.ZipFile(io.BytesIO(data))
        for n in z.namelist():
            if Path(n).name == want and not n.endswith("/"):
                return z.read(n)
        raise ValueError(f"{want} not in {asset}: {z.namelist()[:20]}")
    if ".tar" in asset:
        t = tarfile.open(fileobj=io.BytesIO(data))
        for m in t.getmembers():
            if m.isfile() and Path(m.name).name == want:
                return t.extractfile(m).read()
        raise ValueError(f"{want} not in {asset}")
    return data  # raw binary asset (jq)


def extract_piper_home(data: bytes, dest: Path):
    """Piper ships a folder: binary + libonnxruntime + espeak-ng-data."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    t = tarfile.open(fileobj=io.BytesIO(data))
    for m in t.getmembers():
        parts = Path(m.name).parts
        if len(parts) < 2 or parts[0] != "piper":
            continue
        rel = Path(*parts[1:])
        if ".." in rel.parts:
            continue
        target = dest / rel
        if m.isdir():
            target.mkdir(parents=True, exist_ok=True)
        elif m.isfile():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(t.extractfile(m).read())
    exe = dest / "piper"
    if exe.is_file():
        exe.chmod(0o755)
    # Piper ships versioned .so files without the soname symlinks its
    # binary links against; create them so it actually loads.
    for lib in dest.glob("lib*.so.*"):
        parts = lib.name.split(".so.")
        if len(parts) == 2 and parts[1]:
            soname = dest / f"{parts[0]}.so.{parts[1].split('.')[0]}"
            if not soname.exists():
                soname.symlink_to(lib.name)


def fetch_license(repo: str, tag: str, dest: Path, name: str = "") -> bool:
    if name in LICENSE_URL_OVERRIDES:
        try:
            data = fetch(LICENSE_URL_OVERRIDES[name])
            if len(data) > 100:
                dest.write_bytes(data)
                return True
        except Exception:
            pass
    for cand in LICENSE_CANDIDATES:
        url = f"https://raw.githubusercontent.com/{repo}/{tag}/{cand}"
        try:
            data = fetch(url)
        except Exception:
            continue
        if len(data) > 100:
            dest.write_bytes(data)
            return True
    return False


def load_manifest(batch: str) -> dict:
    p = ROOT / batch / "manifest.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"batch": batch, "tools": {}}


def install_batch(batch: str, check_only=False, record=False) -> dict:
    base = ROOT / batch
    (base / "bin").mkdir(parents=True, exist_ok=True)
    (base / "downloads").mkdir(parents=True, exist_ok=True)
    (base / "licenses").mkdir(parents=True, exist_ok=True)
    man = load_manifest(batch)
    tools = man.setdefault("tools", {})
    ok = True
    for name, (repo, tag, asset, in_arch, out, lic) in SPECS[batch].items():
        entry = tools.setdefault(name, {})
        bin_path = base / "bin" / out
        asset_path = base / "downloads" / asset
        if check_only:
            present = bin_path.is_file()
            h_ok = (present and entry.get("binary_sha256")
                    and sha256(bin_path.read_bytes()) == entry["binary_sha256"])
            print(f"{batch}/{name}: present={present} hash_ok={bool(h_ok)}")
            ok = ok and present and bool(h_ok)
            continue
        if asset_path.is_file() and entry.get("asset_sha256") == sha256(asset_path.read_bytes()):
            data = asset_path.read_bytes()
            print(f"{name}: cached asset verified")
        else:
            url = f"https://github.com/{repo}/releases/download/{tag}/{asset}"
            print(f"{name}: downloading {asset} ...", flush=True)
            data = fetch(url)
            asset_path.write_bytes(data)
        a_hash = sha256(data)
        if entry.get("asset_sha256") and entry["asset_sha256"] != a_hash and not record:
            print(f"{name}: ASSET HASH MISMATCH (manifest {entry['asset_sha256'][:12]} vs {a_hash[:12]}) -- refusing")
            ok = False
            continue
        # upstream checksum file where the project publishes one (uv/ruff style)
        upstream_verified = entry.get("upstream_checksum_verified", False)
        for suffix in (".sha256",):
            try:
                txt = fetch(f"https://github.com/{repo}/releases/download/{tag}/{asset}{suffix}").decode()
                upstream_verified = a_hash in txt
                if upstream_verified:
                    print(f"{name}: upstream checksum verified")
                break
            except Exception:
                pass
        if name == "piper":
            extract_piper_home(data, base / "bin" / "piper-home")
            blob = (base / "bin" / "piper-home" / "piper").read_bytes()
            # voice model (female Amy) -- official Piper voices repo
            vdir = base / "voices"
            vdir.mkdir(exist_ok=True)
            voice_hashes = {}
            for fname, url in PIPER_VOICE["files"].items():
                vp = vdir / fname
                if not vp.is_file():
                    print(f"piper voice: downloading {fname} ...", flush=True)
                    vp.write_bytes(fetch(url))
                voice_hashes[fname] = sha256(vp.read_bytes())
            entry["voice"] = {**PIPER_VOICE, "sha256": voice_hashes}
            # stable entry point expected by status checks
            if bin_path.exists() or bin_path.is_symlink():
                bin_path.unlink()
            bin_path.symlink_to("piper-home/piper")
        else:
            blob = extract_binary(asset, data, in_arch)
            bin_path.write_bytes(blob)
            bin_path.chmod(0o755)
            for extra in EXTRA_BINARIES.get(name, []):
                ep = base / "bin" / extra
                ep.write_bytes(extract_binary(asset, data, extra))
                ep.chmod(0o755)
        lic_ok = fetch_license(repo, tag, base / "licenses" / f"{name}.txt", name)
        entry.update({
            "repo": repo, "tag": tag, "asset": asset,
            "asset_bytes": len(data), "asset_sha256": a_hash,
            "upstream_checksum_verified": bool(upstream_verified),
            "binary": out, "binary_bytes": len(blob),
            "binary_sha256": sha256(blob),
            "license": lic, "license_file": f"licenses/{name}.txt" if lic_ok else None,
        })
        print(f"{name}: installed {out} ({len(blob)//1024} KiB) license_file={lic_ok}")
    if not check_only:
        man["rules"] = {"auto_allow": False, "approval_per_run": True,
                        "keys_required": False,
                        "note": "binaries are local-only; cloud multi-user exec stays disabled"}
        (base / "manifest.json").write_text(
            json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"batch": batch, "ok": ok, "tools": len(SPECS[batch])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", choices=["1", "2", "3", "4", "5", "6", "7", "all"], default="all")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--record", action="store_true",
                    help="accept current downloads as the pinned hashes")
    a = ap.parse_args()
    batches = ([f"github-batch{i}" for i in range(1, 8)] if a.batch == "all"
               else [f"github-batch{a.batch}"])
    results = [install_batch(b, a.check, a.record) for b in batches]
    print(json.dumps(results, ensure_ascii=False))
    sys.exit(0 if all(r["ok"] for r in results) else 1)


if __name__ == "__main__":
    main()
