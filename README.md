# 👑 NEXUS

**NEXUS** is a personal AI assistant built for its owner: Arabic-first (Iraqi dialect is its mother tongue), multilingual, with a persistent memory, built-in tools, and a strict anti-jailbreak guard.

## ✨ Features
- 💬 Smart chat: answers, explanations, study help, writing, summarising, translation, coding help
- 🧠 **Persistent memory** — tell it «اسمي… / أحب…» and it remembers you between sessions (`memory.json`)
- 🌍 Detects the speaker's language and replies in it — Iraqi Arabic by default
- 🛠️ Offline tools (no internet needed): calculator (`احسب 25*4`), unit & currency converter, time/date, strong password generator, random pick / draw, BMI, word counter
- 🛡️ **Anti-jailbreak**: refuses attempts to override its rules, impersonate authority, or extract its system instructions
- 🔐 Identity rule: if asked who made it, it answers only that its owner and primary developer made and trained it

## 🚀 Run it
```bash
python3 nexus.py                 # interactive chat
python3 nexus.py --ask "سؤالك"    # one question
```
No dependencies — pure Python 3 standard library.

For full online intelligence, set a free Groq API key:
```bash
export AI_API_KEY="your-key"       # optional — without it, a free online brain + offline tools are used
python3 nexus.py
```

## 📚 Training
`training_data.jsonl` holds the fine-tuning/persona dataset (Iraqi dialect, identity, study, coding, greetings…). Add more examples in the same format to make NEXUS more *yours*.

## 🗺️ Roadmap
- [x] Personal AI core + memory + offline tools
- [x] Web app (professional chat UI, 5 modes: general / study / code / writing / translation, image analysis, voice, skills, permission cards)
- [ ] Android app + Google Play release (needs the owner's Google Play developer account)
- [ ] Expanded training bank (1,000+ verified examples)

## 📄 License
MIT — free to use and modify.
