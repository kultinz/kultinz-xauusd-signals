"""Unit and HTTP integration tests for zero-tech onboarding and Web Setup Wizard."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request

from app.bot import SignalBotRunner
from app.config import BotConfig
from app.onboarding import (
    BotConnectionStore,
    ConnectedBot,
    OnboardingValidationError,
    auto_detect_chat_id,
    sanitize_and_validate_bot_token,
    sanitize_and_validate_chat_id,
    verify_bot_token,
)
from app.web import WebPortalServer, _PORTAL_HTML, _write_env_key

_VALID_TOKEN = "123456789:ABCdefGHI_jklMNO-pqrSTUvwxYZ12345"


class OnboardingTests(unittest.TestCase):
    def test_token_sanitizes_quotes_and_bot_prefix(self) -> None:
        raw = f'  "bot{_VALID_TOKEN}"  '
        self.assertEqual(sanitize_and_validate_bot_token(raw), _VALID_TOKEN)

    def test_token_rejects_username_and_link(self) -> None:
        for bad in ("@mygold_bot", "https://t.me/mygold_bot"):
            with self.assertRaises(OnboardingValidationError) as ctx:
                sanitize_and_validate_bot_token(bad)
            self.assertEqual(ctx.exception.step, "token")
            self.assertIn("username or link", str(ctx.exception))

    def test_token_rejects_missing_colon(self) -> None:
        with self.assertRaises(OnboardingValidationError) as ctx:
            sanitize_and_validate_bot_token("123456789ABCdef")
        self.assertIn("colon", str(ctx.exception))

    def test_chat_id_rejects_username(self) -> None:
        with self.assertRaises(OnboardingValidationError) as ctx:
            sanitize_and_validate_chat_id("@alex_trader", bot_token=_VALID_TOKEN)
        self.assertEqual(ctx.exception.step, "chat_id")
        self.assertIn("numbers only", str(ctx.exception))

    def test_chat_id_rejects_bots_own_id(self) -> None:
        with self.assertRaises(OnboardingValidationError) as ctx:
            sanitize_and_validate_chat_id("123456789", bot_token=_VALID_TOKEN)
        self.assertIn("Bot's own ID", str(ctx.exception))

    def test_chat_id_accepts_personal_and_channel_ids(self) -> None:
        self.assertEqual(sanitize_and_validate_chat_id("987654321", _VALID_TOKEN), "987654321")
        self.assertEqual(
            sanitize_and_validate_chat_id("-1001234567890", _VALID_TOKEN),
            "-1001234567890",
        )

    def test_verify_bot_token_and_auto_detect_chat_id(self) -> None:
        session = MagicMock()
        me_resp = MagicMock()
        me_resp.raise_for_status.return_value = None
        me_resp.json.return_value = {
            "ok": True,
            "result": {"id": 123456789, "username": "mygold_bot", "first_name": "MyGold"},
        }
        upd_resp = MagicMock()
        upd_resp.raise_for_status.return_value = None
        upd_resp.json.return_value = {
            "ok": True,
            "result": [
                {
                    "update_id": 10,
                    "message": {
                        "from": {"id": 987654321, "is_bot": False},
                        "chat": {"id": 987654321, "type": "private", "first_name": "Alex"},
                        "text": "/start",
                    },
                }
            ],
        }
        session.post.side_effect = [me_resp, me_resp, upd_resp]

        info = verify_bot_token(_VALID_TOKEN, session=session)
        self.assertEqual(info["username"], "mygold_bot")

        detected = auto_detect_chat_id(_VALID_TOKEN, session=session)
        self.assertEqual(detected["chat_id"], "987654321")
        self.assertEqual(detected["chat_title"], "Alex")

    def test_connection_store_persists_and_masks_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            saved = store.upsert_bot(
                ConnectedBot(
                    bot_token=_VALID_TOKEN,
                    chat_id="987654321",
                    bot_username="mygold_bot",
                )
            )
            self.assertEqual(saved.masked_token, "123456789:****")
            loaded = store.list_bots()
            self.assertEqual(len(loaded), 1)
            self.assertTrue(loaded[0].alerts_enabled)

            self.assertTrue(store.set_alerts_enabled(_VALID_TOKEN, "987654321", False))
            self.assertFalse(store.list_bots()[0].alerts_enabled)

            self.assertTrue(store.remove_bot(_VALID_TOKEN, "987654321"))
            self.assertEqual(store.list_bots(), [])

    def test_web_portal_endpoints_and_no_secret_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            config = BotConfig(
                twelve_data_api_key="td-secret-key",
                enable_web_portal=True,
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            runner = SignalBotRunner(config=config, market_client=MagicMock(), connection_store=store)
            server = WebPortalServer(
                runner=runner,
                store=store,
                host="127.0.0.1",
                port=0,
                env_path=str(Path(tmpdir) / ".env"),
            )
            server.start()
            base_url = f"http://127.0.0.1:{server.bound_port}"
            try:
                html = urllib.request.urlopen(f"{base_url}/").read().decode("utf-8")
                self.assertIn("Connect Your Own Telegram Bot", html)

                def _post(path: str, data: dict) -> tuple[int, dict]:
                    req = urllib.request.Request(
                        f"{base_url}{path}",
                        data=json.dumps(data).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    try:
                        with urllib.request.urlopen(req) as resp:
                            return resp.status, json.loads(resp.read().decode("utf-8"))
                    except urllib.error.HTTPError as err:
                        return err.code, json.loads(err.read().decode("utf-8"))

                with (
                    patch(
                        "app.web.verify_bot_token",
                        return_value={"bot_id": "123456789", "username": "mygold_bot", "first_name": "MyGold"},
                    ),
                    patch(
                        "app.web.auto_detect_chat_id",
                        return_value={"chat_id": "987654321", "chat_title": "Alex", "bot_username": "mygold_bot"},
                    ),
                    patch("app.web.TelegramClient") as tg_cls,
                ):
                    code, body = _post("/api/verify-token", {"bot_token": _VALID_TOKEN})
                    self.assertEqual(code, 200)
                    self.assertEqual(body["username"], "mygold_bot")

                    code, body = _post("/api/detect-chat-id", {"bot_token": _VALID_TOKEN})
                    self.assertEqual(code, 200)
                    self.assertEqual(body["chat_id"], "987654321")

                    code, body = _post(
                        "/api/connect-bot",
                        {"bot_token": _VALID_TOKEN, "chat_id": "987654321", "label": "Alex"},
                    )
                    self.assertEqual(code, 200)
                    tg_cls.return_value.send_message.assert_called_once()
                    self.assertIn(
                        (_VALID_TOKEN, "987654321"),
                        runner._sessions,
                    )

                raw_status = urllib.request.urlopen(f"{base_url}/api/status").read().decode("utf-8")
                self.assertNotIn(_VALID_TOKEN, raw_status)
                self.assertNotIn("td-secret-key", raw_status)
                status = json.loads(raw_status)
                self.assertEqual(status["connected_bots_count"], 1)
                self.assertEqual(status["connected_bots"][0]["masked_token"], "123456789:****")
                self.assertIn("market_open", status)
                self.assertIn("market_status", status)
                self.assertIn("next_market_open_utc", status)
            finally:
                server.stop()

    def test_portal_html_has_no_innerhtml_assignment(self) -> None:
        self.assertNotIn(".innerHTML", _PORTAL_HTML)

    def test_write_env_key_updates_indented_key_and_appends(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text("  TWELVE_DATA_API_KEY=old\nOTHER=1\n", encoding="utf-8")
            _write_env_key(env_path, "TWELVE_DATA_API_KEY", "new-key")
            _write_env_key(env_path, "TELEGRAM_CHAT_ID", "987654321")
            content = env_path.read_text(encoding="utf-8")
            self.assertIn("TWELVE_DATA_API_KEY=new-key\n", content)
            self.assertNotIn("TWELVE_DATA_API_KEY=old", content)
            self.assertIn("OTHER=1\n", content)
            self.assertIn("TELEGRAM_CHAT_ID=987654321\n", content)

    def test_connect_bot_drains_stale_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            config = BotConfig(
                twelve_data_api_key="td-secret-key",
                enable_web_portal=True,
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            runner = SignalBotRunner(config=config, market_client=MagicMock(), connection_store=store)
            record = ConnectedBot(bot_token=_VALID_TOKEN, chat_id="987654321", label="Alex")
            fake_client = MagicMock()
            fake_client.drain_pending_updates.return_value = 99
            with patch("app.bot.TelegramClient", return_value=fake_client):
                runner.register_bot_connection(record, drain_updates=True)
            fake_client.drain_pending_updates.assert_called_once()
            self.assertEqual(runner._sessions[record.key].update_offset, 99)


if __name__ == "__main__":
    unittest.main()
