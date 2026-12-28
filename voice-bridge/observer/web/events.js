export const labels={first_frame:'下发首个音频帧',upload:'收到语音上传',asr_start:'语音识别开始',asr:'ASR 识别结果',merged:'合并后输入',route:'选择处理路径',tool:'调用查询工具',first_text:'回答首段',tts:'提交语音合成',audio:'下发正文音频',comfort:'下发搜索提示',generated:'回答生成完成',play_started:'收到播放开始回执',play_finished:'设备确认播放完成',interrupted:'播放被打断',turn_cancel:'取消本轮',continuation:'检测到续说',end:'本轮结束',wake_hit:'检测到唤醒词',wake_state:'唤醒引擎状态',triggered:'确认唤醒',rejected:'唤醒候选被拒绝',capture_begin:'设备开始采集',ack_start:'提示音开始',ack_end:'提示音完成',utterance_start:'检测到提问',utterance_end:'提问结束',answer_pcm:'设备首次提交回答音频',health:'设备健康检查',network:'网络状态',idle_timeout:'等待超时',v2_failure:'语音请求失败',wake_io:'唤醒输入输出'}
export const routes={memory:'记忆处理',weather:'天气查询',fixed:'固定回答',unsupported:'操作未执行',chat:'普通对话',check:'模型判断是否需要检索',web_search:'联网搜索',lightweight:'轻量对话',template:'本地模板',hermes:'Hermes'}
export const reasons={delivered:'已确认送达',superseded:'被新一轮替代',no_speech:'没有有效语音',recognition_failed:'识别失败',cancelled:'已取消',partial_cancelled:'中途打断',soft_endpoint:'自然停顿',segment_limit:'分段上限',explicit_end:'明确结束',candidate_failed:'回答异常'}
export const ms=n=>Number.isFinite(n)?n+' ms':'—'
export const clock=(t,full=true)=>t?new Date(t).toLocaleTimeString('zh-CN',{hour12:false})+(full?'.'+String(t%1000).padStart(3,'0'):''):'—'
export const title=e=>labels[e.stage]||e.stage
export function detail(e,hide){
 return [e.route&&(routes[e.route]||e.route),e.model,e.reason&&(reasons[e.reason]||e.reason),e.ms!=null&&ms(e.ms),e.pcm_ms!=null&&('语音 '+ms(e.pcm_ms)),e.source_count!=null&&e.source_count+' 个来源',e.web_search_ms!=null&&('检索 '+ms(e.web_search_ms)),e.frames>0&&e.frames+' 帧',e.text&&!hide&&e.text,e.fields&&Object.entries(e.fields).map(([k,v])=>k+' '+v).join(' · ')].filter(Boolean).join(' · ')
}
export function groups(events){
 const list=new Map
 for(const e of events){
 const id=e.key+'-'+e.rev
 if(!list.has(id))list.set(id,{id,number:e.turn,rev:e.rev,rows:[],first:e.at})
 const g=list.get(id)
 g.rows.push(e);g[e.stage]=e
 }
 return Array.from(list.values()).reverse()
}
export function status(g){
 if(g.play_finished)return '已播完'
 if(g.end)return reasons[g.end.reason]||g.end.reason
 if(g.play_started)return '播放中'
 if(g.generated)return '等待回执'
 if(g.tool&&!g.first_text)return '查询中'
 return g.rows?.length?title(g.rows.at(-1)):'等待语音'
}

