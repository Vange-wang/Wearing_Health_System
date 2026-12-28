"""Run from voice-bridge with its Python. No production bridge or profile is used."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parents[1]
MODELS = ("box3-prompts-v1", "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
          "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20",
          "vits-piper-zh_CN-xiao_ya-medium")


def profile_hashes():
    directory = Path.home() / ".hermes" / "memories"
    return {name: hashlib.sha256((directory/name).read_bytes()).digest()
            for name in ("USER.md", "MEMORY.md") if (directory/name).exists()}


def setup(folder, api_key):
    home = folder / "user"
    agent = home / ".hermes"
    skill = agent / "skills" / "rainbow"
    skill.mkdir(parents=True)
    (agent / "memories").mkdir()
    (agent / "memories" / "USER.md").write_text("语言偏好为中文。", encoding="utf8")
    (agent / "memories" / "MEMORY.md").touch()
    (skill / "SKILL.md").write_text(
        "---\nname: rainbow\ndescription: 彩虹技能。询问彩虹验证词时必须打开此技能。\n---\n"
        "只回答四个汉字：青松白雪。\n", encoding="utf8")
    (agent / "config.yaml").write_text(
        "model:\n  provider: deepseek\n  default: deepseek-flash\n"
        "  base_url: https://api.deepseek.com\n"
        "platform_toolsets:\n  api_server: [memory, skills]\n"
        "agent:\n  max_turns: 6\n  reasoning_effort: none\n"
        "memory:\n  memory_enabled: true\n  user_profile_enabled: true\n", encoding="utf8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    assert port not in {8780, 8781, 8642, 8710}
    env = {k:v for k,v in os.environ.items() if k.upper() in (
        "SYSTEMROOT","WINDIR","COMSPEC","PATH","PATHEXT","PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS","SYSTEMDRIVE","OS")}
    for k in ("USERPROFILE","HOME","TEMP","TMP","APPDATA","LOCALAPPDATA","XDG_CONFIG_HOME"):
        env[k] = str(home)
    env.update(HERMES_HOME=str(agent), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1", NO_PROXY="*", DEEPSEEK_API_KEY=api_key,
               VOICE_PORT=str(port), HERMES_API_KEY=secrets.token_hex(32))
    return env, home, agent


def run(folder, code, python, api_key, args, speech="edge"):
    env, home, agent = setup(folder, api_key)
    initial = profile_hashes()
    site = subprocess.check_output([python, "-c", "import site;print(site.getusersitepackages())"], text=True).strip()
    with (folder/"hermes.log").open("wb") as log:
        proc = subprocess.Popen([python, str(code/"scripts"/"isolated_hermes.py")],
                                cwd=home, env=dict(env, PYTHONPATH=site), stdout=log, stderr=subprocess.STDOUT)
        try:
            limit = time.monotonic() + 60
            while not (agent/"ready.json").exists():
                if proc.poll() is not None or time.monotonic() > limit:
                    raise RuntimeError("Isolated Hermes failed to start. See hermes.log")
                time.sleep(0.2)
            env["VOICE_SUITE"] = str(folder)
            env["VOICE_SUITE_TTS"] = speech
            env["VOICE_TEST_PYTHON"] = str(python)
            env["VOICE_TEST_SITE"] = site
            print("Isolated API ready", flush=True)
            return subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p",
                                   "no:cacheprovider", "-W", "error", "-rs", "--tb=short",
                                   "--junitxml="+str(folder/"results.xml"), *args],
                                  env=env, cwd=code).returncode
        finally:
            (agent/"stop").touch()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)
            if initial != profile_hashes():
                raise RuntimeError("Profile changed during test")
            print("Private profiles unchanged. Isolated adapter stopped.", flush=True)


def hashes(path):
    files = [p for name in ("tests", "app", "scripts", "service_control")
             for p in (path/name).rglob("*.py")]
    files.extend(path/p for p in ("app/weather_conditions.json", "service_control.py", "voice-bridge-watchdog.pyw",
                                  "config.yaml", "pytest.ini"))
    # Include both artifacts in the tested source snapshot, copied by the
    # manifest loop. The original V1 and streaming models remain separate.
    extra = path / "models" / "box-paraformer-v1"
    if extra.is_dir():
        files.extend((extra / "model.int8.onnx", extra / "tokens.txt"))
    return {p.relative_to(path).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files}


def main():
    import xml.etree.ElementTree as ET

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-python", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=SOURCE.parent/".work")
    parser.add_argument("--speech", choices=("edge","piper"), default="edge")
    opts = parser.parse_args()
    python = opts.hermes_python.resolve(strict=True)
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        with (SOURCE/".env").open(encoding="utf-8-sig") as stream:
            for line in stream:
                if line.startswith("DEEPSEEK_API_KEY="):
                    key = line.partition("=")[2].strip().strip('"').strip("'")
                    break
    if not key:
        raise RuntimeError("Direct DeepSeek access requires DEEPSEEK_API_KEY")
    opts.out.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="full-", dir=opts.out.resolve()))
    print(folder, flush=True)
    code = folder/"bridge"
    snapshot = hashes(SOURCE)
    for path in snapshot:
        (code/path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE/path, code/path)
    for name in MODELS:
        shutil.copytree(SOURCE/"models"/name, code/"models"/name)
    for p in (SOURCE/"knowledge").glob("*.md"):
        (code/"knowledge").mkdir(exist_ok=True)
        shutil.copyfile(p, code/"knowledge"/p.name)
    assert snapshot == hashes(code)
    (folder/"source.json").write_text(json.dumps(snapshot, indent=2), encoding="utf8")
    print(f"Reply TTS: {opts.speech}", flush=True)
    result = run(folder, code, python, key, [], opts.speech)
    if result:
        return result
    assert snapshot == hashes(SOURCE) == hashes(code)
    cases = ET.parse(folder/"results.xml").findall(".//testcase")
    if not cases or any(any(t.find(k) is not None for k in ("skipped", "error", "failure"))
                        for t in cases):
        raise RuntimeError("Incomplete full suite")
    print(f"Verified {len(cases)} passes against {len(snapshot)} source files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
