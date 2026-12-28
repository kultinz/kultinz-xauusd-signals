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
        self.assertEqual(config.candle_outputsize, 60)
        self.assertEqual(config.ema_fast_period, 9)
        self.assertEqual(config.ema_slow_period, 21)
        self.assertEqual(config.rsi_period, 14)
        self.assertEqual(config.atr_period, 14)
        self.assertTrue(config.send_startup_message)
        self.assertTrue(config.enable_telegram_commands)
        self.assertEqual(config.log_level, "INFO")

    def test_rejects_placeholder_values(self) -> None:
        env = {
            "TWELVE_DATA_API_KEY": "your_twelvedata_api_key_here",
            "TELEGRAM_BOT_TOKEN": "your_telegram_bot_token_here",
            "TELEGRAM_CHAT_ID": "your_telegram_chat_id_here",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config()
        msg = str(ctx.exception)
        self.assertIn("TWELVE_DATA_API_KEY", msg)
        self.assertIn("TELEGRAM_BOT_TOKEN", msg)
        self.assertIn("TELEGRAM_CHAT_ID", msg)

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

    def test_rejects_invalid_rsi_thresholds(self) -> None:
        env = {**_BASE_ENV, "RSI_OVERSOLD": "40", "RSI_SELL_MAX": "35"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ConfigError):
                load_config()

    def test_rejects_insufficient_outputsize(self) -> None:
        env = {**_BASE_ENV, "CANDLE_OUTPUTSIZE": "25"}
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


if __name__ == "__main__":
    unittest.main()
