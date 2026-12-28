import {useEffect,useRef,useState} from 'react'
const id=crypto.randomUUID().replaceAll('-','')
let key, pending
async function api(mode,data={},keepalive=false){
 if(!key) {
   pending??=fetch('/api/session',{headers:{'X-Panel':'voice'},cache:'no-store'}).then(r=>r.json()).finally(()=>pending=null)
   key=(await pending).csrf
 }
 const r=await fetch('/api/'+mode,{method:'POST',headers:{'X-Panel':key,'Content-Type':'application/json'},
 body:JSON.stringify({view:id,...data}),keepalive,signal:keepalive?undefined:AbortSignal.timeout(mode==='start'?20000:3500)})
 if(!r.ok){key=null;throw new Error('unavailable')}
 return r.json()
}
export function useFeed(devices){
 const [state,set]=useState({events:[],usb:[],health:{},manager:{},link:{},boot:true})
 const settings=useRef({usb:false,cursor:0,usbCursor:0})
 useEffect(()=>{settings.current.devices=devices},[devices])
 const [serial,setSerial]=useState(false)
 const [message,notify]=useState('')
 const [busy,start]=useState(false)
 const [install,prompt]=useState(null)
 useEffect(()=>{
   let done=false,timer,epoch,stamp
   const x=settings.current
   async function tick(){
    try{
     const value=await api('read',{...x,devices:x.devices&&!document.hidden})
     if(done)return
     const {live,link}=value
     const reset=epoch!==live.epoch||x.cursor>live.cursor
     epoch=live.epoch
     x.cursor=live.cursor||0;x.usbCursor=link.cursor
     set(s=>({...value,connected:!!epoch,events:[...(reset?[]:s.events),...(live.events||[])].slice(-512),
         usb:x.usb?[...s.usb,...link.events].slice(-120):[],dropped:(reset?0:s.dropped||0)+(live.dropped||0)}))
    }catch{
     if(!done)set({events:[],usb:[],manager:{},health:{},link:{},offline:true})
    }
    if(!done)timer=setTimeout(tick,450)
   }
   function leave(){done=true;clearTimeout(timer);if(key)api('close',{},true).catch(()=>{});set(s=>({...s,events:[],usb:[]}))}
   function show(e){if(e.persisted)location.reload()}
   function offer(e){e.preventDefault();prompt(e)}
   window.addEventListener('beforeinstallprompt',offer);window.addEventListener('pagehide',leave);window.addEventListener('pageshow',show)
   tick()
   return ()=>{leave();window.removeEventListener('pagehide',leave);window.removeEventListener('pageshow',show);window.removeEventListener('beforeinstallprompt',offer)}
 },[])
 useEffect(()=>{if(message){const t=setTimeout(()=>notify(''),5500);return()=>clearTimeout(t)}},[message])
 return {...state,serial,message,notify,busy,
  node:async(slot,action,ref)=>{
   try{
    const {result}=await api('node',{slot,action,ref})
    notify(({queued:'已提交，等待 BOX 反馈',expired:'设备状态已变，请重新选择',busy:'请等待上一次操作完成'})[result]||'无法操作')
   }catch{notify('面板没有收到回执，请核对实际状态')}
  },
  toggle:()=>{settings.current.usb=!serial;setSerial(!serial)},
  clear:async()=>{try{await api('clear');set(s=>({...s,events:[],usb:[]}));notify('本机临时记录已清空')}catch{notify('未连接到观测服务')}},
  ensure:async()=>{start(true);try{const r=await api('start');notify(({accepted:'管理器已接收启动请求，请等待就绪',starting:'服务正在启动',refused:'管理器暂未接受启动请求'})[r.result]||'启动失败，请查看设备与服务')}catch{notify('无法连接到本机面板服务')}finally{start(false)}},
  install:async()=>{if(install){await install.prompt();await install.userChoice;prompt(null)}else notify(matchMedia('(display-mode: standalone)').matches?'当前已在独立应用中运行':'可在 Edge 或 Chrome 菜单中选择安装此应用，也可直接使用桌面入口。')}
 }
}
