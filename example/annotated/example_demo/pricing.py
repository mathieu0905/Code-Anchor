# === File Annotation ===
# file: pricing.py
# classes:
#   - DoublePrice (inherits: Price)
#       methods: amount
#       used by: total
#   - Price
#       methods: amount
# functions:
#   - total (used by: checkout)
#       returns: call(...)
# imported by:
#   - shop.py
# === File Annotation ===
# === Class Annotation ===
# class Price
# methods: amount
# === Class Annotation ===
class Price:
# === Function Annotation ===
# method Price.amount
# parent: Price
# used by: total
# returns: name(units)
# === Function Annotation ===
    def amount(self, units):
        return units


# === Class Annotation ===
# class DoublePrice (inherits: Price)
# methods: amount
# used by: total
# === Class Annotation ===
class DoublePrice(Price):
# === Function Annotation ===
# method DoublePrice.amount
# parent: DoublePrice
# used by: total
# returns: BinOp
# === Function Annotation ===
    def amount(self, units):
        return 2 * units


# === Function Annotation ===
# function total
# used by: checkout
# returns: call(...)
# === Function Annotation ===
def total(units):
    return DoublePrice().amount(units)
