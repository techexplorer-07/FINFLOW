# Quick Feature Guide - New Additions

## 🏠 Exit Buttons (Home Navigation)
**Available in**: Settings, Budget, Period, Persona, Categories menus

**How to use**:
1. Click Settings button from dashboard
2. Click any submenu (Budget, Period, Persona, Categories, Reset)
3. Tap 🏠 Home button at the bottom
4. Returns instantly to main dashboard

---

## 📧 Gmail Scan (New Primary Feature)
**Location**: Top-left button on main dashboard

**How to use**:
1. From dashboard, tap 📧 Gmail Scan
2. Bot fetches recent receipts from Gmail
3. Auto-categorizes expenses
4. Generates spending pie chart
5. Provides AI roast based on your persona
6. Shows budget impact

**Requirements**: 
- Gmail connected during onboarding
- Active Gmail account with receipt emails

---

## 🎭 Custom Personas
**Location**: Settings → Persona

**How to add custom persona**:
1. /settings or tap ⚙️ Settings button
2. Tap 🎭 Persona
3. Choose from 9 built-in personas OR tap ✨ Custom
4. Type your custom character name (e.g., "Batman", "Stark", "Hermione")
5. Character activated! Bot will use that persona for financial advice

**Available Built-in Personas**:
- 🍽️ Ramsay (Gordon Ramsay - brutal honesty)
- 👵 Mom (Caring, concerned about your spending)
- 💰 Billionaire (Rich person perspective)
- 🦹 Villain (Dark/cynical humor)
- 🎮 Gamer (Gaming culture references)
- 🔎 Sherlock (Detective/analytical)
- 🎬 Tyler (Tyler Durden style - dark)
- 👨‍💻 Dad (Dad jokes & advice)
- 🤖 Standard (Normal AI voice)

---

## 📂 Custom Categories
**Location**: Settings → Categories

**How to add custom category**:
1. /settings or tap ⚙️ Settings button
2. Tap 📂 Categories
3. See all current categories
4. Tap ➕ Add Custom
5. Type new category name (e.g., "Gym", "Books", "Utilities")
6. Category saved and ready to use

**Default Categories**:
- Food, Transport, Shopping, Entertainment, Health
- Education, Rent, Subscriptions

**Why customize**:
- Better expense tracking for your lifestyle
- Personalized budget breakdowns
- More accurate financial insights

---

## 💨 Quick Logging (3 Ways - Fastest to Slowest)

### Method 1: Just Type Amount (FASTEST ⚡)
```
500
```
- Bot asks which category
- You pick category
- Expense logged

### Method 2: Natural Language
```
200 chai
200 food
₹500 shopping
spent 1000
```
- Bot auto-detects category
- Expense logged immediately
- Saves time vs Method 1

### Method 3: Command
```
/exp 500 food
/sub 99 netflix
```
- Specify amount and category
- Good for structured logging

---

## 📊 Dashboard at a Glance

**Main Dashboard Shows**:
```
🔥 FinFlow — Ramsay Mode
━━━━━━━━━━━━━━━━━━━━━

📊 Budget Status
This Month: ₹15,500 / ₹30,000
[▓▓▓▓▓░░░░░] 52%

✅ ON TRACK
Left: ₹14,500
━━━━━━━━━━━━━━━━━━━━━

⚡ Quick Log
Type: 200 chai

💡 Or tap buttons below →

[📧 Gmail Scan] [⚡ Log]
[📊 Report]     [📱 Subs]
[🔍 Scan]       [⚙️ Settings]
```

**Status Indicators**:
- ✅ ON TRACK (Good, under 85% budget)
- ⚠️ TIGHT! (Warning, 85-100% budget)
- 🚨 OVER BUDGET! (Alert, exceeded budget)

---

## ⚙️ Settings Menu Structure

```
⚙️ SETTINGS

[💰 Budget]     [📅 Period]
[🎭 Persona]    [📂 Categories]
[🔄 Reset]      [🏠 Home]
```

**Each Setting Explained**:
- **💰 Budget**: Set monthly/weekly/daily spending limit
- **📅 Period**: Choose Daily, Weekly, or Monthly tracking
- **🎭 Persona**: Pick character voice for AI advisor
- **📂 Categories**: Manage expense categories for tracking
- **🔄 Reset**: Start onboarding from beginning
- **🏠 Home**: Return to main dashboard

---

## 🎯 Performance Tips

**For Fastest Experience**:
1. Use Method 1-2 logging (natural text, not commands)
2. Click Home button instead of restarting bot
3. Set persona once, customize categories as needed
4. Use Gmail Scan weekly instead of daily manual logging

**Expected Response Times**:
- Dashboard load: <1 second
- Button clicks: <1 second (optimized with caching)
- Gmail Scan: 3-5 seconds (depends on email volume)
- Reports: 2-3 seconds

---

## 📱 Command Reference

| Command | Action |
|---------|--------|
| /start | Open dashboard |
| /help | Show this guide |
| /settings | Open settings menu |
| /exp 500 food | Log expense with command |
| /sub 99 netflix | Log subscription |
| /today | Show today's expenses |
| /scan | Full expense analysis |
| /report | AI financial report |
| /predict | Budget prediction |
| /mode ramsay | Change persona |
| /cancel netflix | Cancel subscription link |

---

## 🆘 Troubleshooting

**Home button not working?**
- Try clicking it again, it should return to /start

**Gmail Scan showing no recipes?**
- Check Gmail connection in onboarding
- Ensure receipts are in Gmail inbox

**Custom persona not showing?**
- Persona saved after 1-2 seconds
- Try logging an expense to see it in action

**Budget calculation wrong?**
- Check tracking period (Daily/Weekly/Monthly)
- All expenses logged under current period count

---

## 💡 Pro Tips

1. **Batch Logging**: Log multiple expenses quickly using natural text
   ```
   200 food
   300 transport
   500 shopping
   ```

2. **Smart Categorization**: Include category in text for instant logging
   ```
   200 chai
   = Bot knows "chai" = "Food"
   ```

3. **Weekly Review**: Use /scan every Friday to catch patterns

4. **Persona Testing**: Try different personas to see different advice styles

5. **Category Optimization**: Add categories matching your actual spending

---

*Need more help? Check /help in bot or read LATEST_UPDATES.md*
