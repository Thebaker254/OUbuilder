#!/usr/bin/env node
// Dump Gen 3 species + moves from a real Pokemon Showdown checkout to JSON for the Python tools.
//   cd /path/to/pokemon-showdown && npm install && node build
//   PS_DIR=/path/to/pokemon-showdown node node/dump_dex.js data/dex.json
// (UNTESTED in the authoring sandbox: no network access to install Showdown.)
const fs = require('fs');
const path = require('path');

const psDir = process.env.PS_DIR;
let PS;
if (psDir) {
  try { PS = require(path.resolve(psDir, 'dist', 'sim')); }
  catch (e) { PS = require(path.resolve(psDir)); }
} else {
  PS = require('pokemon-showdown');
}
const dex = PS.Dex.mod('gen3');
const toID = (s) => String(s).toLowerCase().replace(/[^a-z0-9]/g, '');

function learnsetOf(s) {
  let ld = dex.species.getLearnsetData(s.id);
  let ls = ld && ld.learnset;
  if (!ls && s.baseSpecies && s.baseSpecies !== s.name) {
    ld = dex.species.getLearnsetData(toID(s.baseSpecies));
    ls = ld && ld.learnset;
  }
  const out = [];
  for (const [mv, srcs] of Object.entries(ls || {})) {
    if (srcs.some((x) => String(x).startsWith('3'))) out.push(mv);
  }
  return out;
}

const species = {};
for (const s of dex.species.all()) {
  if (!s.exists || s.num <= 0 || s.gen > 3) continue;
  species[s.id] = {
    name: s.name,
    types: s.types,
    baseStats: s.baseStats,
    abilities: [s.abilities[0], s.abilities[1]].filter(Boolean),
    learnset: learnsetOf(s),
  };
}

const moves = {};
for (const m of dex.moves.all()) {
  if (!m.exists || m.gen > 3 || m.num <= 0) continue;
  moves[m.id] = {
    name: m.name, type: m.type, basePower: m.basePower,
    accuracy: m.accuracy === true ? 100 : m.accuracy, pp: m.pp,
    category: m.category, priority: m.priority, target: m.target,
    flags: m.flags, status: m.status || null, volatileStatus: m.volatileStatus || null,
    sideCondition: m.sideCondition || null, boosts: m.boosts || null,
    selfdestruct: m.selfdestruct || null, drain: m.drain || null, heal: m.heal || null,
    multihit: m.multihit || null,
  };
}

const out = process.argv[2] || 'data/dex.json';
fs.mkdirSync(path.dirname(out), { recursive: true });
fs.writeFileSync(out, JSON.stringify({ species, moves }));
console.log(`Wrote ${out}: ${Object.keys(species).length} species, ${Object.keys(moves).length} moves`);
