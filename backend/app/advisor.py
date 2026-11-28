"""
Shopping advisor: turns a shopper's plain-language need into a short, explained
shortlist so they can buy without comparing dozens of products themselves.

Design notes
- Deterministic (no LLM call): instant, works when the LLM is rate-limited, and
  cannot invent specifications. Every product claim comes from the product's own
  name/tags; general buying advice is phrased as general advice.
- Asks at most ONE clarifying question per topic, then always recommends.
- Returns three roles: best match, best value, step-up — all inside the budget.
"""
from __future__ import annotations

import difflib
import math
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache

try:
    from . import learning as _learning
except ImportError:  # running as a top-level module
    import learning as _learning
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Knowledge: use cases, priorities, product features, product-type guides
# ---------------------------------------------------------------------------

USE_CASES: Dict[str, Dict[str, Any]] = {
    "gym": {"label": "the gym", "words": ["gym", "workout", "work out", "weights", "lifting", "crossfit", "exercise", "fitness"]},
    "running": {"label": "running", "words": ["running", "run ", "jogging", "jog", "marathon", "treadmill"]},
    "yoga": {"label": "yoga", "words": ["yoga", "pilates", "stretching"]},
    "office": {"label": "work", "words": ["office", "work", "meetings", "zoom", "calls", "professional", "wfh", "work from home"]},
    "study": {"label": "studying", "words": ["study", "studying", "college", "school", "exam", "university", "class", "notes"]},
    "commute": {"label": "your commute", "words": ["commute", "metro", "bus", "train", "daily travel", "traffic"]},
    "travel": {"label": "travel", "words": ["travel", "trip", "flight", "vacation", "holiday", "airport", "journey"]},
    "gaming": {"label": "gaming", "words": ["gaming", "game", "games", "gamer", "ps5", "xbox", "pc gaming", "stream"]},
    "outdoor": {"label": "outdoor use", "words": ["outdoor", "trek", "trekking", "hiking", "camping", "rain", "monsoon", "beach"]},
    "formal": {"label": "formal occasions", "words": ["formal", "wedding", "party", "interview", "suit", "ceremony"]},
    "casual": {"label": "everyday wear", "words": ["casual", "everyday wear", "daily wear", "college wear"]},
    "driving": {"label": "driving", "words": ["driving", "drive", "road trip", "bike ride", "riding"]},
    "gift": {"label": "a gift", "words": ["gift", "present", "birthday", "anniversary", "for my dad", "for my mom", "for dad", "for mom",
                                          "for my father", "for my mother", "for my wife", "for my husband", "for my brother",
                                          "for my sister", "for my friend", "for my son", "for my daughter", "for him", "for her"]},
    "home": {"label": "home", "words": ["home", "bedroom", "living room", "relax", "relaxing"]},
}

PRIORITIES: Dict[str, Dict[str, Any]] = {
    "comfort": {"label": "comfort", "words": ["comfort", "comfortable", "soft", "cushion", "long hours", "all day"]},
    "battery": {"label": "battery life", "words": ["battery", "charge", "charging", "long lasting battery"]},
    "durability": {"label": "durability", "words": ["durable", "long lasting", "last long", "sturdy", "strong", "tough", "rough use"]},
    "lightweight": {"label": "light weight", "words": ["light", "lightweight", "portable", "compact", "easy to carry"]},
    "sound": {"label": "sound quality", "words": ["sound", "bass", "audio quality", "music", "clear sound"]},
    "style": {"label": "looks", "words": ["stylish", "style", "look good", "looks", "fashion", "trendy", "premium look"]},
    "value": {"label": "value for money", "words": ["cheap", "affordable", "budget", "value for money", "low price", "economical"]},
    "quiet": {"label": "blocking noise", "words": ["noise", "quiet", "focus", "silence", "noisy"]},
}

# Feature phrases that actually appear in catalog names/tags, explained for a
# first-time buyer, and which use cases / priorities they help.
FEATURES: List[Dict[str, Any]] = [
    {"key": "anc", "match": ["noise cancelling", "noise-cancelling", "anc"], "label": "Noise cancelling",
     "benefit": "blocks out traffic, office chatter and engine hum so you can hear clearly at lower volume",
     "good_for": ["commute", "travel", "office", "study"], "priorities": ["quiet", "sound"]},
    {"key": "tws", "match": ["true wireless", "tws"], "label": "Truly wireless",
     "benefit": "no cable at all, so nothing snags while you move",
     "good_for": ["gym", "running", "commute"], "priorities": ["lightweight"]},
    {"key": "overear", "match": ["over-ear", "over ear"], "label": "Over-ear cushions",
     "benefit": "the pads sit around your ears, which is the most comfortable style for long sessions",
     "good_for": ["office", "study", "gaming", "travel", "home"], "priorities": ["comfort", "sound"]},
    {"key": "fastcharge", "match": ["fast charge", "fast-charge", "fast charging", "quick charge"], "label": "Fast charging",
     "benefit": "a short top-up gives you hours of use when you are in a hurry",
     "good_for": ["travel", "commute", "office"], "priorities": ["battery"]},
    {"key": "wireless", "match": ["wireless", "bluetooth"], "label": "Wireless",
     "benefit": "connects over Bluetooth, no cable to your phone",
     "good_for": ["gym", "commute", "travel"], "priorities": []},
    {"key": "waterres", "match": ["water-resistant", "water resistant", "sweat-proof", "sweatproof"], "label": "Water-resistant",
     "benefit": "copes with sweat and light rain",
     "good_for": ["gym", "running", "outdoor", "commute", "travel"], "priorities": ["durability"]},
    {"key": "waterproof", "match": ["waterproof"], "label": "Waterproof",
     "benefit": "keeps water out even in heavy rain",
     "good_for": ["outdoor", "travel", "running"], "priorities": ["durability"]},
    {"key": "nonslip", "match": ["non-slip", "non slip", "anti-slip", "grip"], "label": "Non-slip grip",
     "benefit": "stays put instead of sliding while you hold a pose or lift",
     "good_for": ["yoga", "gym", "home"], "priorities": ["comfort"]},
    {"key": "thick", "match": ["extra-thick", "extra thick", "thick"], "label": "Extra-thick padding",
     "benefit": "more cushioning for knees, wrists and joints — kinder for beginners",
     "good_for": ["yoga", "home", "gym"], "priorities": ["comfort"]},
    {"key": "memoryfoam", "match": ["memory foam"], "label": "Memory foam",
     "benefit": "moulds to your shape so it stays comfortable for hours",
     "good_for": ["office", "home", "running", "casual"], "priorities": ["comfort"]},
    {"key": "fullgrain", "match": ["full-grain", "full grain"], "label": "Full-grain leather",
     "benefit": "the toughest grade of leather — it lasts for years and ages nicely",
     "good_for": ["office", "formal", "gift"], "priorities": ["durability", "style"]},
    {"key": "leather", "match": ["leather"], "label": "Leather",
     "benefit": "a classic, durable material that looks smart",
     "good_for": ["office", "formal", "gift"], "priorities": ["style", "durability"]},
    {"key": "ergonomic", "match": ["ergonomic"], "label": "Ergonomic shape",
     "benefit": "designed to reduce strain on wrists, neck or back over long use",
     "good_for": ["office", "study", "gaming"], "priorities": ["comfort"]},
    {"key": "insulated", "match": ["insulated", "double-walled", "double walled", "vacuum"], "label": "Insulated",
     "benefit": "keeps drinks cold or hot for hours",
     "good_for": ["gym", "office", "travel", "outdoor", "commute"], "priorities": ["durability"]},
    {"key": "rfid", "match": ["rfid"], "label": "RFID blocking",
     "benefit": "shields contactless cards from being skimmed in crowds",
     "good_for": ["travel", "commute"], "priorities": ["durability"]},
    {"key": "polarized", "match": ["polarized", "polarised"], "label": "Polarised lenses",
     "benefit": "cuts glare from roads, water and glass so your eyes strain less",
     "good_for": ["driving", "outdoor", "travel"], "priorities": ["comfort"]},
    {"key": "heavyduty", "match": ["heavy-duty", "heavy duty", "rugged"], "label": "Heavy-duty build",
     "benefit": "built to survive rough, everyday use",
     "good_for": ["outdoor", "gym", "travel"], "priorities": ["durability"]},
    {"key": "layflat", "match": ["lay-flat", "lay flat"], "label": "Lay-flat binding",
     "benefit": "opens completely flat, so writing to the edge of the page is easy",
     "good_for": ["study", "office"], "priorities": ["comfort"]},
    {"key": "dualvib", "match": ["dual-vibration", "dual vibration"], "label": "Dual vibration motors",
     "benefit": "you feel hits and engine rumble in games",
     "good_for": ["gaming"], "priorities": []},
    {"key": "rgb", "match": ["rgb"], "label": "RGB lighting",
     "benefit": "customisable lights — mostly about looks",
     "good_for": ["gaming"], "priorities": ["style"]},
    {"key": "slipon", "match": ["slip-on", "slip on"], "label": "Slip-on",
     "benefit": "no laces, so they go on and off in seconds",
     "good_for": ["casual", "travel", "gift"], "priorities": ["comfort"]},
    {"key": "hightop", "match": ["high-top", "high top"], "label": "High-top",
     "benefit": "covers the ankle for a little extra support and a street look",
     "good_for": ["casual"], "priorities": ["style"]},
    {"key": "lightweight", "match": ["lightweight", "ultralight", "ultra-light", "featherweight"], "label": "Lightweight",
     "benefit": "less weight to carry or lift every step",
     "good_for": ["running", "travel", "commute", "outdoor"], "priorities": ["lightweight"]},
    {"key": "cotton", "match": ["cotton"], "label": "Cotton",
     "benefit": "soft and breathable, comfortable in Indian heat",
     "good_for": ["casual", "gym", "home"], "priorities": ["comfort"]},
    {"key": "breathable", "match": ["breathable", "mesh", "quick-dry", "quick dry"], "label": "Breathable",
     "benefit": "lets air through so you stay cooler and drier",
     "good_for": ["gym", "running", "casual"], "priorities": ["comfort"]},
    {"key": "highdensity", "match": ["high-density", "high density"], "label": "High-density",
     "benefit": "firmer material that keeps its shape longer",
     "good_for": ["gym", "yoga", "home"], "priorities": ["durability"]},
    {"key": "automatic", "match": ["automatic"], "label": "Automatic movement",
     "benefit": "winds itself from your wrist movement — no battery to replace",
     "good_for": ["formal", "gift", "office"], "priorities": ["style", "durability"]},
    {"key": "quartz", "match": ["quartz"], "label": "Quartz movement",
     "benefit": "battery-powered and very accurate with almost no upkeep",
     "good_for": ["office", "casual", "gift"], "priorities": ["value"]},
    {"key": "chronograph", "match": ["chronograph"], "label": "Chronograph",
     "benefit": "has a built-in stopwatch on the dial",
     "good_for": ["casual", "gift", "driving"], "priorities": ["style"]},
    {"key": "diver", "match": ["diver"], "label": "Diver style",
     "benefit": "a sporty, water-ready design with a rotating bezel",
     "good_for": ["outdoor", "casual"], "priorities": ["durability", "style"]},
    # Note: "titanium" is deliberately NOT a feature — in this catalog it is mostly
    # a series/colour name ("Titanium Edition"), so claiming material benefits
    # would be inventing specs.
    {"key": "amoled", "match": ["amoled"], "label": "AMOLED display",
     "benefit": "a bright, sharp screen that is easy to read outdoors",
     "good_for": ["running", "gym", "casual", "outdoor"], "priorities": ["style"]},
    {"key": "magnetic", "match": ["magnetic"], "label": "Magnetic",
     "benefit": "snaps into place quickly and securely",
     "good_for": ["travel", "office"], "priorities": ["comfort"]},
    {"key": "portable", "match": ["portable"], "label": "Portable",
     "benefit": "small enough to carry around easily",
     "good_for": ["travel", "commute"], "priorities": ["lightweight"]},
    {"key": "spf", "match": ["spf"], "label": "SPF protection",
     "benefit": "protects skin from sunburn and tanning",
     "good_for": ["outdoor", "travel", "casual"], "priorities": []},
]

# Product types a shopper might ask for, with a plain-language explainer.
GUIDES: Dict[str, Dict[str, Any]] = {
    "earbuds": {"name": "earbuds", "aliases": ["earbuds", "earbud", "earphones", "earphone", "in-ear", "tws", "airpods", "true wireless"],
                "exclude": ["headphones", "over-ear"],
                "what": "small wireless buds that sit inside your ears — great for carrying everywhere",
                "look_for": {"commute": "noise cancelling, so you don't have to blast the volume on noisy roads",
                             "gym": "a secure, sweat-resistant fit so they don't fall out",
                             "running": "a secure, sweat-resistant fit so they don't fall out",
                             "office": "noise cancelling and a clear mic for calls",
                             "default": "noise cancelling if you're often somewhere noisy, otherwise comfort and price"},
                "uses": ["commute", "gym", "running", "office", "travel", "study"]},
    "headphones": {"name": "headphones", "aliases": ["headphones", "headphone", "headset", "over-ear", "over ear"],
                   "exclude": ["earbuds", "earbud"],
                   "what": "larger headphones with cushions over your ears — the most comfortable for long listening",
                   "look_for": {"office": "noise cancelling and soft over-ear cushions for long calls",
                                "study": "noise cancelling to help you focus",
                                "gaming": "comfortable over-ear cushions for long sessions",
                                "travel": "noise cancelling for flights and trains",
                                "default": "over-ear comfort first, then noise cancelling if you're around noise"},
                   "uses": ["office", "study", "gaming", "travel", "home"]},
    "smartwatch": {"name": "smartwatches", "aliases": ["smartwatch", "smart watch", "fitness band", "fitness tracker", "smart band"],
                   "exclude": ["strap"],
                   "what": "a watch that shows phone notifications and tracks steps, workouts and sleep",
                   "look_for": {"gym": "workout tracking and a comfortable sport strap",
                                "running": "water resistance and accurate activity tracking",
                                "default": "a bright display, comfortable strap and the features you'll actually use"},
                   "uses": ["gym", "running", "office", "casual", "gift"]},
    "watch": {"name": "watches", "aliases": ["watch", "wristwatch", "analog watch", "chronograph", "diver watch"],
              "exclude": ["smart", "strap", "smartwatch"],
              "what": "a classic wristwatch — a style piece that also tells time",
              "look_for": {"formal": "a clean dial and leather or metal strap",
                           "gift": "a versatile design and a quality movement (automatic or quartz)",
                           "default": "quartz for easy, accurate timekeeping, automatic if you love craftsmanship"},
              "uses": ["formal", "office", "casual", "gift"]},
    "running_shoes": {"name": "running shoes", "aliases": ["running shoes", "running shoe", "runners", "jogging shoes", "sports shoes", "trainers"],
                      "match_all": ["running"], "match_any": ["shoe", "shoes", "sneaker", "trainer", "runner"],
                      "what": "shoes with cushioning and grip made for running and walking",
                      "look_for": {"running": "light weight and good cushioning to protect your knees",
                                   "gym": "a stable, grippy sole for training",
                                   "default": "comfort and cushioning first — try your usual size"},
                      "uses": ["running", "gym", "casual"]},
    "shoes": {"name": "shoes", "aliases": ["shoes", "shoe", "sneakers", "sneaker", "footwear", "boots", "loafers", "slip-ons", "sandals"],
              "category": "footwear",
              "what": "footwear — the right pick depends on where you'll wear it",
              "look_for": {"formal": "leather loafers or formal shoes",
                           "casual": "comfortable sneakers or slip-ons",
                           "outdoor": "boots with a rugged, grippy sole",
                           "default": "comfort and fit first, then style"},
              "uses": ["casual", "formal", "running", "outdoor", "gift"]},
    "backpack": {"name": "backpacks", "aliases": ["backpack", "laptop bag", "rucksack", "school bag", "college bag", "bagpack"],
                 "what": "a bag you carry on both shoulders — the easiest on your back for daily carrying",
                 "look_for": {"office": "a padded laptop sleeve",
                              "travel": "water resistance and a sturdy build",
                              "study": "enough room for books and a laptop",
                              "default": "padded straps, a laptop sleeve if you carry one, and water resistance"},
                 "uses": ["office", "study", "travel", "commute"]},
    "wallet": {"name": "wallets", "aliases": ["wallet", "cardholder", "card holder", "purse"],
               "what": "a wallet or card holder for cash and cards",
               "look_for": {"travel": "RFID blocking to protect your cards",
                            "gift": "full-grain leather — it lasts and looks premium",
                            "default": "full-grain leather for durability, RFID blocking if you travel"},
               "uses": ["gift", "travel", "office", "casual"]},
    "sunglasses": {"name": "sunglasses", "aliases": ["sunglasses", "sunglass", "shades", "goggles"],
                   "what": "sunglasses that protect your eyes from bright sun",
                   "look_for": {"driving": "polarised lenses to cut road glare",
                                "default": "polarised lenses if you drive or go outdoors a lot"},
                   "uses": ["driving", "outdoor", "travel", "casual"]},
    "yoga_mat": {"name": "yoga mats", "aliases": ["yoga mat", "exercise mat", "workout mat", "gym mat", "mat"],
                 "match_any": ["mat"], "exclude": ["mouse", "desk", "mousepad", "pad"],
                 "what": "a padded mat for yoga, stretching and floor workouts",
                 "look_for": {"yoga": "a non-slip surface and extra thickness for your knees",
                              "default": "non-slip grip and enough thickness to be comfortable on hard floors"},
                 "uses": ["yoga", "gym", "home"]},
    "dumbbells": {"name": "dumbbells", "aliases": ["dumbbell", "dumbbells", "weights", "kettlebell"],
                  "what": "hand weights for strength training at home or the gym",
                  "look_for": {"default": "a comfortable grip and a weight you can lift 10–12 times with good form"},
                  "uses": ["gym", "home"]},
    "resistance_bands": {"name": "resistance bands", "aliases": ["resistance band", "resistance bands", "workout band"],
                         "what": "stretchy bands that add resistance — a compact way to train anywhere",
                         "look_for": {"default": "a set with different resistance levels so you can progress"},
                         "uses": ["gym", "home", "travel"]},
    "bottle": {"name": "bottles", "aliases": ["bottle", "water bottle", "flask", "sipper", "tumbler", "shaker"],
               "what": "a reusable bottle or flask for water or drinks",
               "look_for": {"gym": "a leak-proof lid; insulated keeps water cold",
                            "office": "insulation so tea stays hot or water stays cold",
                            "default": "insulated (double-walled) if you want drinks to stay hot or cold"},
               "uses": ["gym", "office", "travel", "outdoor"]},
    "jacket": {"name": "jackets", "aliases": ["jacket", "bomber", "windcheater", "raincoat", "blazer", "coat"],
               "what": "outerwear to keep you warm or dry",
               "look_for": {"outdoor": "water resistance for rain",
                            "formal": "a structured blazer",
                            "default": "water resistance if you're out in the rain, otherwise style and warmth"},
               "uses": ["outdoor", "casual", "formal", "travel"]},
    "hoodie": {"name": "hoodies", "aliases": ["hoodie", "sweatshirt", "sweater"],
               "what": "a soft, warm top for casual wear",
               "look_for": {"default": "cotton for comfort"}, "uses": ["casual", "home", "gym"]},
    "tshirt": {"name": "t-shirts", "aliases": ["t-shirt", "tshirt", "t shirt", "tee", "polo"],
               "what": "an everyday top", "look_for": {"default": "cotton for comfort in hot weather"},
               "uses": ["casual", "gym", "home"]},
    "desk_lamp": {"name": "desk lamps", "aliases": ["desk lamp", "lamp", "study lamp", "table lamp", "reading light"],
                  "what": "a lamp that lights up your desk for reading or work",
                  "look_for": {"study": "an adjustable arm and comfortable, flicker-free light",
                               "default": "adjustable brightness and position"},
                  "uses": ["study", "office", "home"]},
    "controller": {"name": "game controllers", "aliases": ["controller", "gamepad", "joystick"],
                   "what": "a handheld controller for playing games on PC or console",
                   "look_for": {"gaming": "wireless freedom and vibration feedback",
                                "default": "check it's compatible with your PC/console"},
                   "uses": ["gaming"]},
    "microphone": {"name": "microphones", "aliases": ["microphone", "mic", "podcast mic", "streaming mic"],
                   "what": "a USB or studio mic for calls, streaming or podcasts",
                   "look_for": {"default": "a USB mic is plug-and-play and easiest for beginners"},
                   "uses": ["gaming", "office", "study"]},
    "power_bank": {"name": "chargers & power banks", "aliases": ["power bank", "powerbank", "charger", "charging"],
                   "what": "a portable battery or charger to keep your phone going",
                   "look_for": {"travel": "fast charging and a compact size",
                                "default": "fast charging and enough capacity for your phone"},
                   "uses": ["travel", "commute", "office"]},
    "trimmer": {"name": "trimmers & shavers", "aliases": ["trimmer", "shaver", "razor", "beard trimmer"],
                "what": "an electric trimmer or shaver for grooming",
                "look_for": {"default": "cordless use and easy cleaning"}, "uses": ["home", "travel", "gift"]},
    "toothbrush": {"name": "electric toothbrushes", "aliases": ["toothbrush", "electric toothbrush"],
                   "what": "a powered toothbrush that cleans more effectively than a manual one",
                   "look_for": {"default": "a timer and soft bristles"}, "uses": ["home", "travel"]},
    "sunscreen": {"name": "sunscreens", "aliases": ["sunscreen", "sunblock", "spf"],
                  "what": "skin protection against sunburn and tanning",
                  "look_for": {"default": "SPF 30 or higher for daily use"}, "uses": ["outdoor", "travel", "casual"]},
    "notebook": {"name": "notebooks & planners", "aliases": ["notebook", "journal", "planner", "diary"],
                 "what": "paper notebooks and planners for notes and organising",
                 "look_for": {"study": "lay-flat binding so it's easy to write in",
                              "default": "lay-flat binding and paper you enjoy writing on"},
                 "uses": ["study", "office", "gift"]},
    "pen": {"name": "pens", "aliases": ["fountain pen", "pen", "pens"],
            "what": "writing pens — fountain pens make a classic gift",
            "look_for": {"default": "a comfortable grip; fountain pens feel premium for gifting"},
            "uses": ["study", "office", "gift"]},
    "candle": {"name": "candles & diffusers", "aliases": ["candle", "diffuser", "aroma", "aromatherapy"],
               "what": "scented candles or diffusers to make a room feel calm",
               "look_for": {"default": "a scent you like; hand-poured candles burn more evenly"},
               "uses": ["home", "gift"]},
}

TYPE_SUGGESTIONS_BY_USE: Dict[str, List[str]] = {
    "gym": ["earbuds", "bottle", "smartwatch", "dumbbells", "yoga_mat"],
    "running": ["running_shoes", "earbuds", "smartwatch", "bottle"],
    "yoga": ["yoga_mat", "resistance_bands", "bottle"],
    "office": ["backpack", "headphones", "bottle", "wallet"],
    "study": ["desk_lamp", "headphones", "notebook", "backpack"],
    "commute": ["earbuds", "backpack", "bottle"],
    "travel": ["backpack", "earbuds", "power_bank", "sunglasses"],
    "gaming": ["controller", "headphones", "microphone"],
    "outdoor": ["jacket", "bottle", "sunglasses", "shoes"],
    "formal": ["watch", "shoes", "wallet"],
    "casual": ["shoes", "tshirt", "sunglasses", "watch"],
    "driving": ["sunglasses", "watch"],
    "gift": ["watch", "wallet", "headphones", "candle", "pen"],
    "home": ["candle", "desk_lamp", "yoga_mat"],
}
DEFAULT_TYPE_OPTIONS = ["earbuds", "smartwatch", "running_shoes", "backpack", "headphones", "watch"]

RECOMMEND_TRIGGERS = [
    "suggest", "recommend", "recommendation", "best", "which", "should i buy", "should i get", "good",
    "need", "looking for", "want", "help me", "confused", "don't know", "dont know", "no idea", "for my",
    "gift", "under", "below", "budget", "within", "around", "advice", "options", "show me", "find me",
]
SKIP_PATTERNS = re.compile(
    r"\b(compare|vs\.?|versus|checkout|place (the )?order|order (it|this|that|now)|confirm order|track|refund|cancel|"
    r"coupon|promo|discount code|sku)\b|\bSH\d{3,}\b",
    re.IGNORECASE,
)
BUY_WITH_REFERENCE = re.compile(r"\b(buy|order|purchase|get)\b.*\b(first|second|third|1st|2nd|3rd|this|that|it|one)\b", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Requirement parsing
# ---------------------------------------------------------------------------


@dataclass
class Requirements:
    product_type: Optional[str] = None
    use_cases: List[str] = field(default_factory=list)
    priorities: List[str] = field(default_factory=list)
    budget_max: Optional[float] = None
    budget_min: Optional[float] = None
    query_words: List[str] = field(default_factory=list)

    def merged_with(self, newer: "Requirements") -> "Requirements":
        return Requirements(
            product_type=newer.product_type or self.product_type,
            use_cases=list(dict.fromkeys(newer.use_cases + self.use_cases))[:3],
            priorities=list(dict.fromkeys(newer.priorities + self.priorities))[:3],
            budget_max=newer.budget_max if newer.budget_max is not None else self.budget_max,
            budget_min=newer.budget_min if newer.budget_max is not None or newer.budget_min is not None else self.budget_min,
            query_words=newer.query_words or self.query_words,
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "product_type": GUIDES[self.product_type]["name"] if self.product_type else None,
            "use_cases": [USE_CASES[u]["label"] for u in self.use_cases],
            "priorities": [PRIORITIES[p]["label"] for p in self.priorities],
            "budget_max": self.budget_max,
            "budget_min": self.budget_min,
        }


@lru_cache(maxsize=4096)
def _phrase_re(phrase: str) -> "re.Pattern[str]":
    # Whole-word match that also accepts a simple plural ("backpack" -> "backpacks").
    return re.compile(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?:s|es)?(?![a-z0-9])")


def _contains(text: str, phrase: str) -> bool:
    phrase = phrase.strip()
    if not phrase:
        return False
    return _phrase_re(phrase).search(text) is not None


# Spacing variants and frequent misspellings, normalised before parsing.
_SPELLING_FIXES = {
    "ear buds": "earbuds", "ear bud": "earbud", "ear phones": "earphones", "ear phone": "earphone",
    "head phones": "headphones", "head phone": "headphone", "head set": "headset",
    "back pack": "backpack", "bag pack": "backpack", "sun glasses": "sunglasses",
    "smart watches": "smartwatches", "power banks": "power bank", "yogamat": "yoga mat",
    "t shirt": "t-shirt", "tshirts": "t-shirts", "wrist watch": "wristwatch",
}


# Ordinary words that must never be "corrected" into a product word.
_COMMON_WORDS = frozenset("""
about above after again against along already always another around asked below between budget
cheap cheaper could daily every first found great having heavy light little looking maybe might
money never other please price quite really right should shown since small something still their
there these thing think those three today under until using value which while would yours
actually anything better office travel option options suggest recommend things working
""".split())


@lru_cache(maxsize=1)
def _vocabulary() -> Tuple[str, ...]:
    words = set()
    for g in GUIDES.values():
        for a in g["aliases"]:
            if " " not in a and len(a) >= 5:
                words.add(a)
    for u in USE_CASES.values():
        for w in u["words"]:
            w = w.strip()
            if " " not in w and len(w) >= 5:
                words.add(w)
    return tuple(sorted(words))


def normalise_text(text: str) -> str:
    """Lower-case, fix spacing variants, and correct near-miss spellings of
    product/use-case words ("earbudz" -> "earbuds", "hedphones" -> "headphones")."""
    t = " " + re.sub(r"\s+", " ", text.lower()).strip() + " "
    for wrong, right in _SPELLING_FIXES.items():
        t = t.replace(f" {wrong} ", f" {right} ")
    vocab = _vocabulary()
    out = []
    known = set(vocab)
    for tok in t.split():
        word = tok.strip(".,!?;:'\"()")
        is_known = word in known or (word.endswith("s") and word[:-1] in known) or (word.endswith("es") and word[:-2] in known)
        if len(word) >= 5 and word.isalpha() and not is_known and word not in _COMMON_WORDS:
            close = difflib.get_close_matches(word, vocab, n=1, cutoff=0.84)
            if close:
                tok = tok.replace(word, close[0])
        out.append(tok)
    return " " + " ".join(out) + " "


def _amount(num: str, suffix: str) -> float:
    value = float(num.replace(",", ""))
    if suffix and suffix.lower() in ("k", "thousand"):
        value *= 1000
    return value


_MONEY = r"(?:rs\.?|inr|₹|rupees?)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?\s*(?:rs\.?|inr|rupees?|/-)?"


def parse_budget(text: str) -> Tuple[Optional[float], Optional[float]]:
    t = text.lower()
    m = re.search(r"(?:between|from)\s*" + _MONEY + r"\s*(?:and|to|-)\s*" + _MONEY, t)
    if m:
        lo, hi = _amount(m.group(1), m.group(2)), _amount(m.group(3), m.group(4))
        return (min(lo, hi), max(lo, hi))
    m = re.search(_MONEY + r"\s*(?:-|to)\s*" + _MONEY, t)
    if m and (m.group(2) or m.group(4) or "₹" in t or "rs" in t or "budget" in t):
        lo, hi = _amount(m.group(1), m.group(2)), _amount(m.group(3), m.group(4))
        if hi >= 300:
            return (min(lo, hi), max(lo, hi))
    m = re.search(r"(?:under|below|less than|within|max(?:imum)?|up ?to|upto|not more than|budget(?: is| of)?|at most|cheaper than)\s*:?\s*" + _MONEY, t)
    if m:
        return (None, _amount(m.group(1), m.group(2)))
    m = re.search(r"(?:around|about|approx(?:imately)?|roughly|near)\s*" + _MONEY, t)
    if m:
        v = _amount(m.group(1), m.group(2))
        return (round(v * 0.7), round(v * 1.15))
    m = re.search(r"(?:₹|rs\.?|inr)\s*(\d[\d,]*)\s*(k)?|(\d[\d,]*)\s*(k|thousand|rupees|rs|/-)\b", t)
    if m:
        v = _amount(m.group(1) or m.group(3), m.group(2) or (m.group(4) if (m.group(4) or "").lower() in ("k", "thousand") else ""))
        if v >= 300:
            return (None, v)
    return (None, None)


def _type_from_text(t: str) -> Optional[str]:
    best, best_len = None, 0
    for key, g in GUIDES.items():
        for a in g["aliases"]:
            if _contains(t, a) and len(a) > best_len:
                best, best_len = key, len(a)
    # "running shoes" beats "shoes"; "smart watch" beats "watch" via longest alias.
    if best == "shoes" and any(_contains(t, w) for w in ["running", "jogging", "sports"]):
        best = "running_shoes"
    return best


def parse_requirements(text: str) -> Requirements:
    t = normalise_text(text)
    req = Requirements()
    req.product_type = _type_from_text(t)
    for key, u in USE_CASES.items():
        if any(_contains(t, w.strip()) for w in u["words"]):
            req.use_cases.append(key)
    if req.product_type == "running_shoes" and "running" in req.use_cases and len(req.use_cases) > 1:
        pass
    for key, p in PRIORITIES.items():
        if any(_contains(t, w) for w in p["words"]):
            req.priorities.append(key)
    req.budget_min, req.budget_max = parse_budget(t)
    if req.budget_max is not None and "value" in req.priorities and not re.search(r"\b(cheap|affordable|value)\b", t):
        req.priorities.remove("value")  # "budget 3000" is a number, not a "cheap" priority
    req.query_words = [w for w in re.findall(r"[a-z]{3,}", t)]
    return req


def is_recommendation_request(text: str, has_context: bool = False) -> bool:
    """Should the advisor handle this message (vs. the order/compare/LLM paths)?"""
    t = text.lower()
    if SKIP_PATTERNS.search(t) or BUY_WITH_REFERENCE.search(t):
        return False
    req = parse_requirements(t)
    if req.product_type:
        return True
    if req.use_cases and (req.budget_max or any(_contains(t, w) for w in RECOMMEND_TRIGGERS)):
        return True
    if any(_contains(t, w) for w in ["suggest", "recommend", "what should i buy", "help me choose", "help me pick",
                                       "no idea what to buy", "don't know what to buy", "dont know what to buy"]):
        return True
    # Refinements of an ongoing recommendation: "under 2000", "for gym", "cheaper", "more options"
    if has_context and (_AVOID_RE.search(normalise_text(t)) or any(_contains(t, c) for c in BASIC_COLOURS)
                        or any(_contains(t, w) for w in ["prefer", "instead", "rather"])):
        return True
    if has_context and (req.budget_max or req.use_cases or req.priorities or
                        any(_contains(t, w) for w in ["cheaper", "less expensive", "lower price", "more options",
                                                       "other options", "something else", "show more", "better one"])):
        return True
    return False


# ---------------------------------------------------------------------------
# Matching, scoring and explanation
# ---------------------------------------------------------------------------


def _text(item: Dict[str, Any]) -> str:
    return " " + " ".join([item.get("name", ""), " ".join(item.get("tags", []) or []), item.get("category", "")]).lower().replace("_", " ") + " "


def _matches_type(item: Dict[str, Any], type_key: str) -> bool:
    g = GUIDES[type_key]
    txt = _text(item)
    if any(_contains(txt, e) for e in g.get("exclude", [])):
        return False
    if g.get("category") and item.get("category") != g["category"]:
        return False
    if g.get("match_all") and not all(_contains(txt, w) for w in g["match_all"]):
        return False
    if g.get("match_any"):
        return any(_contains(txt, w) for w in g["match_any"])
    if g.get("category"):
        return True
    return any(_contains(txt, a) for a in g["aliases"])


_FEATURE_CACHE: Dict[str, List[Dict[str, Any]]] = {}


def features_of(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    key = f"{item.get('sku')}|{item.get('name')}"
    cached = _FEATURE_CACHE.get(key)
    if cached is not None:
        return cached
    found = _compute_features(item)
    if len(_FEATURE_CACHE) < 50000:
        _FEATURE_CACHE[key] = found
    return found


def _compute_features(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    txt = _text(item)
    found, seen = [], set()
    for f in FEATURES:
        if f["key"] in seen:
            continue
        if any(_contains(txt, m) for m in f["match"]):
            # "full-grain leather" already implies "leather"; "true wireless" implies "wireless"
            if f["key"] == "leather" and "fullgrain" in seen:
                continue
            if f["key"] == "wireless" and "tws" in seen:
                continue
            found.append(f)
            seen.add(f["key"])
    return found


def _base_name(item: Dict[str, Any]) -> str:
    """Product line without colour / edition / generation, so variants collapse."""
    name = item.get("name", "").lower()
    base = re.sub(r"\s*\(.*?\)\s*", " ", name)
    base = re.split(r"\s+-\s+", base)[0]
    for tag in item.get("tags", []) or []:
        if "_" in tag:  # colour tags look like "midnight_navy"
            base = base.replace(tag.replace("_", " "), " ")
    base = re.sub(r"\b(?:gen|mk|v)\s*\d+\b|\b(?:edition|series)\b", " ", base)
    return re.sub(r"\s+", " ", base).strip()


def _score(item: Dict[str, Any], req: Requirements, median_price: Optional[float] = None) -> float:
    feats = features_of(item)
    txt = _text(item)
    score = 1.0
    for f in feats:
        hit_use = any(u in f["good_for"] for u in req.use_cases)
        hit_pri = any(p in f["priorities"] for p in req.priorities)
        score += (3.0 if hit_use else 0.0) + (2.0 if hit_pri else 0.0) + 0.4
    for u in req.use_cases:
        if _contains(txt, u) or any(_contains(txt, w.strip()) for w in USE_CASES[u]["words"][:2]):
            score += 1.5
    if req.budget_max:
        # Within budget, a higher price usually buys better build — mild preference.
        score += 1.2 * min(1.0, item.get("price", 0) / req.budget_max)
    elif median_price:
        # No budget given: a first-time buyer is best served by a mid-priced pick,
        # not the most expensive one.
        ratio = item.get("price", 1) / median_price
        score -= 0.8 * abs(math.log(max(ratio, 1e-6)))
    if item.get("stock", 0) <= 3:
        score -= 0.5
    return score


_INDEX_LOCK = threading.Lock()
# One index per catalog object (chat and voice may hold different list objects
# for the same catalog); bounded so a reloaded catalog doesn't leak memory.
_INDEXES: Dict[Tuple[int, int], Dict[str, List[Dict[str, Any]]]] = {}
_MAX_INDEXES = 4


def _type_index(catalog: List[Dict[str, Any]], type_key: str) -> List[Dict[str, Any]]:
    """Products of a type, computed once per catalog (names/tags are static;
    price and stock are still checked live on every request)."""
    key = (id(catalog), len(catalog))
    with _INDEX_LOCK:
        by_type = _INDEXES.get(key)
        if by_type is None:
            if len(_INDEXES) >= _MAX_INDEXES:
                _INDEXES.pop(next(iter(_INDEXES)))
            by_type = _INDEXES[key] = {}
        cached = by_type.get(type_key)
    if cached is not None:
        return cached
    items = [i for i in catalog if _matches_type(i, type_key)]
    with _INDEX_LOCK:
        by_type[type_key] = items
    return items


def pool_stats(pool: List[Dict[str, Any]]) -> Dict[str, float]:
    prices = sorted(i.get("price", 0) for i in pool) or [0]
    return {"min_price": prices[0], "median_price": prices[len(prices) // 2] or 1}


def ranking_features(item: Dict[str, Any], req: "Requirements", stats: Dict[str, float]) -> Dict[str, float]:
    """Interpretable features the learner weighs. Kept small and bounded (~0..1)."""
    feats = features_of(item)
    price = float(item.get("price", 0) or 0)
    ref = float(req.budget_max or stats.get("median_price") or 1)
    n = len(feats)
    return {
        "use_fit": min(1.0, sum(1 for f in feats if any(u in f["good_for"] for u in req.use_cases)) / 2.0),
        "priority_fit": min(1.0, sum(1 for f in feats if any(p in f["priorities"] for p in req.priorities)) / 2.0),
        "n_features": min(1.0, n / 4.0),
        "price_ratio": min(2.0, price / ref) if ref else 0.0,
        "is_cheapest": 1.0 if price <= stats.get("min_price", 0) else 0.0,
        "value": min(1.0, (n / max(price / 1000.0, 0.5)) / 4.0),
        "low_stock": 1.0 if item.get("stock", 0) <= 3 else 0.0,
    }


def candidates(catalog: List[Dict[str, Any]], req: Requirements, exclude_skus: Optional[set] = None) -> List[Dict[str, Any]]:
    exclude_skus = exclude_skus or set()
    out = []
    source = _type_index(catalog, req.product_type) if req.product_type else catalog
    for item in source:
        if item.get("sku") in exclude_skus or item.get("stock", 0) <= 0:
            continue
        price = item.get("price", 0)
        if req.budget_max is not None and price > req.budget_max:
            continue
        if req.budget_min is not None and price < req.budget_min:
            continue
        out.append(item)
    return out


def _fmt(n: float) -> str:
    return f"₹{n:,.0f}"


def _uses_text(req: Requirements) -> str:
    type_name = GUIDES[req.product_type]["name"] if req.product_type else ""
    labels = [USE_CASES[u]["label"] for u in req.use_cases
              if u != "gift" and USE_CASES[u]["label"] not in type_name]
    return " and ".join(labels[:2])


def _reasons(item: Dict[str, Any], req: Requirements) -> List[str]:
    feats = features_of(item)
    ranked = sorted(
        feats,
        key=lambda f: (any(u in f["good_for"] for u in req.use_cases) * 2 + any(p in f["priorities"] for p in req.priorities)),
        reverse=True,
    )
    reasons = []
    for f in ranked[:3]:
        use = next((u for u in req.use_cases if u in f["good_for"]), None)
        tail = f" — handy for {USE_CASES[use]['label']}" if use and use != "gift" else ""
        reasons.append(f"{f['label']}: {f['benefit']}{tail}.")
    if "gift" in req.use_cases and any(f["key"] in ("fullgrain", "leather", "automatic") for f in feats):
        reasons.append("Feels premium, which makes it a safe gift.")
    if not reasons:
        reasons.append("A straightforward, well-priced option in this category.")
    return reasons[:3]


def _price_note(item: Dict[str, Any], req: Requirements) -> str:
    price = item.get("price", 0)
    if req.budget_max:
        left = req.budget_max - price
        if left < 1:
            return f"{_fmt(price)} — right at your {_fmt(req.budget_max)} budget."
        return f"{_fmt(price)} — {_fmt(left)} under your {_fmt(req.budget_max)} budget."
    return f"{_fmt(price)}."


def _tradeoff(item: Dict[str, Any], best: Dict[str, Any], role: str) -> str:
    if item is best:
        return ""
    mine = {f["key"]: f["label"] for f in features_of(item)}
    theirs = {f["key"]: f["label"] for f in features_of(best)}
    diff = item.get("price", 0) - best.get("price", 0)
    missing = [v for k, v in theirs.items() if k not in mine]
    extra = [v for k, v in mine.items() if k not in theirs]
    if diff < 0:
        s = f"Saves {_fmt(-diff)} compared with the best match"
        s += f", but doesn't list {missing[0].lower()}." if missing else " with similar features."
        return s
    if diff > 0:
        s = f"{_fmt(diff)} more than the best match"
        s += f", and adds {extra[0].lower()}." if extra else " with similar listed features — choose it if you prefer its design."
        return s
    return "Same price as the best match — pick whichever look you prefer."


def _guide_tip(req: Requirements) -> Optional[Dict[str, str]]:
    if not req.product_type:
        return None
    g = GUIDES[req.product_type]
    use = next((u for u in req.use_cases if u in g["look_for"]), None)
    tip = g["look_for"].get(use) if use else g["look_for"]["default"]
    return {"title": f"New to {g['name']}?", "what": g["what"][0].upper() + g["what"][1:] + ".",
            "look_for": f"What matters{(' for ' + USE_CASES[use]['label']) if use else ''}: {tip}."}


def _public(item: Dict[str, Any]) -> Dict[str, Any]:
    return {k: item.get(k) for k in ("sku", "name", "category", "price", "stock", "tags", "image", "description", "colors", "sizes")}


def build_shortlist(catalog: List[Dict[str, Any]], req: Requirements, exclude_skus: Optional[set] = None,
                    pool: Optional[List[Dict[str, Any]]] = None) -> List[Tuple[str, Dict[str, Any]]]:
    if pool is None:
        pool = candidates(catalog, req, exclude_skus)
    if not pool:
        return []
    prices = sorted(i.get("price", 0) for i in pool)
    median = prices[len(prices) // 2] if prices else None
    stats = pool_stats(pool)
    learner = _learning.learner

    def total(i):
        # Hand-written relevance + what the learner has picked up from real choices
        # + a small, bounded Thompson-sampling bonus for exploration.
        return (_score(i, req, median)
                + learner.learned_score(ranking_features(i, req, stats))
                + learner.exploration_bonus(i.get("sku", "")))

    scored = sorted(((total(i), i) for i in pool), key=lambda x: (x[0], -x[1].get("price", 0)), reverse=True)
    # One entry per product line (colour variants collapse).
    uniq, seen = [], set()
    for s, i in scored:
        b = _base_name(i)
        if b in seen:
            continue
        seen.add(b)
        uniq.append((s, i))
    best_score, best = uniq[0]
    best_price = best.get("price", 0)
    best_feats = {f["key"] for f in features_of(best)}
    picks: List[Tuple[str, Dict[str, Any]]] = [("Best match", best)]
    rest = uniq[1:]

    def distinct(item: Dict[str, Any]) -> bool:
        # Every pick must give the shopper a real choice: a different price tier
        # (>=10%) or a different feature set than the picks already shown.
        for _, p in picks:
            same_feats = {f["key"] for f in features_of(item)} == {f["key"] for f in features_of(p)}
            close_price = abs(item.get("price", 0) - p.get("price", 0)) < 0.10 * max(p.get("price", 1), 1)
            if same_feats and close_price:
                return False
        return True

    # Best value: meaningfully cheaper (>=15%) while still a good fit.
    value_pool = [(s, i) for s, i in rest
                  if i.get("price", 0) <= 0.85 * best_price and s >= 0.55 * best_score]
    if value_pool:
        v = max(value_pool, key=lambda x: x[0] / max(1, x[1].get("price", 1)))
        picks.append(("Best value", v[1]))
        rest = [(s, i) for s, i in rest if i is not v[1]]

    # Step-up: adds a feature the best match lacks, or is a clear tier up (>=10%).
    step_pool = [(s, i) for s, i in rest if i.get("price", 0) > best_price and (
        ({f["key"] for f in features_of(i)} - best_feats) or i.get("price", 0) >= 1.10 * best_price)]
    if step_pool:
        picks.append(("Step-up pick", max(step_pool, key=lambda x: x[0])[1]))
        rest = [(s, i) for s, i in rest if i is not picks[-1][1]]

    for s, i in rest:
        if len(picks) >= 3:
            break
        if distinct(i):
            picks.append(("Also worth a look", i))
    return picks


def _option(label: str, message: str) -> Dict[str, str]:
    return {"label": label, "message": message}


def clarifying_question(req: Requirements) -> Optional[Dict[str, Any]]:
    """One question when we can't recommend sensibly yet; None if we can."""
    if not req.product_type and not req.use_cases:
        return {
            "question": "Happy to help you choose! What are you shopping for?",
            "options": [_option(GUIDES[k]["name"].capitalize(), f"I need {GUIDES[k]['name']}") for k in DEFAULT_TYPE_OPTIONS],
        }
    if not req.product_type and req.use_cases:
        use = req.use_cases[0]
        types = TYPE_SUGGESTIONS_BY_USE.get(use, DEFAULT_TYPE_OPTIONS)[:4]
        budget = f" under {_fmt(req.budget_max)}" if req.budget_max else ""
        return {
            "question": f"Great — what kind of item for {USE_CASES[use]['label']}?",
            "options": [_option(GUIDES[k]["name"].capitalize(), f"{GUIDES[k]['name']} for {USE_CASES[use]['label']}{budget}") for k in types],
        }
    if req.product_type and not req.use_cases and req.budget_max is None:
        g = GUIDES[req.product_type]
        return {
            "question": f"Sure! So I can pick the right {g['name']}: what will you mainly use them for, and roughly what's your budget?",
            "options": [_option(USE_CASES[u]["label"].capitalize(), f"{g['name']} for {USE_CASES[u]['label']}") for u in g["uses"][:4]]
                       + [_option("Under ₹2,000", f"{g['name']} under 2000"), _option("Under ₹5,000", f"{g['name']} under 5000")],
        }
    return None


# ---------------------------------------------------------------------------
# Session state + entry point
# ---------------------------------------------------------------------------

_STATE: Dict[str, Dict[str, Any]] = {}
_STATE_TTL = 60 * 60
_STATE_MAX_SESSIONS = 5000
_STATE_LOCK = threading.Lock()
_last_sweep = [0.0]


def _state(session_id: str) -> Dict[str, Any]:
    now = time.time()
    with _STATE_LOCK:
        # Sweep expired sessions at most once a minute, and cap total sessions
        # (oldest first) so memory stays bounded on a long-running server.
        if now - _last_sweep[0] > 60 or len(_STATE) > _STATE_MAX_SESSIONS:
            _last_sweep[0] = now
            for sid in [s for s, v in list(_STATE.items()) if now - v.get("ts", 0) > _STATE_TTL]:
                _STATE.pop(sid, None)
            overflow = len(_STATE) - _STATE_MAX_SESSIONS
            if overflow > 0:
                for sid, _ in sorted(list(_STATE.items()), key=lambda kv: kv[1].get("ts", 0))[:overflow]:
                    _STATE.pop(sid, None)
        st = _STATE.setdefault(session_id, {"req": None, "asked": False, "shown": [], "ts": now})
        st["ts"] = now
        return st


def has_context(session_id: str) -> bool:
    st = _STATE.get(session_id)
    return bool(st and st.get("req"))


def reset(session_id: str) -> None:
    _STATE.pop(session_id, None)


_SESSION_LOCKS: Dict[str, threading.Lock] = defaultdict(threading.Lock)
_SESSION_LOCKS_GUARD = threading.Lock()


def advise(message: str, session_id: str, catalog: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Main entry: returns a chat response payload (type 'recommendation' or a clarifying 'text').

    Serialised per session so concurrent requests from one shopper can't
    interleave their read-modify-write of the conversation state."""
    with _SESSION_LOCKS_GUARD:
        if len(_SESSION_LOCKS) > 5000:
            for sid in [s for s in list(_SESSION_LOCKS) if s not in _STATE][:2500]:
                _SESSION_LOCKS.pop(sid, None)
        lock = _SESSION_LOCKS[session_id]
    with lock:
        return _advise(message, session_id, catalog)


def _advise(message: str, session_id: str, catalog: List[Dict[str, Any]]) -> Dict[str, Any]:
    st = _state(session_id)
    t = message.lower()
    profile = _profile(st)
    update_profile(profile, message)
    new = parse_requirements(message)
    prev: Optional[Requirements] = st.get("req")
    exclude: set = set()

    topic_changed = bool(prev and new.product_type and prev.product_type and new.product_type != prev.product_type)
    if prev and not topic_changed:
        req = prev.merged_with(new)
    else:
        req = new
        st["asked"] = False
        st["shown"] = []
        st["selected_sku"] = None
    # A remembered recipient keeps applying to the next product until they say otherwise.
    if profile.recipient and profile.recipient != "self" and "gift" not in req.use_cases:
        req.use_cases = req.use_cases + ["gift"]
    if profile.recipient == "self" and "gift" in req.use_cases:
        req.use_cases = [u for u in req.use_cases if u != "gift"]

    if prev and st.get("last_rec_id"):
        if any(_contains(t, w) for w in ["cheaper", "less expensive", "lower price", "too expensive", "costly"]):
            _learning.learner.feedback(st["last_rec_id"], "cheaper")
        elif any(_contains(t, w) for w in ["more options", "other options", "something else", "show more", "others"]):
            _learning.learner.feedback(st["last_rec_id"], "more_options")
    if prev and any(_contains(t, w) for w in ["cheaper", "less expensive", "lower price", "too expensive", "costly"]):
        cheapest = min((p["price"] for p in st.get("last_items", [])), default=None)
        if cheapest:
            req.budget_max = cheapest - 1
            req.budget_min = None
    if prev and any(_contains(t, w) for w in ["more options", "other options", "something else", "show more", "others"]):
        exclude = set(st.get("shown", []))

    # One clarifying question per topic, then always recommend.
    if not st.get("asked"):
        q = clarifying_question(req)
        if q:
            st["asked"] = True
            st["req"] = req
            return {"type": "text", "reply": q["question"], "products": [], "comparison": [],
                    "clarify": q, "requirements": req.as_dict(), "context": context_chips(session_id)}

    if not req.product_type:
        # Still no product type after asking: pick the most likely one for the use case.
        use = req.use_cases[0] if req.use_cases else None
        req.product_type = (TYPE_SUGGESTIONS_BY_USE.get(use) or DEFAULT_TYPE_OPTIONS)[0]

    pool = candidates(catalog, req, exclude)
    pool, profile_note = apply_profile(pool, profile)
    considered = len(pool)
    picks = build_shortlist(catalog, req, pool=pool) if pool else []
    # Loop: verify the shortlist against every hard constraint; drop anything that
    # fails and rebuild without it (bounded number of repair rounds).
    picks, verification = verify_and_repair(picks, req, profile, catalog, pool)
    relaxed_note = ""
    if not picks and req.budget_max is not None:
        # Nothing fits the budget: show the closest options above it, clearly labelled.
        over = Requirements(**{**req.__dict__, "budget_max": None, "budget_min": None})
        pool = sorted(apply_profile(candidates(catalog, over, exclude), profile)[0], key=lambda i: i.get("price", 0))[:12]
        if pool:
            picks = build_shortlist(catalog, over, pool=pool)
            relaxed_note = (f"I couldn't find {GUIDES[req.product_type]['name']} within {_fmt(req.budget_max)}, "
                            f"so here are the most affordable ones — the cheapest is {_fmt(pool[0]['price'])}. ")
    st["req"] = req
    if not picks:
        return {"type": "text",
                "reply": f"I couldn't find {GUIDES[req.product_type]['name']} in stock right now. Want me to look for something similar?",
                "products": [], "comparison": [], "requirements": req.as_dict(), "context": context_chips(session_id)}

    best = picks[0][1]
    recs = []
    for role, item in picks:
        recs.append({
            "sku": item["sku"],
            "role": role,
            "reasons": _reasons(item, req),
            "price_note": _price_note(item, req) if not relaxed_note else f"{_fmt(item.get('price', 0))}.",
            "tradeoff": _tradeoff(item, best, role),
        })
    st["shown"] = list(dict.fromkeys(st.get("shown", []) + [i["sku"] for _, i in picks]))
    for rec in recs:
        rec["reasons"] = grounded_reasons(next(i for _, i in picks if i["sku"] == rec["sku"]), rec["reasons"])
    st["last_items"] = [i for _, i in picks]
    st["last_recs"] = recs

    g = GUIDES[req.product_type]
    uses = _uses_text(req)
    for_txt = f" for {uses}" if uses else (" as a gift" if "gift" in req.use_cases else "")
    budget_txt = f" under {_fmt(req.budget_max)}" if req.budget_max and not relaxed_note else ""
    top_reason = (features_of(best) or [{"label": "", "benefit": "it's the strongest all-round option here"}])[0]
    lbl = top_reason.get("label", "")
    lbl = lbl if (len(lbl) > 1 and lbl[1].isupper()) else lbl.lower()
    why = f"{lbl} — {top_reason['benefit']}" if lbl else top_reason["benefit"]
    verdict = f"If you just want one, go with the {best['name']}: {why}."
    value = next((i for r, i in picks if r == "Best value"), None)
    if value is not None:
        best_keys = {f["key"] for f in features_of(best)}
        value_keys = {f["key"] for f in features_of(value)}
        # Default policy: same listed features for less money -> recommend the cheaper one.
        # The learner can override it: if shoppers have consistently chosen pricier
        # items (positive learned price preference), keep the best match instead.
        learned_premium = _learning.enabled() and _learning.learner.weights.get("price_ratio", 0.0) > 0.5
        if best_keys and best_keys <= value_keys and not learned_premium:
            # Same listed features for less money: that is the honest recommendation.
            saved = best.get("price", 0) - value.get("price", 0)
            verdict = (f"If you just want one, go with the {value['name']} — it lists the same key features "
                       f"({', '.join(sorted(f['label'].lower() if not f['label'][1:2].isupper() else f['label'] for f in features_of(best)))}) "
                       f"as the pricier picks and saves you {_fmt(saved)}.")
            for rec in recs:
                if rec["sku"] == value["sku"]:
                    rec["recommended"] = True
    if not any(r.get("recommended") for r in recs):
        recs[0]["recommended"] = True
    # Screens list the recommended pick first, so "the first one" must mean the
    # same card everywhere: store and return the shortlist in display order.
    recs.sort(key=lambda r: not r.get("recommended"))
    order = {r["sku"]: n for n, r in enumerate(recs)}
    picks = sorted(picks, key=lambda p: order[p[1]["sku"]])
    st["last_items"] = [i for _, i in picks]
    # Log what was shown (with the exact features) so feedback can train the ranker.
    stats = pool_stats(pool or [i for _, i in picks])
    rec_id = _learning.learner.log_impression(
        session_id,
        {"product_type": req.product_type, "use_cases": req.use_cases, "budget_max": req.budget_max},
        [{"sku": r["sku"], "role": r["role"], "recommended": bool(r.get("recommended")),
          "features": ranking_features(next(i for _, i in picks if i["sku"] == r["sku"]), req, stats)} for r in recs],
    )
    st["last_rec_id"] = rec_id
    remembered = [s for s in profile.summary() if not s.startswith("gift for") or "gift" in req.use_cases]
    keeping = f"Keeping in mind: {', '.join(remembered)}. " if remembered else ""
    reply = (f"{relaxed_note}{profile_note}{keeping}"
             f"Here are {len(picks)} {g['name']}{for_txt}{budget_txt} I'd shortlist. {verdict}")
    return {
        "type": "recommendation",
        "reply": reply,
        "products": [_public(i) for _, i in picks],
        "comparison": [],
        "recommendations": recs,
        "considered": considered,
        "rec_id": rec_id,
        "verification": verification,
        "guide": _guide_tip(req),
        "requirements": req.as_dict(),
        "context": context_chips(session_id),
        "followups": [
            _option("Why your pick?", "why your pick?"),
            _option("Compare them", "compare them"),
            _option("Cheaper options", "show me cheaper options"),
            _option("More options", "show me more options"),
        ],
    }


def history_note(payload: Dict[str, Any]) -> str:
    """Compact text for the LLM conversation history so follow-ups like
    'buy the first one' can be resolved to the right SKU."""
    if payload.get("type") != "recommendation":
        return payload.get("reply", "")
    lines = [payload["reply"], "Shortlist shown to the customer:"]
    by_sku = {p["sku"]: p for p in payload.get("products", [])}
    for n, r in enumerate(payload.get("recommendations", []), 1):
        p = by_sku.get(r["sku"], {})
        lines.append(f"{n}. {r['role']}: {p.get('name')} (SKU {r['sku']}, price {p.get('price')})")
    return "\n".join(lines)


def spoken_pick(text: str, catalog: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Voice-friendly recommendation: the single pick to offer plus a short reason.

    Used by the Vyora voice agent, where reading out three cards is too much.
    Returns None when the utterance doesn't name a product type or use case.
    """
    req = parse_requirements(text)
    if not req.product_type:
        if not req.use_cases:
            return None
        req.product_type = (TYPE_SUGGESTIONS_BY_USE.get(req.use_cases[0]) or DEFAULT_TYPE_OPTIONS)[0]
    picks = build_shortlist(catalog, req)
    if not picks:
        return None
    best = picks[0][1]
    chosen = best
    value = next((i for r, i in picks if r == "Best value"), None)
    if value is not None:
        bk = {f["key"] for f in features_of(best)}
        if bk and bk <= {f["key"] for f in features_of(value)}:
            chosen = value  # same listed features for less money
    feats = features_of(chosen)
    use = next((u for u in req.use_cases for f in feats if u in f["good_for"]), None)
    reason = ""
    if feats:
        f = feats[0]
        reason = f"{f['label']} — {f['benefit']}"
        if use and use != "gift":
            reason += f", which suits {USE_CASES[use]['label']}"
    return {
        "product": chosen,
        "products": [chosen] + [i for _, i in picks if i is not chosen],
        "reason": reason,
        "requirements": req,
    }


def warm_up(catalog: List[Dict[str, Any]]) -> None:
    """Pre-build the per-type index and feature cache so the first shopper
    doesn't pay the one-off indexing cost. Safe to call from a background thread."""
    try:
        for type_key in GUIDES:
            for item in _type_index(catalog, type_key):
                features_of(item)
        _vocabulary()
    except Exception as e:  # warm-up is best-effort; requests still work without it
        print(f"[advisor] warm-up skipped: {e}")


# ===========================================================================
# Context engineering
#   * ShopperProfile: facts that outlive a single product search (who it's for,
#     colour likes, things to avoid) and carry across topic switches.
#   * Reference resolution over the shortlist on screen ("the second one",
#     "the cheaper one", "the navy one", "both").
#   * Follow-ups answered from catalog facts only: details / suitability,
#     comparison, and selection (opens checkout - never auto-orders).
#   * context_summary(): a compact, factual brief for the LLM and voice agent
#     instead of replaying the whole transcript.
# ===========================================================================

RECIPIENTS = {
    "dad": ["dad", "father", "papa"],
    "mom": ["mom", "mother", "mum", "mummy", "amma"],
    "wife": ["wife"], "husband": ["husband"],
    "brother": ["brother"], "sister": ["sister"],
    "friend": ["friend"], "son": ["son"], "daughter": ["daughter"],
    "girlfriend": ["girlfriend"], "boyfriend": ["boyfriend"],
}
SELF_WORDS = ["for me", "for myself", "myself", "for my own use", "for personal use"]
BASIC_COLOURS = ["rose gold", "black", "white", "blue", "red", "green", "grey", "gray", "brown", "pink", "gold",
                 "silver", "navy", "beige", "tan", "orange", "yellow", "purple", "maroon", "olive", "charcoal"]
FORGET_WORDS = ["forget my preferences", "forget everything", "start over", "reset preferences",
                "clear preferences", "start again"]

_AVOID_RE = re.compile(
    r"\b(?:no|not|without|except|avoid|don't want|dont want|do not want|hate|anything but)\s+"
    r"(?:any\s+|the\s+|a\s+)?([a-z][a-z\- ]{1,24}?)"
    r"(?=\s*(?:,|\.|!|$|\band\b|\bor\b|\bplease\b|\bfor\b|\bunder\b|\bbelow\b|\bthough\b|\bones?\b))"
)
_AVOID_IGNORE = {"idea", "budget", "clue", "sure", "more", "need", "problem", "much", "too", "very", "really",
                 "big", "fan", "rush", "hurry", "worries", "thanks"}
_REF_ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "last": -1}
_ALL_WORDS = ["both", "them", "all three", "all of them", "these", "those", "the three", "the two", "all 3"]

FOLLOWUP_SELECT = ["buy", "i'll take", "ill take", "i will take", "take the", "go with", "i'll go", "choose",
                   "add the", "add it", "get the", "i want the", "order the", "i'll buy", "purchase", "checkout"]
FOLLOWUP_COMPARE = ["compare", "difference", "differences", "vs", "versus", "which is better", "which one is better",
                    "which should i", "which one should", "better between", "how do they differ"]
FOLLOWUP_DETAIL = ["tell me about", "tell me more", "more about", "details", "detail", "why", "explain", "what about", "is it",
                   "is the", "does it", "does the", "good for", "worth", "suitable", "will it", "can i use",
                   "how is", "is that", "any good", "what's special", "whats special"]
SPEC_QUESTIONS = {
    "battery life": ["battery", "charge last", "battery life", "backup"],
    "water resistance": ["waterproof", "water resistant", "water-resistant", "sweat", "rain", "swim"],
    "warranty": ["warranty", "guarantee"],
    "weight": ["weight", "heavy", "how light"],
    "size": ["size", "fit me", "dimensions", "how big"],
    "noise cancelling": ["noise cancelling", "anc", "noise"],
    "microphone": ["mic", "microphone"],
}
SPEC_TO_FEATURES = {"battery life": ["fastcharge"], "water resistance": ["waterres", "waterproof"],
                    "noise cancelling": ["anc"], "weight": ["lightweight"]}


@dataclass
class ShopperProfile:
    recipient: Optional[str] = None
    colours: List[str] = field(default_factory=list)
    avoid: List[str] = field(default_factory=list)

    def summary(self) -> List[str]:
        out = []
        if self.recipient:
            out.append("for yourself" if self.recipient == "self" else f"gift for {self.recipient}")
        if self.colours:
            out.append("prefers " + "/".join(self.colours))
        if self.avoid:
            out.append("no " + ", ".join(self.avoid))
        return out


def _profile(st: Dict[str, Any]) -> ShopperProfile:
    if not isinstance(st.get("profile"), ShopperProfile):
        st["profile"] = ShopperProfile()
    return st["profile"]


def update_profile(profile: ShopperProfile, text: str) -> List[str]:
    """Learn durable facts from a message. Returns notes describing what changed."""
    t = normalise_text(text)
    notes: List[str] = []
    gifty = any(_contains(t, w) for w in ["gift", "present", "birthday", "anniversary"]) or " for my " in t or " for " in t
    if any(_contains(t, w) for w in SELF_WORDS):
        if profile.recipient != "self":
            notes.append("for yourself")
        profile.recipient = "self"
    elif gifty:
        for who, words in RECIPIENTS.items():
            if any(_contains(t, w) for w in words):
                if profile.recipient != who:
                    notes.append(f"gift for {who}")
                profile.recipient = who
                break
    for m in _AVOID_RE.finditer(t):
        phrase = re.sub(r"\b(colou?r|please|thanks|items?|products?)\b", "", m.group(1)).strip(" -")
        if not phrase or phrase in _AVOID_IGNORE or len(phrase) > 20 or phrase.split()[0] in _AVOID_IGNORE:
            continue
        if phrase not in profile.avoid:
            profile.avoid.append(phrase)
            notes.append(f"no {phrase}")
        if phrase in profile.colours:
            profile.colours.remove(phrase)
    for c in BASIC_COLOURS:
        if not _contains(t, c):
            continue
        if any(c == a or c in a.split() for a in profile.avoid):
            continue
        if re.search(r"\b(?:not|no|without|except|avoid|hate)\s+(?:any\s+|the\s+)?" + re.escape(c), t):
            continue
        c = "grey" if c == "gray" else c
        if c == "gold" and "rose gold" in profile.colours:
            continue
        if c not in profile.colours:
            profile.colours.append(c)
            notes.append(f"prefers {c}")
    profile.colours = profile.colours[-3:]
    profile.avoid = profile.avoid[-5:]
    return notes


def _item_text_with_colours(item: Dict[str, Any]) -> str:
    return _text(item) + " " + " ".join(item.get("colors") or []).lower() + " "


def apply_profile(pool: List[Dict[str, Any]], profile: ShopperProfile) -> Tuple[List[Dict[str, Any]], str]:
    """Avoids are hard filters; colour likes narrow the pool only when something matches
    (otherwise we say so rather than returning nothing)."""
    note = ""
    if profile.avoid:
        kept = [i for i in pool if not any(_contains(_item_text_with_colours(i), a) for a in profile.avoid)]
        if kept:
            pool = kept
        elif pool:
            note += f"Everything that fits mentions {', '.join(profile.avoid)}, so I couldn't leave it out. "
    if profile.colours:
        coloured = [i for i in pool if any(_contains(_item_text_with_colours(i), c) for c in profile.colours)]
        if coloured:
            pool = coloured
        elif pool:
            note += f"There are no {'/'.join(profile.colours)} ones that fit, so I've included other colours. "
    return pool, note


def resolve_references(text: str, items: List[Dict[str, Any]], recs: List[Dict[str, Any]]) -> List[int]:
    """Map 'the second one', 'the cheaper one', 'your pick', 'the navy one', 'both' to shortlist positions."""
    if not items:
        return []
    t = normalise_text(text)
    n = len(items)
    m = re.search(r"\b(?:first|top)\s+(two|2|three|3)\b", t)
    if m:
        return list(range(min(2 if m.group(1) in ("two", "2") else 3, n)))
    found: List[int] = []
    for w, idx in _REF_ORDINALS.items():
        if _contains(t, w):
            i = idx if idx >= 0 else n - 1
            if i < n and i not in found:
                found.append(i)
    m = re.search(r"\b(?:number|no\.?|option|#)\s*(one|two|three|[123])\b", t)
    if m:
        i = {"one": 0, "two": 1, "three": 2}.get(m.group(1), None)
        i = int(m.group(1)) - 1 if i is None else i
        if i < n and i not in found:
            found.append(i)
    if found:
        return found
    prices = [i.get("price", 0) for i in items]
    if any(_contains(t, w) for w in ["cheaper one", "cheapest", "cheaper", "less expensive", "lowest price", "budget one"]):
        return [prices.index(min(prices))]
    if any(_contains(t, w) for w in ["pricier", "expensive one", "most expensive", "costlier", "premium one", "step-up", "step up"]):
        return [prices.index(max(prices))]
    if any(_contains(t, w) for w in ["your pick", "my pick", "recommended one", "you recommend", "you recommended", "best one"]):
        return [next((k for k, r in enumerate(recs) if r.get("recommended")), 0)]
    if any(_contains(t, w) for w in ["value one", "best value"]):
        idx = next((k for k, r in enumerate(recs) if r.get("role") == "Best value"), None)
        if idx is not None:
            return [idx]
    if any(_contains(t, w) for w in _ALL_WORDS):
        return list(range(n))
    # Distinctive words ("the navy one", "the prime one")
    words = [w for w in re.findall(r"[a-z]{3,}", t) if w not in _COMMON_WORDS and w not in ("the", "one", "and", "buy", "about", "more", "tell")]
    tokens = [set(re.findall(r"[a-z]{3,}", _item_text_with_colours(it))) for it in items]
    scores = []
    for k, toks in enumerate(tokens):
        others = set().union(*[tok for j, tok in enumerate(tokens) if j != k]) if n > 1 else set()
        scores.append(sum(1 for w in words if w in toks - others))
    if scores and max(scores) > 0 and scores.count(max(scores)) == 1:
        return [scores.index(max(scores))]
    if any(_contains(t, w) for w in ["it", "this", "that", "this one", "that one", "the one"]):
        return [next((k for k, r in enumerate(recs) if r.get("recommended")), 0)]
    return []


def _followup_intent(text: str) -> Optional[str]:
    t = normalise_text(text)
    if any(_contains(t, w) for w in FOLLOWUP_COMPARE):
        return "compare"
    if any(_contains(t, w) for w in FOLLOWUP_SELECT):
        return "select"
    if any(_contains(t, w) for w in FOLLOWUP_DETAIL) or t.strip().endswith("?"):
        return "detail"
    return None


def is_followup(text: str, session_id: str) -> bool:
    """Is this a question/command about the shortlist currently on screen?"""
    st = _STATE.get(session_id)
    if not st or not st.get("last_items"):
        return False
    t = normalise_text(text)
    new = parse_requirements(text)
    current_type = st["req"].product_type if st.get("req") else None
    if new.product_type and new.product_type != current_type:
        return False  # a different product is a new search
    if new.budget_max is not None or any(_contains(t, w) for w in ["cheaper options", "more options", "other options", "show more"]):
        return False  # refinements re-run the search
    intent = _followup_intent(text)
    # Statements of preference ("something in black", "no leather", "prefer blue")
    # refine the search; they are not questions about an item on screen.
    states_pref = bool(_AVOID_RE.search(t)) or any(_contains(t, w) for w in ["prefer", "something", "anything", "instead", "rather", "show me"])
    if states_pref and intent not in ("compare", "select") and not t.strip().endswith("?"):
        return False
    refs = resolve_references(text, st["last_items"], st.get("last_recs", []))
    pronoun = any(_contains(t, w) for w in ["it", "they", "them", "this", "that", "these", "those"])
    if intent == "compare":
        return True
    if intent == "detail" and any(_contains(t, w) for w in ["tell me about", "tell me more", "more about", "what about"]):
        return True
    if intent and (refs or pronoun):
        return True
    return bool(refs) and len(t.split()) <= 8


def _fit_for_use(item: Dict[str, Any], use: str) -> List[Dict[str, Any]]:
    return [f for f in features_of(item) if use in f["good_for"]]


def _detail_answer(item: Dict[str, Any], rec: Optional[Dict[str, Any]], st: Dict[str, Any], question: str) -> str:
    req: Requirements = st.get("req") or Requirements()
    q = normalise_text(question)
    asked_uses = [u for u, spec in USE_CASES.items() if u != "gift" and any(_contains(q, w.strip()) for w in spec["words"])]
    feats = features_of(item)
    name = item["name"]
    lines: List[str] = []
    for use in asked_uses[:1]:
        label = USE_CASES[use]["label"]
        matching = _fit_for_use(item, use)
        if matching:
            f = matching[0]
            lines.append(f"Yes - the {name} suits {label}. It lists {f['label'].lower()}: {f['benefit']}.")
        else:
            msg = f"The {name} doesn't list anything specific for {label}"
            hint = GUIDES.get(req.product_type or "", {}).get("look_for", {}).get(use)
            msg += f" (for {label} you'd want {hint})." if hint else "."
            alt = next((o for o in st.get("last_items", []) if o is not item and _fit_for_use(o, use)), None)
            if alt:
                af = _fit_for_use(alt, use)[0]
                msg += f" The {alt['name']} ({_fmt(alt['price'])}) lists {af['label'].lower()}, so I'd pick that one for {label}."
            lines.append(msg)
    asked_specs = [k for k, ws in SPEC_QUESTIONS.items() if any(_contains(q, w) for w in ws)]
    for spec in asked_specs:
        hit = next((f for f in feats if f["key"] in SPEC_TO_FEATURES.get(spec, [])), None)
        if hit:
            lines.append(f"On {spec}: it lists {hit['label'].lower()} - {hit['benefit']}.")
        else:
            lines.append(f"On {spec}: the catalog doesn't give {spec} details for this model, so I can't promise it - "
                         f"please check before buying.")
    if not lines and rec and rec.get("recommended") and any(_contains(q, w) for w in ["why", "explain", "reason"]):
        others = [o for o in st.get("last_items", []) if o is not item]
        mine = {f["key"] for f in feats}
        same_for_less = [o for o in others if {f["key"] for f in features_of(o)} <= mine and o["price"] > item["price"]]
        if feats:
            lines.append(f"I picked the {name} because it lists " + ", ".join(f["label"].lower() for f in feats[:3])
                         + (f", which matter for {_uses_text(req)}" if _uses_text(req) else "") + ".")
        else:
            prof = _profile(st).summary()
            lines.append(f"I picked the {name} because it best fits what you've told me"
                         + (f" ({', '.join(prof)})" if prof else "") + ".")
        if same_for_less:
            dearest = max(same_for_less, key=lambda o: o["price"])
            lines.append(f"The pricier options on the list don't add any listed feature, and it costs "
                         f"{_fmt(dearest['price'] - item['price'])} less than the {dearest['name']}.")
        elif rec.get("role") == "Best match":
            lines.append("It scored highest for what you told me you need, within your budget.")
        lines.append(_price_note(item, req))
    if not lines:
        lines.append(f"The {name} is {_fmt(item['price'])}, with {item.get('stock', 0)} in stock.")
        if feats:
            lines.append("What it offers: " + "; ".join(f"{f['label'].lower()} ({f['benefit']})" for f in feats[:3]) + ".")
        else:
            lines.append("The catalog doesn't list specific features beyond its name, so choose it mainly on price and looks.")
        if rec and rec.get("tradeoff"):
            lines.append(rec["tradeoff"])
        if rec and rec.get("recommended"):
            lines.append("It's the one I'd buy from this shortlist.")
    return " ".join(lines)


def _compare_answer(items: List[Dict[str, Any]], st: Dict[str, Any]) -> str:
    req: Requirements = st.get("req") or Requirements()
    key_sets = [{f["key"] for f in features_of(i)} for i in items]
    common = set.intersection(*key_sets) if key_sets else set()
    parts = []
    for i, keys in zip(items, key_sets):
        unique = [f["label"].lower() for f in features_of(i) if f["key"] in keys - common]
        parts.append(f"{i['name']} - {_fmt(i['price'])}" + (f", adds {', '.join(unique)}" if unique else ""))
    out = "Here's how they compare: " + "; ".join(parts) + "."
    common_labels = [f["label"].lower() for f in features_of(items[0]) if f["key"] in common]
    if common_labels:
        out += f" All of them list {', '.join(common_labels)}."

    def fit(i):
        return sum(1 for f in features_of(i) if any(u in f["good_for"] for u in req.use_cases))

    best = max(items, key=lambda i: (fit(i), len(features_of(i)), -i["price"]))
    cheapest = min(items, key=lambda i: i["price"])
    best_keys = {f["key"] for f in features_of(best)}
    if best is cheapest or best_keys <= {f["key"] for f in features_of(cheapest)}:
        out += f" My call: the {cheapest['name']} - the same listed features for the least money."
    else:
        extra = [f["label"].lower() for f in features_of(best) if f["key"] not in {g["key"] for g in features_of(cheapest)}]
        out += (f" My call: the {best['name']}" + (f", because it adds {extra[0]}" if extra else "")
                + f". If price matters most, the {cheapest['name']} saves {_fmt(best['price'] - cheapest['price'])}.")
    return out


def handle_followup(message: str, session_id: str) -> Optional[Dict[str, Any]]:
    with _SESSION_LOCKS_GUARD:
        lock = _SESSION_LOCKS[session_id]
    with lock:
        st = _STATE.get(session_id)
        if not st or not st.get("last_items"):
            return None
        items, recs = st["last_items"], st.get("last_recs", [])
        recs_by_sku = {r["sku"]: r for r in recs}
        intent = _followup_intent(message) or "detail"
        refs = resolve_references(message, items, recs)
        # Keep the shortlist's quick replies available after a follow-up answer.
        base = {"comparison": [], "context": context_chips(session_id), "followups": [
            _option("Why your pick?", "why your pick?"),
            _option("Compare them", "compare them"),
            _option("Cheaper options", "show me cheaper options"),
            _option("More options", "show me more options"),
        ]}
        if intent == "compare":
            chosen = [items[i] for i in refs] if len(refs) >= 2 else list(items)
            return {**base, "type": "text", "reply": _compare_answer(chosen, st), "products": [_public(i) for i in chosen]}
        if not refs:
            return {**base, "type": "text", "products": [],
                    "reply": "Which one do you mean - the first, second or third? You can also say 'the cheaper one' or 'your pick'.",
                    "clarify": {"question": "Which one?", "options": [
                        _option(f"#{k + 1} {it['name'][:26]}", f"tell me more about the {['first', 'second', 'third'][k]} one")
                        for k, it in enumerate(items[:3])]}}
        item = items[refs[0]]
        if intent == "select":
            st["selected_sku"] = item["sku"]
            if st.get("last_rec_id"):
                _learning.learner.feedback(st["last_rec_id"], "choose", item["sku"])
            return {**base, "type": "selection", "products": [_public(item)], "selected_sku": item["sku"],
                    "reply": f"Good choice - the {item['name']} for {_fmt(item['price'])}. "
                             f"I've opened it in checkout so you can review it before paying."}
        return {**base, "type": "text", "products": [_public(item)],
                "reply": _detail_answer(item, recs_by_sku.get(item["sku"]), st, message)}


def context_chips(session_id: str) -> List[str]:
    """Short labels of what the agent is remembering (shown in the UI)."""
    st = _STATE.get(session_id)
    if not st:
        return []
    chips: List[str] = []
    req = st.get("req")
    if req and req.product_type:
        chips.append(GUIDES[req.product_type]["name"])
        chips.extend(USE_CASES[u]["label"] for u in req.use_cases[:1] if u != "gift")
        if req.budget_max:
            chips.append(f"under {_fmt(req.budget_max)}")
    chips.extend(_profile(st).summary())
    return chips


def context_summary(session_id: str) -> str:
    """Compact, factual brief of the conversation state for the LLM and voice agent."""
    st = _STATE.get(session_id)
    if not st:
        return ""
    lines: List[str] = []
    prof = _profile(st).summary()
    if prof:
        lines.append("Shopper profile: " + "; ".join(prof) + ".")
    req = st.get("req")
    if req and req.product_type:
        bits = [GUIDES[req.product_type]["name"]]
        if req.use_cases:
            bits.append("for " + ", ".join(USE_CASES[u]["label"] for u in req.use_cases))
        if req.budget_max:
            bits.append(f"budget up to {_fmt(req.budget_max)}")
        lines.append("Currently looking for: " + " ".join(bits) + ".")
    items, recs = st.get("last_items") or [], st.get("last_recs") or []
    if items:
        lines.append("Shortlist on screen (the shopper refers to these by position):")
        for k, it in enumerate(items):
            r = next((x for x in recs if x["sku"] == it["sku"]), {})
            feats = ", ".join(f["label"] for f in features_of(it)) or "no listed features"
            star = " [recommended]" if r.get("recommended") else ""
            lines.append(f"{k + 1}. {it['name']} | SKU {it['sku']} | Rs {it['price']} | stock {it.get('stock', 0)} | {feats}{star}")
    if st.get("selected_sku"):
        lines.append(f"Shopper selected SKU {st['selected_sku']} for checkout.")
    return "\n".join(lines)


def shortlist_for_voice(session_id: str) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    st = _STATE.get(session_id) or {}
    items, recs = st.get("last_items") or [], st.get("last_recs") or []
    rec_sku = next((r["sku"] for r in recs if r.get("recommended")), None)
    pick = next((i for i in items if i["sku"] == rec_sku), items[0] if items else None)
    return items, pick


def forget(session_id: str, text: str) -> bool:
    if any(_contains(normalise_text(text), w) for w in FORGET_WORDS):
        reset(session_id)
        return True
    return False



# ===========================================================================
# Loop engineering: verify -> repair, and grounding of explanations
# ===========================================================================

MAX_REPAIR_ROUNDS = 3


def check_item(item: Dict[str, Any], req: "Requirements", profile: "ShopperProfile",
               catalog_by_sku: Dict[str, Dict[str, Any]], relaxed_budget: bool = False) -> List[str]:
    """Every hard constraint a recommended item must satisfy. Returns violations."""
    problems = []
    live = catalog_by_sku.get(item.get("sku"))
    if live is None:
        return ["not in catalog"]
    if live.get("stock", 0) <= 0:
        problems.append("out of stock")
    if live.get("price") != item.get("price"):
        problems.append("price changed")
    if not relaxed_budget and req.budget_max is not None and live.get("price", 0) > req.budget_max:
        problems.append("over budget")
    if not relaxed_budget and req.budget_min is not None and live.get("price", 0) < req.budget_min:
        problems.append("under minimum")
    if req.product_type and not _matches_type(live, req.product_type):
        problems.append("wrong product type")
    if profile and profile.avoid and any(_contains(_item_text_with_colours(live), a) for a in profile.avoid):
        # only a violation if an avoid-compliant alternative existed (apply_profile decides that)
        problems.append("contains an avoided attribute")
    return problems


def verify_and_repair(picks, req, profile, catalog, pool):
    """Verify each pick; replace failures by rebuilding without them. Bounded loop."""
    by_sku = _catalog_index(catalog)
    relaxed = bool(req.budget_max is not None and pool and all(i.get("price", 0) > req.budget_max for i in pool))
    avoid_possible = bool(profile and profile.avoid and pool and any(
        not any(_contains(_item_text_with_colours(i), a) for a in profile.avoid) for i in pool))
    report = {"rounds": 0, "removed": [], "checks": 0}
    banned: set = set()
    for _ in range(MAX_REPAIR_ROUNDS):
        report["rounds"] += 1
        bad = []
        for _, item in picks:
            report["checks"] += 1
            problems = check_item(item, req, profile, by_sku, relaxed)
            if "contains an avoided attribute" in problems and not avoid_possible:
                problems.remove("contains an avoided attribute")
            if problems:
                bad.append((item["sku"], problems))
        # duplicates (same SKU or same product line) are also a failure
        seen = set()
        for _, item in picks:
            key = _base_name(item)
            if key in seen:
                bad.append((item["sku"], ["duplicate product line"]))
            seen.add(key)
        if not bad:
            break
        for sku, problems in bad:
            banned.add(sku)
            report["removed"].append({"sku": sku, "problems": problems})
        remaining = [i for i in pool if i.get("sku") not in banned]
        picks = build_shortlist(catalog, req, pool=remaining) if remaining else []
    report["ok"] = not report["removed"] or report["rounds"] < MAX_REPAIR_ROUNDS
    return picks, report


_CATALOG_INDEX: Dict[int, Dict[str, Dict[str, Any]]] = {}


def _catalog_index(catalog):
    key = id(catalog)
    idx = _CATALOG_INDEX.get(key)
    if idx is None or len(idx) != len(catalog):
        if len(_CATALOG_INDEX) > 4:
            _CATALOG_INDEX.clear()
        idx = _CATALOG_INDEX[key] = {i.get("sku"): i for i in catalog}
    return idx


def grounded_reasons(item: Dict[str, Any], reasons: List[str]) -> List[str]:
    """Drop any feature claim that the product's own name/tags don't support."""
    keys = {f["label"].lower() for f in features_of(item)}
    known_labels = {f["label"].lower() for f in FEATURES}
    kept = []
    for r in reasons:
        label = r.split(":")[0].strip().lower()
        if label in known_labels and label not in keys:
            continue  # claims a feature this product doesn't list
        kept.append(r)
    return kept or ["A straightforward, well-priced option in this category."]
