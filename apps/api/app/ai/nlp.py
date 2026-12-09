"""Language helpers for WhatsApp orders in English, Urdu script and Roman Urdu.

Used two ways:
  * on its own, as the offline "heuristic" provider (no model, no key), and
  * as a safety net for the LLM: model-proposed SKUs are checked against the catalogue,
    and unmatched phrases get a second chance through `match_product`.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

NUMBER_WORDS = {
    # English
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "twelve": 12,
    "fifteen": 15,
    "twenty": 20,
    "fifty": 50,
    "hundred": 100,
    "dozen": 12,
    "a": 1,
    "an": 1,
    # Roman Urdu
    "ek": 1,
    "aik": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "panch": 5,
    "paanch": 5,
    "chay": 6,
    "che": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
    "dus": 10,
    "bara": 12,
    "barah": 12,
    "pandrah": 15,
    "bees": 20,
    "pachees": 25,
    "tees": 30,
    "chalees": 40,
    "pachas": 50,
    "pachaas": 50,
    "sau": 100,
    "darjan": 12,
    "darjun": 12,
    # Urdu script
    "ایک": 1,
    "دو": 2,
    "تین": 3,
    "چار": 4,
    "پانچ": 5,
    "چھ": 6,
    "سات": 7,
    "آٹھ": 8,
    "نو": 9,
    "دس": 10,
    "بارہ": 12,
    "بیس": 20,
    "پچاس": 50,
    "سو": 100,
    "درجن": 12,
}

# Everyday words for common goods -> English catalogue words.
SYNONYMS = {
    "chawal": "rice",
    "chawul": "rice",
    "chaawal": "rice",
    "چاول": "rice",
    "basmati": "rice",
    "cheeni": "sugar",
    "chini": "sugar",
    "شکر": "sugar",
    "چینی": "sugar",
    "tel": "oil",
    "تیل": "oil",
    "ghee": "ghee",
    "گھی": "ghee",
    "aata": "flour",
    "atta": "flour",
    "ata": "flour",
    "آٹا": "flour",
    "daal": "lentils",
    "dal": "lentils",
    "دال": "lentils",
    "chai": "tea",
    "patti": "tea",
    "پتی": "tea",
    "چائے": "tea",
    "doodh": "milk",
    "dudh": "milk",
    "دودھ": "milk",
    "namak": "salt",
    "نمک": "salt",
    "sabun": "soap",
    "صابن": "soap",
    "juice": "juice",
    "جوس": "juice",
    "sharbat": "juice",
    "pani": "water",
    "پانی": "water",
    "biscuit": "biscuits",
    "biscuits": "biscuits",
    "بسکٹ": "biscuits",
}

UNIT_WORDS = {
    "kg",
    "kgs",
    "kilo",
    "kilos",
    "kilogram",
    "litre",
    "liter",
    "ltr",
    "l",
    "pcs",
    "pc",
    "piece",
    "pieces",
    "packet",
    "packets",
    "pack",
    "packs",
    "bag",
    "bags",
    "bori",
    "boriyan",
    "carton",
    "cartons",
    "dabba",
    "dabbay",
    "bottle",
    "bottles",
    "ctn",
    "units",
    "unit",
    "کلو",
    "بوری",
    "ڈبے",
    "پیکٹ",
    "x",
}

INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "complaint": (
        "complaint",
        "broken",
        "damaged",
        "kharab",
        "kharaab",
        "toota",
        "tuta",
        "galat",
        "wrong",
        "late",
        "nahi aya",
        "nahi aaya",
        "shikayat",
        "شکایت",
        "خراب",
        "غلط",
        "refund",
        "wapas",
    ),
    "payment": (
        "payment",
        "paid",
        "transfer",
        "transferred",
        "paise bhej",
        "paisay bhej",
        "raqam",
        "jazzcash",
        "easypaisa",
        "raast",
        "cheque",
        "check bheja",
        "ادائیگی",
        "رقم",
        "paise bhej diye",
        "paisay bhej diye",
        "transfer kar",
        "jama kar",
        "jama karwa",
        "ادا کر",
    ),
    "price_inquiry": (
        "price",
        "rate",
        "rates",
        "kitne ka",
        "kitnay ka",
        "kitne ki",
        "kitna",
        "kya rate",
        "qeemat",
        "keemat",
        "how much",
        "cost",
        "قیمت",
        "ریٹ",
        "کتنے",
        "کتنا",
        "quotation",
        "quote",
    ),
    "stock_inquiry": (
        "available",
        "in stock",
        "stock",
        "hai kya",
        "hain kya",
        "milega",
        "milegi",
        "mil jayega",
        "dastiyab",
        "دستیاب",
        "موجود",
        "ملے گا",
    ),
    "order": (
        "order",
        "send",
        "bhej",
        "bhejo",
        "bhejdo",
        "bhej do",
        "bhejain",
        "bhejen",
        "chahiye",
        "chahye",
        "chaiye",
        "chahiay",
        "need",
        "want",
        "deliver",
        "dispatch",
        "de do",
        "dedo",
        "dena",
        "laga do",
        "book",
        "rakh do",
        "بھیج",
        "بھیجیں",
        "چاہیے",
        "آرڈر",
        "دے دیں",
    ),
}


def normalise(text: str) -> str:
    t = text.translate(URDU_DIGITS).lower()
    t = re.sub(r"(\d),(\d{3})", r"\1\2", t)  # 1,000 -> 1000
    t = re.sub(r"(\d+)\s*x\b", r"\1 ", t)  # 10x -> 10
    t = re.sub(
        r"(?<![-\w])(\d+)(kg|kgs|l|ltr|pcs|bags?|ctn)\b", r"\1 \2", t
    )  # 5kg -> 5 kg, not in SKUs
    return re.sub(r"[^\w\s\.؀-ۿ-]", " ", t)


def detect_language(text: str) -> str:
    if re.search(r"[؀-ۿ]", text):
        return "ur"
    roman = {
        "hai",
        "hain",
        "kya",
        "ka",
        "ki",
        "ke",
        "chahiye",
        "bhej",
        "bhejo",
        "aur",
        "mujhe",
        "humein",
        "kitne",
        "kitna",
        "nahi",
        "bhai",
        "jee",
        "ji",
        "kal",
        "aaj",
        "wala",
        "wali",
        "yaar",
        "dena",
        "de",
        "do",
        "bori",
        "kar",
        "diya",
        "di",
        "mein",
        "se",
        "ko",
        "plz",
        "acha",
        "theek",
        "thay",
        "tha",
        "pichli",
        "bohat",
        "abhi",
        "jaldi",
        "kab",
        "aap",
        "apka",
        "hum",
        "wapas",
    }
    words = set(re.findall(r"[a-z]+", text.lower()))
    return (
        "roman_ur"
        if len(words & roman) >= 2 or words & {"chahiye", "bhejo", "bhej", "kitne", "mujhe"}
        else "en"
    )


def detect_intent(text: str) -> str:
    t = " " + normalise(text) + " "
    scores = {
        k: sum(1 for w in words if f" {w} " in t or (len(w) > 4 and w in t))
        for k, words in INTENT_KEYWORDS.items()
    }
    best = max(scores, key=lambda k: scores[k])
    if scores[best] == 0:
        return "other"
    # A price question that also says "send" is still an order once quantities are given.
    if best in ("price_inquiry", "stock_inquiry") and scores["order"] and re.search(r"\d", t):
        return "order"
    return best


@dataclass(frozen=True)
class CatalogItem:
    id: str
    sku: str
    name: str
    uom: str

    def keywords(self) -> set[str]:
        words = set(re.findall(r"[a-z]{3,}", f"{self.sku} {self.name}".lower()))
        return words - {"the", "and", "pack", "kgs", "ltr", "pcs"}


def _typo(tok: str) -> str | None:
    """Common misspellings of everyday words: chawl -> chawal -> rice, cheni -> cheeni."""
    if len(tok) < 4 or not tok.isalpha():
        return None
    best = max(SYNONYMS, key=lambda k: SequenceMatcher(None, tok, k).ratio())
    return SYNONYMS[best] if SequenceMatcher(None, tok, best).ratio() >= 0.8 else None


def _tokens(text: str) -> list[str]:
    out: list[str] = []
    for tok in normalise(text).split():
        tok = SYNONYMS.get(tok) or _typo(tok) or tok
        # "two dozen" / "do darjan" -> 24
        if tok in ("dozen", "darjan", "darjun", "درجن") and out and _number(out[-1]) is not None:
            out[-1] = str(int((_number(out[-1]) or 1) * 12))
            continue
        out.append(tok)
    return out


def match_product(phrase: str, catalog: list[CatalogItem]) -> CatalogItem | None:
    """Best catalogue match for a short phrase ("basmati chawal", "OIL-1L", "cooking oil")."""
    words = set(_tokens(phrase))
    best: tuple[float, CatalogItem | None] = (0.0, None)
    for item in catalog:
        if item.sku.lower() in phrase.lower():
            return item
        kw = item.keywords()
        overlap = len(words & kw)
        fuzzy = max(
            (SequenceMatcher(None, w, k).ratio() for w in words for k in kw if len(w) >= 4),
            default=0.0,
        )
        score = overlap + (fuzzy if fuzzy >= 0.8 else 0)
        if score > best[0]:
            best = (score, item)
    return best[1] if best[0] >= 1 else None


@dataclass
class FoundItem:
    query: str
    qty: float
    item: CatalogItem | None


def _number(tok: str) -> float | None:
    if re.fullmatch(r"\d+(\.\d+)?", tok):
        return float(tok)
    return (
        float(NUMBER_WORDS[tok]) if tok in NUMBER_WORDS and tok not in ("a", "an", "do") else None
    )


def _is_product(tok: str, catalog: list[CatalogItem]) -> bool:
    return any(tok in c.keywords() or tok == c.sku.lower() for c in catalog)


def extract_items(text: str, catalog: list[CatalogItem]) -> list[FoundItem]:
    """Find (quantity, product) pairs: '20 bori chawal aur 5 tel' -> [(20, rice), (5, oil)]."""
    toks = _tokens(text)
    found: list[FoundItem] = []
    used: set[str] = set()
    claimed: set[int] = set()
    for i, tok in enumerate(toks):
        cands = [c for c in catalog if tok in c.keywords() or tok == c.sku.lower()]
        if not cands:
            continue
        # Prefer the product whose other keywords also appear nearby ("cooking oil 1l").
        window = set(toks[max(0, i - 3) : i + 4])
        item = max(cands, key=lambda c: len(c.keywords() & window))
        if item.id in used:
            continue
        # Nearest unclaimed number within 3 words, either side ("20 bori chawal" in Roman
        # Urdu, "چاول ۱۵ بوری" in Urdu script), never reaching past another product.
        qty: float | None = None
        for d in (1, 2, 3):
            for j in (i - d, i + d):  # before wins a tie
                if not 0 <= j < len(toks) or j in claimed or _is_product(toks[j], catalog):
                    continue
                if any(_is_product(toks[k], catalog) for k in range(min(i, j) + 1, max(i, j))):
                    continue
                n = _number(toks[j])
                if (
                    n is None
                    and toks[j] == "do"
                    and j < i
                    and j + 1 < len(toks)
                    and toks[j + 1] in UNIT_WORDS
                ):
                    n = 2.0  # "do bori" = two bags; "bhej do" isn't a number
                if n is not None:
                    qty = n
                    claimed.add(j)
                    break
            if qty is not None:
                break
        used.add(item.id)
        found.append(
            FoundItem(query=" ".join(toks[max(0, i - 2) : i + 1]), qty=qty or 1.0, item=item)
        )
    return found


def numbers_in(text: str) -> list[str]:
    """Every number written in a reply, normalised (1,850.00 -> 1850)."""
    t = text.translate(URDU_DIGITS)
    out = []
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", t):
        n = m.replace(",", "")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.append(n)
    return out
