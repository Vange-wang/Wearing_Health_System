"""Isolated service warm-up. No network, secrets, memory, outbox or model calls."""
import asyncio
from types import SimpleNamespace
import pytest

from app import main, quick_speech, turn_asr


@pytest.mark.parametrize('ok', [True, False])
def test_v2_probe_and_cached_feedback_are_independent(monkeypatch, ok):
    async def run():
        base_running, release, maintenance = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Speech:
            active_engine = 'edge'
            last_probe_ok = None

            async def probe(self):
                await base_running.wait()
                self.last_probe_ok = ok
                return ok

            async def synthesize(self, text):
                await release.wait()
                return b'base'

            async def maintain_health(self, interval):
                if self is dialogue:
                    maintenance.set()
                await release.wait()

        base, dialogue = Speech(), Speech()
        async def base_probe(*args, **kwargs):
            base_running.set()
            if ok:
                await release.wait()
            base.last_probe_ok = True

        # Replace all dependencies before the managed startup functions run.
        for name in ('asr', 'streaming_asr', 'llm', 'lightweight_llm', 'tts', 'vad',
                     'pipeline', 'knowledge', 'health_store', 'alert_outbox', 'wechat_pusher',
                     '_startup_resources', '_voice_v2_asr', '_voice_v2_local_tts',
                     '_voice_v2_service', '_voice_v2_dialogue_tts', '_voice_v2_search_ack'):
            monkeypatch.setattr(main, name, None)
        monkeypatch.setattr(main, '_background_tasks', set())
        for name in ('create_asr', 'create_streaming_asr', 'create_llm', 'MemoryClient',
                     'KnowledgeBase', 'Router', 'HealthDataStore', 'process_wechat_outbox_once',
                     'AlertOutbox', 'StreamingPipeline', 'EdgeTTS'):
            monkeypatch.setattr(main, name, lambda *a, **k: object())
        monkeypatch.setattr(main, 'WechatAlertPusher', lambda **k: SimpleNamespace(
            enabled=False, chat_id='', daily_limit=0))
        monkeypatch.setattr(main, 'create_lightweight_llm', lambda *a, **k: None)
        monkeypatch.setattr(turn_asr, 'select_turn_asr', lambda *a: object())
        monkeypatch.setattr(main, 'create_tts', lambda cfg: base)
        monkeypatch.setattr(main, 'probe_edge', base_probe)
        monkeypatch.setattr(main, 'TTSEngine', lambda *a, **k: dialogue)
        monkeypatch.setattr(quick_speech, 'PromptBank', lambda *a:
                            SimpleNamespace(clips={'正在搜索。': b'cached'}))
        for key, value in dict(voice_v2_enabled=True, weather_enabled=False, tts_primary='edge',
                               voice_v2_local_voice='off', voice_v2_web_search=True, llm_engine='hermes',
                               pipeline_ack_query=['好的。'], llm_api_key=lambda: 'mock').items():
            monkeypatch.setattr(main.cfg, key, value)
        try:
            await asyncio.wait_for(main.startup(), 1)
            await asyncio.wait_for(maintenance.wait(), 1)
            assert main._voice_v2_dialogue_tts is dialogue
            assert dialogue.last_probe_ok is ok
            assert main._voice_v2_search_ack == b'cached'
            assert base.last_probe_ok is (None if ok else True)
        finally:
            release.set()
            tasks = list(main._background_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await main._startup_resources.aclose()
    asyncio.run(run())
