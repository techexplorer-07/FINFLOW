import pickle
import os
import re
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import make_pipeline

MODEL_FILE = "expense_brain_pro.pkl"

# --- LAYER 1: THE KNOWLEDGE BASE (Expanded) ---
# In a real startup, this comes from a database of 10,000+ rows.
training_data = [
    # FOOD
    ("Swiggy Order", "Food"), ("Zomato", "Food"), ("Burger King", "Food"), ("Dominos", "Food"),
    ("KFC", "Food"), ("McDonalds", "Food"), ("Pizza Hut", "Food"), ("Starbucks", "Food"),
    ("Chai Point", "Food"), ("Saravana Bhavan", "Food"), ("Lunch", "Food"), ("Dinner", "Food"),
    ("Restaurant", "Food"), ("Cafe", "Food"), ("Bakery", "Food"), ("Ice cream", "Food"),
    ("Coffee shop", "Food"), ("Juice bar", "Food"), ("Fast food", "Food"), ("Grocery", "Food"),
    
    # TRANSPORT
    ("Uber Ride", "Transport"), ("Rapido", "Transport"), ("Ola Cabs", "Transport"), 
    ("Shell Petrol", "Transport"), ("HP Petrol", "Transport"), ("Metro Card", "Transport"),
    ("Fastag", "Transport"), ("Parking", "Transport"), ("Bus ticket", "Transport"),
    ("Train ticket", "Transport"), ("Flight", "Transport"), ("Fuel", "Transport"),
    
    # SHOPPING
    ("Myntra", "Shopping"), ("Amazon", "Shopping"), ("Flipkart", "Shopping"), ("Ajio", "Shopping"),
    ("Zara", "Shopping"), ("H&M", "Shopping"), ("Decathlon", "Shopping"), ("Clothes", "Shopping"),
    ("Dress", "Shopping"), ("Shoes", "Shopping"), ("Shirt", "Shopping"), ("Pants", "Shopping"),
    
    # SUBSCRIPTIONS (The "Sniper" Data)
    ("Netflix", "Subscription"), ("Spotify", "Subscription"), ("Apple", "Subscription"),
    ("Prime Membership", "Subscription"), ("YouTube Premium", "Subscription"),
    ("ChatGPT Plus", "Subscription"), ("Midjourney", "Subscription"),
    
    # AUTOPAY TRIGGERS (The "Intent" Data)
    ("Mandate created", "Recurring_Autopay"), ("Auto-debit scheduled", "Recurring_Autopay"),
    ("SI registered", "Recurring_Autopay"), ("Subscription renewed", "Recurring_Autopay"),
    ("Monthly rental charged", "Recurring_Autopay"), ("E-mandate active", "Recurring_Autopay"),
    
    # TRIALS
    ("Free trial started", "Recurring_Trial"), ("Trial period active", "Recurring_Trial"),
    ("7 days free", "Recurring_Trial")
]

def train_model():
    print("🧠 Training Random Forest Model (TF-IDF)...")
    X = [row[0] for row in training_data]
    y = [row[1] for row in training_data]
    
    # TF-IDF captures "uniqueness" of words better than simple counts
    # Random Forest is more robust to noise than Naive Bayes
    model = make_pipeline(TfidfVectorizer(ngram_range=(1,2)), RandomForestClassifier(n_estimators=100))
    model.fit(X, y)
    
    with open(MODEL_FILE, 'wb') as f: pickle.dump(model, f)
    print("✅ Pro Model Trained.")
    return model

def predict_category(text):
    """
    Hybrid Prediction: Rules -> ML -> Thresholding (Improved)
    """
    if not text or not isinstance(text, str):
        return "Uncategorized", 0.0
    
    text_clean = text.lower()

    # --- LAYER 1: RULE OVERRIDES (Speed & Accuracy) ---
    # Food keywords
    food_keywords = ["swiggy", "zomato", "restaurant", "food", "pizza", "burger", "cafe", "coffee", 
                     "lunch", "dinner", "breakfast", "bakery", "juice", "ice cream", "dominos", "kfc", 
                     "starbucks", "mcd", "mcdonalds", "chai", "tea shop", "diner"]
    if any(word in text_clean for word in food_keywords):
        return "Food", 1.0
    
    # Transport keywords
    transport_keywords = ["uber", "ola", "rapido", "petrol", "fuel", "parking", "bus", "train", 
                         "flight", "metro", "taxi", "cab", "uber eats", "auto", "bike", "delivery",
                         "travel", "car", "service", "mechanic", "gas", "diesel", "automotive", 
                         "transport", "commute", "ride", "journey", "road", "highway"]
    if any(word in text_clean for word in transport_keywords):
        return "Transport", 1.0
    
    # Subscription keywords
    subscription_keywords = ["netflix", "spotify", "youtube premium", "subscription", "apple music", 
                            "prime", "membership", "monthly", "annual", "monthly charge", "app store"]
    if any(word in text_clean for word in subscription_keywords):
        return "Subscription", 1.0
    
    # Shopping keywords (broader set)
    shopping_keywords = ["shoes", "shirt", "dress", "pants", "clothes", "jacket", "jeans", "top", 
                        "myntra", "amazon", "flipkart", "shopping", "store", "mall", "apparel", 
                        "fashion", "footwear", "buy", "purchase", "clothing"]
    if any(word in text_clean for word in shopping_keywords):
        return "Shopping", 1.0
    
    # Electronics keywords
    electronics_keywords = ["phone", "laptop", "gadget", "electronics", "mobile", "iphone", "samsung", 
                          "oneplus", "realme", "computer", "tablet", "watch", "headphones", "airpods"]
    if any(word in text_clean for word in electronics_keywords):
        return "Shopping", 1.0

    # --- LAYER 2: ML PREDICTION (With Lower Threshold) ---
    if not os.path.exists(MODEL_FILE): 
        train_model()
    
    with open(MODEL_FILE, 'rb') as f: 
        model = pickle.load(f)
    
    try:
        prediction = model.predict([text])[0]
        probs = model.predict_proba([text])[0]
        confidence = max(probs)
        
        # --- LAYER 3: RELAXED CONFIDENCE GATE ---
        # Lowered threshold from 0.4 to 0.25 to catch more cases
        # Even if 25% sure, it's better than "Uncategorized"
        if confidence >= 0.25:
            return prediction, confidence
    except Exception:
        pass
    
    # --- LAYER 4: SMART FALLBACK ---
    # If all else fails, use basic heuristics based on frequency
    if "amount" in text_clean or "total" in text_clean or "charge" in text_clean:
        # This looks like a transaction, default to Shopping (most common)
        return "Shopping", 0.2
        
    return "Uncategorized", 0.0

if __name__ == "__main__":
    train_model()
    # Test a complex sentence
    print(predict_category("Debited Rs 500 at PVR Cinemas")) # Should guess Entertainment/Shopping based on patterns