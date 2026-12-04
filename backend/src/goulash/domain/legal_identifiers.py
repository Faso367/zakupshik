"""Check Russian legal identifiers independently of the source and storage."""

import re


def valid_identifier(kind: str, value: str) -> bool:
    if not 10 <= len(value) <= 15 or re.fullmatch(r"[0-9]+", value) is None or not value.strip("0"):
        return False

    digits = tuple(map(int, value))

    def checksum(weights):
        return sum(digit * weight for digit, weight in zip(digits, weights)) % 11 % 10

    if kind == "inn":
        if len(digits) == 10:
            return digits[-1] == checksum((2, 4, 10, 3, 5, 9, 4, 6, 8))
        if len(digits) == 12:
            return (
                digits[-2] == checksum((7, 2, 4, 10, 3, 5, 9, 4, 6, 8))
                and digits[-1] == checksum((3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8))
            )
    if kind == "ogrn" and len(digits) in (13, 15):
        return int(value[:-1]) % (11 if len(digits) == 13 else 13) % 10 == digits[-1]
    return False
