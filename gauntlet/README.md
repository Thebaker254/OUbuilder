# Gauntlet teams

One folder per archetype, one `.txt` Showdown export per team:

    gauntlet/offense/rain_dance.txt
    gauntlet/stall/skarmory_blissey.txt
    gauntlet/slop/registeel_mixed.txt

Fill it from the three Smogon threads (strategy/archetypes, compendium, sample teams):
copy each team's paste into a file (or a multi-team dump with `=== name ===` headers) and run

    python scripts/import_teams.py dump.txt --archetype balance

Pick roughly one team per archetype. Version-control this folder: win rates are only
comparable between runs that used the same gauntlet.
