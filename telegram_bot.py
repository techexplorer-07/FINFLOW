import logging
import asyncio
import datetime
import re
import sqlite3
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder, ContextTypes,
    CommandHandler, MessageHandler, CallbackQueryHandler, filters
)
from groq import Groq

from ingest_gmail import get_gmail_service, fetch_recent_receipts
from roast import get_financial_roast, GROQ_API_KEY
from memory import (
    init_db, is_onboarded,
    log_manual_expense, get_recent_manual_expenses,
    set_user_persona, get_user_persona,
    get_user_settings, save_user_settings,
    get_user_budget, get_tracking_period,
    get_period_total, get_monthly_total, get_category_total,
    get_today_total, get_yesterday_total, days_since_last_log,
    get_all_active_users,
    get_active_subscriptions, get_subscriptions_due_soon,
    upsert_subscription, deactivate_subscription,
)
from ml_engine import predict_category
from visuals import generate_spending_pie_chart
from ai_agent import create_agent
from onboarding import (
    start_onboarding, is_in_onboarding,
    send_step_period,
    handle_onboarding_input, handle_onboarding_callback,
    DEFAULT_CATEGORIES
)
# from retention import start_retention_loops  # TODO: Implement retention loops

TELEGRAM_TOKEN = "8202355056:AAFtTBW7_HyGN3M1yvoAd2i1Q19cp62QEmk"

CANCEL_LINKS = {
    "netflix":  "https://www.netflix.com/cancelplan",
    "spotify":  "https://www.spotify.com/account/subscription",
    "amazon":   "https://www.amazon.in/gp/primecentral",
    "prime":    "https://www.amazon.in/gp/primecentral",
    "hotstar":  "https://www.hotstar.com/in/my-account",
    "youtube":  "https://www.youtube.com/paid_memberships",
    "zomato":   "https://www.zomato.com/gold/manage",
    "swiggy":   "https://www.swiggy.com/super",
    "chatgpt":  "https://chat.openai.com/#settings/DataControls",
    "openai":   "https://platform.openai.com/account/billing",
}

PENDING_CUSTOM_INPUT = {}
QUICK_EXPENSE = {}  # {user_id: {"category": str, "stage": "category" | "amount"}}

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)


# ── helpers ───────────────────────────────────────────────────────────────────

def _bar(spent, budget):
    p = min(int((spent / budget) * 10), 10) if budget > 0 else 0
    return "▓" * p + "░" * (10 - p)

def _period_label(p):
    return {"daily": "Today", "weekly": "This Week", "monthly": "This Month"}.get(p, "Period")

def _days_elapsed(period):
    t = datetime.date.today()
    if period == "daily":   return 1
    if period == "weekly":  return t.weekday() + 1
    return t.day

def _days_left(period):
    import calendar
    t = datetime.date.today()
    if period == "daily":   return 0
    if period == "weekly":  return 6 - t.weekday()
    return calendar.monthrange(t.year, t.month)[1] - t.day

def _get_cached_settings(uid, context):
    """Get cached settings, fallback to DB on miss. OPTIMIZATION: Reduce DB queries."""
    if "cached_settings" not in context.user_data:
        context.user_data["cached_settings"] = get_user_settings(uid)
    return context.user_data["cached_settings"]

def _invalidate_cache(context):
    """Clear cached settings after update."""
    context.user_data.pop("cached_settings", None)

def _set_nav_prev(context, prev_page):
    """Save previous page for back navigation."""
    context.user_data["nav_prev"] = prev_page

def _get_nav_prev(context):
    """Get previous page for back button."""
    return context.user_data.get("nav_prev", "dashboard")

def _get_budget_status(spent, budget):
    """Returns (status_emoji, status_text, percentage)"""
    pct = (spent / budget * 100) if budget > 0 else 0
    if spent > budget:
        return ("🚨", "OVER BUDGET!", pct)
    elif pct >= 85:
        return ("⚠️", "TIGHT!", pct)
    else:
        return ("✅", "ON TRACK", pct)

async def _send_html(bot, chat_id, text, buttons=None, edit=None):
    """Send HTML formatted message. Returns message if edit else None."""
    if buttons:
        if edit:  # Edit existing message
            return await edit.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.HTML)
        else:  # Send new message
            return await bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.HTML)
    else:
        if edit:  # Edit existing message
            return await edit.edit_message_text(text, parse_mode=ParseMode.HTML)
        else:  # Send new message
            return await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)

async def _guard(update, context):
    """Block command if user not onboarded. Returns True = blocked."""
    uid = update.effective_chat.id
    if not is_onboarded(uid):
        await _send_html(context.bot, uid, "👋 Please finish setup first. Type /start!")
        return True
    return False


async def _process_expense_with_analysis(uid, amount, category, context):
    """Shared expense processing logic. Returns True if logged successfully."""
    try:
        if amount <= 0 or amount > 999_999:
            await _send_html(context.bot, uid, "❌ Invalid amount.")
            return False
        
        s = get_user_settings(uid)
        agent = create_agent(uid, s["persona"])
        decision = agent.analyze_expense(amount, category, category)
        
        if decision["decision"] == "BLOCK":
            await _send_html(context.bot, uid, f"🚫 <b>BLOCKED:</b>\n{decision['reason']}\n\n{decision['action']}")
            return False
        
        log_manual_expense(uid, f"{category}: [{decision['decision']}]", amount)
        spent = get_period_total(uid)
        rem = s["budget"] - spent
        roast = get_financial_roast(
            receipts_data=[{"item": category, "amount": amount}],
            persona_key=s["persona"], user_id=uid,
            monthly_budget=s["budget"], days_elapsed=_days_elapsed(s["tracking_period"]),
            decision=decision["decision"], amount=amount, category=category, merchant=category
        )
        
        status_emoji = {"APPROVE":"✅","WARN":"⚠️","EDUCATE":"📚"}.get(decision["decision"],"✅")
        msg = (f"{status_emoji} <b>{decision['decision']}:</b> ₹{int(amount):,} ({category})\n"
               f"<i>{roast}</i>\n\n"
               f"━━━━━━━━━━━━━━━━━\n"
               f"📊 {_period_label(s['tracking_period'])}: ₹{int(spent):,} / ₹{int(s['budget']):,}\n"
               f"📉 Left: ₹{int(rem):,}  [{_bar(spent, s['budget'])}]")
        
        if rem < 0:
            msg += "\n\n🚨 <b>OVER BUDGET!</b>"
        elif rem < s["budget"]*0.15:
            msg += "\n\n⚠️ <b>TIGHT!</b>"
        
        await _send_html(context.bot, uid, msg)
        return True
    except Exception as e:
        logger.error(f"Expense processing {uid}: {e}")
        await _send_html(context.bot, uid, "⚠️ Error processing expense.")
        return False


# ── commands ──────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_chat.id
    init_db()
    if not is_onboarded(uid):
        start_onboarding(context)
        await send_step_period(uid, context.bot)
        return
    s = get_user_settings(uid)
    spent = get_period_total(uid)
    rem   = s["budget"] - spent
    pct = (spent / s["budget"] * 100) if s["budget"] > 0 else 0
    
    # Status emoji based on budget
    if rem < 0:
        status_emoji = "🚨"
        status_text = "OVER BUDGET!"
        status_color = "RED"
    elif pct >= 85:
        status_emoji = "⚠️"
        status_text = "TIGHT!"
        status_color = "ORANGE"
    else:
        status_emoji = "✅"
        status_text = "ON TRACK"
        status_color = "GREEN"
    
    # Quick action buttons - Gmail as main, with exit buttons
    buttons = [
        [InlineKeyboardButton("📧 Gmail Scan", callback_data="cmd_gmail"),
         InlineKeyboardButton("⚡ Log", callback_data="qexp_quick")],
        [InlineKeyboardButton("📊 Report", callback_data="cmd_report"),
         InlineKeyboardButton("📱 Subs", callback_data="cmd_mysubs")],
        [InlineKeyboardButton("� Insights", callback_data="cmd_insights"),
         InlineKeyboardButton("⚙️ Settings", callback_data="cmd_settings")]
    ]
    
    await context.bot.send_message(
        chat_id=uid,
        text=(
            f"🔥 <b>FinFlow — {s['persona'].title()} Mode</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"<b>📊 Budget Status</b>\n"
            f"{_period_label(s['tracking_period'])}: <b>₹{int(spent):,}</b> / ₹{int(s['budget']):,}\n"
            f"[{_bar(spent, s['budget'])}] {int(pct)}%\n\n"
            f"<b>{status_emoji} {status_text}</b>\n"
            f"Left: <b>₹{int(rem):,}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"<b>⚡ Quick Log</b>\n"
            f"Type: <code>200 chai</code>\n\n"
            f"<b>💡 Or tap buttons below →</b>"
        ),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.HTML
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔥 <b>/help - All commands</b>\n\n"
        "🔥 <b>FinFlow Agent Online</b>\n\n"
        "<b>⚡ QUICK LOGGING (fastest):</b>\n"
        "• <code>500</code> (will ask category)\n"
        "• <code>200 chai</code> (auto-categorize)\n"
        "• <code>₹500 food</code>\n\n"
        "<b>📝 COMMAND LOGGING:</b>\n"
        "• <code>/exp 500 food</code>\n"
        "• <code>/sub 99 netflix</code>\n"
        "• <code>/today</code>\n\n"
        "<b>� ANALYSIS:</b>\n"
        "• <code>Gmail Scan</code> - Fetch & analyze receipts\n"
        "• <code>/report</code> - AI insights\n"
        "• <code>/mysubs</code> - Subscription tracker\n\n"
        "<b>🎭 PERSONALITY:</b>\n"
        "• <code>/mode ramsay</code>\n\n"
        "<b>📱 SETTINGS:</b>\n"
        "• <code>/settings</code> - Budget, period, persona\n"
        "• <code>/cancel netflix</code> - Cancel links",
        parse_mode=ParseMode.HTML
    )

async def settings_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    s   = get_user_settings(uid)
    kb  = [
        [InlineKeyboardButton("💰 Budget",    callback_data="set_budget"),
         InlineKeyboardButton("📅 Period",    callback_data="set_period")],
        [InlineKeyboardButton("🎭 Persona",   callback_data="set_persona"),
         InlineKeyboardButton("📂 Categories", callback_data="set_categories")],
        [InlineKeyboardButton("🔄 Redo Setup",  callback_data="set_redo"),
         InlineKeyboardButton("🏠 Home", callback_data="cmd_home")]
    ]
    await update.message.reply_text(
        f"⚙️ <b>Settings</b>\n\n"
        f"📅 Period: <b>{s['tracking_period'].capitalize()}</b>\n"
        f"💰 Budget: <b>₹{int(s['budget']):,}</b>\n"
        f"💵 Income: <b>₹{int(s['income']):,}</b>\n"
        f"🎭 Persona: <b>{s['persona'].title()}</b>\n"
        f"📂 Categories: <b>{', '.join(s['categories']) or 'All'}</b>",
        reply_markup=InlineKeyboardMarkup(kb),
        parse_mode=ParseMode.HTML
    )

async def expense_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    
    # If arguments provided, process expense directly
    if context.args and len(context.args) >= 2:
        try:
            amount = float(context.args[0])
            category = " ".join(context.args[1:]).strip().title()
            await _process_expense_with_analysis(uid, amount, category, context)
            return
        except ValueError:
            pass  # Fall through to category selection
    
    # Show category selection
    s = get_user_settings(uid)
    cats = s.get("categories", DEFAULT_CATEGORIES)
    
    buttons = []
    for i, cat in enumerate(cats):
        if i % 2 == 0:
            buttons.append([])
        buttons[-1].append(InlineKeyboardButton(f"💰 {cat}", callback_data=f"qexp_cat_{cat}"))
    
    await context.bot.send_message(
        chat_id=uid,
        text=(
            "💰 <b>Quick Expense</b>\n\n"
            "Pick category, then type amount:\n"
            "<code>500</code> for ₹500"
        ),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.HTML
    )

async def subscription_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    if not context.args or len(context.args) < 2:
        await update.message.reply_text("📺 Usage: <code>/sub 99 netflix</code>", parse_mode=ParseMode.HTML)
        return
    try:
        amount   = float(context.args[0])
        sub_name = " ".join(context.args[1:]).strip()
        log_manual_expense(uid, f"Subscription: {sub_name.title()}", amount)
        today = datetime.date.today()
        nb    = today.replace(month=today.month % 12 + 1) if today.month < 12 else today.replace(year=today.year+1, month=1)
        upsert_subscription(uid, sub_name.title(), amount, "monthly", nb, "manual")
        s     = get_user_settings(uid)
        spent = get_period_total(uid)
        rem   = s["budget"] - spent
        resp  = (f"📺 <b>Logged & Tracked:</b> {sub_name.title()}\n"
                 f"₹{int(amount):,}/month | Next: {nb.strftime('%d %b %Y')}\n\n"
                 f"📊 {_period_label(s['tracking_period'])}: ₹{int(spent):,} / ₹{int(s['budget']):,}\n"
                 f"📉 Left: ₹{int(rem):,}")
        link = CANCEL_LINKS.get(sub_name.lower())
        if link: resp += f"\n\n💡 To cancel: /cancel {sub_name.lower()}"
        await context.bot.send_message(chat_id=uid, text=resp, parse_mode=ParseMode.HTML)
    except ValueError:
        await context.bot.send_message(chat_id=uid, text="❌ Use: /sub 99 netflix")

async def mysubs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid  = update.effective_chat.id
    subs = get_active_subscriptions(uid)
    if not subs:
        await update.message.reply_text(
            "📭 No subscriptions tracked.\nAdd: <code>/sub 99 netflix</code> or /gmail to auto-detect.",
            parse_mode=ParseMode.HTML)
        return
    total = sum(s["amount"] for s in subs if s["cycle"] == "monthly")
    lines = []
    for s in subs:
        nb = s["next_billing"]
        if nb:
            try:
                nb_dt = datetime.datetime.strptime(nb, "%Y-%m-%d").date()
                dl    = (nb_dt - datetime.date.today()).days
                nb_s  = f"{nb_dt.strftime('%d %b')} ({dl}d)"
                alert = " ⚠️" if dl <= 5 else ""
            except:
                nb_s, alert = nb, ""
        else:
            nb_s, alert = "Unknown", ""
        lines.append(f"• <b>{s['name']}</b> ₹{int(s['amount']):,}/{s['cycle']} | {nb_s}{alert}")
    await update.message.reply_text(
        "📱 <b>Your Subscriptions</b>\n\n" + "\n".join(lines) +
        f"\n\n💸 <b>Monthly total:</b> ₹{int(total):,}",
        parse_mode=ParseMode.HTML)

async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("🔫 Example: <code>/cancel netflix</code>", parse_mode=ParseMode.HTML)
        return
    target = " ".join(context.args).lower()
    link   = CANCEL_LINKS.get(target.split()[0])
    if link:
        kb = [[InlineKeyboardButton(f"🚫 Cancel {target.title()}", url=link)]]
        await update.message.reply_text(
            f"🔫 <b>Target:</b> {target.title()}\nClick to cancel now.",
            reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
        deactivate_subscription(update.effective_chat.id, target)
    else:
        await update.message.reply_text(f"⚠️ No direct link for '{target}'. Cancel from the app.")

async def sms_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    if not context.args:
        await update.message.reply_text("📱 Usage: <code>/sms INR 500 debited Amazon</code>", parse_mode=ParseMode.HTML)
        return
    sms_text = " ".join(context.args)
    try:
        await context.bot.send_chat_action(chat_id=uid, action="typing")
        agent  = create_agent(uid, get_user_persona(uid))
        result = agent.parse_sms(sms_text)
        if result["amount"] <= 0:
            await context.bot.send_message(chat_id=uid, text="❌ Could not extract amount.")
            return
        if result["type"] == "credit":
            log_manual_expense(uid, f"INCOME: {result['merchant']} (SMS)", result["amount"])
            await context.bot.send_message(chat_id=uid,
                text=f"📱 <b>Credit Logged!</b>\n₹{result['amount']:.0f} from {result['merchant']} ✅",
                parse_mode=ParseMode.HTML)
            return
        s        = get_user_settings(uid)
        category = predict_category(result["merchant"])[0] if result["merchant"] != "Unknown" else "Other"
        decision = agent.analyze_expense(result["amount"], category, result["merchant"])
        log_manual_expense(uid, f"{category}: {result['merchant']} [SMS]", result["amount"])
        spent = get_period_total(uid)
        rem   = s["budget"] - spent
        roast = get_financial_roast(
            receipts_data=[{"item": result["merchant"], "amount": result["amount"]}],
            persona_key=s["persona"], user_id=uid,
            monthly_budget=s["budget"], days_elapsed=_days_elapsed(s["tracking_period"]),
            decision=decision["decision"], amount=result["amount"],
            category=category, merchant=result["merchant"]
        )
        await context.bot.send_message(chat_id=uid,
            text=(f"📱 <b>SMS Parsed!</b>\n\n"
                  f"₹{result['amount']:.0f} | {result['merchant']} | {category}\n"
                  f"🤖 <b>{decision['decision']}</b>\n<i>{roast}</i>\n\n"
                  f"━━━━━━━━━━━━━━━━━\n"
                  f"📊 {_period_label(s['tracking_period'])}: ₹{int(spent):,} / ₹{int(s['budget']):,}  [{_bar(spent, s['budget'])}]\n"
                  f"📉 Left: ₹{int(rem):,}"),
            parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.error(f"SMS {uid}: {e}")
        await context.bot.send_message(chat_id=uid, text=f"❌ Error: {str(e)[:80]}\nTry /exp instead.")

async def report_today_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    try:
        conn  = sqlite3.connect("agent_memory.db")
        c     = conn.cursor()
        today = datetime.date.today().strftime("%Y-%m-%d")
        c.execute("SELECT item_name, amount FROM manual_expenses WHERE chat_id=? AND date_logged=?", (str(uid), today))
        rows  = c.fetchall()
        conn.close()
        if not rows:
            await context.bot.send_message(chat_id=uid, text="✅ <b>Today:</b> Nothing logged yet!", parse_mode=ParseMode.HTML)
            return
        total = sum(r[1] for r in rows)
        lines = "\n".join(f"• {r[0]}: ₹{int(r[1]):,}" for r in rows)
        await context.bot.send_message(chat_id=uid,
            text=f"📅 <b>Today:</b>\n\n{lines}\n\n━━━━━\n<b>Total:</b> ₹{int(total):,}",
            parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.error(f"Today cmd: {e}")

async def fetch_gmail_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    await context.bot.send_message(chat_id=uid, text="📧 <b>Fetching Gmail receipts...</b>", parse_mode=ParseMode.HTML)
    try:
        service  = get_gmail_service(str(uid))
        receipts = fetch_recent_receipts(service, str(uid), days=30)
        if not receipts:
            await context.bot.send_message(chat_id=uid, text="📭 No receipts found. Use /exp to log manually.")
            return
        sub_count = 0
        for r in receipts:
            if r.get("transaction_type") in ["SUBSCRIPTION", "TRIAL"] and r.get("amount", 0) > 0:
                upsert_subscription(uid, r.get("source","Unknown"), r["amount"], "monthly", source="gmail")
                sub_count += 1
        msg = "📊 <b>Gmail Receipts (30 days):</b>\n\n"
        total = 0.0
        for i, r in enumerate(receipts[:15], 1):
            total += r.get("amount", 0)
            tag = "🔄" if r.get("transaction_type") == "SUBSCRIPTION" else "💳"
            msg += f"{tag} {r['item'][:45]}: <b>₹{int(r['amount']):,}</b>\n"
        if len(receipts) > 15:
            msg += f"\n...and {len(receipts)-15} more\n"
        msg += f"\n<b>Total:</b> ₹{int(total):,}"
        if sub_count:
            msg += f"\n✅ <b>{sub_count} subscription(s) auto-tracked</b> — /mysubs"
        await context.bot.send_message(chat_id=uid, text=msg, parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.error(f"Gmail {uid}: {e}")
        await context.bot.send_message(chat_id=uid, text=f"❌ Gmail Error: {str(e)[:80]}")

async def switch_mode_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_chat.id
    if not context.args:
        await update.message.reply_text(
            "🎭 Usage: /mode [character]\nPresets: ramsay, tyler, mom, billionaire, villain, dad, gamer, sherlock, standard\nCustom: any name")
        return
    mode = " ".join(context.args).strip()
    set_user_persona(uid, mode)
    await update.message.reply_text(f"✅ <b>Persona:</b> {mode.title()} activated!", parse_mode=ParseMode.HTML)

async def persona_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [
        [InlineKeyboardButton("🍽️ Gordon Ramsay",    callback_data="ramsay")],
        [InlineKeyboardButton("👵 Indian Mom",        callback_data="mom")],
        [InlineKeyboardButton("🕶️ Tech Billionaire", callback_data="billionaire")],
        [InlineKeyboardButton("🤡 Chaotic Villain",   callback_data="villain")],
        [InlineKeyboardButton("🥊 Tyler Durden",      callback_data="tyler")],
        [InlineKeyboardButton("🎮 Hardcore Gamer",    callback_data="gamer")],
        [InlineKeyboardButton("🔍 Sherlock Holmes",   callback_data="sherlock")],
        [InlineKeyboardButton("✨ Custom",            callback_data="custom_input")],
        [InlineKeyboardButton("🤖 Standard",          callback_data="standard")],
    ]
    await update.message.reply_text("🎭 <b>Choose Persona:</b>",
        reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)

async def button_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    # onboarding first
    if await handle_onboarding_callback(update, context):
        return

    # quick expense category selection
    if query.data.startswith("qexp_cat_"):
        category = query.data.replace("qexp_cat_", "")
        uid = query.from_user.id
        QUICK_EXPENSE[uid] = {"category": category, "stage": "amount"}
        await query.answer()
        await query.edit_message_text(
            f"💰 <b>{category}</b>\n\n"
            f"Now type the amount:\n"
            f"<code>500</code> for ₹500",
            parse_mode=ParseMode.HTML
        )
        return

    await query.answer()
    uid  = query.from_user.id
    data = query.data

    if data == "set_redo":
        save_user_settings(uid, onboarded=0)
        start_onboarding(context)
        await query.edit_message_text("🔄 Restarting setup...")
        await send_step_period(uid, context.bot)
        return

    if data == "set_budget":
        context.user_data["awaiting"] = "new_budget"
        _set_nav_prev(context, "settings")
        kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.edit_message_text("💰 <b>Enter new budget:</b>\n\n<code>Example: 25000</code>", 
                                     reply_markup=InlineKeyboardMarkup(kb),
                                     parse_mode=ParseMode.HTML)
        return

    if data == "set_period":
        _set_nav_prev(context, "settings")
        kb = [[InlineKeyboardButton("📅 Daily",   callback_data="sp_daily"),
               InlineKeyboardButton("📆 Weekly",  callback_data="sp_weekly")],
              [InlineKeyboardButton("🗓️ Monthly", callback_data="sp_monthly"),
               InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.edit_message_text("📅 <b>Choose tracking period:</b>", 
                                     reply_markup=InlineKeyboardMarkup(kb),
                                     parse_mode=ParseMode.HTML)
        return

    if data.startswith("sp_"):
        period = data.replace("sp_","")
        save_user_settings(uid, tracking_period=period)
        _invalidate_cache(context)
        await query.edit_message_text(f"✅ <b>Period:</b> {period.capitalize()}", parse_mode=ParseMode.HTML)
        return

    if data == "set_persona":
        _set_nav_prev(context, "settings")
        kb = [[InlineKeyboardButton("🍽️ Ramsay",callback_data="ramsay"),
               InlineKeyboardButton("👵 Mom",   callback_data="mom")],
              [InlineKeyboardButton("💰 Billionaire",callback_data="billionaire"),
               InlineKeyboardButton("🦹 Villain", callback_data="villain")],
              [InlineKeyboardButton("🎮 Gamer", callback_data="gamer"),
               InlineKeyboardButton("🔎 Sherlock", callback_data="sherlock")],
              [InlineKeyboardButton("🎬 Tyler", callback_data="tyler"),
               InlineKeyboardButton("👨‍💻 Dad", callback_data="dad")],
              [InlineKeyboardButton("🤖 Standard",callback_data="standard"),
               InlineKeyboardButton("✨ Custom", callback_data="custom_input")],
              [InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.edit_message_text("🎭 <b>Choose Persona:</b>", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
        return

    if data == "custom_input":
        _set_nav_prev(context, "settings")
        PENDING_CUSTOM_INPUT[uid] = True
        kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.edit_message_text("✨ <b>Type custom persona name:</b>\nExample: Batman, Superman, etc.", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
        return

    if data == "set_categories":
        _set_nav_prev(context, "settings")
        s = get_user_settings(uid)
        cats = s.get("categories", DEFAULT_CATEGORIES)
        buttons = []
        for cat in cats:
            buttons.append([InlineKeyboardButton(f"✅ {cat}", callback_data=f"scat_{cat}")])
        buttons.append([InlineKeyboardButton("➕ Add Custom", callback_data="scat_add"),
                        InlineKeyboardButton("⬅️ Back", callback_data="go_back")])
        await query.edit_message_text(
            f"📂 <b>Categories:</b>\n\nClick to toggle or add custom:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML
        )
        return

    if data.startswith("scat_"):
        if data == "scat_add":
            context.user_data["awaiting"] = "new_category"
            kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
            await query.edit_message_text("📝 <b>Type new category name:</b>\n\nExample: Utilities", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
            return
        return

    # Quick expense from start button
    if query.data == "qexp_quick":
        uid = query.from_user.id
        _set_nav_prev(context, "dashboard")
        s = get_user_settings(uid)
        cats = s.get("categories", DEFAULT_CATEGORIES)
        buttons = []
        for i, cat in enumerate(cats):
            if i % 2 == 0:
                buttons.append([])
            buttons[-1].append(InlineKeyboardButton(f"💰 {cat}", callback_data=f"qexp_cat_{cat}"))
        buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="go_back")])
        await query.edit_message_text(
            f"💰 <b>Quick Expense</b>\n\nPick category, then type amount:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML
        )
        return

    # Command buttons from start
    if query.data == "cmd_report":
        await query.answer()
        uid = query.from_user.id
        _set_nav_prev(context, "dashboard")
        s = get_user_settings(uid)
        agent = create_agent(uid, s["persona"])
        insights = agent.get_actionable_insights()
        spent = get_period_total(uid)
        msg = (f"🤖 <b>AI Report ({_period_label(s['tracking_period'])}):</b>\n\n"
               f"Spent: ₹{int(spent):,} / ₹{int(s['budget']):,}\n\n")
        if insights:
            msg += "<b>Actions:</b>\n"
            for ins in insights: 
                msg += f"\n{ins['message']}"
        else:
            msg += "✅ No critical actions. Keep it up!"
        kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
        return

    if query.data == "cmd_insights":
        await query.answer()
        uid = query.from_user.id
        _set_nav_prev(context, "dashboard")
        s = get_user_settings(uid)
        
        # Get spending by category
        all_expenses = get_recent_manual_expenses(uid)
        category_totals = {}
        for exp in all_expenses:
            cat = exp.get("category", "Other")
            amt = exp.get("amount", 0)
            category_totals[cat] = category_totals.get(cat, 0) + amt
        
        spent = get_period_total(uid)
        msg = f"📈 <b>Spending Breakdown ({_period_label(s['tracking_period'])}):</b>\n\n"
        msg += f"Total Spent: <b>₹{int(spent):,}</b> / ₹{int(s['budget']):,}\n\n"
        
        if category_totals:
            msg += "<b>By Category:</b>\n"
            sorted_cats = sorted(category_totals.items(), key=lambda x: x[1], reverse=True)
            for cat, amt in sorted_cats:
                pct = (amt / spent * 100) if spent > 0 else 0
                msg += f"• {cat}: ₹{int(amt):,} ({int(pct)}%)\n"
        else:
            msg += "✅ No expenses yet. Start logging!"
        
        kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
        return

    if query.data == "cmd_mysubs":
        await query.answer()
        uid = query.from_user.id
        _set_nav_prev(context, "dashboard")
        subs = get_active_subscriptions(uid)
        if not subs:
            kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
            await query.message.reply_text("📭 No subscriptions tracked yet.\n\nUse <code>/sub 99 netflix</code>", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
            return
        msg = "<b>📱 Your Subscriptions:</b>\n\n"
        total = 0
        for s in subs:
            msg += f"• <b>{s['name']}</b>: ₹{int(s['amount']):,}\n"
            total += s['amount']
        msg += f"\n<b>Total:</b> ₹{int(total):,}/month"
        kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
        return

    if query.data == "cmd_settings":
        await query.answer()
        uid = query.from_user.id
        _set_nav_prev(context, "dashboard")
        s = get_user_settings(uid)
        kb = [[InlineKeyboardButton("💰 Budget",  callback_data="set_budget"),
               InlineKeyboardButton("📅 Period",  callback_data="set_period")],
              [InlineKeyboardButton("🎭 Persona", callback_data="set_persona"),
               InlineKeyboardButton("📂 Categories", callback_data="set_categories")],
              [InlineKeyboardButton("🔄 Reset", callback_data="set_redo"),
               InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
        await query.edit_message_text(
            f"⚙️ <b>Settings</b>\n\n"
            f"Budget: ₹{int(s['budget']):,}\n"
            f"Period: {s['tracking_period'].title()}\n"
            f"Persona: {s['persona'].title()}",
            reply_markup=InlineKeyboardMarkup(kb),
            parse_mode=ParseMode.HTML
        )
        return

    if query.data == "cmd_gmail":
        await query.answer()
        uid = query.from_user.id
        _set_nav_prev(context, "dashboard")
        s = get_user_settings(uid)
        await context.bot.send_message(chat_id=uid, text=f"📧 <b>Fetching Gmail receipts...</b>", parse_mode=ParseMode.HTML)
        try:
            service = get_gmail_service(str(uid))
            gmail_data = fetch_recent_receipts(service, str(uid))
            manual_data = get_recent_manual_expenses(str(uid))
            for r in gmail_data:
                if "Category:" not in r["item"]:
                    cat, _ = predict_category(r["item"])
                    r["item"] = f"{cat} - {r['item']}"
            all_data = gmail_data + manual_data
            if not all_data:
                kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
                await context.bot.send_message(chat_id=uid, text="✅ No transactions found. Clean! 💰", reply_markup=InlineKeyboardMarkup(kb))
                return
            dk = "APPROVE" if (s["budget"] - get_period_total(uid)) > 0 else "BLOCK"
            roast = get_financial_roast(receipts_data=all_data, persona_key=s["persona"], user_id=uid,
                                        monthly_budget=s["budget"], days_elapsed=_days_elapsed(s["tracking_period"]),
                                        decision=dk, amount=get_period_total(uid), category="Overall", merchant="Monthly")
            msg = f"🔥 <b>GMAIL SCAN ({s['persona'].upper()}):</b>\n\n{roast}"
            kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
            await _send_html(context.bot, uid, msg, buttons=kb)
        except Exception as e:
            logger.error(f"Gmail: {e}")
            kb = [[InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
            await _send_html(context.bot, uid, "⚠️ Gmail failed. Try /scan instead.", buttons=kb)
        return

    if query.data == "cmd_home":
        await query.answer()
        uid = query.from_user.id
        await start(update, context)
        return

    if query.data == "go_back":
        await query.answer()
        uid = query.from_user.id
        prev_page = _get_nav_prev(context)
        
        if prev_page == "dashboard":
            await start(update, context)
        elif prev_page == "settings":
            s = get_user_settings(uid)
            kb = [[InlineKeyboardButton("💰 Budget",  callback_data="set_budget"),
                   InlineKeyboardButton("📅 Period",  callback_data="set_period")],
                  [InlineKeyboardButton("🎭 Persona", callback_data="set_persona"),
                   InlineKeyboardButton("📂 Categories", callback_data="set_categories")],
                  [InlineKeyboardButton("🔄 Reset", callback_data="set_redo"),
                   InlineKeyboardButton("⬅️ Back", callback_data="go_back")]]
            await query.edit_message_text(
                f"⚙️ <b>Settings</b>\n\n"
                f"Budget: ₹{int(s['budget']):,}\n"
                f"Period: {s['tracking_period'].title()}\n"
                f"Persona: {s['persona'].title()}",
                reply_markup=InlineKeyboardMarkup(kb),
                parse_mode=ParseMode.HTML
            )
        return

    valid = ["ramsay","mom","billionaire","villain","tyler","gamer","sherlock","dad","standard"]
    if data in valid:
        set_user_persona(uid, data)
        PENDING_CUSTOM_INPUT.pop(uid, None)
        _invalidate_cache(context)
        await query.edit_message_text(f"✅ <b>Persona:</b> {data.title()} activated!", parse_mode=ParseMode.HTML)
        return

async def handle_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid  = update.effective_chat.id
    text = update.message.text.strip()

    # quick expense amount input
    if uid in QUICK_EXPENSE and QUICK_EXPENSE[uid].get("stage") == "amount":
        try:
            amount = float(text.replace(",", "").replace("₹", "").strip())
            category = QUICK_EXPENSE[uid]["category"]
            await _process_expense_with_analysis(uid, amount, category, context)
        except ValueError:
            await context.bot.send_message(chat_id=uid, text="❌ Enter a valid number.")
        finally:
            QUICK_EXPENSE.pop(uid, None)
        return

    # onboarding intercept
    if await handle_onboarding_input(update, context):
        return

    # new user → start onboarding
    if not is_onboarded(uid):
        start_onboarding(context)
        await send_step_period(uid, context.bot)
        return

    # awaiting settings input
    awaiting = context.user_data.get("awaiting")
    if awaiting == "new_budget":
        try:
            budget = float(text.replace(",","").replace("₹","").strip())
            save_user_settings(uid, budget=budget)
            _invalidate_cache(context)
            context.user_data["awaiting"] = None
            await context.bot.send_message(chat_id=uid,
                text=f"✅ Budget updated: <b>₹{int(budget):,}</b>", parse_mode=ParseMode.HTML)
        except ValueError:
            await context.bot.send_message(chat_id=uid, text="❌ Enter a valid number.")
        return

    # custom persona
    if PENDING_CUSTOM_INPUT.get(uid):
        persona = text[:50].strip()
        set_user_persona(uid, persona)
        _invalidate_cache(context)
        del PENDING_CUSTOM_INPUT[uid]
        await context.bot.send_message(chat_id=uid,
            text=f"🎭 <b>Persona:</b> '{persona}' activated!", parse_mode=ParseMode.HTML)
        return

    # new category
    if awaiting == "new_category":
        cat = text.strip()[:30]
        s = get_user_settings(uid)
        cats = s.get("categories", DEFAULT_CATEGORIES)
        if cat not in cats:
            cats.append(cat)
            save_user_settings(uid, categories=cats)
            _invalidate_cache(context)
            context.user_data["awaiting"] = None
            await context.bot.send_message(chat_id=uid,
                text=f"✅ <b>Category added:</b> {cat}", parse_mode=ParseMode.HTML)
        else:
            await context.bot.send_message(chat_id=uid, text="⚠️ Category already exists.")
        return

    s      = get_user_settings(uid)
    budget = s["budget"]
    period = s["tracking_period"]
    persona= s["persona"]

    try:
        # SMS detect
        if any(w in text.lower() for w in ["debited","credited","sent","paid"]):
            m = re.search(r'(?:Rs\.?|INR|₹)\s?(\d+(?:,\d+)*(?:\.\d{2})?)', text, re.IGNORECASE)
            if m:
                amount = float(m.group(1).replace(",",""))
                cat, _ = predict_category(text)
                log_manual_expense(uid, f"{cat} (SMS): {text[:25]}...", amount)
                await context.bot.send_message(chat_id=uid,
                    text=f"📩 <b>SMS Caught:</b> ₹{int(amount):,} logged as {cat} ✅",
                    parse_mode=ParseMode.HTML)
                return

        # Natural language
        money_pattern = (
            r'(?:Rs\.?|INR|₹)\s?(\d+(?:,\d+)*(?:\.\d{2})?)'
            r'|(?:\bspent\b|\bpaid\b)\s+(\d+(?:,\d+)*(?:\.\d{2})?)'
            r'|(\d+(?:,\d+)*(?:\.\d{2})?)\s+(?:on|for)'
            r'|^(\d+(?:,\d+)*(?:\.\d{2})?)\s+\w+'
        )
        m = re.search(money_pattern, text, re.IGNORECASE)
        if m:
            raw = next((g for g in m.groups() if g), None)
            if raw:
                amount = float(raw.replace(",",""))
                if amount <= 0 or amount > 999_999:
                    await context.bot.send_message(chat_id=uid, text="❌ Invalid amount.")
                    return
                cat, conf = predict_category(text)
                log_manual_expense(uid, f"{cat}: {text[:30]}", amount)
                spent = get_period_total(uid)
                rem   = budget - spent
                cat_s = get_category_total(uid, cat)
                pct   = spent / budget if budget > 0 else 0
                dk    = "BLOCK" if rem < 0 else "WARN" if pct > 0.85 else "APPROVE"
                roast = get_financial_roast(
                    receipts_data=[{"item": text[:30], "amount": amount}],
                    persona_key=persona, user_id=uid,
                    monthly_budget=budget, days_elapsed=_days_elapsed(period),
                    decision=dk, amount=amount, category=cat, merchant=text[:20]
                )
                ci = "✅" if conf >= 0.7 else "⚠️" if conf >= 0.3 else "❓"
                await context.bot.send_message(chat_id=uid,
                    text=(f"💸 <b>Logged:</b> ₹{int(amount):,} ({cat}) {ci}\n"
                          f"<i>{roast}</i>\n\n"
                          f"━━━━━━━━━━━━━━━━━━\n"
                          f"📊 {_period_label(period)}: ₹{int(spent):,} / ₹{int(budget):,}\n"
                          f"📉 Left: ₹{int(rem):,}  [{_bar(spent,budget)}]\n"
                          f"<i>₹{int(cat_s):,} on {cat} this {period}</i>"
                          + ("\n\n🚨 <b>OVER BUDGET!</b>" if rem < 0 else
                             "\n\n⚠️ <b>TIGHT!</b>" if rem < budget*0.15 else "")),
                    parse_mode=ParseMode.HTML)
                return

    except Exception as e:
        logger.error(f"handle_input {uid}: {e}")
        await context.bot.send_message(chat_id=uid, text="⚠️ Something went wrong. Try again.")
        return

    # financial text queries
    if any(k in text.lower() for k in ["how much","total","budget left","spent this"]):
        spent = get_period_total(uid)
        rem   = budget - spent
        await context.bot.send_message(chat_id=uid,
            text=(f"💰 <b>{_period_label(period)}</b>\n"
                  f"📊 ₹{int(spent):,} / ₹{int(budget):,}  [{_bar(spent,budget)}]\n"
                  f"📉 Left: ₹{int(rem):,}"),
            parse_mode=ParseMode.HTML)
        return

    await context.bot.send_message(chat_id=uid,
        text="🤔 Try:\n• <code>200 chai</code>\n• <code>/scan</code>\n• <code>/mode ramsay</code>",
        parse_mode=ParseMode.HTML)

async def manual_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    s   = get_user_settings(uid)
    await context.bot.send_message(chat_id=uid, text=f"🎨 <b>Analyzing ({s['persona'].upper()})...</b>", parse_mode=ParseMode.HTML)
    try:
        service     = get_gmail_service(str(uid))
        gmail_data  = fetch_recent_receipts(service, str(uid))
        manual_data = get_recent_manual_expenses(str(uid))
        for r in gmail_data:
            if "Category:" not in r["item"]:
                cat, _ = predict_category(r["item"])
                r["item"] = f"{cat} - {r['item']}"
        all_data = gmail_data + manual_data
        if not all_data:
            await context.bot.send_message(chat_id=uid, text="✅ No transactions found. Clean! 💰")
            return
        spent = get_period_total(uid)
        rem   = s["budget"] - spent
        chart = None
        try: chart = generate_spending_pie_chart(all_data, persona=s["persona"])
        except Exception as e: logger.warning(f"Chart: {e}")
        dk    = "APPROVE" if rem > s["budget"]*0.15 else "WARN" if rem > 0 else "BLOCK"
        roast = get_financial_roast(receipts_data=all_data, persona_key=s["persona"], user_id=uid,
                                    monthly_budget=s["budget"], days_elapsed=_days_elapsed(s["tracking_period"]),
                                    decision=dk, amount=spent, category="Overall", merchant="Monthly Spending")
        cap = f"🔥 <b>ANALYSIS ({s['persona'].upper()}):</b>\n\n{roast}"
        if chart:
            try: await context.bot.send_photo(chat_id=uid, photo=chart, caption=cap, parse_mode=ParseMode.HTML)
            except: await context.bot.send_message(chat_id=uid, text=cap, parse_mode=ParseMode.HTML)
        else:
            await context.bot.send_message(chat_id=uid, text=cap, parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.error(f"Scan: {e}")
        await context.bot.send_message(chat_id=uid, text="⚠️ Analysis failed. Try /exp first.")

async def predict_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    s   = get_user_settings(uid)
    agent = create_agent(uid, s["persona"])
    status, days_left, detail = agent.predict_budget_breach()
    spent = get_period_total(uid)
    emoji = {"SAFE":"🟢","WARNING":"🟡","CRITICAL":"🔴"}.get(status,"📊")
    await context.bot.send_message(chat_id=uid,
        text=(f"📊 <b>Forecast ({s['tracking_period'].capitalize()})</b>\n\n"
              f"Spent: ₹{int(spent):,} / ₹{int(s['budget']):,}\n"
              f"Days left: {days_left} | {emoji} <b>{status}</b>\n\n{detail}\n\n"
              + ("🔴 <b>Stop spending now.</b>" if status=="CRITICAL"
                 else "🟡 <b>Reduce by 40%.</b>" if status=="WARNING"
                 else "🟢 <b>On track. Keep it up.</b>")),
        parse_mode=ParseMode.HTML)

async def plan_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    s   = get_user_settings(uid)
    agent = create_agent(uid, s["persona"])
    plan  = agent.create_savings_plan()
    await context.bot.send_message(chat_id=uid, text=f"💡 <b>AI Savings Plan:</b>\n\n{plan}", parse_mode=ParseMode.HTML)

async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    s   = get_user_settings(uid)
    agent    = create_agent(uid, s["persona"])
    insights = agent.get_actionable_insights()
    spent    = get_period_total(uid)
    msg = (f"🤖 <b>AI Report ({_period_label(s['tracking_period'])}):</b>\n\n"
           f"Spent: ₹{int(spent):,} / ₹{int(s['budget']):,}\n\n")
    if insights:
        msg += "<b>Actions:</b>\n"
        for ins in insights: msg += f"\n{ins['message']}"
    else:
        msg += "✅ No critical actions. Keep it up!"
    await context.bot.send_message(chat_id=uid, text=msg, parse_mode=ParseMode.HTML)

async def insights_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _guard(update, context): return
    uid = update.effective_chat.id
    s   = get_user_settings(uid)
    agent    = create_agent(uid, s["persona"])
    insights = agent.get_actionable_insights()
    if not insights:
        await context.bot.send_message(chat_id=uid, text="✅ No insights right now. You're good!")
        return
    msg = "<b>🎯 AI Insights:</b>\n"
    for i, ins in enumerate(insights, 1): msg += f"\n{i}. {ins['message']}"
    await context.bot.send_message(chat_id=uid, text=msg, parse_mode=ParseMode.HTML)


# ── background loops ──────────────────────────────────────────────────────────

async def start_agent_loops(application):
    for chat_id in get_all_active_users():
        try:
            agent = create_agent(chat_id)
            asyncio.create_task(agent.run_background_loop(application.bot, interval_seconds=3600))
        except Exception as e:
            logger.error(f"Agent loop {chat_id}: {e}")

async def subscription_alert_loop(bot):
    logger.info("📱 Subscription alert loop started")
    while True:
        try:
            now_ist = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
            target  = now_ist.replace(hour=10, minute=0, second=0, microsecond=0)
            if now_ist >= target: target += datetime.timedelta(days=1)
            await asyncio.sleep((target - now_ist).total_seconds())
            for uid in get_all_active_users():
                try:
                    due = get_subscriptions_due_soon(uid, days_ahead=5)
                    if not due: continue
                    lines = []
                    for s in due:
                        nb_dt = datetime.datetime.strptime(s["next_billing"], "%Y-%m-%d").date()
                        dl    = (nb_dt - datetime.date.today()).days
                        lines.append(f"• <b>{s['name']}</b> ₹{int(s['amount']):,} — renews in <b>{dl}d</b>")
                    await bot.send_message(chat_id=uid,
                        text=("⏰ <b>Subscription Renewals Coming!</b>\n\n"
                              + "\n".join(lines)
                              + "\n\nUse /mysubs or /cancel to manage."),
                        parse_mode=ParseMode.HTML)
                except Exception as e:
                    logger.error(f"Sub alert {uid}: {e}")
        except Exception as e:
            logger.error(f"Sub alert loop: {e}")
            await asyncio.sleep(3600)


# ── main ──────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    application = ApplicationBuilder().token(TELEGRAM_TOKEN).build()

    async def error_handler(update, context):
        logger.error("Update error:", exc_info=context.error)
    application.add_error_handler(error_handler)

    application.add_handler(CommandHandler('start',    start))
    application.add_handler(CommandHandler('help',     help_command))
    application.add_handler(CommandHandler('settings', settings_command))
    application.add_handler(CommandHandler('gmail',    fetch_gmail_command))
    application.add_handler(CommandHandler('scan',     manual_scan))
    application.add_handler(CommandHandler('mode',     switch_mode_command))
    application.add_handler(CommandHandler('persona',  persona_command))
    application.add_handler(CommandHandler('predict',  predict_command))
    application.add_handler(CommandHandler('plan',     plan_command))
    application.add_handler(CommandHandler('report',   report_command))
    application.add_handler(CommandHandler('insights', insights_command))
    application.add_handler(CommandHandler('cancel',   cancel_command))
    application.add_handler(CommandHandler('sms',      sms_handler))
    application.add_handler(CommandHandler('exp',      expense_command))
    application.add_handler(CommandHandler('sub',      subscription_command))
    application.add_handler(CommandHandler('mysubs',   mysubs_command))
    application.add_handler(CommandHandler('today',    report_today_command))
    application.add_handler(CallbackQueryHandler(button_click))
    application.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_input))

    async def on_startup(app):
        await start_agent_loops(app)
        # await start_retention_loops(app)  # TODO: Implement retention loops
        asyncio.create_task(subscription_alert_loop(app.bot))

    application.post_init = on_startup

    print("[BOT] FinFlow - per-user settings, onboarding, subscription tracking active")
    print("[BOT] Press Ctrl+C to stop.")

    try:
        application.run_polling(allowed_updates=["message", "callback_query"])
    except KeyboardInterrupt:
        print("\n[BOT] Stopped.")
    except Exception as e:
        logger.error(f"Bot error: {e}")