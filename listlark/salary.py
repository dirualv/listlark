"""Salaries as data, not as text.

A salary is None (not published), or

    {"min": 95000.0, "max": 135000.0, "currency": "EUR", "period": "YEAR"}

with `min` <= `max` (equal when the site gives a single figure), `currency` an ISO code or whatever symbol the site
used ("" if unknown) and `period` one of "YEAR", "MONTH", "WEEK", "DAY", "HOUR" or "" (not said, but too much for less
than a year), or, when a site publishes something that is not a figure, or figures that are not clear,

    {"text": "Competitive"}, {"text": "$45 - $60"}

A salary read in the text of an offer may give one end alone ("from 50,000"): then it has `"only": "min"` (or
`"max"`, for "up to 60,000"), and both figures are that one.

The offers that pay less than the user's minimum are set aside, so a figure read wrongly is worse than one that is not
read: figures are only given when everything that is said with them is understood (the currency, the thousands, by what
they are paid). Anything else stays as the site wrote it.

How a salary is written for the reader (thousands, symbols, "per month") is decided where it is shown.
"""

import math
import re

from .text import clean, norm

# A figure, its whole part and its decimals: 61250, 61,250, 61.250, 61 250, 61’250, 6,12,500 (in India), 12.50
FIGURE = r"(\d{1,3}(?:[.,'’\s]\d{3})+|\d{1,2}(?:,\d\d)+,\d{3}|\d+)(?:[.,](\d\d?))?(?!\d)"

# The signs of the currencies, as LinkedIn and most sites write them: a bare "$" is the US dollar, and the others say
# their country. The signs that several currencies share ("kr", "Rs") are left out
SIGNS = {
    "€": "EUR", "£": "GBP", "$": "USD", "US$": "USD", "CA$": "CAD", "C$": "CAD", "AU$": "AUD", "A$": "AUD",
    "NZ$": "NZD", "HK$": "HKD", "SG$": "SGD", "S$": "SGD", "NT$": "TWD", "MX$": "MXN", "R$": "BRL", "¥": "JPY",
    "CN¥": "CNY", "₹": "INR", "₩": "KRW", "₪": "ILS", "₱": "PHP", "₫": "VND", "₺": "TRY", "₴": "UAH", "฿": "THB",
    "zł": "PLN", "Kč": "CZK"}
# The currencies known by their code, and how many thousands of each it takes for a figure that does not say its period
# to be a year's pay: more than nearly anybody earns in a month there, less than most do in a year. The ones that are
# written with three decimals (KWD, TND…) are left out: their "950.000" is not 950 thousand
_A_YEAR_FROM = {
    "AED": 50, "ARS": 6_000, "AUD": 20, "BGN": 10, "BRL": 40, "CAD": 20, "CHF": 25, "CLP": 5_000, "CNY": 60,
    "COP": 20_000, "CRC": 3_000, "CZK": 200, "DKK": 120, "EGP": 100, "EUR": 10, "GBP": 10, "HKD": 100, "HUF": 3_000,
    "IDR": 60_000, "ILS": 60, "INR": 300, "ISK": 3_000, "JPY": 1_500, "KES": 500, "KRW": 15_000, "MAD": 50,
    "MXN": 120, "MYR": 20, "NGN": 3_000, "NOK": 200, "NZD": 20, "PEN": 20, "PHP": 250, "PKR": 600, "PLN": 45,
    "QAR": 50, "RON": 40, "RSD": 700, "SAR": 50, "SEK": 150, "SGD": 25, "THB": 200, "TRY": 300, "TWD": 300,
    "UAH": 250, "USD": 20, "UYU": 300, "VND": 100_000, "ZAR": 150}
_CURRENCY = re.compile("|".join(re.escape(sign) for sign in sorted(SIGNS, key=len, reverse=True))
                       + rf"|(?<![A-Za-z])(?:{'|'.join(_A_YEAR_FROM)}|(?i:eur(?:os?)?))(?![A-Za-z])")

# How each period is said, as `norm` leaves it: in one word, and after "/" or "per"
_PERIODS = {
    "HOUR": (r"hourly|stundlich", r"h|hr|hour|hora|std|stunde|heure|ora|uur|godz"),
    "DAY": (r"daily|taglich", r"d|day|dia|tag|jour|giorno|dag|dzien"),
    "WEEK": (r"weekly|wochentlich|semanal(?:es)?", r"wk|week|semana|woche|semaine|settimana|tydzien"),
    "MONTH": (r"monthly|monatlich|mensual(?:es)?", r"mo|month|mes|monat|mois|mese|maand|mies"),
    "YEAR": (r"yearly|annual(?:ly)?|jahrlich|anual(?:es)?|p\.? ?a", r"y|yr|year|annum|ano|jahr|an|anno|jaar|rok"),
}
_PER = r"(?:/\s?|(?<![\w-])(?:per|an?|pro|im|am|al|a la|por|par) )"
_ANY_PERIOD = "|".join(rf"(?<![\w-])(?:{word})\b|{_PER}(?:{unit})\b" for word, unit in _PERIODS.values())
# What before a period says how much one works, or when one is paid: "40 hours per week", "bi weekly", "paid monthly"
_OF_SOMETHING_ELSE = r"\b(\d+h|hours?|hrs?\.?|horas|stunden|days|shifts?|semi|bi|twice|paid)[ (]+"

LEAST_A_YEAR = 1000             # a year's pay below this was written in thousands

# A text about pay, as `_marked` leaves it: one amount of money or a range, and nothing that is not understood
_AMOUNT = rf"{FIGURE}(?:\s?(k|mil|tsd)\b\.?)?"
_MONEY = rf"(?:¤\w+¤\s?)?{_AMOUNT}(?:\s?¤\w+¤)?(?:\s?(?:gross|brutto|brut[oa]s?)\b)?(?:\s?(?:{_ANY_PERIOD})\.?)?"
_PAY = re.compile(rf"(?:(?:base )?(?:salary|pay)(?: range)?:? )?{_MONEY}(?:\s?(?:[-–—]|to\b|bis\b|a\b)\s?{_MONEY})?")
_HAS_MONEY = re.compile(r"¤\s?\d|\d\s?(?:(?:k|mil|tsd)\b\.?\s?)?¤")


def figure(whole, decimals=""):
    """The number that the two parts of a `FIGURE` make: ("61.250", "5") → 61250.5."""
    return float(re.sub(r"\D", "", whole) + f".{decimals or 0}")


def _number(x, period):
    """What a site gives as a figure, or None if it is not one. In a text, "45.000" is 45 thousand; by the hour, the
    dot is a decimal point: "38.461"."""
    written = re.fullmatch(FIGURE, x.strip()) if isinstance(x, str) and (period != "HOUR" or "," in x) else None
    try:
        x = figure(*written.groups()) if written else float(str(x))
    except ValueError:
        return None
    return x if x > 0 else None


def period_named(text):
    """The period that some words name: "HOUR", "/hr", "per-day-wage", "Hourly pay range" (but not "40 hours per
    week", "bi-weekly" or "paid monthly"). "" if they name none, or several."""
    text = re.sub(_OF_SOMETHING_ELSE, r"\1-", norm(text).strip())
    named = [period for period, (word, unit) in _PERIODS.items()
             if re.fullmatch(rf"{_PER}?(?:{unit})", text)
             or re.search(rf"(?<![\w-])(?:{word}|per[ _-](?:{unit}))\b", text)]
    return named[0] if len(named) == 1 else ""


def make(minimum, maximum=None, currency="", period=""):
    """A salary from the figures a site gives, or None if it gives none. `period`: by what they are paid, as the site
    says it. If it is not one of ours ("semi-month-salary") or it cannot be true, the figures are only a text."""
    currency, named = str(currency or "").upper(), period_named(period)
    a, b = _number(minimum, named), _number(maximum, named)
    if a is None and b is None:
        return None
    a, b = sorted((a or b, b or a))
    a_year = _A_YEAR_FROM.get(currency, math.inf if re.fullmatch("[A-Z]{3}", currency) else 10)
    least = {"YEAR": LEAST_A_YEAR, "": 1000 * a_year}.get(named, 0)
    if (period and not named) or b < least:
        amount = f"{a:.10g}" if a == b else f"{a:.10g}–{b:.10g}"
        return {"text": f"{amount} {currency}".strip() + (f", {str(period).lower()}" if period else "")}
    return {"min": a, "max": b, "currency": currency, "period": named}


def _marked(text):
    """A text as `norm` leaves it, with every currency as its code between two marks: "CA$90K" → "¤cad¤90k"."""
    return norm(_CURRENCY.sub(lambda m: f"¤{SIGNS.get(m[0], m[0][:3])}¤", text))


def has_money(text):
    """Is there an amount of money in a line? In "CHF 95,000/yr", yes; in "2 connections work here", no."""
    return bool(_HAS_MONEY.search(_marked(text)))


def _read(phrase):
    """The salary that a phrase gives (as `_marked` leaves it), or None if anything in it is not clear."""
    currencies = set(re.findall(r"¤(\w+)¤", phrase))
    periods = {period_named(said) for said in re.findall(_ANY_PERIOD, phrase)}
    if not _PAY.fullmatch(phrase) or len(currencies) > 1 or len(periods) > 1:
        return None
    ends = [(figure(whole, decimals), bool(thousands)) for whole, decimals, thousands in re.findall(_AMOUNT, phrase)]
    (low, low_in_k), (high, high_in_k) = ends[0], ends[-1]
    if low_in_k or (high_in_k and low < high):          # "60–100k": the thousands are said once, for both
        low = round(low * 1000, 2)
    if high_in_k:
        high = round(high * 1000, 2)
    if not low <= high <= 10 * low:                     # "45–50.000 €": said once too, but not so clearly
        return None
    return make(low, high, "".join(currencies), "".join(periods))


def from_text(text):
    """"Base salary range 123.000,00 €/year - 210.000,00 €/year" → 123,000 to 210,000 EUR a year.

    None if `text` is empty; {"text": …} if it has no figures, or none that is clear.
    """
    plain = clean(text)
    if not plain:
        return None
    parts = re.split(r"\s?[•·|]\s?", _marked(plain))                    # "Easy Apply · $50/hr - $70/hr"
    paid = [part for part in parts if _HAS_MONEY.search(part)] or parts
    salary = _read(paid[0]) if len(paid) == 1 else None
    return salary if salary and "min" in salary else {"text": plain}
