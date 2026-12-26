"""Bounded food-request interpretation. No catalogue prose enters the planner."""

from __future__ import annotations

import re
import unicodedata

from .policy import ALLERGEN_TERMS

CUISINES = {
    "south indian": "South Indian",
    "north indian": "North Indian",
    "chinese": "Chinese",
    "street food": "Street Food",
    "seafood": "Seafood",
    "dessert": "Desserts",
    "desserts": "Desserts",
    "sweet treat": "Desserts",
    "healthy": "Healthy",
}
NUMBERS = {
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
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "chhah": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
}
WORDS = r"\d+|" + "|".join(NUMBERS)
# Food and dish names are user-language vocabulary. Actual availability and all
# nutritional, price and delivery decisions come from the authenticated MCP.
FOOD = frozenset(
    """
aloo paratha bhel puri butter chicken chettinad kathi roll chilli paneer
chocolate brownie chole bhature crab masala dabeli dal makhani egg biryani
fried rice fish fry fruit custard grilled bowl gulab jamun hyderabadi idli
sambar jeera kadai kung pao lemon dosa medu vada millet khichdi mutton mysore
matar tikka salad pani pav bhaji chikki prawn curry quinoa rasmalai rava upma
rogan josh schezwan sprouts chaat dum hakka noodles manchurian thali coastal
pizza pasta sushi sandwich tofu burger soup ramen falafel kebab ice cream
""".split()
)


FILLER = frozenset(
    """a an the is i'd id i'll i am i'm im we us my me ours
        will want would like love craving have having get find can could you please
        some something food meal lunch dinner breakfast snack dish dishes option
        for of with that which arrives arrive in within min mins minute minutes
        under below than less more over fewer at most max maximum budget up to ₹ rs inr rupees
        order ordering under nice and or vegetarian veg vegan non nonveg jain
        eggetarian light mild spicy hot spice not too less healthy
        make it two one three four five six seven eight nine ten do ek
        portions serving servings portion plate plates vegetarian office team
        recommend whatever they their recommends suggest show list safe quick
        all available any every options choices varieties kinds pick choose
        today delivery deliver delivered get from want without healthy
        kam teekha teekhi tikha chahiye chahie mujhe kuch khana ke andar se
        karo karna kar do lagao jaldi bhejo bhej dena bhai yaar order kijiye
        krdo karlo hai hain favour favourite the my
        to eat my how about around me recommendations restaurant restaurants
        only search anything tonight right now try instead and s what's what a favourite""".split()
)


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().strip().replace("’", "'")
    hindi = {
        "मुझे": "mujhe", "एक": "ek", "दो": "do", "तीन": "teen",
        "चाहिए": "chahiye", "ऑर्डर": "order", "करो": "karo", "भेजो": "bhejo",
        "जल्दी": "jaldi", "हाँ": "haan", "हां": "haan", "जी": "ji",
        "नहीं": "nahi", "नही": "nahi", "कम": "kam", "तीखा": "teekha",
        "तीखी": "teekhi", "डोसा": "dosa", "इडली": "idli", "बिरयानी": "biryani",
        "पनीर": "paneer", "चाट": "chaat", "नूडल्स": "noodles",
    }
    for source, target in hindi.items():
        value = value.replace(source, target)
    value = value.replace("i'm", "i am").replace("i'd", "i would").replace("i'll", "i will")
    return re.sub(r"\s+", " ", value)


def quantity(value: str) -> int:
    return NUMBERS[value] if value in NUMBERS else int(value)


def price_limit(text: str) -> int | None:
    number = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*)"
    limits = []
    for prefix, subtract in [
        (r"under|below|less than|cheaper than", 1),
        (r"up to|within|at most|no more than|not over|maximum|max|budget(?: of)?", 0),
    ]:
        for match in re.finditer(r"\b(?:" + prefix + r")\s*" + number, text):
            if not re.match(r"\s*-?\s*(?:mins?|minutes?)\b", text[match.end() :]):
                limits.append(int(match[1].replace(",", "")) - subtract)
    for match in re.finditer(r"(?:₹|rs\.?|inr)\s*(\d[\d,]*)\s*(?:max(?:imum)?|or less)\b", text):
        limits.append(int(match[1].replace(",", "")))
    for match in re.finditer(number + r"\s*(?:rupees?\s*)?(?:ke andar|se kam)", text):
        limits.append(int(match[1].replace(",", "")) - int("se kam" in match[0]))
    return min(limits, default=None)


def request(text: str) -> dict:
    text = normalize(text)
    text = re.sub(r"\b(biryani|dosa|idli|paratha|thali|vada|roll|rasmalai)s\b", r"\1", text)
    banned: set[str] = set()
    masked = text
    # Collect comma- or conjunction-separated exclusions as a single clause.
    alias = "|".join(
        re.escape(term).replace(r"\ ", "[ -]") for term in sorted(ALLERGEN_TERMS, key=len, reverse=True)
    )
    separator = r"(?:,\s*(?:(?:and|or)\s+)?|/|\band\b|\bor\b)"
    group = rf"(?:{alias})\b(?:\s*{separator}\s*(?:{alias})\b)*"
    exclusion = (
        r"without|avoid|no(?!\s+more\s+than\b)|allergic to|allerg(?:y|ies) to|free of|free from|"
        r"excluding|can't (?:eat|have)|cannot (?:eat|have)"
    )
    patterns = [
        rf"\b(?:{exclusion})\s+(?:(?:any|all)\s+)?({group})",
        rf"\b({group})[ -]free\b",
        rf"\b({group})\s+allerg(?:y|ies)\b",
    ]
    for pattern in patterns:
        for m in re.finditer(pattern, text):
            for term in re.findall(rf"\b({alias})\b", m[1]):
                banned.update(ALLERGEN_TERMS[term.replace("-", " ")])
            masked = masked.replace(m[0], " ")
    req: dict = {"quantity": 1, "allergens": sorted(banned)}
    nonveg = r"\bnon[ -]?veg(?:etarian)?\b"
    if re.search(r"\bjain\b", text):
        req["diet"] = "jain"
    elif re.search(r"\b(?:vegetarian|veg)\b", re.sub(nonveg, "", text)):
        req["diet"] = "veg"
    elif re.search(r"\beggetarian\b", text):
        req["diet"] = "eggetarian"
    elif re.search(nonveg, text):
        req["diet"] = "nonveg"
    budget = price_limit(text)
    if budget is not None:
        req["max_total"] = budget
    eta = re.findall(r"(?:(under|below|less than|fewer than)\s+)?\b(\d+)\s*[- ]?\s*(?:minutes?|mins?)\b", text)
    if eta:
        req["max_eta_minutes"] = min(max(0, int(amount) - bool(strict)) for strict, amount in eta)
    if re.search(r"\b(?:less spicy|not (?:too )?spicy|less spice|mild|light|kam teekha)\b", text):
        req["max_spice"] = 2
    elif re.search(r"\b(?:spicy|hot and spicy|teekha|teekhi|tikha)\b", text):
        req["min_spice"] = 4
    for word, cuisine in CUISINES.items():
        if re.search(rf"\b{word}\b", text):
            req["cuisine"] = cuisine
            masked = re.sub(rf"\b{word}\b", "", masked)
            break

    restaurant = re.search(
        r"\bfrom\s+([\w' -]+?)(?:[,!.?]|\s+(?:under|within|please|with|without|in \d+ minutes)\b|$)",
        masked,
    )
    if restaurant:
        req["restaurant"] = restaurant[1].strip()
        masked = masked.replace(restaurant[0], " ")
    count = (
        re.search(rf"\bfor ({WORDS})\b(?!\s*(?:rupees|minutes|mins))", text)
        or re.search(rf"\b({WORDS})\s+(?:portions?|servings?|plates?)\b", text)
        or re.search(rf"\b({WORDS})\s+(?=(?:{'|'.join(sorted(FOOD))})\b)", text)
    )
    if count:
        req["quantity"] = quantity(count[1])
    tokens = re.findall(r"[^\W\d_]+", re.sub(r"\bno more than\b", "", masked))
    dish = [w for w in tokens if w in FOOD]
    if dish:
        req["query"] = " ".join(dish)
    if re.search(
        r"\b(vegan|halal|kosher|keto|diabetic|celiac|low sodium|organic|sugar[- ]free)\b",
        masked,
    ):
        req["unsupported"] = True
    unknown_exclusion = re.search(rf"\b(?:{exclusion})\s+\w+", masked)
    unknown_free_from = re.search(r"\b(?:\w+-free|(?!(?:be|is|are|was|were|for|delivery|s)\b)\w+ free)\b", masked)
    if unknown_exclusion or unknown_free_from:
        req["unsupported"] = True
    # Reject unrecognised tails in compound allergy lists.
    if any(
        re.search(
            r"^\s*(?:\band\b|\bor\b|,|/)\s*(?!(?:i|order|get|show|find|please|no|"
            r"without|avoid|under|within|less|spicy|mild|vegetarian|jain)\b)\w+",
            text[m.end() :],
        )
        for pat in patterns
        for m in re.finditer(pat, text)
    ):
        req["unsupported"] = True
    if re.search(
        r"\b(?:allerg\w*|intoleran\w*|sensitiv\w*|free from|except|excluding|can.t eat|cannot eat|mustn.t eat)\b",
        masked,
    ):
        req["unsupported"] = True
    # Unknown ingredients and conditions must not be silently dropped just
    # because another piece of the sentence (e.g. a price) was understood.
    unknown = [w for w in tokens if w not in FOOD and w not in FILLER]
    if unknown and (req["allergens"] or set(req) - {"quantity", "allergens"}):
        req["uncertain"] = True
    if re.search(r"\b(?:and|with) (?:a side of|another|an? )\b", text):
        req["compound"] = True
    return req
