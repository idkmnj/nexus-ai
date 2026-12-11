"""Multi-platform gateway adapters sharing one agent + memory.

CLI is fully working. Telegram/Discord adapters are real HTTP clients
activated by tokens from env; without tokens they report honest status
instead of pretending. Sessions map per platform+chat to the same memory.
"""
import json
import urllib.request


class Gateway:
    def __init__(self, agent, queue=None):
        self.agent = agent
        self.queue = queue  # background TaskQueue (scenario 1)

    def handle(self, platform: str, chat_id: str, text: str) -> str:
        return self.agent.run(text, session=f"{platform}:{chat_id}")

    def handle_background(self, platform: str, chat_id: str, text: str):
        if self.queue is None:
            raise RuntimeError("background queue not configured")
        return self.queue.enqueue(text, source=platform, chat_id=chat_id)


class CLIAdapter:
    def __init__(self, gateway: Gateway):
        self.gateway = gateway

    def repl(self, input_fn=input, print_fn=print):
        print_fn("NEXUS Agent OS — اكتب مهمتك، أو exit للخروج")
        while True:
            try:
                text = input_fn("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text.lower() in ("exit", "quit", "خروج"):
                break
            if text:
                print_fn(self.gateway.handle("cli", "local", text))


class TelegramAdapter:
    """Long-polling Telegram bot. Needs TELEGRAM_BOT_TOKEN in env."""

    def __init__(self, gateway: Gateway, token=None):
        self.gateway = gateway
        self.token = token

    def status(self) -> str:
        return "ready" if self.token else "not configured (set TELEGRAM_BOT_TOKEN)"

    def _api(self, method, payload):
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read(1_000_001).decode())

    def poll_once(self, offset=None):
        if not self.token:
            raise RuntimeError(self.status())
        data = self._api("getUpdates", {"offset": offset, "timeout": 30})
        next_offset = offset
        for update in data.get("result", []):
            next_offset = update["update_id"] + 1
            msg = update.get("message") or {}
            text, chat = msg.get("text"), (msg.get("chat") or {}).get("id")
            if text and chat:
                import os
                allow = {x.strip() for x in os.environ.get(
                    "NEXUS_TELEGRAM_ALLOWLIST", "").split(",") if x.strip()}
                if allow and str(chat) not in allow:
                    continue
                if not allow and os.environ.get("NEXUS_ENV") == "production":
                    continue
                answer = self.gateway.handle("telegram", str(chat), text)
                self._api("sendMessage", {"chat_id": chat, "text": answer[:4000]})
        return next_offset


class DiscordAdapter:
    """Discord via webhook send + interaction payload handling.

    Full gateway websocket needs a Discord app/bot token and a websocket
    client; this adapter covers webhook delivery and message handling so
    the core stays dependency-free.
    """

    def __init__(self, gateway: Gateway, webhook_url=None):
        self.gateway = gateway
        self.webhook_url = webhook_url

    def status(self) -> str:
        return "ready (webhook)" if self.webhook_url else "not configured (set DISCORD_WEBHOOK_URL)"

    def handle_message(self, channel_id: str, text: str) -> str:
        answer = self.gateway.handle("discord", channel_id, text)
        if self.webhook_url:
            req = urllib.request.Request(
                self.webhook_url, data=json.dumps({"content": answer[:1900]}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=30).read(65536)
        return answer


class WhatsAppAdapter:
    """WhatsApp via Meta Cloud API webhook payloads.

    Inbound: parse the official webhook shape -> gateway (or background
    queue). Outbound: Graph API send when WHATSAPP_TOKEN +
    WHATSAPP_PHONE_ID are configured; otherwise honest status, and the
    answer is still returned to the caller. No unofficial automation.
    """

    def __init__(self, gateway: Gateway, token=None, phone_id=None,
                 queue=None):
        self.gateway, self.token, self.phone_id = gateway, token, phone_id
        self.queue = queue

    def status(self) -> str:
        return ("ready (Cloud API)" if (self.token and self.phone_id)
                else "not configured (set WHATSAPP_TOKEN + WHATSAPP_PHONE_ID)")

    @staticmethod
    def parse_webhook(payload: dict):
        """Return [(from_number, text)] from a Meta webhook payload."""
        out = []
        for entry in (payload or {}).get("entry", []):
            for change in entry.get("changes", []):
                for msg in (change.get("value") or {}).get("messages", []):
                    text = ((msg.get("text") or {}).get("body") or "").strip()
                    if text and msg.get("from"):
                        out.append((str(msg["from"]), text))
        return out

    def send(self, to: str, text: str) -> bool:
        if not (self.token and self.phone_id):
            return False
        req = urllib.request.Request(
            f"https://graph.facebook.com/v21.0/{self.phone_id}/messages",
            data=json.dumps({"messaging_product": "whatsapp", "to": to,
                             "type": "text",
                             "text": {"body": text[:4000]}}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.token}"}, method="POST")
        urllib.request.urlopen(req, timeout=30).read(65536)
        return True

    def handle_webhook(self, payload: dict, background: bool = False):
        results = []
        for sender, text in self.parse_webhook(payload):
            if background and self.queue is not None:
                item = self.queue.enqueue(text, source="whatsapp",
                                          chat_id=sender)
                results.append({"from": sender, "queued": item["id"]})
            else:
                answer = self.gateway.handle("whatsapp", sender, text)
                self.send(sender, answer)
                results.append({"from": sender, "answer": answer})
        return results
