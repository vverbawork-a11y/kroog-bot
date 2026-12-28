"""
KROOG bot — точка входа.
Сейчас умеет: показывать главное меню, разделы «О компании» и «Техрекомендации».
Заказ и цвета подключим следующими шагами.
"""

import asyncio
import logging
import os
from contextlib import closing, suppress
from pathlib import Path
from aiohttp import web
from aiogram.types import MenuButtonWebApp, WebAppInfo
import shop
import account_links
import verification
import promo_recipients
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError, TelegramServerError
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

import admin
import database
import order
import texts
from config import BOT_TOKEN, MINIAPP_URL
from keyboards import back_to_menu

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()
dp.include_router(admin.router)  # админ-команды склада (только для владельца)
# Legacy chat checkout bypasses the Mini App's durable orders and consent.
# Use the Mini App exclusively; old inline buttons direct users to its menu.
@dp.callback_query(F.data == "menu_order")
async def legacy_order_disabled(callback: CallbackQuery) -> None:
    await callback.answer("Откройте приложение кнопкой «Заказать» в меню бота.", show_alert=True)


# ---------- ГЛАВНОЕ МЕНЮ ----------

@dp.message(CommandStart())
async def start_handler(message: Message) -> None:
    """Простое приветствие: заказ открывается через кнопку меню Telegram."""
    if MINIAPP_URL and message.chat.type == "private" and message.from_user:
        args=(message.text or "").split(maxsplit=1)
        linking=len(args)==2 and args[1].startswith("link_")
        with closing(database.get_connection()) as db, db:
            promo_recipients.remember(db, message.from_user.id, message.from_user.username,
                                      int(message.date.timestamp()))
            if linking:
                token=args[1][5:]
                waiting=account_links.waiting(db,token)
        if linking:
            if not waiting:
                await message.answer("Запрос уже обработан или истёк. Вернитесь на сайт «Круга».")
                return
            await message.answer(
                f"Привязать Telegram к kroogvinyl.ru? Запрос № {account_links.number(token)}.\n\n"
                "Подтвердите, только если сами начали привязку и видите тот же номер на сайте. "
                "На сайте появится ваше имя в Telegram для сверки. "
                "В обоих профилях будут видны заказы, черновики с файлами и промокоды. Лимит резерва станет общим. Не подтверждайте чужие запросы.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="Подтвердить привязку",callback_data="link:"+token)
                ]]))
            return
    await message.answer(texts.WELCOME)


@dp.callback_query(F.data.startswith("link:"))
async def confirm_website(callback: CallbackQuery) -> None:
    message = callback.message
    if not message or message.chat.type!="private" or message.chat.id!=callback.from_user.id:
        await callback.answer("Подтвердите в личном чате с ботом.",show_alert=True)
        return
    with closing(database.get_connection()) as db, db:
        ok=account_links.approve(db,callback.data[5:],callback.from_user.id,callback.from_user.username)
    if not ok:
        await callback.answer("Запрос уже обработан или истёк. Вернитесь на сайт.",show_alert=True)
        return
    await callback.answer("Вернитесь на сайт «Круга».")
    await message.edit_text("Telegram подтверждён. Вернитесь в ту же вкладку сайта и нажмите «Завершить привязку».")


@dp.message(F.contact)
async def promo_contact(message: Message) -> None:
    if MINIAPP_URL:
        with closing(database.get_connection()) as db, db:
            promo_recipients.accept_contact(db, message)


@dp.callback_query(F.data == "menu_main")
async def back_to_main_handler(callback: CallbackQuery) -> None:
    """Кнопка «В меню» — возвращаемся в главное меню."""
    # edit_text меняет уже отправленное сообщение, а не шлёт новое
    await callback.message.edit_text(texts.WELCOME)
    await callback.answer()  # убирает «часики» на кнопке


# ---------- РАЗДЕЛЫ МЕНЮ ----------

@dp.callback_query(F.data == "menu_about")
async def about_handler(callback: CallbackQuery) -> None:
    await callback.message.edit_text(texts.ABOUT, reply_markup=back_to_menu())
    await callback.answer()


@dp.callback_query(F.data == "menu_tech")
async def tech_handler(callback: CallbackQuery) -> None:
    await callback.message.edit_text(texts.TECH, reply_markup=back_to_menu())
    await callback.answer()


@dp.message(Command("link"))
async def link_from_chat(message: Message) -> None:
    """Fallback if the Mini App or the site cannot be opened on this connection."""
    if not MINIAPP_URL or not message.from_user or message.chat.type!="private" or message.chat.id!=message.from_user.id:
        return
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        already=bool(account_links.shared(db,message.from_user.id))
        if not already:
            code=verification.issue_pair_code(db,message.from_user.id,True)
    if already:
        await message.answer("Telegram уже привязан. Войдите на сайт с подтверждённой почтой.")
        return
    await message.answer(
        "Код привязки к kroogvinyl.ru на 10 минут\n"
        f"<code>{code}</code>\n\n"
        "Скопируйте его. На сайте откройте «Мой профиль» → «Привязать по одноразовому коду». "
        "Введите код только в своём профиле. В обоих профилях будут видны заказы, черновики с файлами "
        "и промокоды. Никому не передавайте этот код.")


@dp.message(Command("id"))
async def id_handler(message: Message) -> None:
    """Показывает Telegram ID — нужно, чтобы вписать ADMIN_ID в config.py."""
    await message.answer(
        f"Ваш Telegram ID: <code>{message.from_user.id}</code>\n\n"
        "Перешлите это число разработчику для настройки заявок."
    )


# ---------- ЗАПУСК ----------

async def setup_bot_profile(bot: Bot) -> None:
    """Описание бота (видно до «Запустить») и меню команд."""
    # Команда /start в синем меню рядом с полем ввода. Админские команды
    # сюда НЕ добавляем — чтобы клиенты их не видели (они и так работают).
    await bot.set_my_commands([
        BotCommand(command="start", description="Как заказать пластинку"),
        BotCommand(command="link", description="Код для привязки к сайту"),
    ])
    # Короткое описание — в профиле бота
    await bot.set_my_short_description(
        "Заказ виниловых пластинок 12\" с вашей музыкой."
    )
    # Полное описание — на пустом экране чата, рядом с кнопкой «Запустить»
    await bot.set_my_description(
        "Привет! Это KROOG 🎶\n"
        "Здесь можно заказать виниловую пластинку 12\" с вашей музыкой.\n\n"
        "Нажмите «Запустить», затем «Заказать» слева от поля сообщения.\n\n" + texts.WEB_FALLBACK
    )


async def telegram_profile_worker(bot: Bot, fresh_url: str | None) -> None:
    """Optional Telegram profile changes must never take down the shop."""
    while True:
        try:
            if fresh_url:
                await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
                    text="Заказать", web_app=WebAppInfo(url=fresh_url)), request_timeout=15)
            await setup_bot_profile(bot)
            return
        except Exception as exc:
            logging.warning("Telegram profile setup pending (%s); retrying", type(exc).__name__)
            await asyncio.sleep(30)


async def poll_with_retry(bot: Bot) -> None:
    """aiogram retries getUpdates itself, but initial getMe may fail."""
    while True:
        try:
            await dp.start_polling(bot, close_bot_session=False)
            return
        except (TelegramNetworkError, TelegramServerError, TimeoutError) as exc:
            logging.warning("Telegram polling unavailable (%s); retrying", type(exc).__name__)
            await asyncio.sleep(15)


def telegram_session():
    """Only Telegram traffic uses the optional proxy; never log the URL."""
    proxy = os.getenv("TELEGRAM_PROXY", "").strip()
    if not proxy:
        return AiohttpSession()
    try:
        parts = urlsplit(proxy)
        if parts.scheme not in {"http", "socks5"} or not parts.hostname or not parts.port:
            raise ValueError("Invalid proxy")
        session = AiohttpSession(proxy=proxy)
    except Exception:
        # Keep the shop online even if the proxy configuration is invalid.
        # Do not expose credentials in exception details.
        logging.error("Telegram proxy configuration invalid; using direct connection")
        return AiohttpSession()
    logging.info("Telegram proxy enabled")
    return session


async def main() -> None:
    database.init_db()  # создаём таблицу и стартовые цвета при запуске
    bot = Bot(
        token=BOT_TOKEN,
        session=telegram_session(),
        # Чтобы <b>жирный</b> и <i>курсив</i> в текстах работали автоматически
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    web_runner = None
    runner = None
    notifier = None
    profile = None
    fresh_url = None
    try:
        if MINIAPP_URL:
            try:
                from vinyl_previews import generate
                generate(shop.APP / "assets" / "supplier",
                         shop.APP / "assets" / "previews")
            except Exception:
                # Keep the shop running even if optional photo preparation fails.
                logging.exception("KROOG vinyl preview preparation failed")
            shop.setup()
            runner = web.AppRunner(shop.application(bot))
            await runner.setup()
            await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "3000"))).start()
            # Opt-in only. HTTPS is terminated by a separate kroogvinyl.ru virtual host.
            if os.environ.get("KROOG_WEB_ENABLED") == "1":
                try:
                    import website
                    if not all(os.environ.get("KROOG_SMTP_"+k) for k in ("HOST","USER","PASSWORD")):
                        raise RuntimeError("Website requires SMTP configuration")
                    browser = website.storefront(os.environ["KROOG_WEB_SECRET"].encode())
                    web_runner = web.AppRunner(shop.application(bot, website=browser))
                    await web_runner.setup()
                    await web.TCPSite(web_runner,"127.0.0.1",8091).start()
                except (OSError, KeyError, ValueError, RuntimeError) as error:
                    logging.error("Browser store disabled (%s). Mini App remains available.",type(error).__name__)
                    if web_runner:
                        await web_runner.cleanup()
                        web_runner=None
            # Versioned Telegram menu URL invalidates WebView navigation cache.
            url_parts = urlsplit(MINIAPP_URL)
            query = dict(parse_qsl(url_parts.query, keep_blank_values=True))
            commit = os.getenv("KROOG_COMMIT", "image")
            query["kroog_version"] = commit if commit != "image" else shop.RELEASE
            fresh_url = urlunsplit(url_parts._replace(query=urlencode(query)))
            notifier = asyncio.create_task(shop.notify_orders(bot))
        profile = asyncio.create_task(telegram_profile_worker(bot, fresh_url))
        # The local shop must stay available even when Telegram is unreachable.
        # Web server and database initialization have already succeeded.
        ready_file = os.getenv("KROOG_READY_FILE")
        if ready_file:
            Path(ready_file).write_text("ready", encoding="utf-8")
        await poll_with_retry(bot)
    finally:
        if os.getenv("KROOG_READY_FILE"):
            Path(os.environ["KROOG_READY_FILE"]).unlink(missing_ok=True)
        for task in (profile, notifier):
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        if web_runner:
            await web_runner.cleanup()
        if runner:
            await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
