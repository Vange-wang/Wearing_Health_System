import React,{useState,useMemo} from 'react'
import {createRoot} from 'react-dom/client'
import {House,MessageCircle,Monitor,FileText,Download,ShieldCheck,Power,Mic,AudioLines,Network,Box,Play,User,Bot,Info,Activity,SlidersHorizontal,Eye,EyeOff,Trash2,ChevronDown,ChevronRight,Radio,Usb,Check,Search,Clock3,ArrowLeft,X,Menu,Server,Volume2} from 'lucide-react'
import {useFeed} from './feed'
import {labels,detail,clock,ms,groups,status,title,routes} from './events'
import './style.css'
import Devices from './Devices'
const tabs=['总览','对话记录','设备与服务','事件日志']
const badges=[House,MessageCircle,Monitor,FileText]
const stages=['唤醒','识别','路由','模型','合成','播放']
const glyphs=[Mic,AudioLines,Network,Box,AudioLines,Play]
const palette=['#1bc991','#24ac9b','#efba57','#f3a849','#ae8be2','#8068c6']
const fmt=x=>x==null?'未上报':x===true?'是':x===false?'否':x
function Switch({label,on,action,icon:Icon=Activity}){
 return <button role="switch" aria-checked={on} onClick={action} className="switch"><Icon/>{label}<i/></button>
}
const Wave=React.memo(function Wave({active}){
 return <div className={'wave '+(active?'moving':'')} aria-hidden="true"><svg viewBox="0 0 800 166" preserveAspectRatio="none">{Array.from({length:19},(_,i)=>{
 const d=Array.from({length:401},(_,j)=>{
 const x=j*2,k=i/18,z=x/800
 const h=(Math.sin(z*Math.PI)**.72)*54+4
 return (j?'L':'M')+x+','+(83+h*(Math.sin(z*13.6-1.5+k*2.25)*(.22+.76*k)+.18*Math.sin(z*23+k*8))).toFixed(1)
 }).join('')
 return <path d={d} key={i} stroke={i===18?'#cbfff4':'#51f5c7'} strokeOpacity={.22+.65*i/18} strokeWidth={i===18?2:1.15} fill="none"/>
 })}</svg></div>
})
function Log({rows,hide,debug}){
 if(!rows.length)return <p className="empty">等待新事件。查看唤醒记录，请在「设备与服务」开启 USB 诊断。</p>
 return <ol className="log">{rows.map((e,i)=><li key={e.stage+e.id+'-'+i}>
 <time>{clock(e.at)}</time><div><b>{title(e)}</b> {detail(e,hide)&&<span>{detail(e,hide)}</span>}
 {debug&&<small>{[e.turn&&('轮次 '+e.turn+' · 修订 '+e.rev),e.engine&&('引擎 '+e.engine),e.backend&&('后端 '+e.backend),e.device_ms&&('设备时钟 '+ms(e.device_ms)),e.segment!=null&&('片段 '+e.segment),e.sequence!=null&&('序列 '+e.sequence),e.bytes&&e.bytes+' B',e.generation&&('代次 '+e.generation),e.prior&&'补交回执'].filter(Boolean).join(' · ')}</small>}</div></li>)}</ol>
}
function Talk({g,hide,debug,onHide}){
 return <section className="card talk"><div className="title"><h2>本轮对话</h2><small>{g.number?'#'+g.number+' · 修订 '+g.rev+' · '+status(g):'等待输入'}</small><button className="icon" aria-label={hide?'显示文字':'隐藏文字'} title={hide?'显示文字':'隐藏文字'} onClick={onHide}>{hide?<EyeOff/>:<Eye/>}</button></div>
 {[false,true].map(bot=>{
 const line=bot?g.generated||g.tts:g.merged||g.asr
 const text=bot?(g.generated?.text||g.rows.filter(e=>e.stage==='tts').map(e=>e.text).join('')):line?.text
 return <article key={String(bot)}><div className={bot?'avatar violet':'avatar'}>{bot?<Bot/>:<User/>}</div><div className="bubble"><div className="meta"><b>{bot?'语音助手':'用户'}</b><em>{bot?'输出':'ASR'}</em><small>{bot?g.route?.model||g.route?.backend:ms(g.asr?.ms)}</small><time>{clock(line?.at)}</time></div>
 <p className={!text?'muted':''}>{text?(hide?'文字已隐藏':text):(bot?'生成的回答将在这里显示':'等待设备上传语音')}</p></div></article>
 })}
 <div className="divider"/><div className="title"><h3>处理过程</h3><small>{g.rows.length} 条事件</small></div>
 <Log rows={g.rows} hide={hide} debug={debug}/></section>
}
function Stat({g,usb,wave,setWave,debug,setDebug}){
 const last=g.generated||g.audio||{}
 const diff=(a,b)=>a&&b&&a.at>=b.at?a.at-b.at:null
 const pairs=[['音频上传',diff(g.asr_start,g.upload)],['语音识别',g.asr?.ms],['合并至路由',diff(g.route,g.merged)],['路由至首段',diff(g.first_text,g.route)],['首段至正文音频',diff(g.audio,g.first_text)],['播放回执间隔',diff(g.play_finished,g.play_started)]]
 const total=pairs.slice(0,5).reduce((n,p)=>n+(p[1]||0),0)
 return <section className="card stat"><div className="title"><h2>链路耗时</h2><small title="接收首包到提交首段正文音频，不包含设备端收音"><Info size={15}/> 上传至首音 {ms(diff(g.audio,g.upload))}</small></div>
 <div className="bar">{pairs.slice(0,5).map((p,i)=>p[1]>0&&<i key={i} style={{width:p[1]*100/total+'%',background:palette[i]}}/>)}</div>
 {pairs.map(([k,v],i)=><div className="metric" key={k}><u style={{background:palette[i]}}/>{k}<b>{ms(v)}</b></div>)}
 <div className="major">首段正文语音 <Info size={16} title="从合并文本就绪到第一段正文音频，不含安抚语"/><b>{ms(last.answer_first_ms)}</b></div>
 <details open={debug}><summary>详细指标</summary><Readouts items={{'收到的语音':ms(g.asr_start?.pcm_ms),'模型首段':ms(g.first_text?.ms),'模型总时长':ms(last.llm_total_ms),'查询工具':ms(last.web_search_ms??last.weather_search_ms),'TTS 首包':ms(last.tts_first_ms),'TTS 总时长':ms(last.tts_total_ms),'分句数':last.sentence_count,'输出帧数':last.frames,'音频字节':last.bytes,'最大音频间隔':ms(last.tts_segment_gap_max_ms),'字幕状态':last.caption_status}}/></details>
 <Switch label="链路活动动画" on={wave} action={()=>setWave(!wave)}/><Switch icon={SlidersHorizontal} label="显示详细事件" on={debug} action={()=>setDebug(!debug)}/>
 </section>
}
function Readouts({items}){return <dl>{Object.entries(items).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{fmt(v)}</dd></div>)}</dl>}
function Hero({feed:f,g,wave}){
 const h=f.health,box=h.box||{},ok=h.ready&&box.state==='READY'&&box.session_registered&&box.health_ready
 const wk=f.usb.findLast(e=>e.stage==='wake_hit' && (!g.first || (g.first>e.at && g.first-e.at<65000)))
 const values=[wk?clock(wk.at,false):f.serial?'等待命中':'未接入',ms(g.asr?.ms),routes[g.route?.route]||'—',ms(g.first_text?.ms),ms((g.generated||g.audio)?.tts_first_ms),g.play_finished?'已确认':g.play_started?'播放中':'—']
 return <section className="hero"><Wave active={wave&&!!ok}/><div className="identity"><b><i className={'dot '+(ok?'':'gray')}/> BOX-3</b><h1>{f.boot?'正在连接':f.offline?'面板服务离线':!h.ready?'语音服务未就绪':ok?'设备已连接':'等待设备连接'}</h1>
 <p>{h.protocol||'语音桥'}<s/> {h.asr?.model||'ASR 未就绪'}<s/>{h.tts?.active_engine||'TTS 未就绪'}</p><p>{f.connected?'实时事件已接入':'事件通道未连接'}<s/>{box.last_box_health_age!=null?'设备心跳 '+Math.round(box.last_box_health_age)+' 秒前':'等待设备心跳'}</p></div>
 <div className="steps" title="唤醒为 USB 最近命中时间，播放以设备上报为准">{stages.map((s,i)=>{const Icon=glyphs[i];return <div key={s} className={values[i]!=='—'&&values[i]!=='未接入'?'lit':''}><strong>{s}</strong><span><Icon/></span><small>{values[i]}</small></div>})}</div></section>
}

function Services({f}){
 const h=f.health,box=h.box||{},m=f.manager,net=f.usb.findLast(e=>e.stage==='network')?.fields||{},w=f.usb.findLast(e=>e.stage==='wake_state')?.fields||{}
 const items=[
 ['语音桥',Server,{'服务状态':h.ready?'就绪':'未就绪','协议':h.protocol,'管理器':m.overall,'阶段':m.phase,...Object.fromEntries((m.processes||[]).map(p=>[p.name,(p.verified?'已验证':'待验证')+' · PID '+p.pid]))}],
 ['设备连接',Monitor,{'BOX-3':box.state,'设备注册':box.session_registered,'健康确认':box.health_ready,'心跳距今':box.last_box_health_age!=null?Math.round(box.last_box_health_age)+' 秒':null,'Wi-Fi 信号':net.rssi!=null?net.rssi+' dBm':null,'网络掉线次数':net.drops}],
 ['模型与工具',Box,{'语音识别':h.asr?.model,'语言模型':h.llm?.model,'上次响应模型':h.llm?.response_model,'语音合成':h.tts?.active_engine,'合成探测通过':h.tts?.last_probe_ok,'上次识别':h.recent?.asr?.status,'上次回答':h.recent?.answer?.status,'联网检索':h.web_search_enabled,'记忆操作':h.memory_commands,'原生记忆复核':h.native_review_enabled}],
 ['本机 USB 诊断',Usb,{'COM5':({off:'关闭',on:'只读中',busy:'串口不可用',opening:'连接中',mismatch:'未找到原设备'})[f.link.status],'模型检测次数':w.detect,'唤醒命中次数':w.hits,'已收帧数':w.frames,'设备故障标志':w.fault}]]
 return <div className="services">{items.map(([name,I,items],i)=><section className="card" key={name}><h2><I/>{name}</h2>{i===3&&<Switch icon={Usb} label="读取设备数字事件" on={f.serial} action={f.toggle}/>}<Readouts items={items}/>{i===3&&<p className="note">仅匹配原设备，读取状态与时间，不录音。刷机前请关闭。双路检测数据通过局域网读取，无需启用 USB。</p>}</section>)}</div>
}
function App(){
 const [tab,go]=useState(0),f=useFeed(tab===2),[hide,mask]=useState(false),[wave,motion]=useState(!matchMedia('(prefers-reduced-motion: reduce)').matches),[debug,detailMode]=useState(false),[selected,select]=useState(),[privacy,about]=useState(false),[q,query]=useState(''),[filter,setFilter]=useState('all')
 const all=useMemo(()=>groups(f.events),[f.events])
 const g=(tab===1?all.find(a=>a.id===selected):null)||all[0]||{rows:[]}
 const launch=f.busy||f.manager.overall==='STARTING'
 const ready=f.health.ready
 const talk=<Talk g={g} hide={hide} debug={debug} onHide={()=>mask(!hide)}/>
 const logs=[...f.events,...f.usb].sort((a,b)=>b.at-a.at).filter(e=>(filter==='all'||(filter==='box'?e.device_ms!=null:e.device_ms==null))&&(title(e)+' '+detail(e,hide)).toLowerCase().includes(q.toLowerCase()))
 return <><aside><div className="brand"><div>{[15,26,36,26,15].map((x,i)=><i style={{height:x}} key={i}/>)}</div><div>声迹<small>VOICE BOX</small></div></div>
 <nav>{tabs.map((name,i)=>{const Icon=badges[i];return <button key={name} className={i===tab?'active':''} onClick={()=>{go(i);select(null);window.scrollTo(0,0)}}><Icon/>{name}</button>})}</nav>
 <footer><button onClick={f.install}><Download/>安装应用</button><button onClick={()=>about(true)}><ShieldCheck/>隐私与数据</button></footer></aside>
 <main><header><h1>{tab===0?'实时总览':tabs[tab]}</h1><div className="updated"><i className={'dot '+(f.connected?'':'gray')}/>{f.offline?'离线':f.connected?'实时中':'等待事件通道'} <small>更新于 {clock(f.now,false)}</small></div>
 <button className="primary" disabled={launch||f.offline} onClick={async()=>{if(ready){f.notify('语音服务已运行，无需重复启动');return}await f.ensure()}}><Power/>{launch?'启动中…':ready?'服务运行中':'启动语音服务'}</button></header>
 {f.offline&&<p className="warning">本机面板未连接。请从桌面“声迹”重新打开，正在自动重试。</p>}
 {f.dropped>0&&<p>观测缓冲区已更新，有 {f.dropped} 条较早事件没有收到。</p>}
 {tab===0&&<><Hero feed={f} g={g} wave={wave}/><button className="openNodes" onClick={()=>{go(2);window.scrollTo(0,0)}}><Activity/>查看检测设备的实时读数与连接<ChevronRight/></button><div className="split">{talk}<Stat {...{g,wave,setWave:motion,debug,setDebug:detailMode}}/></div></>}
 {tab===1&&<div className="history"><section className="card"><div className="title"><h2>本次会话</h2><button className="icon" title="清空本机临时记录" aria-label="清空" onClick={f.clear}><Trash2/></button></div>
 {!all.length&&<p className="empty">页面打开期间的每轮识别和续说会列在这里。</p>}
 {all.map(t=><button key={t.id} className={'row '+(t===g?'active':'')} onClick={()=>select(t.id)}><small>{clock(t.first,false)} · #{t.number} / {t.rev} · {status(t)}</small><b>{hide?'文字已隐藏':t.merged?.text||t.asr?.text||'等待识别'}</b></button>)}</section>{talk}</div>}
 {tab===2&&<><Devices f={f}/><Services f={f}/></>}
 {tab===3&&<section className="card ledger"><div className="tools"><div className="search"><Search/><input placeholder="筛选事件或文字" aria-label="筛选事件" value={q} onChange={e=>query(e.target.value)}/></div>
 <select aria-label="事件来源" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部来源</option><option value="host">语音桥</option><option value="box">设备 USB</option></select><button className="icon" onClick={()=>mask(!hide)} title="切换文字可见性">{hide?<EyeOff/>:<Eye/>}</button><button className="icon" title="清空记录" onClick={f.clear}><Trash2/></button></div>
 <Log rows={logs} hide={hide} debug={true}/></section>}
 <div className="bottom">仅限本机 · 本次打开期间的事件保存在内存中<button onClick={()=>about(true)}>隐私说明</button><button onClick={f.install}>安装应用</button></div>
 </main>{f.message&&<div role="status" className="toast">{f.message}</div>}
 {privacy&&<div className="overlay" onClick={()=>about(false)}><section className="card dialog" role="dialog" aria-modal="true" onClick={e=>e.stopPropagation()}><div className="title"><h2>隐私与数据</h2><button className="icon" aria-label="关闭" onClick={()=>about(false)}><X/></button></div>
 <p>只在这台电脑显示。页面打开时，语音桥暂存最近 512 条处理事件。最后一个观察窗口关闭后自动清除，连接异常时约 5 秒到期。隐藏文字只改变显示。清空观测记录不会删除个人记忆。</p>
 <p>面板不录音，不保存对话文件。仅在查看设备页时请求检测数据，读数不进入网页缓存和事件日志。可见内容包括识别文本、处理路径、工具耗时、回答和合成文本。模型内部推理不可见。播放状态以设备回执为准。</p><p>顶部曲线为连接动画。USB 诊断默认关闭，开启后仅查看原设备上报的数字。首段语音按文本就绪至首段正文音频计算，不含安抚语，和从开口到听见的时间不同。</p>
 <button className="primary" onClick={()=>{f.clear();about(false)}}><Trash2/>清空临时记录</button></section></div>}</>
}
createRoot(document.getElementById('root')).render(<App/>)
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{})

