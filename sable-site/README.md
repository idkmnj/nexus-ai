# Sable Agent — Browser Site

Sable Agent © 2026 Redz. All Rights Reserved.

Deploy on Railway from this folder (Dockerfile). Environment: `SABLE_REQUIRE_AUTH=1` is set in the image; Railway provides `PORT` and HTTPS. No API keys are planted — each user enters their own key in their isolated session. Local Ollama/Colab engines are not inside the cloud image; cloud chat uses the user's API key, with local rules fallback.
