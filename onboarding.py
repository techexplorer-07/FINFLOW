"""
onboarding.py — Conversational 5-step setup for new FinFlow users.
Collects: tracking period, budget, income, categories, persona.
State stored in context.user_data across messages.
"""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from memory import save_user_settings

STEPS = ["period", "budget", "income", "categories", "persona"]

PERIOD_LABELS = {"daily": "📅 Daily", "weekly": "📆 Weekly", "monthly": "🗓️ Monthly"}

PERSONA_LABELS = {
    "ramsay":      "🍽️ Gordon Ramsay",
    "mom":         "👵 Indian Mom",
    "billionaire": "🕶️ Tech Billionaire",
    "tyler":       "🥊 Tyler Durden",
    "gamer":       "🎮 Hardcore Gamer",
    "sherlock":    "🔍 Sherlock Holmes",
    "dad":         "👨 Disappointed Dad",
    "standard":    "🤖 Standard (chill)",
}

DEFAULT_CATEGORIES = ["Food", "Transport", "Shopping", "Entertainment", "Health"]

CAT_KEYBOARD = [
    [InlineKeyboardButton("🍕 Food",          callback_data="ob_cat_Food"),
     InlineKeyboardButton("🚌 Transport",     callback_data="ob_cat_Transport")],
    [InlineKeyboardButton("🛍️ Shopping",     callback_data="ob_cat_Shopping"),
     InlineKeyboardButton("🎮 Entertainment", callback_data="ob_cat_Entertainment")],
    [InlineKeyboardButton("💊 Health",        callback_data="ob_cat_Health"),
     InlineKeyboardButton("📚 Education",     callback_data="ob_cat_Education")],
    [InlineKeyboardButton("🏠 Rent",          callback_data="ob_cat_Rent"),
     InlineKeyboardButton("📱 Subscriptions", callback_data="ob_cat_Subscriptions")],
    [InlineKeyboardButton("✅ Done",          callback_data="ob_cat_done")],
]


# ── helpers ───────────────────────────────────────────────────────────────────

def _step(context): return context.user_data.get("onboard_step", STEPS[0])
def _set_step(context, s): context.user_data["onboard_step"] = s

def _save(context, k, v):
    context.user_data.setdefault("onboard_data", {})[k] = v

def _get(context, k, default=None):
    return context.user_data.get("onboard_data", {}).get(k, default)

def is_in_onboarding(context) -> bool:
    return context.user_data.get("onboarding_active", False)

def start_onboarding(context):
    context.user_data["onboarding_active"] = True
    context.user_data["onboard_step"] = STEPS[0]
    context.user_data["onboard_data"] = {}


# ── finish ────────────────────────────────────────────────────────────────────

async def finish_onboarding(chat_id, context, bot):
    data = context.user_data.get("onboard_data", {})
    save_user_settings(
        chat_id,
        tracking_period=data.get("period", "monthly"),
        budget=float(data.get("budget", 30000)),
        income=float(data.get("income", 0)),
        categories=data.get("categories", DEFAULT_CATEGORIES),
        persona=data.get("persona", "standard"),
        onboarded=1
    )
    context.user_data["onboarding_active"] = False

    period = data.get("period", "monthly")
    budget = data.get("budget", 30000)
    persona = data.get("persona", "standard")

    await bot.send_message(
        chat_id=chat_id,
        text=(
            f"🎉 <b>You're all set!</b>\n\n"
            f"📅 Tracking: <b>{period.capitalize()}</b>\n"
            f"💰 Budget: <b>₹{int(float(budget)):,}</b>\n"
            f"🎭 Persona: <b>{PERSONA_LABELS.get(persona, persona.title())}</b>\n\n"
            f"Now just type what you spent — like <code>200 chai</code> — and I'll handle the rest.\n\n"
            f"Type /help for all commands. Let's go! 🔥"
        ),
        parse_mode=ParseMode.HTML
    )


# ── step senders ──────────────────────────────────────────────────────────────

async def send_step_period(chat_id, bot):
    keyboard = [
        [InlineKeyboardButton(PERIOD_LABELS["daily"],   callback_data="ob_period_daily")],
        [InlineKeyboardButton(PERIOD_LABELS["weekly"],  callback_data="ob_period_weekly")],
        [InlineKeyboardButton(PERIOD_LABELS["monthly"], callback_data="ob_period_monthly")],
    ]
    await bot.send_message(
        chat_id=chat_id,
        text=(
            "👋 <b>Welcome to FinFlow!</b>\n\n"
            "I'm your AI financial bodyguard. Quick setup — 5 steps.\n\n"
            "<b>Step 1/5 — How do you want to track your budget?</b>"
        ),
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML
    )


async def send_step_budget(chat_id, bot, period: str):
    label = {"daily": "day", "weekly": "week", "monthly": "month"}.get(period, "month")
    await bot.send_message(
        chat_id=chat_id,
        text=(
            f"<b>Step 2/5 — Budget per {label}?</b>\n\n"
            f"Just type the number:\n"
            f"• <code>30000</code> for monthly\n"
            f"• <code>7000</code> for weekly\n"
            f"• <code>1000</code> for daily"
        ),
        parse_mode=ParseMode.HTML
    )


async def send_step_income(chat_id, bot):
    await bot.send_message(
        chat_id=chat_id,
        text=(
            "<b>Step 3/5 — Monthly income? (optional)</b>\n\n"
            "Helps me calculate your savings rate.\n"
            "Type a number or <code>skip</code>."
        ),
        parse_mode=ParseMode.HTML
    )


async def send_step_categories(chat_id, bot, selected=None):
    selected = selected or []
    selected_str = ", ".join(selected) if selected else "none yet"
    await bot.send_message(
        chat_id=chat_id,
        text=(
            f"<b>Step 4/5 — Which categories to watch closely?</b>\n\n"
            f"Selected: <b>{selected_str}</b>\n\n"
            f"Tap to toggle, press ✅ Done when finished."
        ),
        reply_markup=InlineKeyboardMarkup(CAT_KEYBOARD),
        parse_mode=ParseMode.HTML
    )


async def send_step_persona(chat_id, bot):
    keyboard = [
        [InlineKeyboardButton("🍽️ Gordon Ramsay",    callback_data="ob_persona_ramsay")],
        [InlineKeyboardButton("👵 Indian Mom",        callback_data="ob_persona_mom")],
        [InlineKeyboardButton("🕶️ Tech Billionaire", callback_data="ob_persona_billionaire")],
        [InlineKeyboardButton("🥊 Tyler Durden",      callback_data="ob_persona_tyler")],
        [InlineKeyboardButton("🎮 Hardcore Gamer",    callback_data="ob_persona_gamer")],
        [InlineKeyboardButton("🔍 Sherlock Holmes",   callback_data="ob_persona_sherlock")],
        [InlineKeyboardButton("🤖 Standard (chill)",  callback_data="ob_persona_standard")],
    ]
    await bot.send_message(
        chat_id=chat_id,
        text=(
            "<b>Step 5/5 — Choose your financial bodyguard!</b>\n\n"
            "This is how I'll react to your spending.\n"
            "Change anytime with /mode."
        ),
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML
    )


# ── main handlers ─────────────────────────────────────────────────────────────

async def handle_onboarding_input(update, context) -> bool:
    """Call from handle_input() first. Returns True if consumed."""
    if not is_in_onboarding(context):
        return False

    chat_id = update.effective_chat.id
    text    = update.message.text.strip()
    step    = _step(context)
    bot     = context.application.bot

    if step == "budget":
        try:
            cleaned = text.replace(",", "").replace("₹", "").replace("rs", "").lower().replace("k", "000").strip()
            budget = float(cleaned)
            if budget <= 0 or budget > 10_000_000:
                raise ValueError
            _save(context, "budget", budget)
            _set_step(context, "income")
            await send_step_income(chat_id, bot)
        except ValueError:
            await bot.send_message(chat_id=chat_id, text="❌ Enter a valid number. E.g. <code>30000</code>", parse_mode=ParseMode.HTML)
        return True

    if step == "income":
        try:
            income = 0 if text.lower() in ["skip", "0", "na", "n/a", ""] else float(text.replace(",", "").replace("₹", "").strip())
            _save(context, "income", income)
            _save(context, "categories", [])
            _set_step(context, "categories")
            await send_step_categories(chat_id, bot, [])
        except ValueError:
            await bot.send_message(chat_id=chat_id, text="❌ Enter a number or <code>skip</code>", parse_mode=ParseMode.HTML)
        return True

    return False


async def handle_onboarding_callback(update, context) -> bool:
    """Call from button_click() first. Returns True if consumed."""
    query = update.callback_query
    data  = query.data
    if not data.startswith("ob_"):
        return False

    if not is_in_onboarding(context):
        return False

    await query.answer()
    chat_id = query.from_user.id
    bot     = context.application.bot

    # Period
    if data.startswith("ob_period_"):
        period = data.replace("ob_period_", "")
        _save(context, "period", period)
        _set_step(context, "budget")
        await query.edit_message_text(
            f"✅ <b>Tracking:</b> {PERIOD_LABELS[period]}",
            parse_mode=ParseMode.HTML
        )
        await send_step_budget(chat_id, bot, period)
        return True

    # Categories
    if data.startswith("ob_cat_"):
        if data == "ob_cat_done":
            categories = _get(context, "categories", [])
            if not categories:
                categories = DEFAULT_CATEGORIES
            _save(context, "categories", categories)
            _set_step(context, "persona")
            await send_step_persona(chat_id, bot)
            return True

        cat = data.replace("ob_cat_", "")
        cats = _get(context, "categories", [])
        if cat in cats:
            cats.remove(cat)
        else:
            cats.append(cat)
        _save(context, "categories", cats)
        await send_step_categories(chat_id, bot, cats)
        return True

    # Persona
    if data.startswith("ob_persona_"):
        persona = data.replace("ob_persona_", "")
        _save(context, "persona", persona)
        await finish_onboarding(chat_id, context, bot)
        return True

    return False
