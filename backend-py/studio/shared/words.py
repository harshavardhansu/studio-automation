"""Words in messages for people."""


def many(n: int, one: str, more: str = "") -> str:
    """``1 task``, ``2 tasks``."""
    return f"{n} {one if n == 1 else more or one + 's'}"
