"""Build comparison values without changing the source records."""

import re


# 1. Streets. Replace whole words so Broadway stays Broadway.
STREET_WORDS = {
    "west": "w", "east": "e", "north": "n", "south": "s",
    "northwest": "nw", "northeast": "ne",
    "southwest": "sw", "southeast": "se",
    "street": "st", "road": "rd", "avenue": "ave", "drive": "dr",
    "lane": "ln", "boulevard": "blvd", "court": "ct",
    "suite": "ste", "apartment": "apt",
}


def street_words(value: str | None) -> list[str]:
    text = (value or "").casefold()
    # Ignore dots after letters (W., N.W.) but keep numbers and unit IDs.
    text = re.sub(r"(?<=[a-z])\.", "", text)
    return text.replace(",", " ").split()


def normalize_street(value: str | None) -> str | None:
    words = street_words(value)
    short = [STREET_WORDS.get(word, word) for word in words]
    return " ".join(short) or None


# 2. Names. Preserve brands, cities and campus identifiers.
NAME_WORDS = {"centre": "center", "rehab": "rehabilitation"}


def normalize_name(value: str | None) -> str | None:
    text = (value or "").casefold().replace("&", " and ")
    text = re.sub(r"[\W_]+", " ", text).strip()
    text = re.sub(r"^(the )+", "", text)
    text = re.sub(r"\bhealth care\b", "healthcare", text)
    words = [NAME_WORDS.get(word, word) for word in text.split()]
    return " ".join(words) or None


# 3. Phones. Compare ten US digits. Keep extensions in the raw data.
def normalize_phone(value: str | None) -> str | None:
    text = re.sub(r"(?i)(?:ext(?:ension)?\.?|x|#)\s*\d+\s*$", "", value or "")
    if not re.fullmatch(r"\s*\+?[\d().\s-]+", text):
        return None
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def compare_phones(left: str | None, right: str | None) -> bool | None:
    """Return True for agreement, False for disagreement, None if unknown."""
    a = normalize_phone(left)
    b = normalize_phone(right)
    if a is None or b is None:
        return None
    return a == b


# 4. ZIP codes. Keep leading zeros and never guess corrections.
def normalize_zip(value: str | None) -> str | None:
    match = re.fullmatch(r"([0-9]{5})(?:-?[0-9]{4})?", (value or "").strip())
    return match[1] if match else None


def normalize_place(value: str | None) -> str | None:
    """Ignore case and extra whitespace in a city or state."""
    return " ".join((value or "").casefold().split()) or None
