"""Run only the installed Hermes API adapter, in a throwaway profile."""
import asyncio
import json
import os
from pathlib import Path
import sys


async def serve():
    home = Path(os.environ["HERMES_HOME"]).resolve()
    if (home != Path.cwd().resolve() / ".hermes" or home != Path.home().resolve() / ".hermes"
            or home.parent != Path(__file__).resolve().parents[2] / "user"):
        raise RuntimeError("Run via voice_suite.py in a private workspace")

    def private_api(event, args):
        if event == "socket.getaddrinfo":
            host = args[0]
            if host not in {"127.0.0.1", "::1", "localhost", "api.deepseek.com", None}:
                raise OSError("Only direct DeepSeek requests are enabled")
        if event == "socket.connect" and isinstance(args[1], tuple):
            if args[1][1] in (8710, 8780, 8781, 8642):
                raise OSError("Production service excluded")
    sys.addaudithook(private_api)
    from hermes_constants import get_hermes_home
    assert get_hermes_home().resolve() == home
    from gateway.config import PlatformConfig
    from gateway.platforms.api_server import APIServerAdapter
    from hermes_cli.tools_config import _get_platform_tools
    from gateway.run import _load_gateway_config

    tools = sorted(_get_platform_tools(_load_gateway_config(), "api_server"))
    if set(tools) != {"skills", "memory"}:
        raise RuntimeError(f"Unexpected toolsets: {tools}")
    server = APIServerAdapter(PlatformConfig(enabled=True, extra={
        "host": "127.0.0.1", "port": int(os.environ["VOICE_PORT"]),
        "key": os.environ["HERMES_API_KEY"],
    }))
    if not await server.connect():
        raise RuntimeError("Hermes did not bind")
    try:
        (home / "ready.json").write_text(json.dumps(tools), encoding="utf8")
        while not (home / "stop").exists():
            await asyncio.sleep(0.25)
    finally:
        await server.disconnect()


if __name__ == "__main__":
    asyncio.run(serve())
