# محرك NEXUS المحلي (16GB / 30GB RAM)
نماذج معتمدة فقط: `qwen3:14b` Q4_K_M لبروفايل 16GB/Colab T4، و`qwen3:32b` (منطق/برمجة) و`qwen3:30b-a3b` (أسرع) لبروفايل 30GB. نموذج واحد محمّل بوقت واحد (`OLLAMA_MAX_LOADED_MODELS=1`)، سياق 8192، لترك مساحة للنظام والمراقب.

## بروفايل 16GB / Colab T4
```bash
cd local-engine && NEXUS_PROFILE=16gb ./startup.sh   # auto يختاره تلقائياً إذا الرام <24GB
# أو: NEXUS_PROFILE=16gb ./ollama_serve.sh
ollama list   # qwen3:14b
curl http://127.0.0.1:11434/v1/models
curl http://127.0.0.1:11434/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"qwen3:14b","messages":[{"role":"user","content":"قل مرحبا"}]}'
```
GGUF بديل: `./llama_server.sh /path/qwen3-14b-Q4_K_M.gguf` مع `ALIAS=qwen3:14b CTX=8192`.

## تشغيل Ollama
```bash
cd local-engine && ./ollama_serve.sh
# أو النموذج الأسرع:
NEXUS_MODEL=qwen3:30b-a3b ./ollama_serve.sh
./watchdog.sh   # طرفية ثانية: إعادة تشغيل تلقائية
```
## llama-server (GGUF)
```bash
./llama_server.sh /path/qwen3-32b-Q4_K_M.gguf   # Base URL: http://<ip>:8081/v1
```
## التأكد من الربط
```bash
curl http://127.0.0.1:11434/v1/models
curl http://127.0.0.1:11434/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"qwen3:32b","messages":[{"role":"user","content":"قل مرحبا"}]}'
```
بالتطبيق: زر «🖥 سطح مكتب» ← Base URL ‏`http://<IP الجهاز>:11434/v1` ← اختر النموذج/Temperature/Context ← فحص الربط. الجوال والمحرك بنفس الشبكة المحلية؛ لا تعرّض المنفذ للإنترنت.

## Kaggle / رام سحابي فوق 30GB
- Kaggle: ~30GB RAM + T4×2، جلسة ~12 ساعة وحصة أسبوعية، يحتاج حساباً وتوثيق هاتف بيد المالك. الدفتر الجاهز: `kaggle/nexus_kaggle_engine.ipynb` (Qwen3-32B، بديل 30B-A3B، نفق Cloudflare/ngrok). رابط النفق يُلصق بالتطبيق: سطح مكتب ← Base URL ‏`https://<tunnel>/v1`. النفق غير المصادق مؤقت فقط ولا تشاركه.
- Colab: ~12.7GB RAM + T4 15GB VRAM — يكفي 14B لا 32B كاملاً.
- بدائل رام أكبر: جهاز/سيرفر مالك 32GB+، أو GPU سحابي مدفوع (يحتاج بطاقة المالك) — لا يُعرض كمجاني.
- حد صريح: جلسات Kaggle/Colab تنام وتموت، فالمحرك المحلي يعمل فقط أثناء جلستك، وكل جلسة رابط نفق جديد.

## تثبيت فعلي + Startup (بيئة 30GB / Kaggle)
```bash
cd local-engine && ./startup.sh
# يثبّت Ollama إن غاب، يشغّل serve بالخلفية، ينزّل qwen3:30b-a3b وqwen3:32b، ويتحقق بـ ollama list
./watchdog.sh   # إعادة تشغيل تلقائية عند موت المحرك
curl http://127.0.0.1:11434/v1/models
```
حاوية جاهزة:
```bash
docker build -f Dockerfile.ollama -t nexus-engine .
docker run -d --name nexus-engine --restart unless-stopped -p 127.0.0.1:11434:11434 -v nexus-ollama:/root/.ollama nexus-engine
docker exec nexus-engine ollama list
```
نموذج واحد محمّل بوقت واحد؛ التنزيل الأول ~19GB لكل نموذج ويبقى بالـ volume.
