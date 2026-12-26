"""Build a fresh screen workspace from the prepared 997a8aba SDK.

No device, network access, IDF invocation or changes to the supplied SDK.
"""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys

assets = Path(__file__).resolve().parent
sdk = Path(sys.argv[1]).resolve(strict=True)
destination = Path(sys.argv[2]).resolve()
if destination.exists() or destination.is_relative_to(sdk):
    raise SystemExit("Use a new directory outside the input SDK.")
manifest = json.loads((assets / "inputs.json").read_text(encoding="utf-8"))


def normalized_hash(file):
    return hashlib.sha256(file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def check(root, section):
    for file, expected in manifest[section].items():
        if normalized_hash(root / file) != expected:
            raise SystemExit(f"{section} content mismatch: {file}")


check(sdk, "before")
destination.mkdir(parents=True)
for part in ("main", "components", "spiffs"):
    shutil.copytree(sdk / part, destination / part)
for name in ("CMakeLists.txt", "dependencies.lock", "partitions.csv", "sdkconfig", "sdkconfig.defaults"):
    shutil.copyfile(sdk / name, destination / name)
for file in manifest["before"]:
    original = destination / file
    if file in manifest["patch_files"]:
        original.write_bytes(original.read_bytes().replace(b"\r\n", b"\n"))
# git apply may skip changes if an outer Git worktree owns the target.
# Use apply in an isolated temporary repo with a known worktree root.
import os
import tempfile
with tempfile.TemporaryDirectory(dir=destination) as scratch:
    repo = Path(scratch) / "repo.git"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", "--bare", repo], env=env, check=True)
    cmd = ["git", "--git-dir", repo, "--work-tree", destination, "-c", "core.autocrlf=false",
           "apply", "--whitespace=nowarn", "-p1"]
    patch = (assets / "display.patch").read_bytes().replace(b"\r\n", b"\n")
    for options in (["--check"], []):
        subprocess.run(cmd + options, cwd=destination, env=env, input=patch, check=True)
for source in (assets / "main").iterdir():
    if source.is_file() and source.name in manifest["overlays"]:
        shutil.copyfile(source, destination / "main" / source.name)
check(destination, "after")
for item in ("preview_host", "host"):
    shutil.copytree(assets / item, destination / item)
for name in ("box_art.cjs", "host_test.py", "wire_test.py", "extra.py"):
    shutil.copyfile(assets / name, destination / name)
(destination / "tmp").mkdir()
print("Screen sources verified. No binary was written to a device.")
