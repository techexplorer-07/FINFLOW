import os.path
import datetime
import re
import base64
import calendar
import json
import logging
import time
from datetime import timedelta
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from groq import Groq

# Import database function to save tokens safely
from memory import register_user_token, is_new_threat

# --- RATE LIMITING CACHE ---
API_CALL_CACHE = {}  # Store analyzed emails to avoid re-analyzing
LAST_API_CALL_TIME = 0  # Track last API call for throttling
MIN_API_CALL_INTERVAL = 0.5  # Minimum seconds between API calls

SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']

# Initialize Groq client for AI email analysis
try:
    from roast import GROQ_API_KEY
    groq_client = Groq(api_key=GROQ_API_KEY)
except Exception as e:
    logging.warning(f"Could not initialize Groq client: {e}")
    groq_client = None


# ---------------- AUTH (UPDATED FOR MULTI-USER) ---------------- #

def get_gmail_service(chat_id):
    """
    Authenticates, creates a Gmail API service, AND saves the token to the database.
    Now accepts 'chat_id' so it knows WHICH user to log in.
    """
    # Create a temporary token file unique to this user
    os.makedirs('tokens', exist_ok=True)
    token_file_name = f'tokens/{chat_id}.json'

    # 1. Try to load credentials for this specific user
    creds = None
    if os.path.exists(token_file_name):
        creds = Credentials.from_authorized_user_file(token_file_name, SCOPES)

    # 2. Re-authenticate if necessary
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        
        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(
                'credentials.json', SCOPES
            )
            # This opens browser for login
            creds = flow.run_local_server(port=0)

        # 3. Save the new token
        with open(token_file_name, 'w') as token:
            token.write(creds.to_json())
            
        # 4. Register token in database (Critical for multi-user)
        register_user_token(chat_id, creds.to_json())
        
    return build('gmail', 'v1', credentials=creds)


# ---------------- EMAIL BODY HELPERS ---------------- #

def extract_text_from_payload(payload):
    text = ""
    mime_type = payload.get("mimeType", "")
    body = payload.get("body", {})
    data = body.get("data")

    if data and mime_type in ("text/plain", "text/html"):
        try:
            decoded_bytes = base64.urlsafe_b64decode(data)
            decoded = decoded_bytes.decode("utf-8", errors="ignore")
        except Exception:
            decoded = ""
        if mime_type == "text/html":
            decoded = re.sub(r"<[^>]+>", " ", decoded)
        text += decoded + " "

    for part in payload.get("parts", []):
        text += extract_text_from_payload(part)

    return text


def get_full_body(service, msg_id):
    try:
        message = service.users().messages().get(
            userId="me", id=msg_id, format="full"
        ).execute()
        payload = message.get("payload", {})
        full_text = extract_text_from_payload(payload)
        return full_text.strip()
    except Exception:
        return ""


# ---------------- DATE PARSING HELPERS ---------------- #

def normalize_date_str(date_str):
    s = date_str.strip()
    s = re.sub(r'(\d{1,2})(st|nd|rd|th)', r'\1', s, flags=re.IGNORECASE)
    s = s.replace(",", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def parse_date_str(date_str):
    s = normalize_date_str(date_str)
    formats = [
        '%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%d-%m-%y', '%Y-%m-%d', '%Y/%m/%d',
        '%d %b %Y', '%d %B %Y', '%d %b %y', '%d %B %y',
        '%b %d %Y', '%B %d %Y', '%b %d %y', '%B %d %y',
    ]
    for fmt in formats:
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def extract_candidate_date_strings(text):
    months = r"(?:Jan|January|Feb|February|Mar|March|Apr|April|May|Jun|June|Jul|July|Aug|August|Sep|Sept|September|Oct|October|Nov|November|Dec|December)"
    patterns = [
        r'\d{1,2}[/-]\d{1,2}[/-]\d{2,4}',         
        rf'\d{{1,2}}\s+{months}\s+\d{{2,4}}',      
        rf'{months}\s+\d{{1,2}},?\s+\d{{2,4}}',    
        r'\d{4}[/-]\d{1,2}[/-]\d{1,2}',            
    ]
    candidates = []
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            candidates.append(m.group(0))
    seen = set()
    unique = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique.append(c)
    return unique


def choose_anchor_date(text, email_timestamp_ms):
    email_dt = datetime.datetime.fromtimestamp(int(email_timestamp_ms) / 1000.0)
    candidate_strs = extract_candidate_date_strings(text)
    candidate_dates = []

    for s in candidate_strs:
        d = parse_date_str(s)
        if d:
            candidate_dates.append(d)

    if not candidate_dates:
        return email_dt

    closest = min(candidate_dates, key=lambda d: abs(d - email_dt))
    if abs((closest - email_dt).days) > 365 * 2:
        return email_dt
    return closest


# ---------------- AMOUNT EXTRACTION (KEYWORD-BASED) ---------------- #

def extract_amount(text):
    """
    Extracts transaction amount from email text using keyword-based regex strategy.
    
    Requirements:
    - Only look for numbers after keywords: 'Total', 'Grand Total', 'Paid', 'Amount', 'INR'
    - Ignore years (4 digits starting with '20') unless preceded by currency symbol
    - Ignore phone numbers (10+ digits)
    - If multiple amounts found, return the largest value in 'Total' context
    - Return as float, 0.0 if no valid amount found
    
    Args:
        text (str): Email body text to extract amount from
        
    Returns:
        float: Extracted amount or 0.0 if not found
    """
    if not text or not isinstance(text, str):
        return 0.0
    
    # Normalize text: remove extra whitespace, convert to lowercase for matching
    text_lower = text.lower()
    
    # Pattern to match amounts after keywords
    # Matches: "Total: 500", "Grand Total ₹500", "Paid Rs. 500", "Amount = 500.00", "INR 500"
    keyword_pattern = r'(?:total|grand total|paid|amount|inr)\s*[:=]?\s*(?:Rs\.?|INR|₹)?\s*(\d+(?:,\d+)*(?:\.\d{2})?)'
    
    amounts = []
    
    # Find all keyword-based matches
    for match in re.finditer(keyword_pattern, text_lower, re.IGNORECASE):
        try:
            raw_number = match.group(1)
            amount = float(raw_number.replace(',', ''))
            
            # Filter out invalid amounts:
            # 1. Ignore years (4 digits starting with '20')
            if 2000 <= amount <= 2099:
                continue
            
            # 2. Ignore phone numbers (10+ digits)
            if len(raw_number.replace(',', '')) >= 10:
                continue
            
            # 3. Reject unrealistic amounts (0 or > 1 billion)
            if amount <= 0 or amount > 1_000_000_000:
                continue
            
            amounts.append(amount)
        except (ValueError, AttributeError):
            continue
    
    # If keyword search found amounts, return the largest (prioritizes "Total" context)
    if amounts:
        return max(amounts)
    
    # Fallback: Look for currency symbol followed by amount (but be strict)
    # This catches "₹500" or "Rs. 500" without keywords
    currency_pattern = r'(?:Rs\.?|INR|₹)\s*(\d+(?:,\d+)*(?:\.\d{2})?)'
    for match in re.finditer(currency_pattern, text):
        try:
            raw_number = match.group(1)
            amount = float(raw_number.replace(',', ''))
            
            # Apply same filters as above
            if 2000 <= amount <= 2099 or len(raw_number.replace(',', '')) >= 10:
                continue
            if amount <= 0 or amount > 1_000_000_000:
                continue
            
            amounts.append(amount)
        except (ValueError, AttributeError):
            continue
    
    return max(amounts) if amounts else 0.0


# ---------------- EXPIRY CALCULATION ---------------- #

def calculate_expiry_from_duration(text, email_timestamp_ms):
    """
    Extract expiry/next billing date from email text.
    First tries explicit dates, then falls back to duration parsing.
    """
    anchor_date = choose_anchor_date(text, email_timestamp_ms)
    t = text.lower()
    next_date = None
    found_duration = False

    # PRIORITY 1: Look for explicit dates (e.g., "Next billing: February 15, 2025")
    explicit_date_patterns = [
        r'(?:next billing|renewal date|renews on|expires on|expiry date|billing date|charge date)[\s:]*([A-Za-z]+\s+\d{1,2},?\s+\d{4})',
        r'(?:next billing|renewal date|renews on|expires on)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4})',
        r'(?:next billing|renewal date|renews on|expires on)[\s:]*(\d{4}-\d{2}-\d{2})',
        r'(?:on\s+)?([A-Za-z]+\s+\d{1,2},?\s+\d{4})\s+(?:for|your|to|until)',
    ]
    
    for pattern in explicit_date_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            date_str = match.group(1).strip()
            try:
                # Try parsing various date formats
                for fmt in ['%B %d, %Y', '%b %d, %Y', '%d-%m-%Y', '%m-%d-%Y', '%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y']:
                    try:
                        next_date = datetime.datetime.strptime(date_str, fmt)
                        found_duration = True
                        logging.debug(f"✅ Found explicit expiry date: {next_date.strftime('%Y-%m-%d')}")
                        return next_date
                    except ValueError:
                        continue
            except Exception as e:
                logging.debug(f"❌ Could not parse explicit date '{date_str}': {e}")
                continue

    # PRIORITY 2: Parse duration and add to anchor date
    if any(x in t for x in ['annual', 'yearly', 'per year', '12 months', '365 days', '1 year']):
        try:
            next_date = anchor_date.replace(year=anchor_date.year + 1)
        except ValueError:
            next_date = anchor_date + timedelta(days=365)
        found_duration = True

    elif any(x in t for x in ['quarterly', '3 months', '90 days']):
        next_date = anchor_date + timedelta(days=90)
        found_duration = True

    elif any(x in t for x in ['weekly', '7 days', 'per week']):
        next_date = anchor_date + timedelta(days=7)
        found_duration = True

    elif '14 days' in t or '14-day' in t:
        next_date = anchor_date + timedelta(days=14)
        found_duration = True
        
    elif '30 days' in t or '30-day' in t:
        next_date = anchor_date + timedelta(days=30)
        found_duration = True

    elif any(x in t for x in ['monthly', 'per month', '1 month', 'billing cycle', 'month']):
        month = anchor_date.month + 1
        year = anchor_date.year
        if month > 12:
            month = 1
            year += 1
        day = min(anchor_date.day, calendar.monthrange(year, month)[1])
        next_date = datetime.datetime(year, month, day, anchor_date.hour, anchor_date.minute)
        found_duration = True

    if found_duration and next_date:
        logging.debug(f"✅ Calculated expiry from duration: {next_date.strftime('%Y-%m-%d')}")
    
    return next_date if found_duration else None


# --- AI-POWERED EMAIL ANALYSIS ---
def analyze_email_with_ai(subject, body, sender):
    """
    Uses Groq AI to intelligently parse email and extract:
    1. Was payment actually made? (Yes/No)
    2. What was the amount paid?
    3. What is the transaction type? (Trial, Subscription, One-time purchase)
    4. What is the merchant/brand?
    """
    
    if not groq_client:
        return None
    
    prompt = f"""Analyze this email and determine if payment was made.

EMAIL DETAILS:
From: {sender}
Subject: {subject}
Body: {body[:1500]}

RESPONSE FORMAT (JSON):
{{
    "payment_made": true/false,
    "amount": 0.0,
    "currency": "INR",
    "transaction_type": "TRIAL|SUBSCRIPTION|ONE_TIME|REFUND|DECLINED",
    "merchant": "brand name",
    "confidence": 0.0-1.0,
    "reason": "brief explanation"
}}

RULES:
1. Look for phrases like "charged", "debited", "paid", "transaction successful", "order confirmed"
2. Ignore "trial started" without actual charge - mark as TRIAL
3. Ignore refund emails - mark as REFUND
4. Ignore payment declined/failed emails - mark as DECLINED
5. Extract the ACTUAL amount charged (not original price if discounted)
6. Be strict: only mark payment_made=true if certain payment occurred
7. Return confidence score (1.0 = certain, 0.5 = uncertain, 0.0 = no payment)

Return ONLY valid JSON."""

    try:
        # --- RATE LIMITING: Check cache first ---
        email_hash = hash(prompt[:100])  # Simple hash of email content
        if email_hash in API_CALL_CACHE:
            return API_CALL_CACHE[email_hash]
        
        # --- THROTTLE API CALLS ---
        global LAST_API_CALL_TIME
        time_since_last_call = time.time() - LAST_API_CALL_TIME
        if time_since_last_call < MIN_API_CALL_INTERVAL:
            time.sleep(MIN_API_CALL_INTERVAL - time_since_last_call)
        
        response = groq_client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=300
        )
        
        LAST_API_CALL_TIME = time.time()  # Update last call time
        
        response_text = response.choices[0].message.content.strip()
        
        # Extract JSON from response
        start = response_text.find('{')
        end = response_text.rfind('}') + 1
        if start != -1 and end > start:
            json_str = response_text[start:end]
            result = json.loads(json_str)
            # Cache the result
            API_CALL_CACHE[email_hash] = result
            return result
    except Exception as e:
        logging.error(f"AI Analysis Error: {e}")
        if "429" in str(e) or "rate_limit" in str(e).lower():
            logging.warning("⚠️ RATE LIMIT HIT - Groq daily token limit exceeded. Skipping AI analysis.")
            logging.warning("💡 Solution: Upgrade to Dev Tier at https://console.groq.com/settings/billing")
        return None
    
    return None


# --- EMAIL FILTERING (Skip unnecessary emails) ---
SKIP_KEYWORDS = [
    "welcome", "confirm", "verify email", "activate account", 
    "linkedin", "job", "application", "apply now",
    "promotion", "sale", "discount", "offer",
    "unsubscribe", "manage preferences", "settings",
    "thank you", "forgot password", "reset",
    "delivery", "tracking", "shipped",
    "download", "app", "install"
]

def should_skip_email(subject, sender):
    """
    Returns True if email should be SKIPPED (not analyzed).
    Reduces API calls by filtering out non-transaction emails.
    """
    subject_lower = subject.lower()
    sender_lower = sender.lower()
    
    # Skip if subject/sender matches skip keywords
    for keyword in SKIP_KEYWORDS:
        if keyword in subject_lower or keyword in sender_lower:
            return True
    
    return False

# ---------------- MAIN RECEIPT LOGIC (UPDATED WITH DEDUPLICATION) ---------------- #

def fetch_recent_receipts(service, chat_id, days=30):
    """
    Fetches recent receipts from Gmail using AI-powered analysis.
    Only includes emails where payment was actually confirmed by AI.
    """
    # Calculate date limit
    date_limit = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime('%Y/%m/%d')
    query = (
        f'after:{date_limit} '
        f'(subject:"trial" OR subject:"order" OR subject:"receipt" OR subject:"invoice" OR '
        f'subject:"payment" OR subject:"transaction" OR subject:"charge" OR '
        f'subject:"bill" OR subject:"renew" OR subject:"subscription" OR '
        f'subject:"billing" OR subject:"auto-renew" OR subject:"recurring" OR '
        f'subject:"autopay" OR subject:"mandate" OR subject:"auto-debit" OR '
        f'subject:"membership" OR subject:"premium" OR subject:"plan" OR '
        f'"Netflix" OR "Spotify" OR "Hotstar" OR "OpenAI" OR "ChatGPT" OR "Claude" OR '
        f'"YouTube Premium" OR "Apple" OR "Google One" OR "Prime Video" OR '
        f'"Amazon Prime" OR "Disney" OR "subscription renewed" OR "billing cycle")'
    )

    try:
        results = service.users().messages().list(userId='me', q=query, maxResults=50).execute()
        messages = results.get('messages', [])
        receipts = []

        # 🔴 DEBUG: Show how many emails found
        logging.info(f"📧 Gmail search found {len(messages)} emails in last {days} days")
        
        if not messages:
            logging.warning(f"⚠️ No emails matching keywords in last {days} days")
            logging.warning(f"Query used: {query[:100]}...")
            return []
        
        monthly_locks = {}
        sub_brands_to_lock = ["spotify", "netflix", "apple"]
        processed_transactions = []  # Track what we've already processed

        for idx, msg in enumerate(messages):
            try:
                txt = service.users().messages().get(userId='me', id=msg['id']).execute()
                internal_date_ms = txt['internalDate']
                
                # --- NUCLEAR DEDUPLICATION CHECK ---
                raw_headers = txt.get('payload', {}).get('headers', [])
                early_subject = next((h['value'] for h in raw_headers if h['name'] == 'Subject'), "No Subject")
                early_sender = next((h['value'] for h in raw_headers if h['name'] == 'From'), "Unknown")
                
                # --- FILTER OUT UNIMPORTANT EMAILS (Rate Limit Saver) ---
                if should_skip_email(early_subject, early_sender):
                    logging.debug(f"⏭️ Skipped (low-value): {early_subject[:40]}")
                    continue
                
                logging.debug(f"📧 [{idx+1}] Processing: {early_subject[:50]} from {early_sender[:30]}")
                
                anchor_dt_object_email = choose_anchor_date(early_subject, internal_date_ms)
                anchor_date_str_month = anchor_dt_object_email.strftime('%Y-%m')
                
                found_brand = None
                check_text = (early_sender + " " + early_subject).lower()
                
                for brand in sub_brands_to_lock:
                    if brand in check_text:
                        found_brand = brand.upper()
                        break
                
                if found_brand:
                    lock_key = f"{found_brand}-{anchor_date_str_month}"
                    if lock_key in monthly_locks:
                        logging.debug(f"⏭️  Skipping {found_brand} (already logged this month)")
                        continue
                    monthly_locks[lock_key] = True
                
                # --- GET EMAIL DETAILS ---
                payload = txt['payload']
                headers = payload.get('headers', [])
                subject = next((h['value'] for h in headers if h['name'] == 'Subject'), "No Subject")
                sender = next((h['value'] for h in headers if h['name'] == 'From'), "Unknown")
                
                # Get full email body
                full_body = get_full_body(service, msg['id'])
                logging.debug(f"✉️ Body length: {len(full_body)} chars")
                
                # --- 🤖 AI-POWERED EMAIL ANALYSIS ---
                logging.debug(f"🤖 Calling Groq AI for analysis...")
                ai_result = analyze_email_with_ai(subject, full_body, sender)
                
                if not ai_result:
                    logging.warning(f"❌ AI returned None for: {subject[:40]}")
                    continue
                
                logging.debug(f"✅ AI Result: payment_made={ai_result.get('payment_made')}, amount={ai_result.get('amount')}, confidence={ai_result.get('confidence'):.2f}")
                
                # Only process if AI confirms payment was made
                if not ai_result.get('payment_made', False):
                    logging.debug(f"⏭️  No payment detected in: {subject[:40]}")
                    continue
                
                # Skip if confidence is too low (< 0.5)
                confidence = ai_result.get('confidence', 0)
                if confidence < 0.5:
                    logging.warning(f"⚠️  Low confidence ({confidence:.2f}) for: {subject[:40]}")
                    continue
                
                # Skip refunds and declined payments
                transaction_type = ai_result.get('transaction_type', 'ONE_TIME')
                if transaction_type in ['REFUND', 'DECLINED']:
                    logging.debug(f"⏭️  Skipping {transaction_type}: {subject[:40]}")
                    continue
                
                amount = ai_result.get('amount', 0.0)
                merchant = ai_result.get('merchant', sender.split('<')[0].strip())
                
                # --- SMART HEURISTICS DEDUPLICATION ---
                # Check if we've already processed a similar transaction
                is_duplicate = False
                for prev_trans in processed_transactions:
                    # Same merchant + similar amount + within 24 hours = duplicate
                    merchant_match = prev_trans['merchant'].lower() in merchant.lower() or merchant.lower() in prev_trans['merchant'].lower()
                    amount_match = abs(prev_trans['amount'] - amount) <= 5  # Within ₹5
                    time_diff = abs(int(internal_date_ms) - prev_trans['timestamp']) / 1000 / 3600  # In hours
                    time_match = time_diff < 24
                    
                    if merchant_match and amount_match and time_match:
                        logging.warning(f"🔄 Smart Heuristic: Duplicate detected - {merchant} ₹{amount} (similar to previous)")
                        is_duplicate = True
                        break
                
                if is_duplicate:
                    continue
                
                # Map transaction type to item_type
                if transaction_type == 'TRIAL':
                    item_type = "TRIAL_DANGER"
                elif transaction_type == 'SUBSCRIPTION':
                    item_type = "SUBSCRIPTION_ALERT"
                else:
                    item_type = "SPEND"
                
                # Skip if no amount
                if amount == 0:
                    logging.warning(f"❌ No amount extracted from: {subject[:40]}")
                    continue
                
                logging.info(f"✅ Amount found: ₹{amount} for {merchant}")
                
                # --- EXPIRY DATE LOGIC ---
                expire_date_str = "Unknown"
                days_remaining = None
                expiry_dt_object = None
                
                if item_type in ["SUBSCRIPTION_ALERT", "TRIAL_DANGER"]:
                    explicit_patterns = [
                        r'due by\s+([^\n]+)', r'valid until\s+([^\n]+)', r'valid till\s+([^\n]+)',
                        r'expires on\s+([^\n]+)', r'expiry date\s*[:\-]\s*([^\n]+)',
                        r'next billing date\s*[:\-]?\s*([^\n]+)', r'next payment date\s*[:\-]?\s*([^\n]+)',
                        r'ends on\s+([^\n]+)'
                    ]
                    for pattern in explicit_patterns:
                        m = re.search(pattern, full_body, flags=re.IGNORECASE)
                        if m:
                            raw = m.group(1)
                            candidates = extract_candidate_date_strings(raw)
                            d = parse_date_str(candidates[0]) if candidates else parse_date_str(raw)
                            if d:
                                expiry_dt_object = d
                                logging.debug(f"📅 Expiry date found: {d.strftime('%d/%m/%Y')}")
                                break
                    
                    if not expiry_dt_object:
                        calculated = calculate_expiry_from_duration(full_body, internal_date_ms)
                        if calculated:
                            expiry_dt_object = calculated
                            logging.debug(f"📅 Expiry calculated: {calculated.strftime('%d/%m/%Y')}")
                    
                    if expiry_dt_object:
                        delta = expiry_dt_object - datetime.datetime.now()
                        days = delta.days
                        days_remaining = days
                        if days < 0:
                            diff_str = f"(Due {abs(days)} days ago)"
                        elif days == 0:
                            diff_str = "(Due Today)"
                        else:
                            diff_str = f"(in {days} days)"
                        expire_date_str = f"{expiry_dt_object.strftime('%d/%m/%Y')} {diff_str}"
                
                # --- PERSISTENT DEDUPLICATION ---
                anchor_dt_object = choose_anchor_date(full_body + " " + subject, internal_date_ms)
                anchor_date_str = anchor_dt_object.strftime('%Y-%m-%d')
                
                item_name = f"{merchant} - {subject}"[:50]
                
                if not is_new_threat(chat_id, item_name, amount, anchor_date_str):
                    logging.warning(f"🔄 Duplicate blocked: {item_name}")
                    continue
                
                logging.info(f"✅ LOGGED: {merchant} - ₹{amount} ({transaction_type})")
                
                # Track this transaction for smart deduplication
                processed_transactions.append({
                    'merchant': merchant,
                    'amount': amount,
                    'timestamp': int(internal_date_ms)
                })
                
                receipts.append({
                    'source': merchant,
                    'amount': amount,
                    'item': subject,
                    'type': item_type,
                    'expire_date': expire_date_str,
                    'days_remaining': days_remaining,
                    'snippet': full_body[:120],
                    'confidence': confidence,
                    'transaction_type': transaction_type
                })

            except Exception as e:
                logging.error(f"Error processing email: {e}", exc_info=True)
                continue

        logging.info(f"📊 Total receipts extracted: {len(receipts)}")
        return receipts

    except Exception as e:
        logging.error(f"❌ Error in Gmail Fetch: {e}", exc_info=True)
        return []