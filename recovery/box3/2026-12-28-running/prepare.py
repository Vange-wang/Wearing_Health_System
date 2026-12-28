"""Prepare one isolated BOX3 app build. Never access flash or device settings."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PREP = REPO / "recovery/candidates/2026-12-26-box3/prepare_sdk.py"


def check(label, content, digest):
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError(f"Source mismatch: {label}")


def finish(sdk):
    for name, digest in json.loads((HERE / "manifest.json").read_text())["files"].items():
        check(name, (sdk / name).read_bytes(), digest)
    shutil.copytree(REPO / "Code文档/固件/box3_voice_agent/spiffs", sdk / "spiffs")
    components = sdk / "components"
    changes = json.loads((HERE / "components.json").read_text())
    for name, (before, _) in changes.items():
        file = components / name
        if not before:
            if file.exists():
                raise FileExistsError(file)
            continue
        data = file.read_bytes().replace(b"\r\n", b"\n")
        check(name, data, before)
        file.write_bytes(data)
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(sdk))
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    patch = (HERE / "components.patch").read_bytes().replace(b"\r\n", b"\n")
    subprocess.run(["git", "apply", "--whitespace=nowarn", "-p1", "-"], cwd=components,
                   input=patch, env=env, check=True)
    for name, (_, after) in changes.items():
        check(name, (components / name).read_bytes().replace(b"\r\n", b"\n"), after)
    print("Application and component checks passed:", sdk)


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    subprocess.run([sys.executable, "-B", str(PREP), str(HERE / "firmware")],
                   cwd=output, check=True)
    finish(output / "sdk")
