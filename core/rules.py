# core/rules.py
def normalize_event_type(s: str) -> str:
    s = (s or "").strip().lower()
    mapping = {
        "bizwar": "bizwar", "business war": "bizwar", "biz": "bizwar",
        "rp fabrik": "rpfabrik", "rpfabrik": "rpfabrik", "rp-fabrik": "rpfabrik",
        "waffenfabrik": "waffenfabrik", "waf": "waffenfabrik",
        "ekz": "ekz", "einkaufszentrum": "ekz",
        "weinberge": "weinberge", "weinberg": "weinberge",
        "50er": "50er", "50": "50er",
        "40er": "40er", "40": "40er",
        "gießerei": "giesserei", "giesserei": "giesserei", "guss": "giesserei",
        "hafen": "hafen", "werft": "hafen", "hafen/werft": "hafen",
        "hotel": "hotel", "übernahme des hotels": "hotel", "uebernahme des hotels": "hotel",
        "bank": "flugzeugtraeger", "flugzeugträger": "flugzeugtraeger", "flugzeugtraeger": "flugzeugtraeger",
        "geiselnahmen": "robbery", "shoprobs": "robbery", "shoprob": "robbery",
        "fam raids": "famraids", "fam-raids": "famraids", "famraid": "famraids",
        "cayo": "cayo", "cayo perico": "cayo",
        "state": "statecontrol", "state control": "statecontrol", "statecontrol": "statecontrol",
    }
    return mapping.get(s, s)
