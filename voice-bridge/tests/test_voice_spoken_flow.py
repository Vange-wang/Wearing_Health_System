"""Run V2 routing, synthesis fixture, real HTTP and delivery receipts on synthetic data."""
import asyncio
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
from app.voice_facts import handler
from app.memory import MemoryClient
from app.asr import SherpaOnnxASR
from app.voice_v2_service import VoiceV2Service
from app.mimo_llm import DeepSeekVoiceLLM
from app.tts import wrap_pcm_as_wav


class Fixture(BaseHTTPRequestHandler):
    def _send_json(self,code,data):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())


def test_spoken_dialogue_with_split_asr_and_receipts(tmp_path):
    u=tmp_path/"memories"/"USER.md"
    u.parent.mkdir()
    m=u.with_name("MEMORY.md")
    u.write_text("最喜欢颜色：蓝色。",encoding="utf8")
    m.write_text("项目记录：合成样本",encoding="utf8")
    data={"USER_MD":u,"MEMORY_MD":m,"_lock":threading.Lock(),"Handler":Fixture}
    class Speech:
        async def synthesize(self, text):
            return wrap_pcm_as_wav(bytes(320),16000)
    async def run(port):
        model=object.__new__(DeepSeekVoiceLLM)
        model.memory=MemoryClient(f"http://127.0.0.1:{port}/api/v1/memory",u,m,api_key="synthetic")
        svc=VoiceV2Service(object.__new__(SherpaOnnxASR),model,Speech(),weather=True,web_search=True)
        s=svc.store
        session="2"*32
        s.reset_session(session,s.session_challenge())
        script=[
          ("我想修改记忆","哪"),("颜色","什么"),("粉色","粉色"),("刚才记住了吗","核实"),
          ("把我最喜欢的颜色。\n改成橙色。","橙色"),("撤销","撤销"),("我喜欢什么颜色","粉色"),
          ("新增主用 agent 为 Codex 和 Hermes。\n模型为 Astra 和 DeepSeek。","DeepSeek"),
          ("我的主用智能体有哪些","Hermes"),("我的常用模型有哪些","Astra"),
          ("删掉第一个","DeepSeek"),("我的模型有哪些","DeepSeek"),
          ("帮我记一下。\n车停在地下二层。","地下二层"),("车停在哪里","地下二层"),
          ("删掉这条","删除"),("查看我的备忘","没有"),("删除个人信息外的记忆内容","1条"),("取消","不继续")]
        try:
            for n,(question,expected) in enumerate(script,1):
                prior=u.read_bytes(),m.read_bytes()
                t,_,_=s.reserve(session,n,0,1,0)
                frames=[b async for b in svc.answer(question,t,1)]
                assert frames and expected in t.draft[1],(n,t.draft)
                assert prior==(u.read_bytes(),m.read_bytes())
                t.expected_tx_bytes,t.frame_count,t.generated=4,1,True
                s.event(session,n,1,1,"play_started",generation=n)
                tx=dict(epoch=1,accepted_bytes=4,completed_bytes=4,write_count=1,fence_seq=1,complete_seq=7,
                        descriptor_count=6,descriptor_mask=63,unknown_partial=False,events_lost=0,cancelled=False,
                        session=session,turn=n,revision=1,generation=n)
                assert s.event(session,n,1,2,"play_finished",1,"tx_dma_completed",tx)=="accepted"
                svc.personal.pool.submit(lambda:None).result(3)
            assert "项目记录" in m.read_text(encoding="utf8")
        finally:
            await svc.close()
    with ThreadingHTTPServer(("127.0.0.1",0),handler(data,"synthetic")) as srv:
        thread=threading.Thread(target=srv.serve_forever,daemon=True)
        thread.start()
        try:
            asyncio.run(run(srv.server_port))
        finally:
            srv.shutdown()
            thread.join()
