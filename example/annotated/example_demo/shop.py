# === File Annotation ===
# file: shop.py
# functions:
#   - checkout (invokes: total)
#       returns: call(total)
# imports:
#   - pricing.py:total
# === File Annotation ===
from pricing import total


# === Function Annotation ===
# function checkout
# invokes: total
# returns: call(total)
# === Function Annotation ===
def checkout(count):
    return total(count)
