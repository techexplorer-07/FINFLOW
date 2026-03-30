import matplotlib.pyplot as plt
import io
from ml_engine import predict_category

def generate_spending_pie_chart(receipts_data, persona="standard"):
    """
    Creates a Pie Chart. The TITLE changes based on the Persona.
    Uses ml_engine.predict_category() for consistent, robust categorization.
    """
    if not receipts_data:
        return None

    # 1. Group Data by Category
    category_totals = {}
    for r in receipts_data:
        item = r.get('item', '')
        amount = r.get('amount', 0)
        
        # Try to extract category from item name first (if it's already prefixed)
        # Format: "Category: description" or "Category - description"
        cat = None
        if ": " in item and not item.startswith("http"):
            parts = item.split(": ", 1)
            if len(parts[0]) < 30:  # Category names shouldn't be too long
                potential_cat = parts[0].strip()
                # If it looks like a category (capitalized, not too many words)
                if potential_cat[0].isupper() and len(potential_cat.split()) <= 2:
                    cat = potential_cat
        
        # If no explicit category found, use ML to predict
        if not cat:
            cat, confidence = predict_category(item)
        
        # Add to totals
        category_totals[cat] = category_totals.get(cat, 0) + amount

    # 2. Dynamic Titles based on Persona
    titles = {
        "standard": "Monthly Expense Breakdown",
        "billionaire": "Capital Misallocation Report",
        "villain": "Money You Set On Fire 🔥",
        "dad": "List of Disappointments",
        "gamer": "Gold Wasted on Useless Loot",
    }
    chart_title = titles.get(persona, f"{persona}'s Analysis")

    # 3. Create Plot
    labels = list(category_totals.keys())
    sizes = list(category_totals.values())
    
    # Define colors for each category type
    color_map = {
        "Food": "#ff9999",
        "Transport": "#66b3ff",
        "Shopping": "#99ff99",
        "Subscription": "#ffcc99",
        "Recurring_Autopay": "#c2c2f0",
        "Recurring_Trial": "#ffb3e6",
        "Uncategorized": "#d3d3d3",
    }
    
    colors = [color_map.get(label, "#ffd700") for label in labels]

    fig, ax = plt.subplots(figsize=(8, 6))
    wedges, texts, autotexts = ax.pie(sizes, labels=labels, autopct='%1.1f%%', 
                                        startangle=140, colors=colors)
    
    # Make labels more readable
    for text in texts:
        text.set_fontsize(10)
        text.set_fontweight('bold')
    
    for autotext in autotexts:
        autotext.set_color('white')
        autotext.set_fontweight('bold')
        autotext.set_fontsize(9)
    
    ax.set_title(chart_title, fontsize=14, fontweight='bold', pad=20)

    # Save to memory (not disk) to send faster
    buf = io.BytesIO()
    plt.savefig(buf, format='png', bbox_inches='tight', dpi=100)
    buf.seek(0)
    plt.close()
    
    return buf