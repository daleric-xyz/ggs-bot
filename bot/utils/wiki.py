BASE = "https://oldschool.runescape.wiki/w/Special:FilePath/"


def sprite(filename: str) -> str:
    """Return a direct-link wiki image URL Discord can embed as a thumbnail."""
    return BASE + filename.replace(" ", "_")


SKILL_ICON = {
    "attack":       sprite("Attack_icon.png"),
    "defence":      sprite("Defence_icon.png"),
    "strength":     sprite("Strength_icon.png"),
    "hitpoints":    sprite("Hitpoints_icon.png"),
    "ranged":       sprite("Ranged_icon.png"),
    "prayer":       sprite("Prayer_icon.png"),
    "magic":        sprite("Magic_icon.png"),
    "cooking":      sprite("Cooking_icon.png"),
    "woodcutting":  sprite("Woodcutting_icon.png"),
    "fletching":    sprite("Fletching_icon.png"),
    "fishing":      sprite("Fishing_icon.png"),
    "firemaking":   sprite("Firemaking_icon.png"),
    "crafting":     sprite("Crafting_icon.png"),
    "smithing":     sprite("Smithing_icon.png"),
    "mining":       sprite("Mining_icon.png"),
    "herblore":     sprite("Herblore_icon.png"),
    "agility":      sprite("Agility_icon.png"),
    "thieving":     sprite("Thieving_icon.png"),
    "slayer":       sprite("Slayer_icon.png"),
    "farming":      sprite("Farming_icon.png"),
    "runecraft":    sprite("Runecraft_icon.png"),
    "hunter":       sprite("Hunter_icon.png"),
    "construction": sprite("Construction_icon.png"),
    "sailing":      sprite("Sailing_icon.png"),
    "overall":      sprite("Stats_icon.png"),
}
