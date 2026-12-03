def estimate_tokens(text):
    """Conservative, offline estimate based on UTF-8 size, including non-ASCII."""
    return (len(text.encode("utf-8")) + 2) // 3
