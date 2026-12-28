import React,{useRef,useState,useEffect} from 'react'
import {Watch,HeartPulse,Droplets,BatteryMedium,BluetoothConnected,BluetoothOff} from 'lucide-react'
import './devices.css'
const states=['未连接','正在连接','正在识别','已连接','正在断开']
function Reading({icon:Icon,title,value,unit,accent}){
 return <div className={'peerMetric '+accent}><span><Icon/>{title}</span>
 <b>{value??'—'}</b> <small>{unit}</small></div>
}
export default function Devices({f}){
 const [confirm,ask]=useState(null),[sending,send]=useState(false)
 const dialog=useRef(null)
 const data=f.devices||{},rows=data.rows||[]
 const live=data.state==='live'
 const valid=confirm&&live&&rows[confirm.slot-1]?.ref===confirm.ref&&!data.busy
 useEffect(()=>{
  if(valid)dialog.current?.showModal()
  else if(confirm)ask(null)
 },[valid,confirm])
 async function submit(row,action){
  if(sending||data.busy)return
  send(true);ask(null)
  try{await f.node(row.slot,action,row.ref)}finally{send(false)}
 }
 return <section className="wearables">
 <div className="deviceTitle"><h2>检测设备</h2>
 <span role="status">{data.notice||(live?'实时更新':data.state==='offline'||f.offline?'BOX 未就绪':'等待设备更新')}</span></div>
 <div className="deviceGrid">{[1,2].map(slot=>{
  const n=rows[slot-1]||{},connected=n.phase===3,phase=n.phase
  const enabled=live&&n.ref&&!sending&&!n.pending&&!data.busy&&(phase===0||connected)
  const Icon=connected?BluetoothConnected:BluetoothOff
  const label=connected?'断开':'连接'
  return <section className={'card wearable '+(connected?'online':'')} key={slot}>
    <div className="peerTop"><span className="wIcon"><Watch/></span>
     <div><h3>设备{slot===1?'一':'二'}{n.chosen&&<small>使用中</small>}</h3>
     <span className="linkLine"><Icon/>{live?(n.pending?'正在处理':n.ref?states[phase]:'尚未发现'):'状态未知'}</span></div>
     <button aria-label={label+'设备'+slot} disabled={!enabled} onClick={()=>connected?ask(n):submit(n,'connect')}>{label}</button>
    </div>
    <div className="sample">
     <Reading icon={HeartPulse} accent="heart" title="心率" value={n.hr} unit="次/分"/>
     <Reading icon={Droplets} accent="oxygen" title="血氧" value={n.oxygen} unit="%"/>
     <Reading icon={BatteryMedium} accent="battery" title="电量" value={n.battery} unit="%"/>
    </div>
    <div className="readingAge">{!live?'等待 BOX 回传状态':!connected?(n.ref?'连接后可查看实时读数':'请打开检测件，放到 BOX 附近'):n.age==null?'等待新的测量数据':(n.age<2000?'刚刚采样':Math.floor(n.age/1000)+' 秒前采样')+(!n.hr&&!n.oxygen?' · 暂无有效心率和血氧':'')}</div>
  </section>
 })}</div>
 {valid&&<dialog className="confirmDevice" ref={dialog} onCancel={()=>ask(null)} aria-labelledby="disconnectTitle">
 <h2 id="disconnectTitle">断开设备{confirm.slot===1?'一':'二'}？</h2>
 <p>本次开机将暂停这台设备的自动重连。需要时可点“连接”恢复。</p>
 <div><button autoFocus onClick={()=>ask(null)}>取消</button><button onClick={()=>submit(confirm,'disconnect')}>确认断开</button></div></dialog>}
 </section>
}
