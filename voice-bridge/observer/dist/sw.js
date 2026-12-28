const version='shengji-3'
self.addEventListener('install',e=>e.waitUntil((async()=>{
 const c=await caches.open(version)
 const html=await fetch('/',{cache:'reload'})
 const paths=[...((await html.clone().text()).matchAll(/"(\/assets\/[\w.-]+)"/g))].map(m=>m[1])
 await c.addAll([...paths,'/icon192.png','/icon512.png','/app.webmanifest'])
 await c.put('/',html)
 await self.skipWaiting()
})()))
self.addEventListener('activate',e=>e.waitUntil((async()=>{
 for(const k of await caches.keys()) if(k.startsWith('shengji-')&&k!==version)await caches.delete(k)
 await self.clients.claim()
})()))
self.addEventListener('fetch',e=>{
 const url=new URL(e.request.url)
 if(e.request.method!=='GET'||url.origin!==self.location.origin||url.pathname.startsWith('/api/')||url.pathname==='/ping')return
 e.respondWith(fetch(e.request).catch(async()=>await caches.match(e.request)||Response.error()))
})
