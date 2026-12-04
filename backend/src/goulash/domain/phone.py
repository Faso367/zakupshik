"""Build dial links for full Russian and international phone numbers."""

import re

_PHONE = re.compile(
    r"(?P<number>\+?(?:[0-9 .\-\u00a0\u202f]|\([0-9]+\))+)"
    r"(?:\s*[,;]?\s*(?:доб(?:авочный)?\.?|ext(?:ension)?\.?|x|#)"
    r"\s*[:=]?\s*(?P<extension>[0-9]{1,10}))?",
    re.IGNORECASE,
)


def phone_href(value: str) -> str | None:
    match = _PHONE.fullmatch(value.strip())
    if match is None:
        return None

    number = match["number"]
    digits = re.sub(r"[^0-9]", "", number)
    if number.startswith("+"):
        if not 10 <= len(digits) <= 15 or digits.startswith("0"):
            return None
    elif len(digits) == 11 and digits.startswith(("7", "8")):
        digits = "7" + digits[1:]
    elif len(digits) == 10 and not digits.startswith("0"):
        digits = "7" + digits
    else:
        return None

    href = f"tel:+{digits}"
    extension = match["extension"]
    return f"{href};ext={extension}" if extension is not None else href
