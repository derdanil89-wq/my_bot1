# bot.py

import asyncio
import html
import logging
import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import RetryAfter, TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

import db
from config import ADMIN_IDS, BOT_TOKEN, TIMEZONE


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

logger = logging.getLogger(__name__)

router = Router()
MOSCOW_TZ = ZoneInfo(TIMEZONE)


class PromoStates(StatesGroup):
    waiting_code = State()


class CustomBetStates(StatesGroup):
    waiting_bet = State()


class CreateTaskStates(StatesGroup):
    waiting_channel = State()
    waiting_reward = State()
    waiting_mode = State()


class CreatePromoStates(StatesGroup):
    waiting_code = State()
    waiting_reward = State()
    waiting_activations = State()


class BanStates(StatesGroup):
    waiting_user_id = State()
    waiting_reason = State()


class UnbanStates(StatesGroup):
    waiting_user_id = State()


class ResetRatingStates(StatesGroup):
    waiting_user_id = State()
    waiting_confirmation = State()


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def now_moscow() -> datetime:
    return datetime.now(MOSCOW_TZ)


def moscow_date() -> str:
    return now_moscow().date().isoformat()


def yesterday_date() -> str:
    return (now_moscow().date() - timedelta(days=1)).isoformat()


def time_until_midnight() -> str:
    current = now_moscow()
    next_day = (current + timedelta(days=1)).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    seconds = int((next_day - current).total_seconds())
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def register_from_event(user) -> None:
    db.register_user(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name,
    )


def main_menu(user_id: int) -> ReplyKeyboardMarkup:
    rows = [
        [
            KeyboardButton(text="🎁 Получить баллы"),
            KeyboardButton(text="🎡 Колесо фортуны"),
        ],
        [
            KeyboardButton(text="📣 Задания"),
            KeyboardButton(text="🎟 Промокод"),
        ],
        [
            KeyboardButton(text="📊 Мой профиль"),
        ],
    ]

    if is_admin(user_id):
        rows.append(
            [
                KeyboardButton(text="🛠 Админ-панель"),
            ]
        )

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder="Выберите действие",
    )


def admin_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📊 Статистика"),
            ],
            [
                KeyboardButton(text="📣 Создать задание"),
                KeyboardButton(text="🎟 Создать промокод"),
            ],
            [
                KeyboardButton(text="🔨 Заблокировать"),
                KeyboardButton(text="🔓 Разблокировать"),
            ],
            [
                KeyboardButton(text="♻️ Сбросить рейтинг"),
            ],
            [
                KeyboardButton(text="🔙 В меню"),
            ],
        ],
        resize_keyboard=True,
    )


def wheel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="1 балл", callback_data="wheel:1"),
                InlineKeyboardButton(text="3 балла", callback_data="wheel:3"),
            ],
            [
                InlineKeyboardButton(text="5 баллов", callback_data="wheel:5"),
                InlineKeyboardButton(text="10 баллов", callback_data="wheel:10"),
            ],
            [
                InlineKeyboardButton(
                    text="✏️ Своя ставка",
                    callback_data="wheel:custom",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔙 В меню",
                    callback_data="wheel:menu",
                ),
            ],
        ]
    )


def reset_confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, сбросить",
                    callback_data="reset:yes",
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="reset:no",
                ),
            ],
        ]
    )


def task_keyboard(tasks) -> InlineKeyboardMarkup:
    buttons = []

    for task in tasks:
        mode_text = "разово" if task["mode"] == "once" else "ежедневно"
        label = f"✅ {task['channel']} — +{task['reward']} ({mode_text})"

        buttons.append(
            [
                InlineKeyboardButton(
                    text=label[:64],
                    callback_data=f"task:{task['id']}",
                )
            ]
        )

    buttons.append(
        [
            InlineKeyboardButton(
                text="🔙 В меню",
                callback_data="tasks:menu",
            )
        ]
    )

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def unban_keyboard(users) -> InlineKeyboardMarkup:
    buttons = []

    for user in users:
        name = user["first_name"] or user["username"] or str(user["user_id"])
        label = f"{name} — {user['user_id']}"

        buttons.append(
            [
                InlineKeyboardButton(
                    text=label[:64],
                    callback_data=f"unban:{user['user_id']}",
                )
            ]
        )

    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def show_profile(message: Message) -> None:
    register_from_event(message.from_user)

    user = db.get_user(message.from_user.id)
    if user is None:
        await message.answer("Не удалось загрузить профиль.")
        return

    spins = db.get_spins_today(message.from_user.id, moscow_date())

    text = (
        "📊 <b>Мой профиль</b>\n\n"
        f"👤 Имя: {html.escape(user['first_name'] or 'Без имени')}\n"
        f"🆔 ID: <code>{user['user_id']}</code>\n"
        f"💰 Баллы: <b>{user['balance']}</b>\n"
        f"🔥 Серия бонусов: <b>{user['streak']}</b> дн.\n"
        f"🎡 Вращения сегодня: <b>{spins}/3</b>"
    )

    await message.answer(text)


async def show_wheel(message: Message) -> None:
    register_from_event(message.from_user)

    user = db.get_user(message.from_user.id)
    if user is None:
        await message.answer("Не удалось загрузить баланс.")
        return

    spins = db.get_spins_today(message.from_user.id, moscow_date())

    text = (
        "🎡 <b>Колесо фортуны</b>\n\n"
        f"💰 Ваш баланс: <b>{user['balance']}</b>\n"
        f"🎟 Осталось вращений сегодня: <b>{3 - spins}</b>\n\n"
        "Шансы:\n"
        "▫️ 60% — проигрыш\n"
        "▫️ 25% — возврат ставки\n"
        "▫️ 12% — x2\n"
        "▫️ 3% — x5\n\n"
        "Выберите ставку:"
    )

    await message.answer(text, reply_markup=wheel_keyboard())


async def perform_spin(message: Message, user_id: int, bet: int) -> None:
    multiplier = random.choices(
        population=[0, 1, 2, 5],
        weights=[60, 25, 12, 3],
        k=1,
    )[0]

    result = db.spin_wheel(
        user_id=user_id,
        bet=bet,
        multiplier=multiplier,
        today=moscow_date(),
    )

    if not result["ok"]:
        reason = result["reason"]

        if reason == "not_enough_points":
            text = (
                "❌ Недостаточно баллов.\n\n"
                f"Ваш баланс: <b>{result['balance']}</b>"
            )
        elif reason == "limit_reached":
            text = "⏰ Вы уже использовали все 3 вращения сегодня."
        elif reason == "invalid_bet":
            text = "❌ Ставка должна быть положительным числом."
        else:
            text = "❌ Не удалось выполнить вращение."

        await message.edit_text(text, reply_markup=wheel_keyboard())
        return

    frames = [
        "🎡 <b>Колесо вращается...</b>\n\n▫️ 🔴 ▫️ 🔵 ▫️ 🟡 ▫️",
        "🎡 <b>Колесо вращается...</b>\n\n▫️ 🟡 ▫️ 🔴 ▫️ 🔵 ▫️",
        "🎡 <b>Колесо замедляется...</b>\n\n▫️ 🔵 ▫️ 🟡 ▫️ 🔴 ▫️",
    ]

    for frame in frames:
        try:
            await message.edit_text(frame)
            await asyncio.sleep(0.45)
        except TelegramAPIError as error:
            logger.warning("Ошибка анимации колеса: %s", error)

    if multiplier == 0:
        result_text = (
            "😔 Ставка проиграла.\n"
            f"Ставка: <b>{bet}</b>"
        )
    elif multiplier == 1:
        result_text = (
            "🙂 Возврат ставки!\n"
            f"Вы получили обратно: <b>{bet}</b>"
        )
    else:
        result_text = (
            f"🎉 Поздравляем! Выпало <b>x{multiplier}</b>!\n"
            f"Вы получили: <b>{result['reward']}</b>"
        )

    final_text = (
        "🎡 <b>Результат вращения</b>\n\n"
        f"{result_text}\n\n"
        f"💰 Баланс: <b>{result['balance']}</b>\n"
        f"🎟 Вращений использовано: <b>{result['spins_used']}/3</b>"
    )

    await message.edit_text(
        final_text,
        reply_markup=wheel_keyboard(),
    )


class BanMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)

        if user is not None and not is_admin(user.id):
            existing_user = db.get_user(user.id)

            if existing_user is not None and existing_user["is_banned"]:
                reason = existing_user["ban_reason"] or "Причина не указана"

                if isinstance(event, CallbackQuery):
                    await event.answer(
                        "🚫 Вы заблокированы",
                        show_alert=True,
                    )

                    if event.message is not None:
                        await event.message.answer(
                            "🚫 <b>Вы заблокированы</b>\n\n"
                            f"Причина: {html.escape(reason)}"
                        )
                elif isinstance(event, Message):
                    await event.answer(
                        "🚫 <b>Вы заблокированы</b>\n\n"
                        f"Причина: {html.escape(reason)}"
                    )

                return

        return await handler(event, data)


router.message.outer_middleware(BanMiddleware())
router.callback_query.outer_middleware(BanMiddleware())


@router.message(Command("start"))
async def command_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    register_from_event(message.from_user)

    await message.answer(
        "👋 <b>Добро пожаловать!</b>\n\n"
        "Здесь можно получать баллы, выполнять задания, "
        "использовать промокоды и испытывать удачу в колесе фортуны 🎉\n\n"
        "Выберите действие в меню:",
        reply_markup=main_menu(message.from_user.id),
    )


@router.message(F.text == "🔙 В меню")
async def back_to_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    register_from_event(message.from_user)

    await message.answer(
        "🏠 Вы вернулись в главное меню.",
        reply_markup=main_menu(message.from_user.id),
    )


@router.message(F.text == "🎁 Получить баллы")
async def daily_bonus(message: Message) -> None:
    register_from_event(message.from_user)

    result = db.claim_daily_bonus(
        user_id=message.from_user.id,
        today=moscow_date(),
        yesterday=yesterday_date(),
    )

    if not result["ok"] and result["reason"] == "already_claimed":
        text = (
            "🎁 <b>Ежедневный бонус уже получен</b>\n\n"
            f"🔥 Серия: <b>{result['streak']}</b> дн.\n"
            f"💰 Баланс: <b>{result['balance']}</b>\n\n"
            f"До следующего бонуса: <b>{time_until_midnight()}</b>"
        )
    elif result["ok"]:
        text = (
            "🎁 <b>Бонус получен!</b>\n\n"
            f"Вы получили: <b>+{result['reward']}</b> баллов\n"
            f"🔥 Серия: <b>{result['streak']}</b> дн.\n"
            f"💰 Баланс: <b>{result['balance']}</b>\n\n"
            f"Следующий бонус будет доступен через: "
            f"<b>{time_until_midnight()}</b>"
        )
    else:
        text = "❌ Не удалось получить бонус."

    await message.answer(text)


@router.message(F.text == "🎡 Колесо фортуны")
async def wheel_start(message: Message) -> None:
    await show_wheel(message)


@router.callback_query(F.data == "wheel:custom")
async def custom_bet_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.set_state(CustomBetStates.waiting_bet)
    await callback.answer()

    if callback.message is not None:
        await callback.message.answer(
            "✏️ Введите свою ставку целым числом от 1 до 1 000 000:"
        )


@router.message(CustomBetStates.waiting_bet)
async def custom_bet_input(
    message: Message,
    state: FSMContext,
) -> None:
    try:
        bet = int((message.text or "").strip())
    except ValueError:
        await message.answer("❌ Введите целое число.")
        return

    if bet <= 0 or bet > 1_000_000:
        await message.answer(
            "❌ Ставка должна быть от 1 до 1 000 000."
        )
        return

    await state.clear()

    spin_message = await message.answer("🎡 Подготавливаем колесо...")
    await perform_spin(
        message=spin_message,
        user_id=message.from_user.id,
        bet=bet,
    )


@router.callback_query(F.data.startswith("wheel:"))
async def wheel_callback(callback: CallbackQuery) -> None:
    if callback.message is None:
        await callback.answer()
        return

    action = callback.data.split(":", 1)[1]

    if action == "menu":
        await callback.answer()
        await callback.message.answer(
            "🏠 Главное меню",
            reply_markup=main_menu(callback.from_user.id),
        )
        return

    try:
        bet = int(action)
    except ValueError:
        await callback.answer("Некорректная ставка", show_alert=True)
        return

    await callback.answer()

    await perform_spin(
        message=callback.message,
        user_id=callback.from_user.id,
        bet=bet,
    )


@router.message(F.text == "📣 Задания")
async def tasks_list(message: Message) -> None:
    register_from_event(message.from_user)

    tasks = db.get_tasks()

    if not tasks:
        await message.answer(
            "📣 Сейчас активных заданий нет.\n"
            "Загляните позже!"
        )
        return

    text = (
        "📣 <b>Задания</b>\n\n"
        "Подпишитесь на канал или выполните условие, "
        "затем нажмите на нужное задание.\n\n"
    )

    for task in tasks:
        mode_text = "разовое" if task["mode"] == "once" else "ежедневное"
        text += (
            f"▫️ {html.escape(task['channel'])} — "
            f"+{task['reward']} баллов, {mode_text}\n"
        )

    await message.answer(
        text,
        reply_markup=task_keyboard(tasks),
    )


@router.callback_query(F.data == "tasks:menu")
async def tasks_menu_callback(callback: CallbackQuery) -> None:
    await callback.answer()

    if callback.message is not None:
        await callback.message.answer(
            "🏠 Главное меню",
            reply_markup=main_menu(callback.from_user.id),
        )


@router.callback_query(F.data.startswith("task:"))
async def task_callback(callback: CallbackQuery) -> None:
    if callback.message is None:
        await callback.answer()
        return

    try:
        task_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некорректное задание", show_alert=True)
        return

    task = db.get_task(task_id)

    if task is None or not task["is_active"]:
        await callback.answer(
            "Задание больше недоступно.",
            show_alert=True,
        )
        return

    try:
        member = await callback.bot.get_chat_member(
            chat_id=task["channel"],
            user_id=callback.from_user.id,
        )

        allowed_statuses = {"member", "administrator", "creator"}

        is_subscribed = (
            member.status in allowed_statuses
            or (
                member.status == "restricted"
                and getattr(member, "is_member", False)
            )
        )

        if not is_subscribed:
            await callback.answer(
                "Сначала подпишитесь на канал.",
                show_alert=True,
            )
            return

    except TelegramAPIError as error:
        logger.warning(
            "Не удалось проверить подписку %s для пользователя %s: %s",
            task["channel"],
            callback.from_user.id,
            error,
        )

        await callback.answer(
            "Не удалось проверить подписку. "
            "Проверьте, что канал указан правильно.",
            show_alert=True,
        )
        return

    result = db.claim_task(
        user_id=callback.from_user.id,
        task_id=task_id,
        mode=task["mode"],
        today=moscow_date(),
        reward=int(task["reward"]),
    )

    if not result["ok"]:
        await callback.answer(
            "Вы уже получали награду за это задание сегодня.",
            show_alert=True,
        )
        return

    await callback.answer("Награда начислена!")

    await callback.message.answer(
        "🎉 <b>Задание выполнено!</b>\n\n"
        f"Начислено: <b>+{result['reward']}</b> баллов\n"
        f"Ваш баланс: <b>{result['balance']}</b>"
    )


@router.message(F.text == "🎟 Промокод")
async def promo_start(
    message: Message,
    state: FSMContext,
) -> None:
    await state.set_state(PromoStates.waiting_code)

    await message.answer(
        "🎟 Введите промокод одним сообщением:"
    )


@router.message(PromoStates.waiting_code)
async def promo_input(
    message: Message,
    state: FSMContext,
) -> None:
    code = (message.text or "").strip().upper()

    if not code or len(code) > 100:
        await message.answer("❌ Некорректный промокод.")
        return

    result = db.redeem_promocode(
        user_id=message.from_user.id,
        code=code,
    )

    await state.clear()

    if result["ok"]:
        await message.answer(
            "🎉 <b>Промокод активирован!</b>\n\n"
            f"Начислено: <b>+{result['reward']}</b> баллов\n"
            f"Ваш баланс: <b>{result['balance']}</b>"
        )
    elif result["reason"] == "not_found":
        await message.answer("❌ Такой промокод не найден.")
    elif result["reason"] == "no_activations":
        await message.answer(
            "❌ Все активации этого промокода уже использованы."
        )
    elif result["reason"] == "already_used":
        await message.answer(
            "❌ Вы уже использовали этот промокод."
        )
    else:
        await message.answer("❌ Не удалось активировать промокод.")


@router.message(F.text == "📊 Мой профиль")
async def profile_handler(message: Message) -> None:
    await show_profile(message)


@router.message(F.text == "🛠 Админ-панель")
async def admin_panel_handler(message: Message) -> None:
    if not is_admin(message.from_user.id):
        await message.answer("❌ У вас нет доступа.")
        return

    await message.answer(
        "🛠 <b>Админ-панель</b>\n\n"
        "Выберите нужное действие:",
        reply_markup=admin_menu(),
    )


@router.message(F.text == "📊 Статистика")
async def statistics_handler(message: Message) -> None:
    if not is_admin(message.from_user.id):
        return

    stats = db.get_statistics(moscow_date())

    text = (
        "📊 <b>Статистика</b>\n\n"
        f"👥 Игроков: <b>{stats['players']}</b>\n"
        f"🎁 Бонусов сегодня: <b>{stats['bonuses_today']}</b>\n"
        f"🎡 Вращений сегодня: <b>{stats['spins_today']}</b>\n"
        f"💰 Всего баллов: <b>{stats['total_points']}</b>\n"
        f"📣 Активных заданий: <b>{stats['tasks']}</b>\n"
        f"🎟 Промокодов: <b>{stats['promocodes']}</b>\n"
        f"🚫 Заблокировано: <b>{stats['banned']}</b>"
    )

    await message.answer(text)


@router.message(F.text == "📣 Создать задание")
async def create_task_start(
    message: Message,
    state: FSMContext,
) -> None:
    if not is_admin(message.from_user.id):
        return

    await state.set_state(CreateTaskStates.waiting_channel)

    await message.answer(
        "📣 Введите username канала или его ID.\n\n"
        "Примеры:\n"
        "<code>@my_channel</code>\n"
        "<code>-1001234567890</code>"
    )


@router.message(CreateTaskStates.waiting_channel)
async def create_task_channel(
    message: Message,
    state: FSMContext,
) -> None:
    channel = (message.text or "").strip()

    if not channel or len(channel) > 200:
        await message.answer("❌ Некорректный канал.")
        return

    await state.update_data(channel=channel)
    await state.set_state(CreateTaskStates.waiting_reward)

    await message.answer("💰 Введите награду в баллах:")


@router.message(CreateTaskStates.waiting_reward)
async def create_task_reward(
    message: Message,
    state: FSMContext,
) -> None:
    try:
        reward = int((message.text or "").strip())
    except ValueError:
        await message.answer("❌ Введите целое число.")
        return

    if reward <= 0 or reward > 1_000_000:
        await message.answer(
            "❌ Награда должна быть от 1 до 1 000 000."
        )
        return

    await state.update_data(reward=reward)
    await state.set_state(CreateTaskStates.waiting_mode)

    await message.answer(
        "Выберите режим задания:\n\n"
        "<code>once</code> — один раз\n"
        "<code>daily</code> — ежедневно"
    )


@router.message(CreateTaskStates.waiting_mode)
async def create_task_mode(
    message: Message,
    state: FSMContext,
) -> None:
    mode = (message.text or "").strip().lower()

    if mode not in {"once", "daily"}:
        await message.answer(
            "❌ Напишите только <code>once</code> или <code>daily</code>."
        )
        return

    data = await state.get_data()

    task_id = db.create_task(
        channel=data["channel"],
        reward=int(data["reward"]),
        mode=mode,
    )

    await state.clear()

    await message.answer(
        "✅ <b>Задание создано!</b>\n\n"
        f"ID задания: <code>{task_id}</code>\n"
        f"Канал: {html.escape(data['channel'])}\n"
        f"Награда: <b>{data['reward']}</b>\n"
        f"Режим: <b>{mode}</b>"
    )


@router.message(F.text == "🎟 Создать промокод")
async def create_promo_start(
    message: Message,
    state: FSMContext,
) -> None:
    if not is_admin(message.from_user.id):
        return

    await state.set_state(CreatePromoStates.waiting_code)

    await message.answer(
        "🎟 Введите новый промокод.\n"
        "Он автоматически будет преобразован в верхний регистр."
    )


@router.message(CreatePromoStates.waiting_code)
async def create_promo_code(
    message: Message,
    state: FSMContext,
) -> None:
    code = (message.text or "").strip().upper()

    if not code or len(code) > 100 or " " in code:
        await message.answer(
            "❌ Код должен быть без пробелов и не длиннее 100 символов."
        )
        return

    await state.update_data(code=code)
    await state.set_state(CreatePromoStates.waiting_reward)

    await message.answer("💰 Введите количество баллов:")


@router.message(CreatePromoStates.waiting_reward)
async def create_promo_reward(
    message: Message,
    state: FSMContext,
) -> None:
    try:
        reward = int((message.text or "").strip())
    except ValueError:
        await message.answer("❌ Введите целое число.")
        return

    if reward <= 0 or reward > 1_000_000:
        await message.answer(
            "❌ Награда должна быть от 1 до 1 000 000."
        )
        return

    await state.update_data(reward=reward)
    await state.set_state(CreatePromoStates.waiting_activations)

    await message.answer(
        "🔢 Введите количество доступных активаций:"
    )


@router.message(CreatePromoStates.waiting_activations)
async def create_promo_activations(
    message: Message,
    state: FSMContext,
) -> None:
    try:
        activations = int((message.text or "").strip())
    except ValueError:
        await message.answer("❌ Введите целое число.")
        return

    if activations <= 0 or activations > 1_000_000:
        await message.answer(
            "❌ Количество активаций должно быть от 1 до 1 000 000."
        )
        return

    data = await state.get_data()

    created = db.create_promocode(
        code=data["code"],
        reward=int(data["reward"]),
        activations=activations,
    )

    await state.clear()

    if not created:
        await message.answer(
            "❌ Такой промокод уже существует."
        )
        return

    await message.answer(
        "✅ <b>Промокод создан!</b>\n\n"
        f"Код: <code>{html.escape(data['code'])}</code>\n"
        f"Награда: <b>{data['reward']}</b>\n"
        f"Активаций: <b>{activations}</b>"
    )


@router.message(F.text == "🔨 Заблокировать")
async def ban_start(
    message: Message,
    state: FSMContext,
) -> None:
    if not is_admin(message.from_user.id):
        return

    await state.set_state(BanStates.waiting_user_id)

    await message.answer(
        "🔨 Введите Telegram ID пользователя:"
    )


@router.message(BanStates.waiting_user_id)
async def ban_user_id(
    message: Message,
    state: FSMContext,
) -> None:
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        await message.answer("❌ ID должен быть числом.")
        return

    if is_admin(user_id):
        await message.answer(
            "❌ Администратора нельзя заблокировать."
        )
        return

    if db.get_user(user_id) is None:
        await message.answer(
            "❌ Пользователь ещё не запускал бота."
        )
        return

    await state.update_data(user_id=user_id)
    await state.set_state(BanStates.waiting_reason)

    await message.answer(
        "📝 Введите причину блокировки:"
    )


@router.message(BanStates.waiting_reason)
async def ban_reason(
    message: Message,
    state: FSMContext,
) -> None:
    reason = (message.text or "").strip()

    if not reason:
        await message.answer("❌ Причина не может быть пустой.")
        return

    data = await state.get_data()
    user_id = int(data["user_id"])

    success = db.ban_user(
        user_id=user_id,
        reason=reason,
    )

    await state.clear()

    if success:
        await message.answer(
            f"✅ Пользователь <code>{user_id}</code> заблокирован."
        )
    else:
        await message.answer(
            "❌ Не удалось заблокировать пользователя."
        )


@router.message(F.text == "🔓 Разблокировать")
async def unban_start(
    message: Message,
    state: FSMContext,
) -> None:
    if not is_admin(message.from_user.id):
        return

    banned_users = db.get_banned_users()

    if not banned_users:
        await message.answer(
            "✅ Заблокированных пользователей нет."
        )
        return

    await state.clear()

    await message.answer(
        "🔓 Выберите пользователя для разблокировки:",
        reply_markup=unban_keyboard(banned_users),
    )


@router.callback_query(F.data.startswith("unban:"))
async def unban_callback(callback: CallbackQuery) -> None:
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    try:
        user_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некорректный ID", show_alert=True)
        return

    success = db.unban_user(user_id)

    if success:
        await callback.answer("Пользователь разблокирован")

        if callback.message is not None:
            await callback.message.edit_text(
                f"✅ Пользователь <code>{user_id}</code> разблокирован."
            )
    else:
        await callback.answer(
            "Пользователь не найден.",
            show_alert=True,
        )


@router.message(F.text == "♻️ Сбросить рейтинг")
async def reset_rating_start(
    message: Message,
    state: FSMContext,
) -> None:
    if not is_admin(message.from_user.id):
        return

    await state.set_state(ResetRatingStates.waiting_user_id)

    await message.answer(
        "♻️ Введите ID пользователя, которому нужно сбросить рейтинг:"
    )


@router.message(ResetRatingStates.waiting_user_id)
async def reset_rating_user_id(
    message: Message,
    state: FSMContext,
) -> None:
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        await message.answer("❌ ID должен быть числом.")
        return

    if is_admin(user_id):
        await message.answer(
            "❌ Нельзя сбросить рейтинг администратора."
        )
        return

    user = db.get_user(user_id)

    if user is None:
        await message.answer("❌ Пользователь не найден.")
        return

    await state.update_data(user_id=user_id)
    await state.set_state(ResetRatingStates.waiting_confirmation)

    await message.answer(
        "⚠️ <b>Подтвердите сброс рейтинга</b>\n\n"
        f"Пользователь: <code>{user_id}</code>\n"
        f"Текущий баланс: <b>{user['balance']}</b>\n"
        f"Текущая серия: <b>{user['streak']}</b>\n\n"
        "Баллы и серия будут обнулены.",
        reply_markup=reset_confirmation_keyboard(),
    )


@router.callback_query(F.data == "reset:yes")
async def reset_rating_confirm(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    data = await state.get_data()

    if "user_id" not in data:
        await state.clear()
        await callback.answer(
            "Сессия сброса устарела.",
            show_alert=True,
        )
        return

    user_id = int(data["user_id"])
    success = db.reset_rating(user_id)

    await state.clear()

    if success:
        await callback.answer("Рейтинг сброшен")

        if callback.message is not None:
            await callback.message.edit_text(
                f"✅ Рейтинг пользователя <code>{user_id}</code> сброшен."
            )
    else:
        await callback.answer(
            "Пользователь не найден.",
            show_alert=True,
        )


@router.callback_query(F.data == "reset:no")
async def reset_rating_cancel(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer("Отменено")

    if callback.message is not None:
        await callback.message.edit_text(
            "❌ Сброс рейтинга отменён."
        )


async def send_broadcast_message(bot: Bot, user_id: int) -> None:
    text = (
        "🌅 <b>Новый день!</b>\n\n"
        "Забирай ежедневный бонус и не забывай про серию 🔥"
    )

    for attempt in range(2):
        try:
            await bot.send_message(
                chat_id=user_id,
                text=text,
            )
            return
        except RetryAfter as error:
            delay = float(error.retry_after)

            logger.warning(
                "Telegram попросил подождать %.2f секунд для %s",
                delay,
                user_id,
            )

            if attempt == 0:
                await asyncio.sleep(delay)
            else:
                logger.error(
                    "Не удалось отправить сообщение после RetryAfter: %s",
                    user_id,
                )
        except TelegramAPIError as error:
            logger.warning(
                "Telegram API error для пользователя %s: %s",
                user_id,
                error,
            )
            return
        except Exception:
            logger.exception(
                "Непредвиденная ошибка рассылки для пользователя %s",
                user_id,
            )
            return


async def midnight_broadcast(bot: Bot) -> None:
    user_ids = db.get_all_user_ids()

    logger.info(
        "Начинается рассылка нового дня. Получателей: %s",
        len(user_ids),
    )

    for user_id in user_ids:
        await send_broadcast_message(bot, user_id)

        delay = random.uniform(0.05, 0.1)
        await asyncio.sleep(delay)

    logger.info("Рассылка нового дня завершена.")


async def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN == "ВСТАВЬТЕ_НОВЫЙ_ТОКЕН_СЮДА":
        raise RuntimeError(
            "В config.py необходимо вставить токен бота."
        )

    db.init_db()

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
        ),
    )

    dispatcher = Dispatcher()
    dispatcher.include_router(router)

    scheduler = AsyncIOScheduler(
        timezone=MOSCOW_TZ,
    )

    scheduler.add_job(
        midnight_broadcast,
        trigger=CronTrigger(
            hour=0,
            minute=0,
            timezone=MOSCOW_TZ,
        ),
        args=[bot],
        id="midnight_broadcast",
        replace_existing=True,
        misfire_grace_time=300,
    )

    scheduler.start()

    logger.info("Бот запущен.")
    logger.info("Часовой пояс планировщика: %s", TIMEZONE)

    try:
        await dispatcher.start_polling(bot)
    finally:
        logger.info("Остановка планировщика...")
        scheduler.shutdown(wait=False)

        logger.info("Закрытие соединения с Telegram...")
        await bot.session.close()

        logger.info("Бот остановлен корректно.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Получен сигнал остановки. Бот завершил работу.")
    except Exception:
        logging.exception("Критическая ошибка при запуске бота.")
