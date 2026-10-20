# ou-builder: anchor-based Gen 3 OU team builder (stages 1-3)

Give it **any** Gen 3 set (a Showdown export). It builds a team around that set from
ladder usage data plus damage calculations, and reports how the team handles the top
threats. Nothing is specific to any one Pokémon. If the anchor has no usage-stats entry
(a genuinely unexplored Pokémon), it falls back to calc-based checks and a usage-ranked
candidate pool.

    examples/lanturn.txt   <- just an example input

## Setup

    # 1. Real Gen 3 data from a Showdown checkout (one time, needs network)
    git clone https://github.com/smogon/pokemon-showdown && cd pokemon-showdown && npm install && node build
    cd ../ou-builder
    PS_DIR=../pokemon-showdown node node/dump_dex.js data/dex.json

    # 2. Optional, for the local gauntlet only
    pip install -r requirements.txt

## Extra commands

    python -m ou_builder friends-foes --team my_team.txt   # teammates / checks / counters-to-counters per member (CSV in reports/)

`friends-foes` reads the structured chaos JSON instead of scanning text sections, so a Pokemon with a short or missing
section cannot spill into the next one. The build and analyze reports also include a Checklist line
(Rock resists, Spikes/Dugtrio-vulnerable count, spinner) and a Speed tiers table.
`examples/sheet_team.txt` is the sample team from the ADV Team Tool sheet.

## Reviewing games

    python -m ou_builder review-replay --file replay.html --me YourShowdownName --save-opponent gauntlet/ladder_bots/name.txt

Summarises a saved replay (or raw log): result, faints in order and what hit them, hazards, damage taken by source,
moves used into immunities, and what the opponent revealed. `--save-opponent` writes the opponent's revealed team as
a PARTIAL set list (moves seen only, no EVs) that can serve as a rough sparring partner in the gauntlet.

## Team requirements

After the greedy fill, the builder checks hard requirements and swaps members in if needed: a Rapid Spin user when
Spikes are common and 3+ members are grounded, a Rock resist when Rock Slide is common, and an answer to Dugtrio
or Magneton when they are common and would trap a team member. Swaps are listed under Notes in the report.

## Practice arena (4 bots + you, on a local server)

Prediction: every bot asks "what would the opponent consider their best play?" (their moves scored the same way ours are), then scores its own options by expected payoff against that guess, blended in by a per-bot weight. `tft` (tit for tat) plays the high-value line while the opponent keeps doing the predicted thing; after a turn where they did something else, it assumes they will keep varying and answers that. One-ply only, and the opponent's set/bench are guesses.

Bots: `greedy` (always the top-scored play), `mixup` (20% chance of the runner-up), `aggro`
(attacks, rarely switches, uses Explosion), `stall` (status, recovery, switches). Each one
scores every move/switch with the damage calc, status/hazard/recovery rules, then plays.

    # window 1 (leave open):  cd pokemon-showdown   then   node pokemon-showdown start --no-security
    # window 2, in ou-builder:
    pip install poke-env
    python -m ou_builder make-teams --n 6 --include reports\lanturn\team.txt
    python -m ou_builder arena --games 20      (add --agents greedy,mixup,aggro,stall,tft to include the tit-for-tat bot)
    python -m ou_builder review-batch

Join as a human at http://localhost:8000 (pick any name, Gen 3 OU, paste your team, Battle!).
Games vs. you are logged with the opponent name; replays land in runs/replays/<bot>/.
`--mode league` plays a round robin instead of the ladder (no human needed).

**Untested live**: the sandbox could not run a server or poke-env. The decision logic and the
poke-env adapter (with fake battles) are unit-tested; the networked parts are not.

## Counter-meta team

    python -m ou_builder counter-meta

Reads the teams in `teams\` plus any teams human opponents showed in `runs\replays` (counted 3x), blends them into the
Smogon usage data (the weight on the local field grows with how many teams were seen, max 0.7), tries the most-used
mons as anchors, and saves the best-covering team as `teams\counter_<mon>.txt`. Run the arena again and `review-batch`
shows whether it actually beats the field. Small samples are noisy; treat it as a hypothesis to test.

## Real sets library (recommended)

    python -m ou_builder fetch-sets      # downloads the Gen 3 OU common-spreads paste to data/gen3ou_sets.txt

With a library loaded: (1) every threat is modelled as *all* its common sets, so a wall has to handle
Tyranitar's Dragon Dance and special sets, not one averaged set (damage shown is vs. the worst set);
(2) teammates are real sets, picked by how well they match ladder usage; (3) the report lists your
anchor's alternative sets from the library, scored on the same team. Add more pokepast.es pastes with
`fetch-sets --url <link> --url <link2>`. `fetch-sets` also prints any species/moves it could not match.

## Use

    python -m ou_builder fetch-stats                      # newest published month, 1500 cutoff (falls back to 0)
    python -m ou_builder build --set examples/lanturn.txt # -> reports/lanturn/{team.txt,report.md,threat_matrix.csv}
    python -m ou_builder analyze --team my_team.txt       # threat matrix + gap audit for any existing team
    PS_DIR=../pokemon-showdown python -m ou_builder validate --team reports/lanturn/team.txt
    python -m ou_builder gauntlet --team reports/lanturn/team.txt --games 50 --out runs/lanturn_v1.json

Offline: add `--stats-file path/to/gen3ou-1500.json` (the `chaos/` file from smogon.com/stats/YYYY-MM/).

## What it does

1. **Stats layer** (`stats.py`): loads `chaos/gen3ou-1500.json` (the machine-readable twin of the
   `moveset/*.txt` page): usage, spreads, items, moves, teammates, checks & counters.
   Tries the current month, then walks back up to 4 months.
2. **Core builder** (`core_builder.py`): anchor's top checks (stats, padded with damage-calc results) ->
   candidate pool (anchor's top teammates + top-usage mons) -> check-the-check links -> every 3-mon core
   scored on usage-weighted threat coverage, how many of the anchor's checks it answers, teammate
   synergy, and typing (anchor-weakness cover vs. stacked weaknesses) -> greedy fill to six, with bonuses
   for Rapid Spin when Spikes are common, and a cap on Explosion users.
3. **Analysis** (`analysis.py`): threat matrix for the top 20 species. Each cell is the best-move damage
   range in both directions plus speed, classed as `check` / `wall+status` / `wall` / `revenge` / none.
   Then a gap audit: Spikes/spin, Dugtrio/Magneton trapping (Gen 3 rules), weather, phazing, Explosion
   trades, stacked weaknesses, pressure on bulky threats, uncovered threats.
4. **Gauntlet** (`gauntlet.py`): plays the team vs. archetype teams in `gauntlet/` on a local server,
   with Wilson 95% intervals.

The slot-1 anchor set is never modified.

## Tested vs. untested (be aware)

Tested here, offline, with **synthetic fixtures** (`tests/make_fixtures.py`; invented usage numbers):
set parsing, Gen 3 stat/damage maths (checked against hand calculations and known Blissey/Skarmory stats),
type chart, stats accessors, month fallback, end-to-end build incl. an anchor missing from the stats,
`analyze`, team import. Run: `python -m unittest tests.test_core`.

**Not run** (the authoring sandbox had no network): live Smogon download, `node/dump_dex.js`, PS
`validate-team`, the poke-env gauntlet. Assumptions to verify on first run:
- chaos JSON field layout (`usage`, and `"Checks and Counters": {mon: [count, p, d]}`, ranked by `p - 4d`);
- `validate-team` accepts export-format text on stdin (otherwise pack it first);
- poke-env's constructor/import names for your installed version (`gauntlet.py` tries common spellings).

## Known simplifications (calc)

No crits, no Intimidate/Flash Fire/weather-speed effects, only common items modelled, variable-power moves
mostly ignored (Return = 102, Hidden Power = 70), Explosion handled as a trade. Threats are one
spread/item/ability each, with the union of their common attacks; usage-derived teammate sets are
the most common value of each field independently, so edit them before trusting them.

## Roadmap (stages 4-5)

Battle agent with damage-aware switching; 10-game ladder batches with saved logs; review loop that
proposes 1-2 constrained changes per cycle, tested on the gauntlet before being kept; anchor-set changes
only every 20-30 battles; role-value-over-replacement scoring to find underrated Pokémon.
