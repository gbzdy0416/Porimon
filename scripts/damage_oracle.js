#!/usr/bin/env node
/**
 * damage_oracle.js
 *
 * Reads a JSON request from stdin, computes damage ranges via @smogon/calc,
 * and writes a JSON response to stdout.
 *
 * Node module resolution: run from /workspace/repos/pokemon-showdown (or any
 * directory that has @smogon/calc in node_modules), or set NODE_PATH.
 *
 * ── Request schema ──────────────────────────────────────────────────────────
 * {
 *   "gen": 8,                         // generation number (default 8)
 *   "attacker": {
 *     "species":  "Garchomp",
 *     "level":    50,                 // default 50
 *     "nature":   "Jolly",            // optional
 *     "ability":  "Rough Skin",       // optional
 *     "item":     "Choice Band",      // optional; null = unknown
 *     "status":   "brn",             // optional: brn/par/psn/tox/slp/frz
 *     "evs":  {"atk": 252},          // optional; omit = 0
 *     "ivs":  {"atk": 31},           // optional; omit = 31
 *     "boosts": {"atk": 1}           // optional in-battle stat boosts
 *   },
 *   "defender": { ... },              // same shape
 *   "move": "Earthquake",             // move name or id
 *   "field": {                        // optional
 *     "weather": "Sun",               // Sun/Rain/Sand/Snow
 *     "terrain": "Electric",          // Electric/Grassy/Misty/Psychic
 *     "attackerSide": {
 *       "isReflect": false,
 *       "isLightScreen": false,
 *       "isAuroraVeil": false
 *     },
 *     "defenderSide": {
 *       "isReflect": false,
 *       "isLightScreen": false,
 *       "isAuroraVeil": false
 *     }
 *   },
 *   // Extreme-corner overrides: compute multiple scenarios in one call.
 *   // Each scenario merges on top of attacker/defender/field above.
 *   "scenarios": [
 *     {
 *       "label": "max_atk",
 *       "attacker": {"nature": "Adamant", "evs": {"atk": 252}, "item": "Choice Band"},
 *       "defender": {"nature": "Hardy",   "evs": {}}
 *     },
 *     {
 *       "label": "min_atk",
 *       "attacker": {"nature": "Modest",  "evs": {}},
 *       "defender": {"nature": "Impish",  "evs": {"def": 252}, "item": "Rocky Helmet"}
 *     }
 *   ]
 * }
 *
 * ── Response schema ──────────────────────────────────────────────────────────
 * {
 *   "results": [
 *     {
 *       "label":       "max_atk",          // scenario label (or "default")
 *       "damage":      [min, max],          // normal hit roll range [int, int]
 *       "rolls":       [d1,d2,...,d16],     // all 16 rolls
 *       "crit_damage": [min, max],          // crit roll range
 *       "crit_rolls":  [...],
 *       "pct":         [minPct, maxPct],    // % of defender max HP (2dp)
 *       "crit_pct":    [minPct, maxPct],
 *       "desc":        "252 Atk Choice Band Garchomp Earthquake vs. ...",
 *       "crit_desc":   "...",
 *       "immune":      false                // true if the move does 0 damage
 *     }
 *   ],
 *   "error": null    // error message string if something went wrong
 * }
 */

'use strict';

// Allow running from any cwd by resolving @smogon/calc relative to this script
const path = require('path');
const calcDir = path.join(__dirname, '..', 'repos', 'pokemon-showdown', 'node_modules');
require('module').Module._nodeModulePaths(__dirname);

let smogonCalc;
try {
  // Try local node_modules first (script dir), then the showdown directory
  smogonCalc = require('@smogon/calc');
} catch (_) {
  smogonCalc = require(path.join(calcDir, '@smogon', 'calc'));
}

const { Generations, Pokemon, Move, Field, calculate } = smogonCalc;

// ── helpers ──────────────────────────────────────────────────────────────────

const STATUS_MAP = {
  brn: 'brn', burn: 'brn',
  par: 'par', paralysis: 'par',
  psn: 'psn', poison: 'psn',
  tox: 'tox', badpoison: 'tox',
  slp: 'slp', sleep: 'slp',
  frz: 'frz', freeze: 'frz',
};

function mergeDeep(base, overlay) {
  if (!overlay) return { ...base };
  const out = { ...base };
  for (const k of Object.keys(overlay)) {
    if (overlay[k] !== null && typeof overlay[k] === 'object' && !Array.isArray(overlay[k])) {
      out[k] = mergeDeep(base[k] || {}, overlay[k]);
    } else {
      out[k] = overlay[k];
    }
  }
  return out;
}

function buildPokemon(gen, spec) {
  const opts = {};
  if (spec.level   != null) opts.level   = spec.level;
  if (spec.nature  != null) opts.nature  = spec.nature;
  if (spec.ability != null) opts.ability = spec.ability;
  if (spec.item    != null) opts.item    = spec.item;
  if (spec.evs     != null) opts.evs     = spec.evs;
  if (spec.ivs     != null) opts.ivs     = spec.ivs;
  if (spec.boosts  != null) opts.boosts  = spec.boosts;
  if (spec.status  != null) opts.status  = STATUS_MAP[spec.status.toLowerCase()] || spec.status;
  if (spec.currentHp != null) opts.curHP = spec.currentHp; // fraction 0-100
  return new Pokemon(gen, spec.species, opts);
}

function buildField(spec) {
  if (!spec) return new Field();
  const opts = {};
  if (spec.weather) opts.weather = spec.weather;
  if (spec.terrain) opts.terrain = spec.terrain;
  if (spec.attackerSide) opts.attackerSide = spec.attackerSide;
  if (spec.defenderSide) opts.defenderSide = spec.defenderSide;
  return new Field(opts);
}

function runCalc(gen, atkSpec, defSpec, moveName, fieldSpec) {
  const attacker = buildPokemon(gen, atkSpec);
  const defender = buildPokemon(gen, defSpec);
  const field    = buildField(fieldSpec);
  const move     = new Move(gen, moveName);

  const normal = calculate(gen, attacker, defender, move, field);
  const critMove = new Move(gen, moveName, { isCrit: true });
  const crit   = calculate(gen, attacker, defender, critMove, field);

  const defHp = defender.originalCurHP || defender.maxHP();

  function pct(dmg) {
    return defHp > 0 ? Math.round(dmg / defHp * 10000) / 100 : 0;
  }

  const normalRolls = Array.isArray(normal.damage) ? normal.damage : [normal.damage];
  const critRolls   = Array.isArray(crit.damage)   ? crit.damage   : [crit.damage];

  const nMin = Math.min(...normalRolls);
  const nMax = Math.max(...normalRolls);
  const cMin = Math.min(...critRolls);
  const cMax = Math.max(...critRolls);

  return {
    damage:      [nMin, nMax],
    rolls:       normalRolls,
    crit_damage: [cMin, cMax],
    crit_rolls:  critRolls,
    pct:         [pct(nMin), pct(nMax)],
    crit_pct:    [pct(cMin), pct(cMax)],
    desc:        normal.desc(),
    crit_desc:   crit.desc(),
    immune:      nMin === 0 && nMax === 0,
  };
}

// ── main ─────────────────────────────────────────────────────────────────────

let raw = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => { raw += chunk; });
process.stdin.on('end', () => {
  let req;
  try {
    req = JSON.parse(raw);
  } catch (e) {
    process.stdout.write(JSON.stringify({ results: [], error: `JSON parse error: ${e.message}` }) + '\n');
    process.exit(0);
  }

  try {
    const genNum = req.gen || 8;
    const gen    = Generations.get(genNum);
    const move   = req.move;

    if (!move)             throw new Error('missing field: move');
    if (!req.attacker)     throw new Error('missing field: attacker');
    if (!req.defender)     throw new Error('missing field: defender');

    const scenarios = req.scenarios && req.scenarios.length > 0
      ? req.scenarios
      : [{ label: 'default' }];

    const results = scenarios.map(scenario => {
      const atkSpec  = mergeDeep(req.attacker, scenario.attacker);
      const defSpec  = mergeDeep(req.defender, scenario.defender);
      const fieldSpec = mergeDeep(req.field || {}, scenario.field);
      const label    = scenario.label || 'default';

      try {
        return { label, ...runCalc(gen, atkSpec, defSpec, move, fieldSpec) };
      } catch (err) {
        return { label, error: err.message };
      }
    });

    process.stdout.write(JSON.stringify({ results, error: null }) + '\n');
  } catch (e) {
    process.stdout.write(JSON.stringify({ results: [], error: e.message }) + '\n');
  }

  process.exit(0);
});
