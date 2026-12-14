"use strict";
const $=id=>document.getElementById(id);
const api=async(p,m="GET",b)=>{const r=await fetch(p,{method:m,headers:{"Content-Type":"application/json","X-Sable-Locale":LANG==="ar"?"ar-IQ":"en-US"},body:b?JSON.stringify(b):undefined});const j=await r.json().catch(()=>({}));if(!r.ok){if(r.status===401&&j.error_code==="login_required")showAuthGate();throw new Error(j.error||r.status)}return j};
function showAuthGate(){$("authGate").style.display="flex"}
// No logo/mascot (cancelled logo removed): plain Sable wordmark only.
(function(){const el=$("wordmark");if(el){el.textContent="Sable";el.className="wordmark";}})();
const mascotState=s=>{};
// i18n toggle: Arabic RTL <-> English LTR, persisted, sent to backend.
const I18N={ar:{chat:"محادثة",files:"ملفات",term:"ترمنال",agents:"وكلاء",skills:"مهارات",git:"Git",memory:"ذاكرة",settings:"إعدادات",send:"إرسال",pipeline:"تشغيل الوكلاء التسعة",login:"دخول",register:"إنشاء حساب",guest:"تخطي كضيف",ph:"اطلب مهمة… أو /help"},
en:{chat:"Chat",files:"Files",term:"Terminal",agents:"Agents",skills:"Skills",git:"Git",memory:"Memory",settings:"Settings",send:"Send",pipeline:"Run the nine agents",login:"Log in",register:"Create account",guest:"Continue as guest",ph:"Ask for a task… or /help"}};
let LANG=localStorage.getItem("sable-lang")||"ar";
function applyLang(l){LANG=l;localStorage.setItem("sable-lang",l);document.documentElement.lang=l;document.documentElement.dir=l==="ar"?"rtl":"ltr";
document.querySelectorAll("[data-i18n]").forEach(e=>{const v=I18N[l][e.dataset.i18n];if(v)e.textContent=v});
$("input").placeholder=I18N[l].ph;$("langToggle").textContent=l==="ar"?"EN":"عربي"}
$("langToggle").onclick=()=>applyLang(LANG==="ar"?"en":"ar");applyLang(LANG);
// tabs
document.querySelectorAll("#tabs button").forEach(b=>b.onclick=()=>{document.querySelectorAll("#tabs button").forEach(x=>x.classList.remove("on"));b.classList.add("on");document.querySelectorAll(".tab").forEach(x=>x.classList.remove("on"));$("tab-"+b.dataset.tab).classList.add("on");loaders[b.dataset.tab]?.()});
async function engine(){try{const e=await api("/api/engine/status");$("engineStatus").textContent="المحرك الفعال: "+(e.active_engine||"غير معروف")+(e.ollama?.models?.length?" ("+e.ollama.models.join("، ")+")":"")}catch(e){$("engineStatus").textContent="المحرك غير متصل"}}
engine();setInterval(engine,20000);
// auth gate: cloud mode requires email login or guest; session cookie only,
// identity header is never sent (server session always wins).
let AUTH_REQUIRED=false;
async function refreshAccount(){if(!AUTH_REQUIRED){$("accountBtn").hidden=true;return}
try{const me=await api("/api/auth/me");$("accountBtn").hidden=false;
$("accountBtn").textContent=(me.guest?(LANG==="ar"?"ضيف":"Guest"):me.email)+" — "+(LANG==="ar"?"خروج":"Log out")}catch(e){$("accountBtn").hidden=true}}
async function authInit(){try{const h=await api("/api/health");AUTH_REQUIRED=!!h.auth_required;if(!AUTH_REQUIRED)return;
try{await api("/api/auth/me");refreshAccount()}catch(e){showAuthGate()}}catch(e){}}
async function authPost(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-Sable-Locale":LANG==="ar"?"ar-IQ":"en-US"},body:JSON.stringify(body||{})});
const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||r.status);return j}
let authBusy=false;
async function authDo(path,body){if(authBusy)return;authBusy=true;
["authLogin","authRegister","authGuest"].forEach(id=>$(id).disabled=true);
try{await authPost(path,body);$("authGate").style.display="none";$("authPass").value="";$("authErr").textContent="";
engine();refreshAccount();api("/api/permissions").then(p=>$("mode").value=p.mode).catch(()=>{})}
catch(e){$("authErr").textContent=e.message}
finally{authBusy=false;["authLogin","authRegister","authGuest"].forEach(id=>$(id).disabled=false)}}
$("accountBtn").onclick=async()=>{if(!confirm(LANG==="ar"?"تسجيل الخروج؟":"Log out?"))return;
try{await authPost("/api/auth/logout",{})}catch(e){}
$("authPass").value="";$("accountBtn").hidden=true;showAuthGate()};
$("authForm").onsubmit=e=>{e.preventDefault();authDo("/api/auth/login",{email:$("authEmail").value,password:$("authPass").value})};
$("authRegister").onclick=()=>authDo("/api/auth/register",{email:$("authEmail").value,password:$("authPass").value});
$("authGuest").onclick=()=>authDo("/api/auth/guest",{});
authInit();

api("/api/permissions").then(p=>$("mode").value=p.mode).catch(()=>{});
$("mode").onchange=async()=>{if(!confirm("تغيير وضع الصلاحيات إلى "+$("mode").value+"؟"))return;await api("/api/permissions","POST",{mode:$("mode").value,approved:true})};
// chat with stop/steer
let ctrl=null,history=[];
function addMsg(t,me){const d=document.createElement("div");d.className="msg "+(me?"me":"ai");d.textContent=t;$("msgs").appendChild(d);d.scrollIntoView();history.push({role:me?"user":"assistant",content:t});return d}
addMsg("أهلاً، أنا Sable Code. اطلب مهمة أو اكتب /help",false);
$("send").onclick=async()=>{const t=$("input").value.trim();if(!t)return;$("input").value="";addMsg(t,true);mascotState("thinking");
$("stop").hidden=false;ctrl=new AbortController();$("steps").textContent="يفكر وينفذ…";
const sendChat=async(approved)=>{const r=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json","X-Sable-Locale":LANG==="ar"?"ar-IQ":"en-US"},signal:ctrl.signal,body:JSON.stringify({message:t,mode:$("mode").value,approved:!!approved})});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j};
try{let j=await sendChat(false);
if((j.tools||[]).some(x=>x.status==="approval_required")&&confirm("هذه المهمة تحتاج موافقتك الظاهرة للتنفيذ. تنفيذ؟"))j=await sendChat(true);
$("steps").textContent=(j.steps||j.progress||[]).map(s=>typeof s==="string"?s:(s.agent||s.step||"")+" "+(s.status||"")).join("\n");
addMsg(j.reply||JSON.stringify(j),false);mascotState("success");engine()}
catch(e){addMsg(e.name==="AbortError"?"أوقفت المهمة.":"خطأ: "+e.message,false);mascotState("error")}
$("stop").hidden=true;$("steps").textContent=""};
$("stop").onclick=()=>ctrl?.abort();
$("input").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();$("send").click()}});
$("pipeline").onclick=async()=>{const t=$("input").value.trim()||prompt("مهمة الوكلاء التسعة:");if(!t)return;addMsg("تسعة وكلاء: "+t,true);$("steps").textContent="الخط يعمل ويراجع…";
try{const j=await api("/api/pipeline","POST",{task:t});$("steps").textContent=(j.steps||[]).map(s=>s.agent+": "+s.status).join("\n");addMsg(j.reply||j.summary||JSON.stringify(j).slice(0,2000),false);mascotState("success")}catch(e){addMsg("خطأ: "+e.message,false);mascotState("error")}};
$("compact").onclick=async()=>{const j=await api("/api/context/compact","POST",{messages:history});addMsg(j.compacted?`ضُغط السياق ${j.chars_before} ← ${j.chars_after}`:"السياق قصير، لا حاجة للضغط",false)};
// voice: real Web Speech, honest if unsupported
let rec=null,speaking=false;
$("voice").onclick=()=>{const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
if(!SR){$("voiceState").textContent="المتصفح لا يدعم التعرف الصوتي هنا";return}
if(rec){rec.stop();rec=null;$("voiceState").textContent="";return}
rec=new SR();rec.lang="ar-IQ";rec.interimResults=true;$("voiceState").textContent="🎙 يسمع… اضغط للإيقاف";
rec.onresult=e=>{const t=[...e.results].map(r=>r[0].transcript).join("");$("input").value=t;
if(e.results[e.results.length-1].isFinal){rec.stop();rec=null;$("send").click()}};
rec.onerror=e=>{$("voiceState").textContent="خطأ صوت: "+e.error;rec=null};rec.start()};
// loaders
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const card=(t,b)=>`<div class="card"><b>${esc(t)}</b><div>${esc(b||"")}</div></div>`;
const loaders={
files:async()=>{try{const j=await api("/api/files?path="+encodeURIComponent($("fpath").value));$("flistout").textContent=JSON.stringify(j,null,1).slice(0,4000);if(j.content!==undefined)$("fedit").value=j.content}catch(e){$("flistout").textContent=e.message}},
agents:async()=>{const j=await api("/api/agents");$("agents").innerHTML=(j.agents||[]).map(a=>card(a.name||a.id,a.role||a.description||"")).join("")},
skills:async()=>{const j=await api("/api/skills");const items=j.skills||j.items||j.external||[];$("skills").innerHTML=card("المهارات",JSON.stringify(j).slice(0,1500))},
mcp:async()=>{const j=await api("/api/mcp/servers");$("mcp").innerHTML=(j.servers||[]).map(s=>card(s.name,s.command+" — أدوات: "+(s.tools?.length||0))).join("")||card("لا خوادم","أضف أمر stdio أو رابط HTTP")},
providers:async()=>{const j=await api("/api/providers");$("providers").innerHTML=card("المزودون",JSON.stringify(j).slice(0,1500))},
memory:async()=>{const j=await api("/api/memory?q="+encodeURIComponent($("mq").value));$("memory").innerHTML=(j.items||[]).map(m=>card(m.layer||"ذاكرة",m.content||m.text||"")).join("")},
settings:async()=>{const j=await api("/api/project");$("sablemd").value=(j.sable_md??j.content)||""},
git:async()=>{$("gout").textContent=JSON.stringify(await api("/api/git/status"),null,1)}};
window.discover=async id=>{try{alert(JSON.stringify(await api(`/api/mcp/servers/${id}/discover`,"POST",{})).slice(0,800));loaders.mcp()}catch(e){alert(e.message)}};
$("flist").onclick=loaders.files;
$("fsave").onclick=async()=>{if(!confirm("حفظ الملف؟ تُنشأ نقطة استرجاع قبل الكتابة"))return;try{$("fdiffout").textContent=JSON.stringify(await api("/api/files/write","POST",{path:$("fpath").value,content:$("fedit").value,mode:$("mode").value}))}catch(e){$("fdiffout").textContent=e.message}};
$("fdiff").onclick=async()=>{$("fdiffout").textContent=(await api("/api/files/diff","POST",{path:$("fpath").value,content:$("fedit").value})).diff||"لا فروق"};
// Server-bound approval: after the visible confirm(), fetch a single-use
// token bound to this exact command body, then execute with it.
async function boundApproval(action,body){try{const canon=JSON.stringify(Object.fromEntries(Object.entries(body).sort(([a],[b])=>a<b?-1:1)));const buf=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(canon));const detail=[...new Uint8Array(buf)].map(b=>b.toString(16).padStart(2,"0")).join("");const r=await api("/api/approvals","POST",{action,detail,approved:true});return r.approval_token||""}catch(e){return ""}}
$("run").onclick=async()=>{const c=$("cmd").value;try{let j;try{j=await api("/api/terminal","POST",{command:c,mode:$("mode").value})}catch(e){if(!confirm("تنفيذ الأمر؟ "+c))return;const tok=await boundApproval("POST /api/terminal",{command:c,mode:$("mode").value});j=await api("/api/terminal","POST",{command:c,approved:true,approval_token:tok,mode:$("mode").value})}$("termout").textContent=(j.output||JSON.stringify(j))}catch(e){$("termout").textContent=e.message}};
$("wt").onclick=async()=>{$("wtout").textContent=JSON.stringify(await api("/api/subagents/worktree","POST",{name:$("wtname").value||"sub"}),null,1)};
$("mcpadd").onclick=async()=>{if(!confirm("إضافة خادم MCP قد يشغّل أدوات. موافقة؟"))return;await api("/api/mcp/servers","POST",{name:$("mcpname").value,command:$("mcpcmd").value,approved:true});loaders.mcp()};
$("psave").onclick=async()=>{try{$("pout").textContent=JSON.stringify(await api("/api/providers","POST",{type:$("ptype").value,base_url:$("pbase").value,model:$("pmodel").value,api_key:$("pkey").value}));$("pkey").value="";engine()}catch(e){$("pout").textContent=e.message}};
$("ptest").onclick=async()=>{try{$("pout").textContent=JSON.stringify(await api("/api/providers/test","POST",{type:$("ptype").value,base_url:$("pbase").value,model:$("pmodel").value,api_key:$("pkey").value}))}catch(e){$("pout").textContent=e.message}};
$("gstatus").onclick=loaders.git;
$("gdiff").onclick=async()=>{$("gout").textContent=(await api("/api/git/diff")).diff||"لا فروق"};
$("ginit").onclick=async()=>{if(confirm("تهيئة git؟"))$("gout").textContent=JSON.stringify(await api("/api/git/init","POST",{approved:true}))};
$("gcommit").onclick=async()=>{if(confirm("Commit كل التغييرات؟"))$("gout").textContent=JSON.stringify(await api("/api/git/commit","POST",{message:$("gmsg").value,approved:true}))};
$("gpr").onclick=async()=>{$("gout").textContent=JSON.stringify(await api("/api/git/pr","POST",{}),null,1)};
$("msearch").onclick=loaders.memory;
$("madd").onclick=async()=>{await api("/api/memory","POST",{content:$("mnew").value});$("mnew").value="";loaders.memory()};
$("smdsave").onclick=async()=>{$("setout").textContent=JSON.stringify(await api("/api/project","POST",{content:$("sablemd").value,approved:true}))};
$("smdinit").onclick=async()=>{$("setout").textContent=JSON.stringify(await api("/api/project/init","POST",{}));loaders.settings()};
$("hooksbtn").onclick=async()=>{$("setout").textContent=JSON.stringify(await api("/api/hooks"),null,1)};
$("permbtn").onclick=async()=>{$("setout").textContent=JSON.stringify(await api("/api/permissions"),null,1)};
if("serviceWorker" in navigator)navigator.serviceWorker.register("sw.js").catch(()=>{});
