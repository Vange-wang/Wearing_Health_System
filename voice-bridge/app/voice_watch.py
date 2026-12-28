"""Volatile, opt-in V2 observer. Producers run on the ASGI loop, never wait or log."""
import asyncio
from collections import deque
import secrets
import time

_TTL = 5.0
_ALLOWED = frozenset(("segment","reason","pcm_ms","ms","text","route","backend","model",
                      "engine","frames","bytes","source_count","generation","prior","sequence",
                      "llm_ttft_ms","llm_total_ms","llm_first_content_ms","llm_first_sse_ms",
                      "answer_first_ms","comfort_first_ms","tts_first_ms","tts_total_ms",
                      "sentence_count","chunk_count","tts_segment_gap_max_ms","web_search_status",
                      "web_search_ms","weather_search_ms","tool_seen","tool_elapsed_ms","caption_status"))

class Window:
    def __init__(self):
        self.queue=deque(maxlen=512)
        self.clients={}
        self.timer=None
        self.seq=0
        self.epoch=secrets.token_hex(8)

    def expire(self):
        now=time.monotonic()
        self.clients={k:v for k,v in self.clients.items() if v[0]>now}
        if not self.clients:
            self.queue.clear()
        if self.timer:
            self.timer.cancel()
            self.timer=None
        if self.clients:
            self.timer=asyncio.get_running_loop().call_at(min(v[0] for v in self.clients.values()),self.expire)

    def poll(self,key,cursor,mode):
        self.expire()
        if mode=="close":
            self.clients.pop(key,None)
            self.expire()
            return {}
        if mode=="clear":
            self.queue.clear()
            self.epoch=secrets.token_hex(8)
        if key not in self.clients and len(self.clients)>=12:
            return {"error":"capacity"}
        baseline=self.clients.get(key,(0,self.seq))[1]
        self.clients[key]=(time.monotonic()+_TTL,baseline)
        self.expire()
        after=max(cursor if cursor<=self.seq else 0,baseline)
        # Bound rendering even after a suspended tab or a burst of revisions.
        # The cursor advances through actual deliveries, never past unread events.
        dropped=max(0,self.seq-after-len(self.queue))
        events=[]
        if after < self.seq:
            for row in self.queue:
                if row[0]>after:
                    events.append(self.render(*row))
                    if len(events)==12:break
        return {"epoch":self.epoch,"cursor":events[-1]["id"] if events else self.seq,
                "dropped":dropped,"events":events}

    @staticmethod
    def render(seq,at,key,number,revision,stage,data):
        fields={k:(v[:8000] if k=="text" else v[:100]) if isinstance(v,str) else v
                for k,v in data.items() if k in _ALLOWED and type(v) in (int,bool,float,str)}
        return dict(id=seq,at=at,key=key,turn=number,rev=revision,stage=stage,**fields)

    def emit(self,turn,revision,stage,**data):
        if not self.clients:
            return
        try:
            if not any(t>time.monotonic() for t,_ in self.clients.values()):
                return
            # Session names, audio, profiles and prompts never enter the buffer.
            key=getattr(turn,"_watch_key",None)
            if key is None:
                key=turn._watch_key=secrets.token_hex(5)
            self.seq+=1
            self.queue.append((self.seq,time.time_ns()//1000000,key,turn.number,revision,stage,
                               {k:v for k,v in data.items() if k in _ALLOWED}))
        except Exception:
            # A diagnostic must never fail the voice request.
            return

watch=Window()
