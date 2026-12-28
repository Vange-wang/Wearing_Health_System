"""Isolated credentials for tests which call protected routes without server startup."""
import pytest


@pytest.fixture
def device_token():
    from app import main
    from app.device_auth import install_device_auth

    # Starlette State proxies attributes into a separate mapping. pytest's
    # monkeypatch.setattr undo may delete the key instead of restoring it.
    state = main.app.state
    original = state.device_auth
    token = "fixture-only"
    try:
        install_device_auth(main.app, token=token, mode="required")
        yield token
    finally:
        state.device_auth = original


@pytest.fixture
def offline_voice_client(device_token):
    """Use the real ASGI routes and auth, without starting network/model workers."""
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app, headers={"X-Device-Token": device_token})
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(scope="session")
def isolated_hermes():
    """Never send integration writes to a user's default Hermes instance."""
    import json
    import os
    from pathlib import Path
    import httpx

    if "VOICE_SUITE" not in os.environ:
        pytest.skip("Run scripts/voice_suite.py to use a private live test profile")
    folder = Path(os.environ["VOICE_SUITE"]).resolve()
    home = folder / "user" / ".hermes"
    assert home == Path.home().resolve() / ".hermes" == Path(os.environ["HERMES_HOME"]).resolve()
    assert (folder / "bridge").resolve() == Path.cwd().resolve()
    assert not (Path.cwd() / ".env").exists()
    port = int(os.environ["VOICE_PORT"])
    assert 1024 < port <= 65535 and port not in (8642, 8710, 8780, 8781)
    assert set(json.loads((home / "ready.json").read_text(encoding="utf8"))) == {"memory", "skills"}
    url = f"http://127.0.0.1:{port}"
    health = httpx.get(url + "/health", trust_env=False, timeout=5)
    assert health.status_code == 200
    return home, url


@pytest.fixture(scope="module")
def live_bridge(isolated_hermes):
    """Real ASGI lifespan, ASR, router, upstream LLMs and TTS, no LAN broadcasts."""
    import os
    import threading
    from copy import copy
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app import main
    from app.device_auth import install_device_auth
    from app.discovery_runtime import DiscoveryRuntime
    from app.local_voice import load_local_voice

    home, url = isolated_hermes
    cfg = copy(main.cfg)
    cfg.llm_api_server_url = url + "/v1"
    cfg.user_profile_path = home / "memories" / "USER.md"
    cfg.memory_file_path = home / "memories" / "MEMORY.md"
    cfg.memory_api_url = url + "/api/v1/memory"
    cfg.health_wechat_push_enabled = False
    cfg.health_wechat_chat_id = ""
    cfg.voice_v2_enabled = cfg.weather_enabled = False
    cfg.router_skill_keywords = ["彩虹技能", "记忆工具"]
    cfg.pipeline_ack_query = []
    assert cfg.lw_base_url.rstrip("/") == "https://api.deepseek.com"
    assert cfg.llm_api_key() == os.environ["HERMES_API_KEY"]
    voice = load_local_voice(cfg)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DiscoveryRuntime, "start", lambda self: None)
        patch.setattr(DiscoveryRuntime, "close", lambda self: None)
        patch.setattr(main, "cfg", cfg)
        if os.environ.get("VOICE_SUITE_TTS") == "piper":
            patch.setattr(main, "create_tts", load_local_voice)
        for name in ("asr", "streaming_asr", "llm", "lightweight_llm", "tts", "vad",
                     "pipeline", "knowledge", "alert_outbox", "wechat_pusher", "health_store",
                     "_startup_resources", "_voice_v2_service", "_voice_v2_local_tts",
                     "_voice_v2_dialogue_tts", "_voice_v2_search_ack"):
            patch.setattr(main, name, getattr(main, name))
        state = main.app.state
        original = dict(state._state)
        try:
            install_device_auth(main.app, token="isolated-e2e", mode="required")
            with TestClient(main.app, headers={"X-Device-Token": "isolated-e2e"}) as client:
                assert main.pipeline is not None and main.streaming_asr is not None
                assert main.llm.name == "hermes" and main.lightweight_llm.name == "deepseek"
                assert not main.wechat_pusher.enabled

                def ask(text):
                    audio = client.portal.call(voice.synthesize, text)
                    return client.post("/api/v1/voice/chat/stream",
                                       files={"audio": ("question.wav", audio, "audio/wav")})

                def clear_context():
                    main.llm.conversation_history.clear()
                    main.pipeline.router.reset()
                    with main.pipeline._last_round_lock:
                        main.pipeline._last_round = None

                try:
                    yield SimpleNamespace(client=client, ask=ask, home=home,
                                          history=main.llm.conversation_history, clear=clear_context)
                finally:
                    # Background extraction shares the LLM transport. Finish it
                    # before the ASGI lifespan closes that transport.
                    for thread in threading.enumerate():
                        if thread.name.endswith("(_extract_memory_sync)"):
                            thread.join(timeout=20)
                            assert not thread.is_alive()
        finally:
            state._state.clear()
            state._state.update(original)


@pytest.fixture
def voice_turn(live_bridge):
    live_bridge.clear()
    return live_bridge
