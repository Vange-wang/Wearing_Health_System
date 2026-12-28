"""V2 initialization/readiness and request outcomes are independent signals."""
from .asr import SherpaOnnxASR, ParaformerASR

def snapshot(service):
    if service is None:
        return {'protocol':'voice-v2','process_alive':True,'ready':False,'status':'unavailable',
                'reason':'not_initialized','providers':{},'recent_requests':{}}
    selected = service._pick_dialogue_tts(False) if hasattr(service, '_pick_dialogue_tts') else service.tts
    tts=selected.health() if selected is not None else {}
    asr_ok=service.asr is not None and (
        type(service.asr) not in (SherpaOnnxASR, ParaformerASR) or getattr(service.asr,'recognizer',None) is not None)
    model_ok=service.model is not None
    tts_ok=bool(selected is not None and tts.get('active_engine') not in (None,'unavailable')
                and tts.get('last_probe_ok') is True)
    ready=bool(service.initialized and asr_ok and model_ok and tts_ok)
    providers={
        'asr':{'provider':getattr(service.asr,'name',type(service.asr).__name__),
               'model':getattr(service.asr,'model','sensevoice' if type(service.asr) is SherpaOnnxASR else None),
               'initialized':asr_ok,'last_call_ok':getattr(service.asr,'last_call_ok',None)},
        'llm':{'provider':getattr(service.model,'name',None),'model':getattr(service.model,'model',None),
               'initialized':model_ok,**service.last_model_report},
        'tts':dict(tts,initialized=selected is not None),
    }
    # Recent failure remains visible; it is not evidence of process/network loss.
    return {'protocol':'voice-v2','process_alive':True,'ready':ready,
            'status':'ok' if ready else 'unavailable',
            'reason':None if ready else 'provider_not_ready',
            'providers':providers,'memory_commands':getattr(service, 'personal', None) is not None,
            'native_review_enabled':getattr(getattr(service, 'personal', None), 'review', None) is not None,
            'web_search_enabled':getattr(service,'web_search',False),
            'recent_requests':{k:dict(v) for k,v in service.recent_requests.items()}}
