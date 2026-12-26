def mask_number(value: str | None) -> str | None:
    """Hide all but the last four characters of an account or mobile number."""
    if not value:
        return value
    if len(value) <= 4:
        return "X" * len(value)
    return "X" * (len(value) - 4) + value[-4:]
