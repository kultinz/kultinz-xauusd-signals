"""Unit tests for configuration loading and validation."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.config import ConfigError, load_config

_BASE_ENV = {
    "TWELVE_DATA_API_KEY": "real-td-key",
    "TELEGRAM_BOT_TOKEN": "123456:real-token",
    "TELEGRAM_CHAT_ID": "987654321",
}


class ConfigTests(unittest.TestCase):
    def test_load_valid_defaults(self) -> None:
        with patch.dict(os.environ, _BASE_ENV, clear=True):
            config = load_config()
        self.assertEqual(config.symbol, "XAU/USD")
        self.assertEqual(config.candle_interval, "10min")
        self.assertEqual(config.check_interval_seconds, 600)
        self.assertEqual(config.candle_outputsize, 200)
        self.assertEqual(config.ema_fast_period, 9)
        self.assertEqual(config.ema_slow_period, 21)
        self.assertEqual(config.ema_trend_period, 50)
        self.assertEqual(config.rsi_period, 14)
        self.assertEqual(config.adx_period, 14)
        self.assertEqual(config.adx_min, 18.0)
        self.assertEqual(config.min_confidence, 75)
        self.assertEqual(config.atr_period, 14)
        self.assertEqual(config.atr_sl_multiplier, 1.6)
        self.assertEqual(config.atr_tp1_multiplier, 0.75)
        self.assertEqual(config.atr_tp2_multiplier, 1.8)
        self.assertTrue(config.send_startup_message)
        self.assertTrue(config.enable_telegram_commands)
        self.assertFalse(config.enable_web_portal)
        self.assertEqual(config.log_level, "INFO")

    def test_rejects_placeholder_values(self) -> None:
        env = {
            "TWELVE_DATA_API_KEY": "your_twelvedata_api_key_here",
            "TELEGRAM_BOT_TOKEN": "your_telegram_bot_token_here",
            "TELEGRAM_CHAT_ID": "your_telegram_chat_id_here",
            "CONNECTIONS_FILE": "/tmp/nonexistent_bots_test.json",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config()
        msg = str(ctx.exception)
        self.assertIn("TWELVE_DATA_API_KEY", msg)
        self.assertIn("TELEGRAM_BOT_TOKEN", msg)
        self.assertIn("TELEGRAM_CHAT_ID", msg)

    def test_web_portal_allows_missing_telegram_credentials(self) -> None:
        env = {
            "TWELVE_DATA_API_KEY": "real-td-key",
            "TELEGRAM_BOT_TOKEN": "your_telegram_bot_token_here",
            "TELEGRAM_CHAT_ID": "your_telegram_chat_id_here",
            "ENABLE_WEB_PORTAL": "true",
        }
        with patch.dict(os.environ, env, clear=True):
            config = load_config(require_telegram=True)
        self.assertTrue(config.enable_web_portal)
        self.assertEqual(config.telegram_bot_token, "")
        self.assertEqual(config.telegram_chat_id, "")

    def test_dry_run_allows_missing_telegram_credentials(self) -> None:
        with patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "real-td-key"}, clear=True):
            config = load_config(require_telegram=False)
        self.assertEqual(config.twelve_data_api_key, "real-td-key")
        self.assertEqual(config.telegram_bot_token, "")
        self.assertEqual(config.telegram_chat_id, "")

    def test_rejects_invalid_interval(self) -> None:
        env = {**_BASE_ENV, "CANDLE_INTERVAL": "7min"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_invalid_ema_periods(self) -> None:
        env = {**_BASE_ENV, "EMA_FAST_PERIOD": "21", "EMA_SLOW_PERIOD": "9"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_invalid_ema_trend_period(self) -> None:
        env = {**_BASE_ENV, "EMA_TREND_PERIOD": "20"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_invalid_tp1_tp2_order(self) -> None:
        env = {**_BASE_ENV, "ATR_TP1_MULTIPLIER": "2.0", "ATR_TP2_MULTIPLIER": "1.5"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_legacy_atr_tp_multiplier_fallback(self) -> None:
        env = {**_BASE_ENV, "ATR_TP_MULTIPLIER": "2.6"}
        with patch.dict(os.environ, env, clear=True):
            config = load_config()
        self.assertEqual(config.atr_tp2_multiplier, 2.6)

    def test_rejects_invalid_rsi_thresholds(self) -> None:
        env = {**_BASE_ENV, "RSI_OVERSOLD": "40", "RSI_SELL_MAX": "35"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_insufficient_outputsize(self) -> None:
        env = {**_BASE_ENV, "CANDLE_OUTPUTSIZE": "40"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_short_check_interval(self) -> None:
        env = {**_BASE_ENV, "CHECK_INTERVAL_SECONDS": "5"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_non_positive_atr_multipliers(self) -> None:
        env = {**_BASE_ENV, "ATR_SL_MULTIPLIER": "0"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_cleans_quoted_secrets_and_bot_prefix(self) -> None:
        env = {
            "TWELVE_DATA_API_KEY": '  "real-td-key"  ',
            "TELEGRAM_BOT_TOKEN": "  'bot123456:real-token'  ",
            "TELEGRAM_CHAT_ID": '  "987654321"  ',
        }
        with patch.dict(os.environ, env, clear=True):
            config = load_config()
        self.assertEqual(config.twelve_data_api_key, "real-td-key")
        self.assertEqual(config.telegram_bot_token, "123456:real-token")
        self.assertEqual(config.telegram_chat_id, "987654321")

    def test_missing_env_error_mentions_bot_hosting_environment_tab(self) -> None:
        env = {"CONNECTIONS_FILE": "/tmp/nonexistent_bots_test.json"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config()
        msg = str(ctx.exception)
        self.assertIn("bot-hosting.net", msg)
        self.assertIn("Environment", msg)

    def test_rejects_username_or_link_in_telegram_bot_token(self) -> None:
        for bad_token in ("@mygold_bot", "https://t.me/mygold_bot", "123456-missing-colon"):
            env = {**_BASE_ENV, "TELEGRAM_BOT_TOKEN": bad_token}
            with patch.dict(os.environ, env, clear=True):
                with self.assertRaises(ConfigError):
                    load_config()

    def test_rejects_non_numeric_telegram_chat_id(self) -> None:
        for bad_chat in ("@alex_trader", "abc123"):
            env = {**_BASE_ENV, "TELEGRAM_CHAT_ID": bad_chat}
            with patch.dict(os.environ, env, clear=True):
                with self.assertRaises(ConfigError):
                    load_config()

    def test_rejects_bot_own_id_as_telegram_chat_id(self) -> None:
        env = {
            **_BASE_ENV,
            "TELEGRAM_BOT_TOKEN": "123456:real-token",
            "TELEGRAM_CHAT_ID": "123456",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config()
        self.assertIn("Bot's own ID", str(ctx.exception))

    def test_parses_multiple_chat_ids_and_merges_allowed_chat_ids(self) -> None:
        env = {
            "TWELVE_DATA_API_KEY": "real-td-key",
            "TELEGRAM_BOT_TOKEN": "123456:real-token",
            "TELEGRAM_CHAT_ID": "-100333333, 987654321, 987654321",
            "ALLOWED_CHAT_IDS": "111222333; 444555666",
            "ENABLE_ACCESS_REQUESTS": "false",
        }
        with patch.dict(os.environ, env, clear=True):
            config = load_config()
        self.assertEqual(
            config.telegram_chat_ids,
            ("-100333333", "987654321", "111222333", "444555666"),
        )
        # First positive (private) ID is automatically selected as admin when ADMIN_CHAT_ID is unset.
        self.assertEqual(config.admin_chat_id, "987654321")
        self.assertFalse(config.enable_access_requests)

    def test_explicit_admin_chat_id_is_prepended_and_validated(self) -> None:
        env = {
            "TWELVE_DATA_API_KEY": "real-td-key",
            "TELEGRAM_BOT_TOKEN": "123456:real-token",
            "TELEGRAM_CHAT_ID": "111222333",
            "ADMIN_CHAT_ID": "999888777",
        }
        with patch.dict(os.environ, env, clear=True):
            config = load_config()
        self.assertEqual(config.admin_chat_id, "999888777")
        self.assertEqual(config.telegram_chat_ids, ("999888777", "111222333"))

    def test_rejects_invalid_entry_in_comma_separated_chat_ids(self) -> None:
        env = {
            **_BASE_ENV,
            "TELEGRAM_CHAT_ID": "987654321,@bad_username",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config()
        self.assertIn("@bad_username", str(ctx.exception))

    def test_market_hours_defaults_and_validation(self) -> None:
        with patch.dict(os.environ, _BASE_ENV, clear=True):
            cfg = load_config()
        self.assertTrue(cfg.respect_market_hours)
        self.assertEqual(cfg.max_candle_age_minutes, 45)

        env_disabled = {**_BASE_ENV, "RESPECT_MARKET_HOURS": "false", "MAX_CANDLE_AGE_MINUTES": "0"}
        with patch.dict(os.environ, env_disabled, clear=True):
            cfg_disabled = load_config()
        self.assertFalse(cfg_disabled.respect_market_hours)
        self.assertEqual(cfg_disabled.max_candle_age_minutes, 0)

        env_bad = {**_BASE_ENV, "MAX_CANDLE_AGE_MINUTES": "-5"}
        with patch.dict(os.environ, env_bad, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_recap_and_lot_config_defaults_and_validation(self) -> None:
        with patch.dict(os.environ, _BASE_ENV, clear=True):
            cfg = load_config()
        self.assertTrue(cfg.enable_daily_recap)
        self.assertTrue(cfg.enable_weekly_recap)
        self.assertEqual(cfg.recap_candle_outputsize, 800)
        self.assertEqual(cfg.lot_contract_size, 100.0)

        env_bad_contract = {**_BASE_ENV, "LOT_CONTRACT_SIZE": "0"}
        with patch.dict(os.environ, env_bad_contract, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

        env_bad_recap = {**_BASE_ENV, "RECAP_CANDLE_OUTPUTSIZE": "20"}
        with patch.dict(os.environ, env_bad_recap, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_advanced_protection_config_defaults_and_validation(self) -> None:
        with patch.dict(os.environ, _BASE_ENV, clear=True):
            cfg = load_config()
        self.assertTrue(cfg.enable_tp_sl_alerts)
        self.assertTrue(cfg.enable_htf_confirmation)
        self.assertEqual(cfg.htf_ema_fast_period, 9)
        self.assertEqual(cfg.htf_ema_slow_period, 21)
        self.assertTrue(cfg.enable_session_filter)
        self.assertEqual(cfg.session_start_hour_utc, 7)
        self.assertEqual(cfg.session_end_hour_utc, 20)
        self.assertTrue(cfg.enable_news_filter)
        self.assertEqual(cfg.news_blackout_before_minutes, 20)
        self.assertEqual(cfg.news_blackout_after_minutes, 20)

        for bad_overrides in (
            {"HTF_EMA_FAST_PERIOD": "21", "HTF_EMA_SLOW_PERIOD": "9"},
            {"SESSION_START_HOUR_UTC": "24"},
            {"NEWS_BLACKOUT_BEFORE_MINUTES": "300"},
        ):
            with patch.dict(os.environ, {**_BASE_ENV, **bad_overrides}, clear=True):
                with self.assertRaises(ConfigError):
                    load_config()


if __name__ == "__main__":
    unittest.main()
