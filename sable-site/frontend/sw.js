const C="sable-agent-v4";
const STATIC=[".","index.html","styles.css","app.js","manifest.webmanifest"];
self.addEventListener("install",e=>{self.skipWaiting();e.waitUntil(caches.open(C).then(c=>c.addAll(STATIC)))});
self.addEventListener("activate",e=>e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
self.addEventListener("fetch",e=>{const u=new URL(e.request.url);
if(e.request.method!=="GET"||u.origin!==self.location.origin)return;
const name=u.pathname.split("/").pop()||"index.html";
// Only the known static shell is cached. API, /v1 and every other
// response (per-user data) never enters the cache, so a shared device
// cannot replay the previous user's data after logout.
if(!STATIC.includes(name)&&!u.pathname.startsWith("/vendor/"))return;
e.respondWith(fetch(e.request).then(r=>{const c=r.clone();caches.open(C).then(x=>x.put(e.request,c));return r}).catch(()=>caches.match(e.request)))});
