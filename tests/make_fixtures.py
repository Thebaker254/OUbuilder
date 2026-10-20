"""Generates SYNTHETIC fixtures for offline testing. Not real Smogon data and not
authoritative Pokemon data: the usage numbers are invented and base stats were
typed from memory. Real runs use data/dex.json (from node/dump_dex.js) and the
live chaos JSON."""
import json
import os

HERE = os.path.dirname(__file__)

SPECIES = {  # name: (types, hp/atk/def/spa/spd/spe, abilities)
    "Lanturn": (["Water", "Electric"], (125, 58, 58, 76, 76, 67), ["Volt Absorb", "Illuminate"]),
    "Skarmory": (["Steel", "Flying"], (65, 80, 140, 40, 70, 70), ["Keen Eye", "Sturdy"]),
    "Blissey": (["Normal"], (255, 10, 10, 75, 135, 55), ["Natural Cure", "Serene Grace"]),
    "Snorlax": (["Normal"], (160, 110, 65, 65, 110, 30), ["Immunity", "Thick Fat"]),
    "Salamence": (["Dragon", "Flying"], (95, 135, 80, 110, 80, 100), ["Intimidate"]),
    "Tyranitar": (["Rock", "Dark"], (100, 134, 110, 95, 100, 61), ["Sand Stream"]),
    "Metagross": (["Steel", "Psychic"], (80, 135, 130, 95, 90, 70), ["Clear Body"]),
    "Gengar": (["Ghost", "Poison"], (60, 65, 60, 130, 75, 110), ["Levitate"]),
    "Zapdos": (["Electric", "Flying"], (90, 90, 85, 125, 90, 100), ["Pressure"]),
    "Swampert": (["Water", "Ground"], (100, 110, 90, 85, 90, 60), ["Torrent"]),
    "Suicune": (["Water"], (100, 75, 115, 90, 115, 85), ["Pressure"]),
    "Celebi": (["Psychic", "Grass"], (100, 100, 100, 100, 100, 100), ["Natural Cure"]),
    "Jirachi": (["Steel", "Psychic"], (100, 100, 100, 100, 100, 100), ["Serene Grace"]),
    "Starmie": (["Water", "Psychic"], (60, 75, 85, 100, 85, 115), ["Illuminate", "Natural Cure"]),
    "Heracross": (["Bug", "Fighting"], (80, 125, 75, 40, 95, 85), ["Swarm", "Guts"]),
    "Dugtrio": (["Ground"], (35, 80, 50, 50, 70, 120), ["Sand Veil", "Arena Trap"]),
    "Magneton": (["Electric", "Steel"], (50, 60, 95, 120, 70, 70), ["Magnet Pull", "Sturdy"]),
    "Forretress": (["Bug", "Steel"], (75, 90, 140, 60, 60, 40), ["Sturdy"]),
    "Registeel": (["Steel"], (80, 75, 150, 75, 150, 50), ["Clear Body"]),
    "Milotic": (["Water"], (95, 60, 79, 100, 125, 81), ["Marvel Scale"]),
    "Gyarados": (["Water", "Flying"], (95, 125, 79, 60, 100, 81), ["Intimidate"]),
    "Raikou": (["Electric"], (90, 85, 75, 115, 100, 115), ["Pressure"]),
    "Claydol": (["Ground", "Psychic"], (60, 70, 105, 70, 120, 75), ["Levitate"]),
    "Exeggutor": (["Grass", "Psychic"], (95, 95, 85, 125, 65, 55), ["Chlorophyll"]),
}

S, P, X = "Status", "Physical", "Special"   # category only matters for status vs damaging here
MOVES = {  # name: (type, bp, accuracy, category)
    "Reversal": ("Fighting", 0, 100, P), "Flail": ("Normal", 0, 100, P), "Endure": ("Normal", 0, 100, S),
    "Thunderbolt": ("Electric", 95, 100, X), "Surf": ("Water", 95, 100, X), "Rest": ("Psychic", 0, 100, S),
    "Sleep Talk": ("Normal", 0, 100, S), "Spikes": ("Ground", 0, 100, S), "Drill Peck": ("Flying", 80, 100, P),
    "Whirlwind": ("Normal", 0, 100, S), "Toxic": ("Poison", 0, 85, S), "Softboiled": ("Normal", 0, 100, S),
    "Seismic Toss": ("Fighting", 0, 100, P), "Thunder Wave": ("Electric", 0, 100, S),
    "Flamethrower": ("Fire", 95, 100, X), "Ice Beam": ("Ice", 95, 100, X), "Curse": ("Ghost", 0, 100, S),
    "Return": ("Normal", 102, 100, P), "Earthquake": ("Ground", 100, 100, P), "Shadow Ball": ("Ghost", 80, 100, X),
    "Dragon Dance": ("Dragon", 0, 100, S), "Dragon Claw": ("Dragon", 80, 100, X), "Rock Slide": ("Rock", 75, 90, P),
    "Fire Blast": ("Fire", 120, 85, X), "Brick Break": ("Fighting", 75, 100, P), "Pursuit": ("Dark", 40, 100, P),
    "Focus Punch": ("Fighting", 150, 100, P), "Meteor Mash": ("Steel", 100, 85, P),
    "Explosion": ("Normal", 250, 100, P), "Psychic": ("Psychic", 90, 100, X), "Ice Punch": ("Ice", 75, 100, P),
    "Fire Punch": ("Fire", 75, 100, P), "Hypnosis": ("Psychic", 0, 60, S), "Calm Mind": ("Psychic", 0, 100, S),
    "Roar": ("Normal", 0, 100, S), "Leech Seed": ("Grass", 0, 90, S), "Recover": ("Normal", 0, 100, S),
    "Wish": ("Normal", 0, 100, S), "Protect": ("Normal", 0, 100, S), "Rapid Spin": ("Normal", 20, 100, P),
    "Megahorn": ("Bug", 120, 85, P), "Swords Dance": ("Normal", 0, 100, S), "Aerial Ace": ("Flying", 60, 100, P),
    "Substitute": ("Normal", 0, 100, S), "Hydro Pump": ("Water", 120, 80, X), "Sleep Powder": ("Grass", 0, 75, S),
    "Giga Drain": ("Grass", 60, 100, X), "Hidden Power Ice": ("Ice", 70, 100, P),
    "Hidden Power Fire": ("Fire", 70, 100, P), "Hidden Power Bug": ("Bug", 70, 100, P),
    "Hidden Power Flying": ("Flying", 70, 100, P), "Baton Pass": ("Normal", 0, 100, S),
}

# name: usage, ability, item, spread, [(move, share)], [teammates], [checks]
CHAOS = {
    "Skarmory": (.38, "Keen Eye", "Leftovers", "Impish:252/0/252/0/0/4",
                 [("Spikes", .9), ("Drill Peck", .8), ("Whirlwind", .7), ("Rest", .5), ("Toxic", .3), ("Sleep Talk", .2)],
                 ["Blissey", "Zapdos", "Tyranitar", "Gengar", "Celebi"], ["Metagross", "Zapdos", "Gengar"]),
    "Blissey": (.35, "Natural Cure", "Leftovers", "Bold:0/0/252/0/252/4",
                [("Seismic Toss", .9), ("Softboiled", .9), ("Thunder Wave", .6), ("Flamethrower", .5), ("Toxic", .3), ("Ice Beam", .2)],
                ["Skarmory", "Tyranitar", "Heracross", "Dugtrio"], ["Heracross", "Tyranitar"]),
    "Snorlax": (.34, "Immunity", "Leftovers", "Careful:96/252/0/0/160/0",
                [("Curse", .8), ("Return", .8), ("Rest", .6), ("Sleep Talk", .5), ("Earthquake", .5), ("Shadow Ball", .3)],
                ["Skarmory", "Celebi", "Gengar"], ["Heracross", "Gengar"]),
    "Salamence": (.33, "Intimidate", "Leftovers", "Adamant:0/252/0/0/4/252",
                  [("Dragon Dance", .7), ("Brick Break", .6), ("Earthquake", .8), ("Rock Slide", .6), ("Fire Blast", .5), ("Dragon Claw", .3)],
                  ["Skarmory", "Blissey", "Celebi"], ["Skarmory", "Jirachi", "Registeel"]),
    "Tyranitar": (.40, "Sand Stream", "Leftovers", "Adamant:0/252/0/0/4/252",
                  [("Pursuit", .9), ("Rock Slide", .8), ("Earthquake", .6), ("Fire Blast", .5), ("Focus Punch", .4), ("Dragon Dance", .3)],
                  ["Skarmory", "Blissey", "Zapdos"], ["Heracross", "Swampert"]),
    "Metagross": (.30, "Clear Body", "Leftovers", "Adamant:0/252/4/0/0/252",
                  [("Meteor Mash", .95), ("Earthquake", .85), ("Explosion", .7), ("Psychic", .5), ("Rock Slide", .3)],
                  ["Skarmory", "Blissey", "Zapdos"], ["Suicune", "Swampert", "Blissey"]),
    "Gengar": (.30, "Levitate", "Leftovers", "Timid:0/0/0/252/4/252",
               [("Thunderbolt", .6), ("Ice Punch", .7), ("Fire Punch", .6), ("Explosion", .8), ("Shadow Ball", .6), ("Hypnosis", .5)],
               ["Skarmory", "Snorlax", "Blissey"], ["Tyranitar", "Heracross"]),
    "Zapdos": (.30, "Pressure", "Leftovers", "Timid:0/0/4/252/0/252",
               [("Thunderbolt", .95), ("Hidden Power Ice", .7), ("Rest", .6), ("Sleep Talk", .5), ("Thunder Wave", .4), ("Toxic", .3)],
               ["Skarmory", "Tyranitar", "Blissey"], ["Raikou", "Magneton", "Registeel"]),
    "Swampert": (.27, "Torrent", "Leftovers", "Relaxed:252/0/200/0/56/0",
                 [("Surf", .9), ("Earthquake", .9), ("Ice Beam", .6), ("Rest", .4), ("Sleep Talk", .3), ("Toxic", .3)],
                 ["Skarmory", "Zapdos", "Celebi"], ["Celebi", "Exeggutor"]),
    "Suicune": (.30, "Pressure", "Leftovers", "Bold:252/0/252/0/0/4",
                [("Surf", .9), ("Ice Beam", .7), ("Calm Mind", .8), ("Rest", .8), ("Sleep Talk", .7), ("Roar", .2)],
                ["Skarmory", "Snorlax", "Metagross"], ["Raikou", "Celebi", "Zapdos"]),
    "Celebi": (.22, "Natural Cure", "Leftovers", "Calm:252/0/0/0/252/4",
               [("Psychic", .7), ("Leech Seed", .5), ("Recover", .8), ("Hidden Power Fire", .5), ("Baton Pass", .4), ("Calm Mind", .4)],
               ["Skarmory", "Snorlax", "Swampert"], ["Tyranitar", "Heracross", "Gengar"]),
    "Jirachi": (.20, "Serene Grace", "Leftovers", "Careful:252/0/0/0/252/4",
                [("Wish", .8), ("Protect", .8), ("Ice Punch", .6), ("Fire Punch", .6), ("Psychic", .4), ("Calm Mind", .3)],
                ["Skarmory", "Tyranitar", "Salamence"], ["Heracross", "Tyranitar"]),
    "Starmie": (.25, "Natural Cure", "Leftovers", "Timid:0/0/0/252/4/252",
                [("Surf", .9), ("Thunderbolt", .6), ("Ice Beam", .7), ("Rapid Spin", .8), ("Recover", .8), ("Psychic", .5)],
                ["Skarmory", "Snorlax", "Blissey"], ["Zapdos", "Raikou", "Celebi"]),
    "Heracross": (.20, "Guts", "Choice Band", "Adamant:0/252/0/0/4/252",
                  [("Megahorn", .95), ("Brick Break", .7), ("Rock Slide", .6), ("Earthquake", .6), ("Focus Punch", .4), ("Swords Dance", .3)],
                  ["Skarmory", "Blissey", "Celebi"], ["Skarmory", "Zapdos", "Jirachi"]),
    "Dugtrio": (.22, "Arena Trap", "Leftovers", "Jolly:0/252/0/0/4/252",
                [("Earthquake", .99), ("Rock Slide", .8), ("Aerial Ace", .7), ("Substitute", .4)],
                ["Blissey", "Skarmory", "Gengar"], ["Skarmory", "Gengar", "Zapdos"]),
    "Magneton": (.15, "Magnet Pull", "Leftovers", "Modest:0/0/0/252/4/252",
                 [("Thunderbolt", .9), ("Hidden Power Fire", .6), ("Toxic", .4), ("Thunder Wave", .4), ("Substitute", .3), ("Explosion", .3)],
                 ["Skarmory", "Snorlax", "Blissey"], ["Swampert", "Claydol"]),
    "Forretress": (.18, "Sturdy", "Leftovers", "Relaxed:252/0/200/0/56/0",
                   [("Spikes", .9), ("Rapid Spin", .8), ("Explosion", .8), ("Toxic", .3), ("Hidden Power Bug", .2)],
                   ["Skarmory", "Blissey", "Gengar"], ["Tyranitar", "Heracross"]),
    "Registeel": (.06, "Clear Body", "Leftovers", "Careful:252/0/4/0/252/0",
                  [("Seismic Toss", .8), ("Toxic", .8), ("Rest", .7), ("Sleep Talk", .6), ("Curse", .4), ("Thunder Wave", .4)],
                  ["Blissey", "Skarmory", "Snorlax"], ["Heracross", "Tyranitar"]),
    "Milotic": (.15, "Marvel Scale", "Leftovers", "Bold:252/0/252/0/0/4",
                [("Surf", .9), ("Ice Beam", .7), ("Recover", .8), ("Toxic", .5), ("Rest", .3), ("Sleep Talk", .2)],
                ["Skarmory", "Snorlax", "Celebi"], ["Zapdos", "Raikou", "Celebi"]),
    "Gyarados": (.14, "Intimidate", "Leftovers", "Adamant:0/252/0/0/4/252",
                 [("Dragon Dance", .9), ("Earthquake", .8), ("Hydro Pump", .5), ("Hidden Power Flying", .5), ("Rest", .3), ("Sleep Talk", .3)],
                 ["Skarmory", "Blissey", "Snorlax"], ["Zapdos", "Raikou", "Magneton"]),
    "Raikou": (.10, "Pressure", "Leftovers", "Timid:0/0/4/252/0/252",
               [("Thunderbolt", .95), ("Calm Mind", .7), ("Hidden Power Ice", .6), ("Rest", .6), ("Sleep Talk", .5), ("Roar", .2)],
               ["Skarmory", "Tyranitar", "Snorlax"], ["Swampert", "Claydol"]),
    "Claydol": (.12, "Levitate", "Leftovers", "Bold:252/0/252/0/0/4",
                [("Earthquake", .8), ("Rapid Spin", .9), ("Explosion", .5), ("Ice Beam", .5), ("Psychic", .4), ("Toxic", .3)],
                ["Skarmory", "Blissey", "Zapdos"], ["Gengar", "Tyranitar", "Heracross"]),
    "Exeggutor": (.15, "Chlorophyll", "Leftovers", "Modest:0/0/0/252/4/252",
                  [("Sleep Powder", .8), ("Psychic", .8), ("Explosion", .7), ("Giga Drain", .5), ("Hidden Power Fire", .4), ("Substitute", .4)],
                  ["Skarmory", "Snorlax", "Blissey"], ["Tyranitar", "Heracross", "Gengar"]),
    # Anchor with deliberately thin stats, like a lesser-used mon:
    "Lanturn": (.03, "Volt Absorb", "Leftovers", "Modest:40/0/0/252/216/0",
                [("Thunderbolt", .95), ("Surf", .95), ("Rest", .9), ("Sleep Talk", .9)],
                ["Skarmory", "Snorlax", "Celebi"], ["Celebi", "Exeggutor", "Magneton"]),
}


def to_id(s):
    return "".join(c for c in s.lower() if c.isalnum())


def build():
    dex = {"species": {}, "moves": {}}
    for n, (types, bs, abil) in SPECIES.items():
        dex["species"][to_id(n)] = {"name": n, "types": types, "abilities": abil,
                                    "baseStats": dict(zip(["hp", "atk", "def", "spa", "spd", "spe"], bs))}
    for n, (t, bp, acc, cat) in MOVES.items():
        dex["moves"][to_id(n)] = {"name": n, "type": t, "basePower": bp, "accuracy": acc, "category": cat}

    data = {}
    for n, (use, abil, item, spread, moves, mates, checks) in CHAOS.items():
        w = 100000 * use
        data[n] = {
            "usage": use, "Raw count": int(w),
            "Abilities": {abil: w}, "Items": {item: w * .8, "Choice Band": w * .2} if item != "Choice Band" else {item: w},
            "Spreads": {spread: w * .6, spread.replace("252", "248", 1): w * .4},
            "Moves": {m: w * s for m, s in moves},
            "Teammates": {t: 100 - 12 * i for i, t in enumerate(mates)},
            "Checks and Counters": {c: [200.0, 0.75 - 0.05 * i, 0.03] for i, c in enumerate(checks)},
        }
    chaos = {"info": {"metagame": "gen3ou", "cutoff": 1500, "number of battles": 99999}, "data": data}
    os.makedirs(os.path.join(HERE, "fixtures"), exist_ok=True)
    with open(os.path.join(HERE, "fixtures", "mini_dex.json"), "w", encoding="utf-8") as f:
        json.dump(dex, f, indent=1)
    with open(os.path.join(HERE, "fixtures", "mini_chaos.json"), "w", encoding="utf-8") as f:
        json.dump(chaos, f, indent=1)


if __name__ == "__main__":
    build()
    print("fixtures written")
