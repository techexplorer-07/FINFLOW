"""
AUTONOMOUS FINANCIAL AI AGENT
- Real-time expense analysis
- Autonomous decision making (APPROVE/WARN/BLOCK)
- Budget predictions
- Adaptive learning
- Proactive recommendations
- Subscription management
"""

import asyncio
import datetime
import logging
import re
import sqlite3
from ingest_gmail import fetch_recent_receipts, get_gmail_service
from memory import (
    get_monthly_total, get_recent_manual_expenses, 
    get_user_learning_profile,
    save_user_learning_profile
)
from ml_engine import predict_category
from roast import get_financial_roast

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

MONTHLY_BUDGET = 30000
DB_NAME = "agent_memory.db"

class FinancialAIAgent:
    """
    AUTONOMOUS AGENT - NOT A LOGBOOK
    
    Makes real decisions:
    - APPROVE: Transaction safe, add to budget
    - WARN: Caution zone, alert user
    - BLOCK: Too risky, recommend alternatives
    - EDUCATE: Teach better spending habits
    """
    
    def __init__(self, chat_id, user_persona="standard"):
        self.chat_id = chat_id
        self.persona = user_persona
        self.learning_profile = get_user_learning_profile(chat_id) or {
            "total_expenses": 0,
            "overspend_count": 0,
            "best_warning_type": "sarcasm",  # Learns what resonates
            "subscriptions_tracked": [],
            "spending_patterns": {},
            "blocked_count": 0,
            "learned_preferences": {},
            "responded_to_warnings": []
        }
        self.decisions_log = []
        self._ensure_db_tables()
    
    def _ensure_db_tables(self):
        """Create necessary database tables if they don't exist"""
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            
            # Table for unified transaction store
            c.execute('''CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT,
                source TEXT,
                amount REAL,
                merchant TEXT,
                category TEXT,
                timestamp TEXT,
                decision TEXT,
                raw_text TEXT
            )''')
            
            # Table for agent decisions
            c.execute('''CREATE TABLE IF NOT EXISTS agent_decisions (
                chat_id TEXT,
                decision TEXT,
                reason TEXT,
                amount REAL,
                timestamp TEXT,
                confidence REAL
            )''')
            
            # Keep existing manual_expenses table
            c.execute('''CREATE TABLE IF NOT EXISTS manual_expenses (
                chat_id TEXT,
                item_name TEXT,
                amount REAL,
                date_logged TEXT
            )''')
            
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Database initialization error: {e}")
    
    # ============= TIER 1: REAL-TIME DECISION ENGINE =============
    
    def analyze_expense(self, amount: float, category: str, merchant: str) -> dict:
        """
        AI makes autonomous decisions about expenses.
        Not just logging - actually deciding if it should happen.
        
        Returns:
        {
            "decision": "APPROVE|WARN|BLOCK|EDUCATE",
            "reason": "explanation",
            "action": "what to do next",
            "confidence": 0.0-1.0
        }
        """
        current_month = get_monthly_total(self.chat_id)
        remaining = MONTHLY_BUDGET - current_month
        category_total = self._get_category_total(category)
        
        decision = {
            "decision": "APPROVE",
            "reason": "",
            "action": "",
            "confidence": 0.95,
            "amount": amount,
            "category": category,
            "merchant": merchant
        }
        
        # === RULE 1: Budget Overspend Detection ===
        if current_month + amount > MONTHLY_BUDGET:
            decision["decision"] = "WARN"
            decision["reason"] = f"⚠️ This will push you over budget (₹{remaining} left)"
            decision["action"] = "Alert user, ask for confirmation"
            decision["confidence"] = 0.9
            
            # If SEVERELY over, escalate to BLOCK
            if current_month + amount > MONTHLY_BUDGET * 1.2:  # 20% over
                decision["decision"] = "BLOCK"
                decision["reason"] = f"🔴 HARD STOP: Will exceed budget by ₹{(current_month + amount - MONTHLY_BUDGET):.0f}"
                decision["action"] = "Block transaction, suggest alternatives"
                decision["confidence"] = 0.95
        
        # === RULE 2: Category Limits ===
        category_limits = {
            "Food": 8000,
            "Transport": 3000,
            "Shopping": 5000,
            "Subscription": 2000
        }
        
        if category in category_limits:
            limit = category_limits[category]
            if category_total + amount > limit:
                decision["decision"] = "WARN"
                decision["reason"] = f"⚠️ {category} limit exceeded (₹{int(category_total)}/₹{limit} spent)"
                decision["action"] = "Alert: Category budget exhausted"
                decision["confidence"] = 0.85
        
        # === RULE 3: High Transaction Alert ===
        if amount > 2000:
            decision["decision"] = "WARN"
            decision["reason"] = f"🔥 Large transaction: ₹{int(amount)}"
            decision["action"] = "Require manual confirmation"
            decision["confidence"] = 0.8
        
        # === RULE 4: Subscription Detection ===
        if "subscription" in merchant.lower() or category == "Subscription":
            decision["decision"] = "EDUCATE"
            decision["reason"] = f"📺 New subscription? {merchant}"
            decision["action"] = "Track renewal date, offer cancel options later"
            decision["confidence"] = 0.9
            self.learning_profile["subscriptions_tracked"].append({
                "merchant": merchant,
                "amount": amount,
                "date": datetime.date.today().isoformat()
            })
        
        # === RULE 5: Junk Spending Detection ===
        junk_keywords = ["junk food", "fast food", "energy drink", "soda", "alcohol", "cigarette"]
        if any(keyword in merchant.lower() for keyword in junk_keywords):
            decision["decision"] = "EDUCATE"
            decision["reason"] = f"🍔 Junk food alert: {merchant}"
            decision["action"] = "Health warning + savings opportunity"
            decision["confidence"] = 0.85
        
        # === RULE 6: Duplicate Detection (Within 1 hour) ===
        recent_same = self._detect_duplicate(merchant, amount)
        if recent_same:
            decision["decision"] = "BLOCK"
            decision["reason"] = f"🔄 Possible duplicate: {merchant} ₹{amount} logged recently"
            decision["action"] = "Block & ask if duplicate"
            decision["confidence"] = 0.9
        
        # Log this decision
        self.decisions_log.append(decision)
        self._save_decision(decision)
        
        return decision
    
    # ============= TIER 1B: SMS PARSER =============
    
    def parse_sms(self, sms_text: str) -> dict:
        """
        Extract transaction data from Indian bank SMS formats.
        
        Supported formats:
        - "INR X.XX debited"
        - "Rs.X credited"
        - "debited for Rs X"
        - "towards MERCHANT"
        - "to MERCHANT"
        - "at MERCHANT"
        - "ATM withdrawal"
        - "balance: ₹X"
        
        Returns:
        {
            "amount": float,
            "merchant": str,
            "type": "debit|credit",
            "account_last4": str,
            "raw_text": str,
            "decision": "APPROVE|WARN|BLOCK|PENDING"
        }
        """
        result = {
            "amount": 0.0,
            "merchant": "Unknown",
            "type": "debit",
            "account_last4": "",
            "raw_text": sms_text
        }
        
        # Extract amount using multiple regex patterns
        amount_patterns = [
            r'INR\s+([\d,]+\.?\d*)',           # INR 100.50
            r'Rs\.?\s+([\d,]+\.?\d*)',         # Rs.100 or Rs 100
            r'₹\s*([\d,]+\.?\d*)',             # ₹100
            r'balance[:\s]+(₹|Rs\.?|INR)?\s*([\d,]+\.?\d*)',  # balance: ₹100 or Balance Rs.100
            r'debited[:\s]+(₹|Rs\.?|INR)?\s*([\d,]+\.?\d*)',  # debited: 100
            r'credited[:\s]+(₹|Rs\.?|INR)?\s*([\d,]+\.?\d*)', # credited: 100
        ]
        
        for pattern in amount_patterns:
            matches = re.finditer(pattern, sms_text, re.IGNORECASE)
            for match in matches:
                # Handle patterns with or without currency symbol
                if len(match.groups()) > 1:
                    amount_str = match.group(len(match.groups()))
                else:
                    amount_str = match.group(1)
                
                try:
                    amount = float(amount_str.replace(',', '').strip())
                    if amount > 0 and amount < 1_000_000:  # Realistic amount range
                        result["amount"] = amount
                        break
                except (ValueError, AttributeError):
                    continue
            
            if result["amount"] > 0:
                break
        
        # Extract transaction type with better heuristics
        text_lower = sms_text.lower()
        if any(x in text_lower for x in ['credit', 'credited', 'received', 'deposited', 'incoming', 'inward']):
            result["type"] = "credit"
        elif any(x in text_lower for x in ['debit', 'debited', 'withdrawal', 'withdrawn', 'deducted', 'outgoing']):
            result["type"] = "debit"
        else:
            result["type"] = "debit"  # Default to debit for ambiguous SMS
        
        # Extract merchant name with improved patterns
        merchant_patterns = [
            r'towards\s+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|\s+at|\s+ref|\s+Acc|\s+App|$)',  # towards MERCHANT
            r'to\s+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|\s+at|\s+ref|\s+Acc|$)',               # to MERCHANT
            r'at\s+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|\s+ref|\s+Acc|$)',                    # at MERCHANT
            r'for\s+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|\s+at|\s+via|\s+ref|$)',              # for MERCHANT
            r'(?:merchant|store|shop)[:\s]+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|\s+ref|$)',   # merchant: MERCHANT
            r'(?:payment|debit)\s+at\s+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|$)',              # payment at MERCHANT
            r'(?:atm|withdrawal|cash)\s+at\s+([A-Za-z0-9\s&\-\.]+?)(?:\s+on|$)',        # ATM at MERCHANT
        ]
        
        for pattern in merchant_patterns:
            match = re.search(pattern, sms_text, re.IGNORECASE)
            if match:
                merchant = match.group(1).strip()
                if merchant and len(merchant) > 1:
                    result["merchant"] = merchant
                    break
        
        # Handle special cases
        if result["merchant"] == "Unknown":
            # Try to extract from sender email or other patterns
            if "atm" in text_lower or "withdrawal" in text_lower:
                result["merchant"] = "ATM Withdrawal"
            elif "transfer" in text_lower or "sent" in text_lower:
                result["merchant"] = "Money Transfer"
            elif "payment" in text_lower:
                result["merchant"] = "Online Payment"
        
        # Improve account number extraction (also try different patterns)
        acc_patterns = [
            r'(?:Acc\.?|Account|A/C|AC)[:\s]*(\d{4})',     # Acc: 1234 or Account 1234
            r'x{3,}(\d{4})',                                  # xxx1234
            r'XXXX(\d{4})',                                   # XXXX1234
        ]
        
        for pattern in acc_patterns:
            match = re.search(pattern, sms_text, re.IGNORECASE)
            if match:
                result["account_last4"] = match.group(1)
                break
        
        # Auto-analyze this expense (for debits only)
        if result["amount"] > 0 and result["type"] == "debit":
            try:
                category = predict_category(result["merchant"])[0] if result["merchant"] != "Unknown" else "Other"
                decision = self.analyze_expense(result["amount"], category, result["merchant"])
                result["decision"] = decision["decision"]  # Attach AI decision
            except Exception as e:
                logger.warning(f"Could not analyze SMS expense: {e}")
                result["decision"] = "PENDING"
        else:
            result["decision"] = "PENDING"
        
        return result
    
    # ============= TIER 1C: UNIFIED TRANSACTION STORE =============
    
    def add_transaction(self, source: str, amount: float, merchant: str, category: str) -> dict:
        """
        Unified entry point for all transaction sources.
        
        Args:
            source: "SMS", "GMAIL", "MANUAL"
            amount: Transaction amount
            merchant: Merchant/vendor name
            category: Expense category
            
        Returns:
            AI decision dict
        """
        decision = self.analyze_expense(amount, category, merchant)
        
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            c.execute(
                '''INSERT INTO transactions 
                (chat_id, source, amount, merchant, category, timestamp, decision, raw_text)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    str(self.chat_id),
                    source,
                    amount,
                    merchant,
                    category,
                    datetime.datetime.now().isoformat(),
                    decision["decision"],
                    f"{merchant} - {category}"
                )
            )
            conn.commit()
            conn.close()
            
            logger.info(f"✅ Transaction recorded: {source} | {merchant} | ₹{amount} | {decision['decision']}")
        except Exception as e:
            logger.error(f"Failed to record transaction: {e}")
        
        return decision
    
    # ============= TIER 2: AUTONOMOUS ACTIONS =============
    
    def should_block_merchant(self, merchant: str) -> bool:
        """
        AI learns which merchants to avoid based on user behavior.
        If user keeps blocking/regretting purchases from a merchant → Agent blocks proactively.
        """
        if merchant in self.learning_profile["learned_preferences"].get("avoid_merchants", []):
            return True
        return False
    
    def predict_budget_breach(self) -> tuple:
        """
        Autonomous prediction: Will user go over budget?
        Returns: (status, days_until_breach, recommendation)
        """
        current_spent = get_monthly_total(self.chat_id)
        remaining = MONTHLY_BUDGET - current_spent
        
        today = datetime.date.today()
        days_left_in_month = (datetime.date(today.year, today.month, 1) + datetime.timedelta(days=32)).replace(day=1) - today
        days_left = days_left_in_month.days
        
        if days_left <= 0:
            return ("MONTH_ENDED", 0, "Reset for new month")
        
        # Calculate daily burn rate
        daily_rate = current_spent / max(1, (today.day - 1))
        projected_total = daily_rate * today.day + (daily_rate * days_left)
        
        if projected_total > MONTHLY_BUDGET * 1.2:
            return ("CRITICAL", days_left, f"🔴 CRITICAL: Will overspend by ₹{projected_total - MONTHLY_BUDGET:.0f}")
        elif projected_total > MONTHLY_BUDGET:
            return ("WARNING", days_left, f"🟡 WARNING: On track to exceed budget by ₹{projected_total - MONTHLY_BUDGET:.0f}")
        else:
            buffer = MONTHLY_BUDGET - projected_total
            return ("SAFE", days_left, f"🟢 SAFE: ₹{buffer:.0f} buffer remaining")
    
    def create_savings_plan(self) -> str:
        """
        AI generates autonomous savings recommendations based on spending analysis.
        """
        current_spent = get_monthly_total(self.chat_id)
        remaining = MONTHLY_BUDGET - current_spent
        
        # Analyze category spending
        categories = self._analyze_categories()
        top_category = max(categories.items(), key=lambda x: x[1])[0] if categories else "None"
        
        if remaining < 0:
            return (
                f"🚨 <b>EMERGENCY PLAN:</b>\n"
                f"You're ₹{abs(remaining):.0f} over budget.\n\n"
                f"<b>IMMEDIATE ACTIONS:</b>\n"
                f"1. Cancel unnecessary subscriptions\n"
                f"2. Reduce {top_category} spending\n"
                f"3. Avoid big purchases for 3 days\n"
                f"4. Fast or cook at home"
            )
        elif remaining < MONTHLY_BUDGET * 0.1:  # Less than 10% remaining
            return (
                f"⚠️ <b>TIGHT BUDGET PLAN:</b>\n"
                f"Only ₹{remaining:.0f} left this month.\n\n"
                f"<b>PRIORITIZE:</b>\n"
                f"1. Essentials only\n"
                f"2. Skip shopping/dining out\n"
                f"3. Use public transport\n"
                f"4. Cut {top_category} by 50%"
            )
        else:
            return (
                f"✅ <b>BALANCED PLAN:</b>\n"
                f"₹{remaining:.0f} buffer available.\n\n"
                f"<b>TO STAY ON TRACK:</b>\n"
                f"1. Daily limit: ₹{remaining/max(1, (30-datetime.date.today().day)):.0f}\n"
                f"2. Keep {top_category} under ₹{self._get_category_total(top_category)*0.8:.0f}\n"
                f"3. Save ₹500+ this month\n"
                f"4. Review subscriptions"
            )
    
    def get_actionable_insights(self) -> list:
        """
        AI provides autonomous recommendations (not just analysis).
        Actions the user should take RIGHT NOW.
        """
        insights = []
        
        # Check subscriptions
        subs = self.learning_profile.get("subscriptions_tracked", [])
        if len(subs) > 3:
            insights.append({
                "type": "ACTION",
                "priority": "HIGH",
                "message": f"🔴 <b>Cancel {len(subs)} subscriptions:</b> Costing ₹{sum(s['amount'] for s in subs):.0f}/month"
            })
        
        # Check overspend
        status, _, _ = self.predict_budget_breach()
        if status == "CRITICAL":
            insights.append({
                "type": "URGENT",
                "priority": "CRITICAL",
                "message": "🚨 STOP SPENDING NOW. You're running out of budget."
            })
        elif status == "WARNING":
            insights.append({
                "type": "WARNING",
                "priority": "HIGH",
                "message": "⚠️ Reduce spending by 40% to stay on track."
            })
        
        # Check for savings opportunity
        current = get_monthly_total(self.chat_id)
        if current < MONTHLY_BUDGET * 0.5:
            insights.append({
                "type": "OPPORTUNITY",
                "priority": "MEDIUM",
                "message": f"💡 You're under budget! Save the extra ₹{MONTHLY_BUDGET - current:.0f}"
            })
        
        return insights
    
    # ============= TIER 3: LEARNING & ADAPTATION =============
    
    def learn_from_user_action(self, decision_id: str, user_response: str) -> None:
        """
        AI learns from how user responds to warnings.
        If user always ignores "EDUCATE" warnings → Stop showing them.
        If user always accepts suggestions → Show more proactive recommendations.
        """
        if user_response == "accept":
            self.learning_profile["best_warning_type"] = "sarcasm"  # They respond to humor
            self.learning_profile["responded_to_warnings"].append(decision_id)
        elif user_response == "ignore":
            # User ignored warning - don't bother next time
            self.learning_profile["best_warning_type"] = "data"  # Switch tactics
        
        # Save updated profile
        save_user_learning_profile(self.chat_id, self.learning_profile)
    
    def adapt_to_user(self) -> str:
        """
        Returns the communication style that works best for this user.
        """
        response_rate = len(self.learning_profile.get("responded_to_warnings", [])) / max(1, len(self.decisions_log))
        
        if response_rate > 0.8:  # User responds to most warnings
            return "aggressive"  # Be stricter
        elif response_rate < 0.2:  # User ignores warnings
            return "silent"  # Only block critical
        else:
            return "balanced"  # Middle ground
    
    # ============= INTERNAL HELPERS =============
    
    def _get_category_total(self, category: str) -> float:
        """Get total spent in a category this month"""
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            current_month = datetime.datetime.now().strftime('%Y-%m')
            pattern = f"{category}:%"
            c.execute(
                "SELECT SUM(amount) FROM manual_expenses WHERE chat_id=? AND item_name LIKE ? AND date_logged >= ?",
                (str(self.chat_id), pattern, f"{current_month}-01")
            )
            total = c.fetchone()[0]
            conn.close()
            return float(total) if total else 0.0
        except:
            return 0.0
    
    def _detect_duplicate(self, merchant: str, amount: float) -> bool:
        """Check if same merchant+amount logged in last 5 minutes (exact match only)"""
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            five_minutes_ago = (datetime.datetime.now() - datetime.timedelta(minutes=5)).isoformat()
            # Changed to exact match on item_name and within 5-minute window to allow legitimate repeated category spending
            c.execute(
                "SELECT COUNT(*) FROM manual_expenses WHERE chat_id=? AND item_name=? AND amount=? AND date_logged >= ?",
                (str(self.chat_id), f"{merchant.title()}: Quick Log", amount, five_minutes_ago)
            )
            count = c.fetchone()[0]
            conn.close()
            return count > 0
        except:
            return False
    
    def _analyze_categories(self) -> dict:
        """Analyze spending by category"""
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            c.execute(
                "SELECT item_name, SUM(amount) FROM manual_expenses WHERE chat_id=? GROUP BY item_name",
                (str(self.chat_id),)
            )
            results = c.fetchall()
            conn.close()
            
            categories = {}
            for item, total in results:
                cat = item.split(":")[0].strip()
                categories[cat] = categories.get(cat, 0) + total
            return categories
        except:
            return {}
    
    def _save_decision(self, decision: dict) -> None:
        """Save AI decision to database for auditing"""
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            c.execute(
                "INSERT OR IGNORE INTO agent_decisions VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(self.chat_id),
                    decision["decision"],
                    decision["reason"],
                    decision["amount"],
                    datetime.datetime.now().isoformat(),
                    decision["confidence"]
                )
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Failed to save decision: {e}")
        
        logger.info(f"🤔 Agent Decision: {decision['decision']} for ₹{decision['amount']} ({decision['category']})")
    
    def make_decision(self, amount, category, item):
        """
        Decision tree for expense handling
        """
        current_total = get_monthly_total(str(self.chat_id))
        remaining = MONTHLY_BUDGET - current_total
        
        # --- RULE 1: Already over budget ---
        if remaining <= 0:
            logger.warning(f"⛔ BLOCK: Already over budget by ₹{abs(remaining)}")
            return "BLOCK"
        
        # --- RULE 2: This expense will exceed budget ---
        if amount > remaining:
            logger.warning(f"⚠️ WARN: Will exceed budget by ₹{amount - remaining}")
            return "WARN"
        
        # --- RULE 3: Luxury categories (jewelry, entertainment) ---
        if category in ["Shopping", "Entertainment"]:
            if amount > remaining * 0.2:  # More than 20% of remaining
                logger.warning(f"💸 EDUCATE: High luxury spend detected")
                return "EDUCATE"
        
        # --- RULE 4: Recurring expenses (subscriptions) ---
        if category == "Subscription":
            annual_cost = amount * 12
            if annual_cost > MONTHLY_BUDGET * 2:
                logger.warning(f"📺 WARN: Annual cost ₹{annual_cost} is high")
                return "WARN"
        
        # --- DEFAULT: Approve ---
        logger.info(f"✅ APPROVE: Normal expense ₹{amount}")
        return "APPROVE"
    
    # ============= TIER 5: MULTI-STEP PLANNING =============
    
    def _get_reduction_method(self, category):
        """Get specific tips for reducing category spending"""
        tips = {
            "Food": "Cook at home 3x/week instead of ordering",
            "Shopping": "Wait 24hrs before buying - ask if you really need it",
            "Transport": "Carpool 2 days/week instead of solo rides",
            "Subscription": "Cancel unused subscriptions (audit them)",
            "Entertainment": "Use free entertainment (parks, friends, home movies)"
        }
        return tips.get(category, "Review and optimize this category")
    
    # ============= TIER 6: REPORTING =============
    
    def generate_ai_report(self):
        """
        Generate comprehensive AI agent report
        """
        current_total = get_monthly_total(str(self.chat_id))
        
        report = {
            "timestamp": datetime.datetime.now().isoformat(),
            "current_spending": current_total,
            "budget": MONTHLY_BUDGET,
            "status": "ON_TRACK" if current_total <= MONTHLY_BUDGET else "OVER_BUDGET",
            "predictions": self.predict_budget_breach(),
            "savings_plan": self.create_savings_plan(),
            "persona": self.persona,
            "learning_profile": self.learning_profile
        }
        
        logger.info(f"📋 AI Report Generated: {report['status']}")
        return report
    
    # ============= TIER 7: BACKGROUND AGENT LOOP =============
    
    async def run_background_loop(self, bot, interval_seconds: int = 3600) -> None:
        """
        Autonomous background loop running every hour.
        
        Performs:
        1. Budget breach prediction and warnings
        2. Subscription expiry alerts
        3. Daily summary at 9 PM IST
        
        Args:
            bot: Telegram bot instance
            interval_seconds: Loop interval (default 3600 = 1 hour)
        """
        logger.info(f"🤖 Background loop started for chat_id {self.chat_id} with interval {interval_seconds}s")
        
        while True:
            try:
                # --- Check 1: Budget Breach Prediction ---
                status, days_left, message = self.predict_budget_breach()
                
                if status == "CRITICAL":
                    logger.critical(f"🔴 CRITICAL budget alert for {self.chat_id}")
                    await self.send_autonomous_warning(
                        bot,
                        f"🚨 CRITICAL: {message}\n\n{self.create_savings_plan()}"
                    )
                elif status == "WARNING":
                    logger.warning(f"🟡 WARNING budget alert for {self.chat_id}")
                    await self.send_autonomous_warning(bot, f"⚠️ {message}")
                
                # --- Check 2: Subscription Expiry Alerts ---
                subs = self.learning_profile.get("subscriptions_tracked", [])
                for sub in subs:
                    sub_date = datetime.date.fromisoformat(sub["date"])
                    days_until = (sub_date + datetime.timedelta(days=30) - datetime.date.today()).days
                    
                    if 0 < days_until <= 3:  # Expiring in next 3 days
                        alert = (
                            f"📺 <b>Subscription Alert:</b>\n"
                            f"{sub['merchant']} (₹{sub['amount']}) renews in {days_until} days\n\n"
                            f"<b>Options:</b>\n"
                            f"1. Keep subscription\n"
                            f"2. Cancel subscription"
                        )
                        await bot.send_message(chat_id=self.chat_id, text=alert, parse_mode="HTML")
                        logger.info(f"📺 Sent subscription alert for {sub['merchant']}")
                
                # --- Check 3: Daily Summary at 9 PM IST ---
                now_ist = datetime.datetime.now() + datetime.timedelta(hours=5, minutes=30)  # IST offset
                if now_ist.hour == 21 and now_ist.minute < interval_seconds // 60:
                    current_spent = get_monthly_total(self.chat_id)
                    insights = self.get_actionable_insights()
                    
                    summary = (
                        f"📊 <b>Daily Financial Summary - {datetime.date.today()}</b>\n\n"
                        f"Spent today: <b>Checking expenses...</b>\n"
                        f"Total this month: <b>₹{current_spent:.0f} / ₹{MONTHLY_BUDGET}</b>\n"
                        f"Remaining: <b>₹{MONTHLY_BUDGET - current_spent:.0f}</b>\n\n"
                    )
                    
                    if insights:
                        summary += "<b>📌 Key Actions:</b>\n"
                        for insight in insights:
                            summary += f"• {insight['message']}\n"
                    
                    await bot.send_message(chat_id=self.chat_id, text=summary, parse_mode="HTML")
                    logger.info(f"📊 Sent daily summary to {self.chat_id}")
                
                # Wait for next cycle
                await asyncio.sleep(interval_seconds)
                
            except Exception as e:
                logger.error(f"Error in background loop for {self.chat_id}: {e}")
                await asyncio.sleep(interval_seconds)
    
    async def send_autonomous_warning(self, bot, message: str) -> None:
        """
        Send warning without user asking (Truly Autonomous!)
        
        Args:
            bot: Telegram bot instance
            message: Warning message to send
        """
        try:
            await bot.send_message(
                chat_id=self.chat_id,
                text=message,
                parse_mode="HTML"
            )
            logger.info(f"📤 Sent autonomous warning to user {self.chat_id}")
        except Exception as e:
            logger.error(f"Failed to send warning to {self.chat_id}: {e}")


# ============= MAIN: Initialize Agent =============

def create_agent(chat_id: str, persona: str = "standard") -> FinancialAIAgent:
    """Factory function to create an AI agent"""
    return FinancialAIAgent(chat_id, persona)
