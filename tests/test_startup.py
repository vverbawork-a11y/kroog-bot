"""Telegram network failures must not stop the shop or deployment."""
import unittest
from unittest.mock import AsyncMock, patch
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe, SetChatMenuButton
import main


class StartupTests(unittest.IsolatedAsyncioTestCase):
    def test_proxy_only_applies_to_telegram_session(self):
        with patch.dict("os.environ", {"TELEGRAM_PROXY": "socks5://example.com:1080"}), \
                patch.object(main, "AiohttpSession") as session:
            self.assertIs(main.telegram_session(), session.return_value)
            session.assert_called_once_with(proxy="socks5://example.com:1080")

    def test_no_proxy_uses_direct_session(self):
        with patch.dict("os.environ", {"TELEGRAM_PROXY": ""}), \
                patch.object(main, "AiohttpSession") as session:
            main.telegram_session()
            session.assert_called_once_with()

    def test_invalid_proxy_keeps_shop_available(self):
        with patch.dict("os.environ", {"TELEGRAM_PROXY": "invalid"}), \
                patch.object(main, "AiohttpSession") as session:
            main.telegram_session()
            session.assert_called_once_with()

    async def test_profile_retries_after_network_failure(self):
        bot = AsyncMock()
        bot.set_chat_menu_button.side_effect = [
            TelegramNetworkError(method=SetChatMenuButton(), message="timeout"), None]
        with patch.object(main, "setup_bot_profile", new_callable=AsyncMock) as profile, \
                patch.object(main.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            await main.telegram_profile_worker(bot, "https://example.com/")
            self.assertEqual(bot.set_chat_menu_button.await_count, 2)
            profile.assert_awaited_once()
            sleep.assert_awaited_once_with(30)

    async def test_polling_retries_initial_network_failure(self):
        with patch.object(main.dp, "start_polling", new_callable=AsyncMock) as polling, \
                patch.object(main.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            polling.side_effect = [TelegramNetworkError(method=GetMe(), message="timeout"), None]
            await main.poll_with_retry(AsyncMock())
            self.assertEqual(polling.await_count, 2)
            sleep.assert_awaited_once_with(15)
