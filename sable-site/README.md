# Sable Agent — Browser Site

Sable Agent © 2026 Redz. All Rights Reserved.

Deploy on Railway from this folder (Dockerfile). Environment: `SABLE_REQUIRE_AUTH=1` is set in the image; Railway provides `PORT` and HTTPS. No API keys are planted — each user enters their own key in their isolated session. Local Ollama/Colab engines are not inside the cloud image; cloud chat uses the user's API key, with local rules fallback.

Sable Next tools (ast-grep, Repomix, OpenSpec, Schemathesis) are integrated in the backend as approval-gated agent skills (max 3 per role/task) via the local router `~/workspace/tools/sable-next/bin/sable-next-tools.py`. That router is a local-machine tool and is not inside the cloud image: on Railway the tools report `installed=false` and runs fail closed. No user data or keys are shipped in this package (`data/` is git/docker-ignored).
