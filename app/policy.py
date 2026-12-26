"""Catalogue-backed rules shared by discovery, cart mutation and checkout."""
from __future__ import annotations

import math
import re


class CommerceError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


GROUP_TTL = 24 * 3600
CENTRES = {
    "Bengaluru": (12.9716, 77.5946), "Chennai": (13.0827, 80.2707),
    "Mumbai": (19.0760, 72.8777), "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867), "Pune": (18.5204, 73.8567),
}
ALLERGENS = {
    "peanut": ["peanuts", "groundnut", "groundnuts"],
    "tree_nut": ["tree nuts", "tree nut", "tree_nuts", "cashew", "cashews", "almond", "almonds", "walnut", "walnuts", "pistachio", "pistachios"],
    "dairy": ["milk", "lactose"], "gluten": ["wheat"],
    "egg": ["eggs"], "soy": ["soya", "soybean", "soybeans"],
    "shellfish": ["shrimp", "prawn", "prawns", "crustaceans"],
}
ALLERGEN_TERMS = {
    term: (label,) for label, aliases in ALLERGENS.items() for term in (label, *aliases)
}
ALLERGEN_TERMS.update(nut=("peanut", "tree_nut"), nuts=("peanut", "tree_nut"))
DIETS = ["nonveg", "eggetarian", "veg", "jain"]


def integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise CommerceError("invalid_input", f"{name} must be an integer from {low} to {high}.")
    return value


def city_name(value):
    if isinstance(value, str):
        city = value.strip().casefold()
        city = {"bangalore": "bengaluru", "new delhi": "delhi"}.get(city, city)
        for canonical in CENTRES:
            if city == canonical.casefold():
                return canonical
    raise CommerceError("unsupported_city", "Choose one of " + ", ".join(CENTRES) + ".")


def diet_name(value):
    name = re.sub(r"[-_ ]", "", str(value).lower())
    name = {"vegetarian": "veg", "nonvegetarian": "nonveg", "egg": "eggetarian"}.get(name, name)
    if name not in DIETS:
        raise CommerceError("unsupported_diet", "Supported diets are veg, nonveg, eggetarian and jain.")
    return name


def allergens_list(values):
    if not isinstance(values, list) or len(values) > 40:
        raise CommerceError("invalid_allergens", "Provide allergens as a list.")
    keys = set()
    for raw in values:
        item = str(raw).strip().lower().replace("-", " ")
        labels = ALLERGEN_TERMS.get(item)
        if not labels:
            raise CommerceError("unsupported_allergen", "The catalogue cannot verify this allergen. Supported allergens: " + ", ".join(ALLERGENS) + ".")
        keys.update(labels)
    return sorted(keys)


def profile_fields(fields):
    city = city_name(fields.get("city", "Bengaluru"))
    lat, lng = fields.get("lat"), fields.get("lng")
    if lat is None and lng is None:
        lat, lng = CENTRES[city]
    if not all(type(v) in (float, int) and math.isfinite(v) and abs(v) <= bound for v, bound in [(lat, 90), (lng, 180)]):
        raise CommerceError("invalid_coordinates", "Supply both latitude and longitude in degrees.")
    address = fields.get("address") or ""
    if not isinstance(address, str) or len(address) > 300:
        raise CommerceError("invalid_address", "Supply an address of up to 300 characters.")
    return dict(city=city, diet=diet_name(fields.get("diet", "nonveg")),
                allergens=allergens_list(fields.get("allergens", [])),
                budget=integer(fields.get("budget", 2000), "Budget in rupees", 1, 1000000),
                address=address.strip(), lat=lat, lng=lng)


def merge_constraints(base, new):
    if new is None:
        return dict(base)
    limits = {"max_total": (0, 1000000), "max_price": (0, 1000000),
              "max_eta_minutes": (0, 10000), "min_spice": (0, 5), "max_spice": (0, 5)}
    if not isinstance(new, dict) or set(new) - ({"allergens", "diet"} | set(limits)):
        raise CommerceError("invalid_constraints", "Unknown cart constraint.")
    out = dict(base)
    for key, value in new.items():
        if value is None:
            continue
        if key == "allergens":
            out[key] = sorted(set(base.get(key, [])) | set(allergens_list(value)))
        elif key == "diet":
            out[key] = max(base.get(key, "nonveg"), diet_name(value), key=DIETS.index)
        else:
            value = integer(value, key, *limits[key])
            combine = max if key == "min_spice" else min
            out[key] = combine(value, base.get(key, value))
    return out


def restrictions(profile, extra=None):
    return merge_constraints({"diet": profile["diet"], "allergens": profile["allergens"],
                              "max_total": profile["budget"]}, extra)


def violation(dish, rules):
    diet = rules["diet"]
    allergens = dish["allergens"]
    if dish["veg_type"] not in ("veg", "egg", "nonveg") or not isinstance(allergens, list) or any(
        not isinstance(label, str) or label not in ALLERGENS for label in allergens
    ):
        return CommerceError("unverified_dish", "The catalogue cannot verify this dish's diet or allergen labels.", 409)
    if (diet in ("veg", "jain") and dish["veg_type"] != "veg"
        or diet == "jain" and not dish["jain_friendly"]
        or diet == "eggetarian" and dish["veg_type"] == "nonveg"):
        return CommerceError("diet_conflict", f"{dish['name']} is incompatible with the {diet} diet.")
    forbidden = set(allergens) & set(rules["allergens"])
    if forbidden:
        return CommerceError("allergen_conflict", f"{dish['name']} contains {', '.join(sorted(forbidden))}.")
    if dish["price"] > rules.get("max_price", rules["max_total"]):
        return CommerceError("price_limit", "This item exceeds the price limit.")
    if dish["eta_minutes"] > rules.get("max_eta_minutes", math.inf):
        return CommerceError("eta_limit", "This item exceeds the delivery time limit.")
    if not rules.get("min_spice", 0) <= dish["spice_level"] <= rules.get("max_spice", 5):
        return CommerceError("spice_limit", "This item falls outside the requested spice range.")
    return None


def travel_minutes(restaurant, profile):
    lat1, lat2 = map(math.radians, (profile["lat"], restaurant["lat"]))
    dlat = lat2 - lat1
    dlng = math.radians(restaurant["lng"] - profile["lng"])
    a = math.sin(dlat / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2)**2
    km = 2 * 6371 * math.asin(math.sqrt(min(1, a)))
    return math.ceil(km / 25 * 60)
