"""Show paise as rupees."""


def rupees(paise: int) -> str:
    """12345678 paise -> ₹1,23,456.78 (Indian grouping: last 3 digits, then pairs)."""
    whole, cents = divmod(paise, 100)
    head, tail = str(whole)[:-3], str(whole)[-3:]
    pairs = []
    while head:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return f"₹{','.join([*pairs, tail])}.{cents:02d}"
