"""Normalisers for Pakistani tax and contact identifiers.

Each takes what a user might type ("42101-1234567-1", "0300 1234567") and returns the
canonical stored form, or raises ValueError with a message fit to show the user.
"""

import re

_DIGITS = re.compile(r"\D")

# Unit descriptions offered in the UI. To be reconciled with PRAL's UoM reference API in M3.
UOMS: tuple[str, ...] = (
    "Numbers, pieces, units",
    "KG",
    "Gram",
    "MT",
    "Liter",
    "Meter",
    "Square Metre",
    "Cubic Metre",
    "Dozen",
    "Pair",
    "Set",
    "Kilowatt hour",
)

PROVINCES: tuple[str, ...] = (
    "Sindh",
    "Punjab",
    "Khyber Pakhtunkhwa",
    "Balochistan",
    "Islamabad Capital Territory",
    "Gilgit-Baltistan",
    "Azad Jammu and Kashmir",
)


def _blank(v: str | None) -> str | None:
    return v.strip() if v and v.strip() else None


def ntn(v: str | None) -> str | None:
    """7-digit NTN, optionally with its check digit: '1234567' or '1234567-8'."""
    if (v := _blank(v)) is None:
        return None
    d = _DIGITS.sub("", v)
    if len(d) == 7:
        return d
    if len(d) == 8:
        return f"{d[:7]}-{d[7]}"
    raise ValueError("NTN must be 7 digits, optionally followed by a check digit (1234567-8)")


def cnic(v: str | None) -> str | None:
    if (v := _blank(v)) is None:
        return None
    d = _DIGITS.sub("", v)
    if len(d) != 13:
        raise ValueError("CNIC must be 13 digits (42101-1234567-1)")
    return d


def strn(v: str | None) -> str | None:
    if (v := _blank(v)) is None:
        return None
    d = _DIGITS.sub("", v)
    if len(d) != 13:
        raise ValueError("STRN must be 13 digits")
    return d


def hs_code(v: str | None) -> str | None:
    """PCT/HS code stored as '8471.3010'. Accepts '84713010' too."""
    if (v := _blank(v)) is None:
        return None
    d = _DIGITS.sub("", v)
    if len(d) != 8:
        raise ValueError("HS code must have 8 digits (8471.3010)")
    return f"{d[:4]}.{d[4:]}"


def phone_pk(v: str | None) -> str | None:
    """Normalise to E.164. Local mobiles (03001234567) become +923001234567."""
    if (v := _blank(v)) is None:
        return None
    d = _DIGITS.sub("", v)
    if d.startswith("00"):
        d = d[2:]
    elif d.startswith("0") and len(d) == 11:
        d = "92" + d[1:]
    if not 10 <= len(d) <= 15:
        raise ValueError("Phone number looks wrong; use 03001234567 or +923001234567")
    return "+" + d


def province(v: str | None) -> str | None:
    if (v := _blank(v)) is None:
        return None
    for p in PROVINCES:
        if p.lower() == v.lower():
            return p
    raise ValueError(f"Province must be one of: {', '.join(PROVINCES)}")


_UOM_ALIASES = {
    **{
        a: "Numbers, pieces, units"
        for a in (
            "numbers",
            "number",
            "nos",
            "no",
            "pcs",
            "pc",
            "piece",
            "pieces",
            "unit",
            "units",
            "each",
            "ea",
        )
    },
    **{a: "KG" for a in ("kgs", "kilogram", "kilograms")},
    **{a: "Gram" for a in ("g", "gm", "gms", "grams")},
    **{a: "Liter" for a in ("l", "ltr", "litre", "litres", "liters")},
    **{a: "Meter" for a in ("m", "mtr", "metre", "metres", "meters")},
    **{a: "MT" for a in ("ton", "tons", "tonne", "tonnes", "metric ton")},
    "doz": "Dozen",
    "kwh": "Kilowatt hour",
}


def uom(v: str) -> str:
    key = v.strip().lower()
    for u in UOMS:
        if u.lower() == key:
            return u
    if key in _UOM_ALIASES:
        return _UOM_ALIASES[key]
    raise ValueError(f"Unit must be one of: {', '.join(UOMS)}")
