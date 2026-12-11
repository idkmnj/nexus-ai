// Actual UI screenshots (390x844) via playwright-core headless shell.
import { chromium } from 'playwright-core';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';
const root = new URL('..', import.meta.url).pathname;
const types = {'.html':'text/html','.jpg':'image/jpeg','.js':'text/javascript'};
const srv = createServer(async (req,res)=>{
  const path = req.url==='/'||req.url==='/chat' ? '/chat.html' : req.url.split('?')[0];
  try{ const data = await readFile(join(root,path));
    res.writeHead(200,{'Content-Type':types[extname(path)]||'application/octet-stream'}); res.end(data);
  }catch{ res.writeHead(404); res.end('{}'); }
});
await new Promise(r=>srv.listen(18766,'127.0.0.1',r));
const browser = await chromium.launch({args:['--no-sandbox']});
const page = await browser.newPage({viewport:{width:390,height:844},deviceScaleFactor:2});
const errors=[]; page.on('pageerror',e=>errors.push(String(e)));
await page.goto('http://127.0.0.1:18766/chat',{waitUntil:'networkidle'});
await page.evaluate(()=>{
  appendUser('انسخ واجهتك كلها كاملة بنفس الفريمات، الأفتار فوق والاسم وكذا');
  appendAssistant('تمام، بنيتها: الأفتار فوق والاسم وonline، خمسة تبويبات تحت، سايدبار وإعدادات وبروفايل — وبنفس السلاسة.',{promptText:'x'});
  document.getElementById('onlineLabel').textContent='Nexus is working…';
});
await page.waitForTimeout(600);
await page.screenshot({path:join(root,'screenshots/nexus-ui-mobile.png')});
await page.evaluate(()=>{document.getElementById('onlineLabel').textContent='online';openSidebar()});
await page.waitForTimeout(600);
await page.screenshot({path:join(root,'screenshots/nexus-ui-sidebar.png')});
await page.evaluate(()=>{closeSidebar();renderProfile();openSheet('profileSheet')});
await page.waitForTimeout(700);
await page.screenshot({path:join(root,'screenshots/nexus-ui-profile.png')});
await page.evaluate(()=>{closeSheet('profileSheet');openSettings()});
await page.waitForTimeout(700);
await page.screenshot({path:join(root,'screenshots/nexus-ui-settings.png')});
console.log(JSON.stringify({ok:errors.length===0,errors}));
await browser.close(); srv.close();
