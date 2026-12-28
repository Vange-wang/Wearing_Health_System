"""Opt-in v2 framed transport. Authentication precedes all turn allocation."""
import asyncio
import hashlib
import logging
import json
import struct
import time
from fastapi import APIRouter, Request, HTTPException
from starlette.responses import StreamingResponse, JSONResponse
from .device_auth import require_device_token
from .audio_input import bounded_chunks, AudioInputTooLarge, AudioInputIdleTimeout
from .pipeline import SEARCH_STARTED, SEARCH_FINISHED
from .voice_turn import TurnError
from .voice_watch import watch
from .box_nodes import resolve as resolve_nodes
from .box_actions import session_command
from .tx_audio_quantity import stereo_output_bytes


_telemetry = logging.getLogger("voice-bridge.v2")


def packet(kind, data):
    return kind + struct.pack('!I',len(data)) + data


async def frames(request, limit):
    buf=bytearray()
    async for chunk in bounded_chunks(request.stream(),limit,idle_timeout_seconds=5):
        # ASGI chunks are not protocol frames; drain before accepting more.
        for offset in range(0,len(chunk),16384):
            buf.extend(chunk[offset:offset+16384])
            while len(buf)>=5:
                kind=bytes(buf[:1]);size=int.from_bytes(buf[1:5],'big')
                if kind not in (b'P',b'E') or size<1 or size>(16384 if kind==b'P' else 512):
                    raise TurnError('invalid_frame',400)
                if len(buf)<5+size: break
                payload=bytes(buf[5:5+size]);del buf[:5+size]
                yield kind,payload
    if buf: raise TurnError('truncated_frame',400)


def integer(request,name):
    values=request.headers.getlist(name)
    if len(values)!=1 or not values[0].isascii() or not values[0].isdigit() or len(values[0])>10:
        raise TurnError('invalid_header',400)
    return int(values[0])


def identity(request):
    values=request.headers.getlist('x-voice-session')
    if len(values)!=1: raise TurnError('invalid_header',400)
    return values[0],integer(request,'x-voice-turn'),integer(request,'x-voice-revision')


def apply_prior_events(request,store,session,number):
    values=request.headers.getlist('x-voice-prior-events')
    if not values:return
    if len(values)!=1 or len(values[0])>1024:raise TurnError('invalid_prior_events',400)
    # BOX sends the same header on each segment. The previous turn may
    # already have been forgotten after the first segment took ownership.
    digest=hashlib.sha256(values[0].encode('latin-1')).digest()
    turn=store.turn
    if (turn is not None and turn.active and turn.session==session and turn.number==number
            and turn.prior_receipt_digest==digest):
        return digest
    data=json.loads(values[0])
    if not isinstance(data,dict) or set(data)!={'session','turn','revision','events'}:raise TurnError('invalid_prior_events',400)
    if data['session']!=session or type(data['turn']) is not int or data['turn']!=number-1:raise TurnError('prior_event_owner',400)
    events=data['events']
    if not isinstance(events,list) or not 1<=len(events)<=2:raise TurnError('invalid_prior_events',400)
    for event in events:
        if not isinstance(event,dict) or set(event)-{'seq','kind','frames','completion','tx','generation'}:raise TurnError('invalid_prior_events',400)
        if event.get('kind') not in ('play_started','play_finished','interrupted'):raise TurnError('invalid_prior_events',400)
        store.event(session,data['turn'],data['revision'],event['seq'],event['kind'],event.get('frames',0),event.get('completion'),event.get('tx'),event.get('generation'),prior=True)
    return digest


def make_router(resolve):
    router=APIRouter()
    def service(request):
        require_device_token(request)
        # v2 cannot allocate unauthenticated sessions even when v1 observes tokens.
        auth=request.app.state.device_auth
        if auth.mode!='required': raise HTTPException(503,'v2 requires strict authentication')
        value=resolve()
        if value is None: raise HTTPException(503,'v2 disabled')
        return value

    def respond(request,svc,turn,session,number,revision,seq):
        store=svc.store
        if turn.response_claim_revision == revision:
            return JSONResponse({"status":"duplicate","segment":seq})
        turn.response_claim_revision=revision
        if request.headers.get("x-voice-search-ui") == "1":
            turn.search_ui_revision=revision
        async def body():
            task=asyncio.current_task()
            # ASGI may start this iterator after a continuation owns the turn.
            # A late iterator must neither occupy capacity nor cancel its owner.
            if not store.current(turn,revision):
                reason = turn.failure if turn is store.turn and turn.revision == revision else 'stale_revision'
                yield packet(b'X',json.dumps({'error':reason or 'retired'}).encode())
                return
            if len(store.outputs) >= 2:
                try:
                    await store.wait_output_slot(turn, revision, store.outputs)
                except TurnError as exc:
                    if store.current(turn, revision):
                        store.retire(turn, exc.code)
                    yield packet(b'X', json.dumps({'error': exc.code}).encode())
                    return
            store.outputs.add(task)
            turn.candidate=task
            try:
                started = time.monotonic()
                text=await store.merged(turn,revision,seq)
                _telemetry.info("input_ready rev=%d wait_ms=%d", revision, round((time.monotonic()-started)*1000))
                if not store.current(turn,revision):return
                watch.emit(turn,revision,"merged",text=text,ms=round((time.monotonic()-started)*1000))
                meta={'session':session,'turn':number,'revision':revision,'last_segment':seq}
                parse=getattr(svc,'box_command',None)
                request_box=parse(text) if parse else None
                if not request_box and parse and ("同学" in text or "退" in text):
                    # Input is already authenticated and merged. Treat only short
                    # stand-alone wake-like ASR from the BOX as a new call.
                    samples = turn.segments[0].samples if seq==0 else 0
                    packet_nodes = request.headers.get("x-box-nodes","")
                    request_box = session_command(text,samples,
                        len(packet_nodes)==100 and packet_nodes.startswith(session))
                if request_box:
                    if request_box.action:
                        meta['box_action']=request_box.action
                    turn.box_revision=revision
                    if getattr(request_box, "operation", "") or getattr(request_box, "metrics", 0):
                        request_box=resolve_nodes(request_box,svc.nodes,session,svc.box_data,meta)
                yield packet(b'M',json.dumps(meta).encode())
                if not store.current(turn,revision):return
                audio=(svc.answer(text,turn,revision,box=request_box) if request_box else svc.answer(text,turn,revision))
                async for data in audio:
                    if not store.current(turn,revision):return
                    if data is SEARCH_STARTED or data is SEARCH_FINISHED:
                        yield packet(b'M', b'{"search":true}' if data is SEARCH_STARTED else b'{"search":false}')
                        continue
                    if not turn.frame_count:
                        watch.emit(turn,revision,"first_frame",ms=round((time.monotonic()-started)*1000))
                        _telemetry.info("output_first rev=%d after_upload_ms=%d", revision, round((time.monotonic()-started)*1000))
                    pcm_bytes=stereo_output_bytes(data)
                    turn.expected_tx_bytes+=pcm_bytes
                    turn.frame_count+=1
                    yield packet(b'F',struct.pack('!I',turn.frame_count)+data)
                    # Only completed audio sends can renew the idle deadline.
                    if pcm_bytes and store.current(turn,revision):
                        turn.last_pcm_at=asyncio.get_running_loop().time()
                        if turn.first_pcm_at is None:
                            turn.first_pcm_at=turn.last_pcm_at
                if store.current(turn,revision):
                    turn.generated=True
                    yield packet(b'D',json.dumps({'frames':turn.frame_count}).encode())
            except TurnError as exc:
                if store.current(turn,revision):store.retire(turn,exc.code,failed_output=True)
                yield packet(b'X',json.dumps({'error':exc.code}).encode())
            except asyncio.CancelledError:
                raise
            except Exception:
                if store.current(turn,revision):
                    store.retire(turn,'candidate_failed',failed_output=True)
                    yield packet(b'X',b'{"error":"candidate_failed"}')
            finally:
                if turn.candidate is task:turn.candidate=None
                store.outputs.discard(task)
                store.output_changed()
        return StreamingResponse(body(),media_type='application/x-voice-v2')

    @router.post('/api/v2/voice/local-observer')
    async def local_observer(request:Request):
        import re
        h=request.headers
        if (not request.client or request.client.host!="127.0.0.1" or h.get("host")!="127.0.0.1:8710"
                or any(n in h for n in ("origin","forwarded","x-forwarded-for","sec-fetch-site"))):
            raise HTTPException(403,"local only")
        service(request)
        viewer=h.get("x-observer-id","")
        mode=h.get("x-observer-mode","")
        cursor=h.get("x-observer-cursor","")
        if not (re.fullmatch("[a-f0-9]{32}",viewer) and re.fullmatch("[0-9]{1,15}",cursor)
                and mode in ("read","close","clear")):
            raise HTTPException(400,"bad observer")
        return JSONResponse(watch.poll(viewer,int(cursor),mode),headers={"Cache-Control":"no-store"})

    @router.get('/api/v2/voice/health')
    async def protocol_health(request:Request):
        svc=service(request)
        body=svc.health()
        if packet_nodes := request.headers.get("x-box-nodes"):
            svc.nodes.accept(svc.store.session,packet_nodes)
        from .discovery_runtime import runtime
        discovery=runtime(request)
        if discovery is not None:
            discovery.receipts.health(request,body.get('ready') is True)
            body.update(discovery.status())
        return body

    @router.get('/api/v2/voice/nodes')
    async def node_status(request:Request):
        svc=service(request)
        return JSONResponse({"nodes":svc.nodes.availability(svc.store.session)},
                            headers={"Cache-Control":"no-store"})

    @router.post('/api/v2/voice/stream')
    async def stream(request:Request):
        svc=service(request);store=svc.store;turn=seg=None;duplicate=False
        start_clock = time.monotonic()
        first_clock = None
        try:
            session,number,revision=identity(request)
            seq=integer(request,'x-voice-segment');start=integer(request,'x-voice-sample-start')
            turn,seg,duplicate=store.reserve(session,number,seq,revision,start,commit=False)
            if session==store.session and (packet_nodes:=request.headers.get("x-box-nodes")):
                svc.nodes.accept(session,packet_nodes)
            digest=hashlib.sha256();count=0;end=None
            async for kind,payload in frames(request,store.limits.segment_bytes+4096):
                if end is not None: raise TurnError('data_after_end',400)
                if kind==b'P':
                    if first_clock is None:
                        first_clock = time.monotonic()
                    count+=len(payload)
                    if count>store.limits.segment_bytes or len(payload)%2: raise TurnError('pcm_bounds',413)
                    digest.update(payload)
                    if not duplicate:
                        if seg is None:
                            prior_digest=apply_prior_events(request,store,session,number)
                            turn,seg,duplicate=store.reserve(session,number,seq,revision,start)
                            if not duplicate and prior_digest is not None:
                                turn.prior_receipt_digest=prior_digest
                            if not duplicate and payload and hasattr(svc, 'prepare_upload'):
                                svc.prepare_upload(turn, revision)
                            # Another completed request may have won while this
                            # connection was waiting for its first PCM packet.
                        if not duplicate:store.append(turn,seg,payload)
                else:
                    end=json.loads(payload)
                    if not isinstance(end,dict) or set(end)!={'reason','samples','sha256'}:raise TurnError('invalid_end',400)
            if end is None:raise TurnError('missing_end',400)
            if type(end['samples']) is not int or end['samples']*2!=count or end['sha256']!=digest.hexdigest():raise TurnError('segment_digest',400)
            if duplicate:
                if (seg.digest,seg.samples,seg.reason)!=(end['sha256'],end['samples'],end['reason']):raise TurnError('replay_conflict')
                return JSONResponse({'status':'duplicate','segment':seq})
            if seg is None:raise TurnError('no_speech',400)
            store.finish(turn,seg,end['reason'],end['samples'],end['sha256'],svc.recognize)
            _telemetry.info("upload_done rev=%d pcm_ms=%d before_pcm_ms=%d upload_ms=%d", revision, count//32,
                            round((first_clock-start_clock)*1000), round((time.monotonic()-first_clock)*1000))
            if seg.reason=='segment_limit':
                return JSONResponse({'status':'segment_accepted','segment':seq})

            return respond(request,svc,turn,session,number,revision,seq)
        except TurnError as exc:
            if turn is not None and seg is not None and not duplicate and not seg.complete:store.retire(turn,exc.code)
            if exc.status == 409:
                logging.getLogger("voice-bridge.v2").warning("stream_conflict reason=%s", exc.code)
            raise HTTPException(exc.status,exc.code) from None
        except (AudioInputTooLarge,AudioInputIdleTimeout) as exc:
            if isinstance(exc, AudioInputIdleTimeout):
                _telemetry.warning("upload_idle has_pcm=%d elapsed_ms=%d", int(first_clock is not None),
                                   round((time.monotonic()-start_clock)*1000))
            if turn is not None and seg is not None and not duplicate:store.retire(turn,'body_limit')
            raise HTTPException(413 if isinstance(exc,AudioInputTooLarge) else 408,'body_limit') from None
        except (ValueError,TypeError,KeyError):
            if turn is not None and seg is not None and not duplicate:store.retire(turn,'invalid_body')
            raise HTTPException(400,'invalid_body') from None
        except BaseException:
            if turn is not None and not duplicate and seg is not None and not seg.complete:store.retire(turn,'upload_disconnected')
            raise

    @router.post('/api/v2/voice/commit')
    async def commit_boundary(request:Request):
        svc=service(request);store=svc.store
        try:
            session,number,revision=identity(request)
            seq=integer(request,'x-voice-segment')
            start=integer(request,'x-voice-sample-start')
            raw=bytearray()
            async for chunk in bounded_chunks(request.stream(),256,idle_timeout_seconds=5):raw.extend(chunk)
            data=json.loads(raw)
            if not isinstance(data,dict) or set(data)!={'samples','sha256'}:raise TurnError('invalid_commit',400)
            turn=store.identify(session,number)
            seg=turn.segments.get(seq)
            if (turn is not store.turn or revision!=turn.revision or seq!=len(turn.segments)-1
                or seg is None or not seg.complete or seg.reason!='segment_limit'
                or seg.start!=start or seg.revision!=revision):raise TurnError('invalid_commit')
            if type(data['samples']) is not int or (data['samples'],data['sha256'])!=(seg.samples,seg.digest):raise TurnError('segment_digest',400)
            if session==store.session and (packet_nodes:=request.headers.get("x-box-nodes")):
                svc.nodes.accept(session,packet_nodes)
            return respond(request,svc,turn,session,number,revision,seq)
        except TurnError as exc:raise HTTPException(exc.status,exc.code) from None
        except (AudioInputTooLarge,AudioInputIdleTimeout):raise HTTPException(413,'commit_body_limit') from None
        except (ValueError,TypeError,KeyError):raise HTTPException(400,'invalid_commit') from None

    @router.post('/api/v2/voice/events')
    async def events(request:Request):
        svc=service(request)
        try:
            session,number,revision=identity(request)
            raw=bytearray()
            async for chunk in bounded_chunks(request.stream(),512,idle_timeout_seconds=5):raw.extend(chunk)
            event=json.loads(raw)
            if not isinstance(event,dict) or set(event)-{'seq','kind','frames','completion','tx','generation'}:raise TurnError('invalid_event',400)
            result=svc.store.event(session,number,revision,event['seq'],event['kind'],event.get('frames',0),event.get('completion'),event.get('tx'),event.get('generation'))
            return {'status':result}
        except TurnError as exc:raise HTTPException(exc.status,exc.code) from None
        except (AudioInputTooLarge,AudioInputIdleTimeout):raise HTTPException(413,'event_body_limit') from None
        except (ValueError,TypeError,KeyError):raise HTTPException(400,'invalid_event') from None

    @router.get('/api/v2/voice/session')
    async def session_challenge(request:Request):
        return {'challenge':service(request).store.session_challenge()}

    @router.post('/api/v2/voice/session')
    async def reset_session(request:Request):
        svc=service(request)
        from .discovery_runtime import runtime
        discovery=runtime(request)
        if discovery is not None and not discovery.receipts.session_allowed(request):raise HTTPException(409,'stale_box_origin')
        try:
            raw=bytearray()
            async for chunk in bounded_chunks(request.stream(),256,idle_timeout_seconds=5):raw.extend(chunk)
            data=json.loads(raw)
            if not isinstance(data,dict) or set(data)!={'session','challenge'}:raise TurnError('invalid_session',400)
            svc.store.reset_session(data['session'],data['challenge'])
            if discovery is not None:discovery.receipts.session(request,svc.store)
            result={'status':'registered'}
            if discovery is not None:result['pc_instance']=discovery.instance.hex()
            return result
        except TurnError as exc:raise HTTPException(exc.status,exc.code) from None
        except (AudioInputTooLarge,AudioInputIdleTimeout):raise HTTPException(413,'session_body_limit') from None
        except (ValueError,TypeError,KeyError):raise HTTPException(400,'invalid_session') from None
    return router
