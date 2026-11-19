#!/usr/bin/env node
/**
 * damage_oracle.js — @smogon/calc bridge (stdin CLI + optional HTTP server import).
 *
 * CLI: JSON on stdin → JSON on stdout (unchanged).
 * Server: see damage_oracle_server.js (POST JSON → JSON).
 *
 * Env for HTTP mode (Python): DAMAGE_ORACLE_URL=http://127.0.0.1:8090/
 */

'use strict';

const path = require('path');
const calcDir = path.join(__dirname, '..', 'repos', 'pokemon-showdown', 'node_modules');
require('module').Module._nodeModulePaths(__dirname);

let smogonCalc;
try {
  smogonCalc = require('@smogon/calc');
} catch (_) {
  smogonCalc = require(path.join(calcDir, '@smogon', 'calc'));
}

const { Generations, Pokemon, Move, Field, calculate } = smogonCalc;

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
  if (spec.level != null) opts.level = spec.level;
  if (spec.nature != null) opts.nature = spec.nature;
  if (spec.ability != null) opts.ability = spec.ability;
  if (spec.item != null) opts.item = spec.item;
  if (spec.evs != null) opts.evs = spec.evs;
  if (spec.ivs != null) opts.ivs = spec.ivs;
  if (spec.boosts != null) opts.boosts = spec.boosts;
  if (spec.status != null) opts.status = STATUS_MAP[spec.status.toLowerCase()] || spec.status;
  if (spec.currentHp != null) opts.curHP = spec.currentHp;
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
  const field = buildField(fieldSpec);
  const move = new Move(gen, moveName);

  const normal = calculate(gen, attacker, defender, move, field);
  const critMove = new Move(gen, moveName, { isCrit: true });
  const crit = calculate(gen, attacker, defender, critMove, field);

  const defHp = defender.originalCurHP || defender.maxHP();

  function pct(dmg) {
    return defHp > 0 ? Math.round(dmg / defHp * 10000) / 100 : 0;
  }

  const normalRolls = Array.isArray(normal.damage) ? normal.damage : [normal.damage];
  const critRolls = Array.isArray(crit.damage) ? crit.damage : [crit.damage];

  const nMin = Math.min(...normalRolls);
  const nMax = Math.max(...normalRolls);
  const cMin = Math.min(...critRolls);
  const cMax = Math.max(...critRolls);

  return {
    damage: [nMin, nMax],
    rolls: normalRolls,
    crit_damage: [cMin, cMax],
    crit_rolls: critRolls,
    pct: [pct(nMin), pct(nMax)],
    crit_pct: [pct(cMin), pct(cMax)],
    desc: normal.desc(),
    crit_desc: crit.desc(),
    immune: nMin === 0 && nMax === 0,
  };
}

/**
 * @param {object} req - same schema as documented at top of file (historical)
 * @returns {{ results: object[], error: string|null }}
 */
function computeDamageRequest(req) {
  try {
    const genNum = req.gen || 8;
    const gen = Generations.get(genNum);
    const move = req.move;

    if (!move) throw new Error('missing field: move');
    if (!req.attacker) throw new Error('missing field: attacker');
    if (!req.defender) throw new Error('missing field: defender');

    const scenarios = req.scenarios && req.scenarios.length > 0
      ? req.scenarios
      : [{ label: 'default' }];

    const results = scenarios.map(scenario => {
      const atkSpec = mergeDeep(req.attacker, scenario.attacker);
      const defSpec = mergeDeep(req.defender, scenario.defender);
      const fieldSpec = mergeDeep(req.field || {}, scenario.field);
      const label = scenario.label || 'default';

      try {
        return { label, ...runCalc(gen, atkSpec, defSpec, move, fieldSpec) };
      } catch (err) {
        return { label, error: err.message };
      }
    });

    return { results, error: null };
  } catch (e) {
    return { results: [], error: e.message };
  }
}

module.exports = { computeDamageRequest, mergeDeep, buildPokemon, buildField, runCalc };

// ── CLI: stdin → stdout ───────────────────────────────────────────────────────

if (require.main === module) {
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
      return;
    }
    const out = computeDamageRequest(req);
    process.stdout.write(JSON.stringify(out) + '\n');
    process.exit(0);
  });
}
