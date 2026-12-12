class Price:
    def amount(self, units):
        return units


class DoublePrice(Price):
    def amount(self, units):
        return 2 * units


def total(units):
    return DoublePrice().amount(units)
