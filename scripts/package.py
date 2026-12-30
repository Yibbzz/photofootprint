"""Build dist/photofootprint-<version>.zip for QGIS ("Install from ZIP", or upload to plugins.qgis.org).

Usage: python3 scripts/package.py [--release] [--out FOLDER]

Checks metadata.txt has what the QGIS plugin repository asks for. --release also refuses
placeholders (TODO) and a version that does not match the git tag, if building on a tag.
"""

import argparse
import configparser
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "photofootprint")
REQUIRED = ("name", "qgisMinimumVersion", "description", "about", "version", "author", "email",
            "repository", "tracker", "license")
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git"}
SKIP_EXT = (".pyc", ".pyo", ".orig", ".rej", ".swp")


def read_metadata(plugin=PLUGIN):
    meta = configparser.ConfigParser(interpolation=None)
    meta.optionxform = str               # keys are case-sensitive (qgisMinimumVersion)
    meta.read(os.path.join(plugin, "metadata.txt"), encoding="utf-8")
    return meta["general"]


def check(meta, release=False, tag=None, plugin=PLUGIN):
    """Problems with the metadata, as sentences (empty if none)."""
    problems = [f"metadata.txt: '{k}' is missing" for k in REQUIRED if not meta.get(k, "").strip()]
    if not re.fullmatch(r"\d+\.\d+\.\d+", meta.get("version", "")):
        problems.append("metadata.txt: version must look like 1.2.3")
    icon = meta.get("icon")
    if not icon or not os.path.exists(os.path.join(plugin, icon)):
        problems.append("metadata.txt: icon is missing or the file does not exist")
    if release:
        for k, v in meta.items():
            if "TODO" in v:
                problems.append(f"metadata.txt: '{k}' is still a placeholder (TODO)")
        if tag and tag.lstrip("v") != meta.get("version"):
            problems.append(f"git tag {tag} does not match version {meta.get('version')}")
    return problems


def build(out_dir, plugin=PLUGIN):
    meta = read_metadata(plugin)
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"photofootprint-{meta['version']}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(plugin):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if name.endswith(SKIP_EXT):
                    continue
                full = os.path.join(root, name)
                z.write(full, os.path.relpath(full, os.path.dirname(plugin)))
        for name in ("LICENSE", "README.md"):
            z.write(os.path.join(ROOT, name), f"photofootprint/{name}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", action="store_true", help="refuse placeholders; check the tag")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    args = ap.parse_args(argv)
    tag = os.environ.get("GITHUB_REF_NAME") if os.environ.get("GITHUB_REF_TYPE") == "tag" else None
    problems = check(read_metadata(), args.release, tag)
    for p in problems:
        print(p, file=sys.stderr)
    if problems and args.release:
        return 1
    print(build(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
