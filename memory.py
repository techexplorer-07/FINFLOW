import sqlite3
import datetime
import json

DB_NAME = "agent_memory.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS manual_expenses
                 (chat_id TEXT, item_name TEXT, amount REAL, date_logged DATE)''')
    c.execute('''CREATE TABLE IF NOT EXISTS seen_bills
                 (chat_id TEXT, item_name TEXT, amount REAL, date_text TEXT, first_seen DATE,
                  UNIQUE(chat_id, item_name, date_text))''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_auth
                 (chat_id TEXT PRIMARY KEY, token_json TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS agent_decisions
                 (chat_id TEXT, decision TEXT, reason TEXT, amount REAL, category TEXT, timestamp TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_learning
                 (chat_id TEXT PRIMARY KEY, learning_data TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_settings (
                    chat_id         TEXT PRIMARY KEY,
                    persona         TEXT    DEFAULT "standard",
                    budget          REAL    DEFAULT 30000,
                    tracking_period TEXT    DEFAULT "monthly",
                    income          REAL    DEFAULT 0,
                    categories      TEXT    DEFAULT "[]",
                    onboarded       INTEGER DEFAULT 0
                 )''')
    c.execute('''CREATE TABLE IF NOT EXISTS subscriptions (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id         TEXT,
                    name            TEXT,
                    amount          REAL,
                    billing_cycle   TEXT    DEFAULT "monthly",
                    next_billing    DATE,
                    source          TEXT    DEFAULT "manual",
                    active          INTEGER DEFAULT 1,
                    UNIQUE(chat_id, name)
                 )''')
    conn.commit()
    conn.close()

def _ensure_user(c, chat_id):
    c.execute("INSERT OR IGNORE INTO user_settings (chat_id) VALUES (?)", (str(chat_id),))

def get_user_settings(chat_id) -> dict:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    _ensure_user(c, chat_id)
    conn.commit()
    c.execute("SELECT persona, budget, tracking_period, income, categories, onboarded FROM user_settings WHERE chat_id=?", (str(chat_id),))
    row = c.fetchone()
    conn.close()
    if row:
        return {"persona": row[0] or "standard", "budget": float(row[1] or 30000),
                "tracking_period": row[2] or "monthly", "income": float(row[3] or 0),
                "categories": json.loads(row[4] or "[]"), "onboarded": bool(row[5])}
    return {"persona": "standard", "budget": 30000, "tracking_period": "monthly", "income": 0, "categories": [], "onboarded": False}

def save_user_settings(chat_id, **kwargs):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    _ensure_user(c, chat_id)
    for key, value in kwargs.items():
        if key == "categories" and isinstance(value, list):
            value = json.dumps(value)
        c.execute(f"UPDATE user_settings SET {key}=? WHERE chat_id=?", (value, str(chat_id)))
    conn.commit()
    conn.close()

def is_onboarded(chat_id) -> bool:
    return get_user_settings(chat_id)["onboarded"]

def get_user_persona(chat_id) -> str:
    return get_user_settings(chat_id)["persona"]

def set_user_persona(chat_id, persona: str):
    save_user_settings(chat_id, persona=persona)

def get_user_budget(chat_id) -> float:
    return get_user_settings(chat_id)["budget"]

def get_tracking_period(chat_id) -> str:
    return get_user_settings(chat_id)["tracking_period"]

def log_manual_expense(chat_id, item: str, amount: float):
    if amount <= 0 or amount > 9_999_999:
        raise ValueError(f"Invalid amount: {amount}")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    today = datetime.date.today().strftime("%Y-%m-%d")
    c.execute("INSERT INTO manual_expenses (chat_id, item_name, amount, date_logged) VALUES (?,?,?,?)",
              (str(chat_id), str(item), float(amount), today))
    conn.commit()
    conn.close()
    return today

def get_recent_manual_expenses(chat_id, days=30):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    limit = (datetime.date.today() - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    c.execute("SELECT item_name, amount, date_logged FROM manual_expenses WHERE chat_id=? AND date_logged >= ?", (str(chat_id), limit))
    rows = c.fetchall()
    conn.close()
    return [{"item": r[0], "amount": r[1], "expire_date": r[2], "type": "MANUAL"} for r in rows]

def get_period_total(chat_id) -> float:
    period = get_tracking_period(chat_id)
    today  = datetime.date.today()
    if period == "daily":
        start = end = today.strftime("%Y-%m-%d")
    elif period == "weekly":
        start = (today - datetime.timedelta(days=today.weekday())).strftime("%Y-%m-%d")
        end   = today.strftime("%Y-%m-%d")
    else:
        start = today.strftime("%Y-%m-01")
        end   = today.strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COALESCE(SUM(amount),0) FROM manual_expenses WHERE chat_id=? AND date_logged BETWEEN ? AND ?", (str(chat_id), start, end))
    result = c.fetchone()[0]
    conn.close()
    return float(result)

def get_monthly_total(chat_id) -> float:
    return get_period_total(chat_id)

def get_category_total(chat_id, category: str) -> float:
    period = get_tracking_period(chat_id)
    today  = datetime.date.today()
    if period == "daily":
        start = today.strftime("%Y-%m-%d")
    elif period == "weekly":
        start = (today - datetime.timedelta(days=today.weekday())).strftime("%Y-%m-%d")
    else:
        start = today.strftime("%Y-%m-01")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COALESCE(SUM(amount),0) FROM manual_expenses WHERE chat_id=? AND item_name LIKE ? AND date_logged >= ?", (str(chat_id), f"{category}:%", start))
    result = c.fetchone()[0]
    conn.close()
    return float(result)

def get_today_total(chat_id) -> float:
    today = datetime.date.today().strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COALESCE(SUM(amount),0) FROM manual_expenses WHERE chat_id=? AND date_logged=?", (str(chat_id), today))
    result = c.fetchone()[0]
    conn.close()
    return float(result)

def get_yesterday_total(chat_id) -> float:
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COALESCE(SUM(amount),0) FROM manual_expenses WHERE chat_id=? AND date_logged=?", (str(chat_id), yesterday))
    result = c.fetchone()[0]
    conn.close()
    return float(result)

def days_since_last_log(chat_id) -> int:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT date_logged FROM manual_expenses WHERE chat_id=? ORDER BY date_logged DESC LIMIT 1", (str(chat_id),))
    row = c.fetchone()
    conn.close()
    if not row:
        return 999
    last = datetime.datetime.strptime(row[0], "%Y-%m-%d").date()
    return (datetime.date.today() - last).days

def upsert_subscription(chat_id, name, amount, billing_cycle="monthly", next_billing=None, source="manual"):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    nb = next_billing.strftime("%Y-%m-%d") if next_billing else None
    c.execute("""INSERT INTO subscriptions (chat_id, name, amount, billing_cycle, next_billing, source, active)
                 VALUES (?,?,?,?,?,?,1)
                 ON CONFLICT(chat_id, name) DO UPDATE SET
                     amount=excluded.amount, billing_cycle=excluded.billing_cycle,
                     next_billing=excluded.next_billing, source=excluded.source, active=1""",
              (str(chat_id), name, amount, billing_cycle, nb, source))
    conn.commit()
    conn.close()

def get_active_subscriptions(chat_id) -> list:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT name, amount, billing_cycle, next_billing FROM subscriptions WHERE chat_id=? AND active=1 ORDER BY next_billing ASC", (str(chat_id),))
    rows = c.fetchall()
    conn.close()
    return [{"name": r[0], "amount": r[1], "cycle": r[2], "next_billing": r[3]} for r in rows]

def get_subscriptions_due_soon(chat_id, days_ahead=5) -> list:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    today  = datetime.date.today().strftime("%Y-%m-%d")
    future = (datetime.date.today() + datetime.timedelta(days=days_ahead)).strftime("%Y-%m-%d")
    c.execute("SELECT name, amount, billing_cycle, next_billing FROM subscriptions WHERE chat_id=? AND active=1 AND next_billing BETWEEN ? AND ?", (str(chat_id), today, future))
    rows = c.fetchall()
    conn.close()
    return [{"name": r[0], "amount": r[1], "cycle": r[2], "next_billing": r[3]} for r in rows]

def deactivate_subscription(chat_id, name: str):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE subscriptions SET active=0 WHERE chat_id=? AND LOWER(name)=LOWER(?)", (str(chat_id), name))
    conn.commit()
    conn.close()

def is_new_threat(chat_id, item, amount, date_text) -> bool:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT * FROM seen_bills WHERE chat_id=? AND item_name=? AND date_text=?", (str(chat_id), item, date_text))
    if c.fetchone() is None:
        c.execute("INSERT INTO seen_bills VALUES (?,?,?,?,?)", (str(chat_id), item, amount, date_text, datetime.date.today()))
        conn.commit()
        conn.close()
        return True
    conn.close()
    return False

def register_user_token(chat_id, token_json: str):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO user_auth (chat_id, token_json) VALUES (?,?)", (str(chat_id), token_json))
    conn.commit()
    conn.close()

def get_user_learning_profile(chat_id):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT learning_data FROM user_learning WHERE chat_id=?", (str(chat_id),))
    row = c.fetchone()
    conn.close()
    return json.loads(row[0]) if row else None

def save_user_learning_profile(chat_id, data: dict):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO user_learning (chat_id, learning_data) VALUES (?,?)", (str(chat_id), json.dumps(data)))
    conn.commit()
    conn.close()

def log_agent_decision(chat_id, decision, amount, category, timestamp):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("INSERT INTO agent_decisions (chat_id, decision, amount, category, timestamp) VALUES (?,?,?,?,?)", (str(chat_id), decision, amount, category, timestamp))
    conn.commit()
    conn.close()

def get_all_active_users() -> list:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT DISTINCT chat_id FROM manual_expenses")
    rows = c.fetchall()
    conn.close()
    return [r[0] for r in rows] if rows else []