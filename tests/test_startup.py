"""Telegram network failures must not stop the shop or deployment."""
import unittest
from unittest.mock import AsyncMock, patch
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe, SetChatMenuButton
import main


class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_personal_telegram_link_requires_explicit_private_confirmation(self):
        from unittest.mock import MagicMock
        from types import SimpleNamespace
        token="a"*32
        msg=SimpleNamespace(text="/start link_"+token,chat=SimpleNamespace(type="private",id=43),
            from_user=SimpleNamespace(id=43,username="buyer"),date=MagicMock(),answer=AsyncMock(),edit_text=AsyncMock())
        callback=SimpleNamespace(message=msg,from_user=msg.from_user,data="link:"+token,answer=AsyncMock())
        with patch.object(main,"MINIAPP_URL","https://example.org"), \
                patch("main.database.get_connection"), patch("main.promo_recipients.remember"), \
                patch("main.account_links.waiting",return_value=True), \
                patch("main.account_links.approve",return_value=True) as approve:
            await main.start_handler(msg)
            self.assertIn(main.account_links.number(token),msg.answer.call_args.args[0])
            markup=msg.answer.call_args.kwargs["reply_markup"]
            self.assertEqual(markup.inline_keyboard[0][0].callback_data,callback.data)
            approve.assert_not_called()
            msg.chat.id=44
            await main.confirm_website(callback)
            approve.assert_not_called()
            msg.chat.id=43
            await main.confirm_website(callback)
            self.assertEqual(approve.call_args.args[1:],(token,43,"buyer"))
            self.assertIn("Завершить привязку",msg.edit_text.call_args.args[0])

    async def test_link_from_chat_only_replies_to_the_private_owner(self):
        from types import SimpleNamespace
        msg=SimpleNamespace(chat=SimpleNamespace(type="group",id=43),
            from_user=SimpleNamespace(id=43),answer=AsyncMock())
        with patch.object(main,"MINIAPP_URL","https://example.org"), \
                patch("main.database.get_connection"), patch("main.account_links.shared",return_value=None), \
                patch("main.verification.issue_pair_code",return_value="test-code") as issue:
            await main.link_from_chat(msg)
            msg.answer.assert_not_awaited()
            msg.chat.type="private"
            await main.link_from_chat(msg)
            self.assertEqual(issue.call_args.args[1:],(43,True))
            self.assertIn("test-code",msg.answer.call_args.args[0])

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
