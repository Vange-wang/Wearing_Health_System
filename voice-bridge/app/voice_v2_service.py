"""V2 voice adapter with bounded read-only weather and public web lookup."""
import asyncio
import copy
import logging
import re
import time
from types import SimpleNamespace
from .llm import ConversationHistory, TOOL_SENTINEL
from .memory import MemoryClient
from .voice_personal import Personal
from .box_actions import command, guidance
from .box_nodes import Nodes
from .voice_web_search import CheckedChat, needs_agent_check
from .mimo_llm import DeepSeekVoiceLLM
from .mimo_asr import MiMoBufferedASR
from .turn_asr import TurnASR
from .voice_watch import watch
from .quick_speech import FixedAnswer, PromptBank, fixed_answer
from .weather import WeatherRouteCandidate, OpenMeteoWeatherSearch
from .pipeline import SEARCH_STARTED, StreamingPipeline, TimingRecord
from .router import LIGHTWEIGHT
from .voice_turn import TurnStore, Limits, TurnError
from .stream_resources import OwnedSyncStream

WRITE_INTENTS=('发消息','发邮件','发送','支付','购买','下单','删除','修改文件','写入','创建提醒','设置闹钟','订票','转账','上传','发布')
PENDING_ACTION='这项操作需要在完整发言确认后另行提交，当前没有执行。'

def is_write_request(text):
    # Read-only questions about a release share the verb with publishing commands.
    if "发布" in text and not re.search(r"(?:帮我|替我|给我|请你|请帮忙|我要|我想).{0,8}发布", text):
        if re.search(r"(?:最新|刚刚|最近|何时|什么时候|新近|刚|已经)发布|发布(?:了|的|日期|时间|会|吗|日|于|过|什么|哪些)",text) and not re.search(r"^(?:请|给我|帮忙)?发布", text):
            text = text.replace("发布", "")
        text = re.sub(r"发布(?=了什么|了哪些|了吗|的(?:消息|新闻|公告|版本)|会|日期|时间)", "", text)
    return any(word in text for word in WRITE_INTENTS)


class PendingAction:
    name='pending_action'
    def __init__(self,history):self.conversation_history=history
    def stream_chat(self,text):
        return OwnedSyncStream(iter([PENDING_ACTION]),SimpleNamespace(close=lambda:None),{},
                               lambda:self.conversation_history.remember(text,PENDING_ACTION))

class BoundedAnswer:
    def __init__(self,backend):
        self.backend=backend;self.name=backend.name
    def stream_chat(self,text):
        inner=self.backend.stream_chat(text)
        inner.defer_history_commit()
        search_enabled = isinstance(self.backend, CheckedChat)
        class Stream:
            count=0
            stats=inner.stats
            def __iter__(self):return self
            def __next__(self):
                part=next(inner)
                if part is TOOL_SENTINEL and search_enabled:
                    return part
                if not isinstance(part,str):raise TurnError('invalid_model_output')
                self.count+=len(part)
                if self.count>8000:raise TurnError('answer_capacity',413)
                return part
            def defer_history_commit(self):inner.defer_history_commit()
            def commit_history(self):inner.commit_history()
            def close(self):inner.close()
        return Stream()


class TurnHistory(ConversationHistory):
    def remember_input(self,text):
        with self._lock:
            self._messages.append({'role':'user','content':text})
            self._last_active=time.time()


class VoiceV2Service:
    def __init__(self, asr, model, tts, *, limits=Limits(), weather=False, web_search=False, search_ack=None, dialogue_tts=None, local_tts=None, memory_review=None, box_data=None):
        # Exact classes, not user-controlled names or prompt-only policy.
        # Hermes and subclasses with arbitrary tool methods are rejected.
        if type(model) is not DeepSeekVoiceLLM:
            raise ValueError('v2 only permits tool-free DeepSeek and bounded MiMo ASR')
        self.turn_asr=TurnASR(asr)
        self.asr,self.model,self.tts,self.weather=asr,model,tts,weather
        self.weather_search = OpenMeteoWeatherSearch() if weather else None
        self.web_search = web_search
        self.search_ack = search_ack
        self.dialogue_tts = dialogue_tts
        self.local_tts = local_tts
        self.box_data = box_data
        self.nodes = Nodes()
        from .config import BASE_DIR
        self.prompts = PromptBank(BASE_DIR / "models" / "box3-prompts-v1")
        if self.search_ack is None:
            self.search_ack = self.prompts.clips.get("正在搜索。")
        self.store=TurnStore(TurnHistory(),limits)
        self.personal = None
        if isinstance(getattr(model, "memory", None), MemoryClient):
            self.personal = Personal(model.memory, memory_review)
            self.store.on_delivery = self.personal.delivered
        self.initialized=True
        self.recent_requests={}
        self.last_model_report={}
        self._answer_cleanup_tasks=set()
        self._upload = None
        self._closing_upload = None

    def prepare_upload(self, turn, revision):
        """Hide Edge setup under microphone upload only in cloud-only mode."""
        if self._upload or (self._closing_upload and not self._closing_upload.done()):
            return
        engine = self._pick_dialogue_tts(False)
        if getattr(engine, 'active_engine', None) != 'edge' or not hasattr(engine, 'open_preconnect'):
            return
        timing = TimingRecord()
        timing.early_edge = timing.resources.task(engine.open_preconnect(), resource_result=True)
        timer = asyncio.get_running_loop().call_later(2.5, self._expire_upload)
        self._upload = (turn, revision, engine, timing, timer)

    def _expire_upload(self):
        if self._upload is not None:
            _, _, _, timing, timer = self._upload
            self._upload = None
            timer.cancel()
            self._closing_upload = asyncio.create_task(timing.resources.aclose())

    def _claim_upload(self, turn, revision, engine):
        if self._upload is not None:
            owner, rev, prepared, timing, timer = self._upload
            if owner is turn and rev == revision:
                if engine is prepared:
                    timer.cancel()
                    self._upload = None
                    return timing
                self._expire_upload()
        return TimingRecord()

    def health(self):
        from .voice_v2_health import snapshot
        return snapshot(self)

    def outcome(self,stage,status,code=None):
        self.recent_requests[stage]={'status':status,'code':code,'at':time.time()}

    async def recognize(self,pcm):
        # Private stream owns an explicit copy; provider finally.clear cannot
        # mutate the segment owner while another revision still needs its ASR.
        self.outcome('asr','running')
        started = time.monotonic()
        try:
            text=await self.turn_asr.recognize(pcm)
            self.outcome('asr','success')
            logging.getLogger('voice-bridge.v2').info('asr_done pcm_ms=%d elapsed_ms=%d',
                len(pcm)//32, round((time.monotonic()-started)*1000))
            return text
        except asyncio.CancelledError:
            self.outcome('asr','cancelled')
            raise
        except Exception as exc:
            from .asr import ASRError
            rejected=isinstance(exc,ASRError) and str(exc) in ('no_signal','no_meaningful_speech')
            self.outcome('asr','rejected' if rejected else 'failed','no_speech' if rejected else 'recognition_failed')
            raise

    def _pick_dialogue_tts(self, ordinary_dialogue):
        if self.local_tts is not None and self.local_tts.last_probe_ok is True:
            return self.local_tts
        variant = self.dialogue_tts
        # V2 prepares the voice before ASR knows the route. Keep one timbre
        # for questions, weather and search. V1 and alerts retain the base voice.
        if variant is not None and variant.last_probe_ok is True:
            return variant
        return self.tts

    box_command = staticmethod(command)

    async def answer(self,text,turn,revision, *, box=None):
        if len(self.store.output_leases) >= 2:
            await self.store.wait_output_slot(turn, revision, self.store.output_leases)
        lease=object()
        history=ConversationHistory()
        # Candidate-private input/history. Existing pipeline may commit only here.
        with history._lock:
            history._messages.extend(self.store.history.snapshot())
        model=copy.copy(self.model)
        model.conversation_history=history
        # This candidate may read the local USER profile through _system_prompt.
        # Only the delivery callback has write access, never provisional LLM extraction.
        model.memory=None
        personal_line, action = None, None
        if self.personal and not box:
            try:
                personal_line, action = self.personal.plan(text, turn)
            except (ValueError, OSError):
                personal_line = "我暂时读不到个人记忆，这次没有修改。"

        model.tool_route_configured=False
        model.spoken_answer=True
        model.direct_weather_configured=self.weather
        backend=model
        if self.weather and not box:
            backend=WeatherRouteCandidate(model,model,self.weather_search,enabled=True,general_locations=True)
        weather_target = backend.weather_target(text) if self.weather and not box else None
        weather_request = weather_target is not None and not personal_line
        write_request = not box and not personal_line and is_write_request(text)
        private_voice = None
        if box:
            local_line, private_voice = guidance(box, self.box_data)
        else:
            local_line = None if weather_request or write_request else personal_line or fixed_answer(text)
        if write_request:backend=PendingAction(history)
        elif local_line is not None:
            backend = FixedAnswer(history, local_line)
        elif self.web_search and not weather_request and needs_agent_check(text):
            model.public_web_configured = True
            backend = CheckedChat(model)
        router=None
        if not weather_request and not isinstance(backend,PendingAction):
            # V2 keeps its text/followup semantics; only select the existing fast path.
            router=SimpleNamespace(normalize_asr=lambda value:value,
                                   classify_followup=lambda value:None,
                                   route=lambda *_:LIGHTWEIGHT)
        ordinary_dialogue = not weather_request and not write_request and not isinstance(backend, CheckedChat)
        model.natural_dialogue_style = ordinary_dialogue
        selected_tts = private_voice or self._pick_dialogue_tts(ordinary_dialogue)
        if private_voice is None and local_line and local_line in self.prompts.clips:
            selected_tts = self.prompts
        route = (box.route if box else "memory" if personal_line else "weather" if weather_request else "unsupported"
                 if write_request else "fixed" if local_line else "check" if isinstance(backend,CheckedChat) else "chat")
        watch.emit(turn,revision,"route",route=route,backend=backend.name,
                   model=getattr(model,"model",None) if route in ("check","chat","weather") else None,
                   engine=getattr(selected_tts,"name",type(selected_tts).__name__))
        backend=BoundedAnswer(backend)
        pipe=StreamingPipeline(None,backend,selected_tts,None,sentence_gap_ms=0,
                               max_frame_bytes=256*1024,tts_workers=2,queue_capacity=4,router=router,
                               smooth_dialogue=ordinary_dialogue,
                               comfort_text="正在搜索。", acknowledgements={"web_search": self.search_ack})
        self.outcome('answer','running')
        timing=self._claim_upload(turn,revision,selected_tts)
        timing.captions_enabled=True;timing.private_input=True
        if watch.clients:
            timing.watch=lambda stage,**kw:watch.emit(turn,revision,stage,**kw)
        if private_voice is None and selected_tts is self.local_tts:
            timing.fallback_tts = self.tts
        timing.search_ui = getattr(turn,"search_ui_revision",0) == revision
        timing.weather_search_ui = timing.search_ui and bool(weather_target) and weather_target != "?" and not write_request
        gen=pipe.run_text(text,timing)
        quiescent=asyncio.Event()
        self.store.output_leases[lease]=quiescent
        try:
            if timing.weather_search_ui:
                yield SEARCH_STARTED
            async for data in gen:
                if not self.store.current(turn,revision):raise TurnError('stale_revision')
                yield data
            if timing.get('weather_status')=='failed':raise TurnError('weather_failed')
            if timing.get('web_search_status')=='failed':raise TurnError('web_search_failed')
            messages=history.snapshot()
            if len(messages)<2 or messages[-2].get('content')!=text or messages[-1].get('role')!='assistant':
                raise TurnError('candidate_history_missing')
            if self.store.current(turn,revision):
                turn.draft=(text,messages[-1]['content'])
                watch.emit(turn,revision,"generated",text=turn.draft[1],frames=turn.frame_count,
                           bytes=turn.expected_tx_bytes,**timing.as_dict())
                turn.memory_action = (revision, action)
            self.outcome('answer','generated')
        except asyncio.CancelledError:
            self.outcome('answer','cancelled')
            raise
        except Exception:
            self.outcome('answer','failed','answer_failed')
            raise
        finally:
            self.last_model_report={'last_call_ok':getattr(model,'last_call_ok',None),
                                    'response_model':getattr(model,'last_response_model',None)}
            def released():
                self.store.output_leases.pop(lease,None)
                self.store.output_changed()
                quiescent.set()
            async def cleanup():
                try:
                    await gen.aclose()
                finally:
                    try:
                        await timing.resources.aclose()
                    finally:
                        # Even a cleanup error must register the callback; the
                        # resource owner, not response cancellation, gates release.
                        timing.resources.when_quiescent(released)
            cleanup_task=asyncio.create_task(cleanup())
            self._answer_cleanup_tasks.add(cleanup_task)
            def finished(task):
                self._answer_cleanup_tasks.discard(task)
                if not task.cancelled():
                    task.exception()  # Observe detached cleanup failures.
            cleanup_task.add_done_callback(finished)
            # Repeated response cancellation cannot abandon cleanup or its lease.
            await asyncio.shield(cleanup_task)

    async def close(self):
        self.initialized=False
        self._expire_upload()
        if self._closing_upload:
            await asyncio.gather(self._closing_upload, return_exceptions=True)
        await self.store.close()
        if self.personal:
            await asyncio.to_thread(self.personal.pool.shutdown, wait=True)
            close = getattr(self.personal.review, "close", None)
            if close:
                await asyncio.to_thread(close)
        pending=list(self.store.output_leases.values())
        if pending:
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in pending)),5)
