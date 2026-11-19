#!/usr/bin/env node
/**
 * Long-lived HTTP server for @smogon/calc (avoids per-request Node startup).
 *
 *   cd repos/pokemon-showdown && npm install   # once
 *   DAMAGE_ORACLE_PORT=8090 node ../scripts/damage_oracle_server.js
 *
 * Python: export DAMAGE_ORACLE_URL=http://127.0.0.1:8090/
 *
 * POST / or POST /calc  Content-Type: application/json  body = same JSON as damage_oracle.js stdin
 * GET  /health          → {"ok":true}
 */
'use strict';

const http = require('http');
const path = require('path');

const port = parseInt(process.env.DAMAGE_ORACLE_PORT || '8090', 10);
const host = process.env.DAMAGE_ORACLE_HOST || '127.0.0.1';

// Resolve @smogon/calc from pokemon-showdown/node_modules
const psRoot = path.join(__dirname, '..', 'repos', 'pokemon-showdown');
process.chdir(psRoot);

const { computeDamageRequest } = require(path.join(__dirname, 'damage_oracle.js'));

const server = http.createServer((req, res) => {
  const url = req.url.split('?')[0];

  if (req.method === 'GET' && (url === '/health' || url === '/')) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: true, service: 'damage_oracle' }));
    return;
  }

  if (req.method !== 'POST' || (url !== '/' && url !== '/calc')) {
    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: 'not found', hint: 'POST / or /calc with JSON body' }));
    return;
  }

  let body = '';
  req.on('data', chunk => { body += chunk; });
  req.on('end', () => {
    let json;
    try {
      json = JSON.parse(body || '{}');
    } catch (e) {
      res.writeHead(400, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ results: [], error: `JSON parse error: ${e.message}` }));
      return;
    }
    const out = computeDamageRequest(json);
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(out));
  });
});

server.listen(port, host, () => {
  // eslint-disable-next-line no-console
  console.error(`[damage_oracle_server] http://${host}:${port}/  (POST JSON → damage results)`);
});
