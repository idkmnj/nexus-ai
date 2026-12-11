// Login-screen screenshot (390x844): unauthenticated /api/auth/me
// 401 makes the real first-open screen appear, as in production.
import { chromium } from 'playwright-core';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';
const root = new URL('..', import.meta.url).pathname;
const types = {'.html':'text/html','.jpg':'image/jpeg'};
const srv = createServer(async (req,res)=>{
  const path = req.url==='/'||req.url==='/chat' ? '/chat.html' : req.url.split('?')[0];
  if (path.startsWith('/api/')) { res.writeHead(401,{'Content-Type':'application/json'});
    return res.end(JSON.stringify({ok:false,error:'login required'})); }
  try{ const data = await readFile(join(root,path));
    res.writeHead(200,{'Content-Type':types[extname(path)]||'application/octet-stream'}); res.end(data);
  }catch{ res.writeHead(404); res.end('{}'); }
});
await new Promise(r=>srv.listen(18767,'127.0.0.1',r));
const browser = await chromium.launch({args:['--no-sandbox']});
const page = await browser.newPage({viewport:{width:390,height:844},deviceScaleFactor:2});
const errors=[]; page.on('pageerror',e=>errors.push(String(e)));
await page.goto('http://127.0.0.1:18767/chat',{waitUntil:'networkidle'});
await page.waitForSelector('#auth-screen.show');
await page.fill('#auth-name','نزار');
await page.fill('#auth-email','owner@example.com');
await page.waitForTimeout(500);
await page.screenshot({path:join(root,'screenshots/nexus-login-mobile.png')});
console.log(JSON.stringify({ok:errors.length===0,errors,
  visible:await page.isVisible('#login-form')}));
await browser.close(); srv.close();
