/*
 * eda-preflight · bench board builder (KNOWN-GOOD boards, spec driven)
 *
 * Runs INSIDE the real EasyEDA Pro editor via `lceda-pro invoke --code-file`.
 * The spec is injected by scripts/build_bench_board.py into __SPEC__.
 *
 * WHY A BUILDER AND NOT A HAND-WRITTEN FIXTURE
 * --------------------------------------------
 * A rule set that only ever reports problems is untrustworthy. The bench
 * needs boards whose design is CORRECT, built in the real editor from real
 * library parts, so that the auditor staying silent on them is evidence of a
 * low false-positive rate rather than an assertion.
 *
 * ROUTING IS GEOMETRY-DRIVEN AND COLLISION-FREE BY CONSTRUCTION
 * -------------------------------------------------------------
 * The earlier hand-written fixture drew a shared vertical "trunk" per net
 * and ran horizontal stubs into it. The editor MERGES wires that touch or
 * overlap, so two stubs of different nets that happened to share a row
 * (y = 2400) were silently welded into one wire: VCC_3V3 and GND became a
 * single net. The board looked right to a human reader; the netlist said
 * otherwise.
 *
 * This builder never shares a corridor:
 *   * every pin gets its OWN short stub, pointing OUTWARD from its own
 *     symbol (direction is derived from the device's pin bounding box);
 *   * two stubs may only overlap when they belong to the SAME net;
 *   * a stub may not touch any other pin of any device;
 *   * the net name is handed to `sch_PrimitiveWire.create(points, net)`,
 *     which is the editor's own way of saying "this wire IS this net" —
 *     the editor then stores a NET attribute on the wire.
 *
 * Every build ends with a SELF-CHECK against the editor's own netlist:
 * the pin->net assignment the editor computed must match the spec exactly.
 * A builder that cannot prove it wired the board correctly has no business
 * shipping a "known-good" fixture.
 */
const SPEC = __SPEC__;

const log = [];
const note = (name, value) => { log.push({ name, value }); return value; };
const fail = (msg) => { throw new Error(msg); };

/* ------------------------------------------------------------------ */
/* 1. project + sheet                                                   */
/* ------------------------------------------------------------------ */
const pname = 'preflight_bench_' + SPEC.slug + '_' + Date.now();
const puuid = note('createProject', await eda.dmt_Project.createProject(
  pname, undefined, undefined, undefined, SPEC.title || 'eda-preflight known-good bench board'));
if (!puuid) fail('createProject failed');
if (!note('openProject', await eda.dmt_Project.openProject(puuid))) fail('openProject failed');
if (!note('waitForReady', await eda.dmt_Project.waitForReady(puuid, 30000))) fail('project not ready');

const suuid = note('createSchematic', await eda.dmt_Schematic.createSchematic());
if (!suuid) fail('createSchematic failed');
await new Promise(r => setTimeout(r, 1800));
const sinfo = await eda.dmt_Schematic.getSchematicInfo(suuid);
const page = (sinfo && sinfo.page && sinfo.page[0]) || null;
if (!page || !page.uuid) fail('no schematic page: ' + JSON.stringify(sinfo));
const tab = note('openDocument', await eda.dmt_EditorControl.openDocument(page.uuid));
if (!tab) fail('openDocument failed');
if (!note('waitForDocumentReady', await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000)))
  fail('document not ready');

/* ------------------------------------------------------------------ */
/* 2. place the REAL library parts                                      */
/* ------------------------------------------------------------------ */
const placed = [];
for (const p of SPEC.parts) {
  let dev = null;
  try {
    const r = await eda.lib_Device.search(p.key, undefined, undefined, undefined, 20, 1);
    const arr = Array.isArray(r) ? r : [];
    // prefer the exact manufacturer part number; fall back to the first hit
    dev = arr.find(x => x.name === p.key) || arr[0] || null;
  } catch (e) { note('search_' + p.ref + '_error', String(e)); }
  if (!dev) { note('search_' + p.ref, 'no library hit'); continue; }

  let comp = null;
  try {
    comp = await eda.sch_PrimitiveComponent.create(dev, p.x, p.y, undefined, 0, false, true, true);
  } catch (e) { note('create_' + p.ref + '_error', String(e)); continue; }
  if (!comp) { note('create_' + p.ref + '_error', 'falsy'); continue; }

  const id = comp.getState_PrimitiveId ? comp.getState_PrimitiveId() : comp.id;
  try { await eda.sch_PrimitiveComponent.modify(id, { designator: p.ref }); }
  catch (e) { note('modify_' + p.ref + '_error', String(e)); }
  placed.push({ ref: p.ref, id, device: dev.name, supplierId: dev.supplierId,
                desc: dev.description || '', fp: dev.footprintName });
}
note('placed', placed);
if (placed.length !== SPEC.parts.length)
  fail('only ' + placed.length + '/' + SPEC.parts.length + ' parts placed');

/* ------------------------------------------------------------------ */
/* 3. read the REAL pin geometry back from the editor                  */
/* ------------------------------------------------------------------ */
const allComps = await eda.sch_PrimitiveComponent.getAll();
const pinsByRef = {};
for (const c of (allComps || [])) {
  const ref = c.getState_Designator && c.getState_Designator();
  if (!ref) continue;
  const pid = c.getState_PrimitiveId ? c.getState_PrimitiveId() : c.id;
  let pins = [];
  try { pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(pid); }
  catch (e) { note('pins_' + ref + '_error', String(e)); continue; }
  pinsByRef[ref] = (pins || []).map(p => ({
    number: String(p.pinNumber || ''),
    name: String(p.pinName || ''),
    x: p.x, y: p.y
  }));
}
note('pinCounts', Object.fromEntries(Object.entries(pinsByRef).map(([k, v]) => [k, v.length])));

/* ------------------------------------------------------------------ */
/* 4. resolve spec pins -> real pins                                    */
/* ------------------------------------------------------------------ */
function resolvePin(ref, want) {
  const pins = pinsByRef[ref] || [];
  const byNumber = pins.filter(p => p.number === want);
  if (byNumber.length) return byNumber;
  return pins.filter(p => p.name === want);
}

const targets = [];           // {net, ref, pin, name, x, y}
const unresolved = [];
for (const n of SPEC.nets) {
  for (const ps of n.pins) {
    const hits = resolvePin(ps.ref, ps.pin);
    if (!hits.length) { unresolved.push(n.net + ':' + ps.ref + '.' + ps.pin); continue; }
    for (const h of hits) {
      targets.push({ net: n.net, ref: ps.ref, pin: h.number, name: h.name, x: h.x, y: h.y });
    }
  }
}
if (unresolved.length) fail('unresolved pins: ' + unresolved.join(', '));

/* ------------------------------------------------------------------ */
/* 5. outward direction per pin (from the device's own pin bounding box)*/
/* ------------------------------------------------------------------ */
function bbox(ref) {
  const pins = pinsByRef[ref] || [];
  let minx = Infinity, maxx = -Infinity, miny = Infinity, maxy = -Infinity;
  for (const p of pins) {
    if (p.x < minx) minx = p.x;
    if (p.x > maxx) maxx = p.x;
    if (p.y < miny) miny = p.y;
    if (p.y > maxy) maxy = p.y;
  }
  return { minx, maxx, miny, maxy, cx: (minx + maxx) / 2, cy: (miny + maxy) / 2 };
}
function outward(ref, pin) {
  const b = bbox(ref);
  const dx = pin.x - b.cx, dy = pin.y - b.cy;
  const halfW = (b.maxx - b.minx) / 2, halfH = (b.maxy - b.miny) / 2;
  if (halfW > 0 && Math.abs(dx) >= halfW - 1e-6) return dx >= 0 ? { x: 1, y: 0 } : { x: -1, y: 0 };
  if (halfH > 0 && Math.abs(dy) >= halfH - 1e-6) return dy >= 0 ? { x: 0, y: 1 } : { x: 0, y: -1 };
  return Math.abs(dx) >= Math.abs(dy) ? { x: dx >= 0 ? 1 : -1, y: 0 }
                                     : { x: 0, y: dy >= 0 ? 1 : -1 };
}

/* ------------------------------------------------------------------ */
/* 6. collision-free stub assignment                                    */
/* ------------------------------------------------------------------ */
const STUB = Number(SPEC.stub || 40);
const CLEAR = 1.5;   // units; anything closer counts as "touching"

function distPointSeg(px, py, x1, y1, x2, y2) {
  const dx = x2 - x1, dy = y2 - y1;
  const L = dx * dx + dy * dy;
  let t = L === 0 ? 0 : ((px - x1) * dx + (py - y1) * dy) / L;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}
function segsHit(a, b) {
  // axis-aligned segments: overlap test on the shared axis + containment
  const ah = a.y1 === a.y2, bh = b.y1 === b.y2;
  if (ah && bh) {
    if (Math.abs(a.y1 - b.y1) > CLEAR) return false;
    const lo = Math.max(Math.min(a.x1, a.x2), Math.min(b.x1, b.x2));
    const hi = Math.min(Math.max(a.x1, a.x2), Math.max(b.x1, b.x2));
    return hi - lo >= -CLEAR;
  }
  if (!ah && !bh) {
    if (Math.abs(a.x1 - b.x1) > CLEAR) return false;
    const lo = Math.max(Math.min(a.y1, a.y2), Math.min(b.y1, b.y2));
    const hi = Math.min(Math.max(a.y1, a.y2), Math.max(b.y1, b.y2));
    return hi - lo >= -CLEAR;
  }
  const h = ah ? a : b, v = ah ? b : a;
  const hx = Math.min(h.x1, h.x2), hX = Math.max(h.x1, h.x2);
  const vy = Math.min(v.y1, v.y2), vY = Math.max(v.y1, v.y2);
  return v.x1 >= hx - CLEAR && v.x1 <= hX + CLEAR &&
         h.y1 >= vy - CLEAR && h.y1 <= vY + CLEAR;
}

// every pin of every device is an obstacle except the pin we are wiring
const obstacles = [];
for (const ref of Object.keys(pinsByRef)) {
  for (const p of pinsByRef[ref]) obstacles.push({ ref, x: p.x, y: p.y });
}

function okFor(t, seg, taken) {
  // must not touch another pin of another device
  for (const o of obstacles) {
    if (o.ref === t.ref && Math.abs(o.x - t.x) < 1e-9 && Math.abs(o.y - t.y) < 1e-9) continue;
    if (distPointSeg(o.x, o.y, seg.x1, seg.y1, seg.x2, seg.y2) < CLEAR) return false;
  }
  // must not touch a stub of a DIFFERENT net
  for (const s of taken) {
    if (s.net === t.net) continue;
    if (segsHit(seg, s.seg)) return false;
  }
  return true;
}

const taken = [];
const routed = [];
for (const t of targets) {
  const d = outward(t.ref, t);
  const cands = [];
  for (const len of [STUB, STUB * 2, STUB * 3]) {
    cands.push({ x1: t.x, y1: t.y, x2: t.x + d.x * len, y2: t.y + d.y * len });
  }
  // fall back to the perpendicular direction if the preferred one is blocked
  const alt = { x: -d.y, y: d.x };
  for (const len of [STUB, STUB * 2]) {
    cands.push({ x1: t.x, y1: t.y, x2: t.x + alt.x * len, y2: t.y + alt.y * len });
    cands.push({ x1: t.x, y1: t.y, x2: t.x - alt.x * len, y2: t.y - alt.y * len });
  }
  let chosen = null;
  for (const seg of cands) {
    if (okFor(t, seg, taken)) { chosen = seg; break; }
  }
  if (!chosen) fail('no collision-free stub for ' + t.net + ':' + t.ref + '.' + t.pin);
  taken.push({ net: t.net, seg: chosen });
  routed.push({ net: t.net, ref: t.ref, pin: t.pin, name: t.name, seg: chosen });
}
note('routed', routed);

/* ------------------------------------------------------------------ */
/* 7. draw the wires                                                    */
/* ------------------------------------------------------------------ */
const drawn = [];
for (const r of routed) {
  const s = r.seg;
  try {
    const w = await eda.sch_PrimitiveWire.create([[s.x1, s.y1, s.x2, s.y2]], r.net);
    drawn.push({ net: r.net, ref: r.ref, pin: r.pin, ok: !!w });
    if (!w) fail('wire create returned falsy for ' + r.net + ':' + r.ref + '.' + r.pin);
  } catch (e) { fail('wire create failed for ' + r.net + ':' + r.ref + '.' + r.pin + ': ' + e); }
}
note('wires', drawn);

await new Promise(r => setTimeout(r, 1200));

/* ------------------------------------------------------------------ */
/* 8. SELF-CHECK against the EDITOR's own netlist                       */
/* ------------------------------------------------------------------ */
const netlist = await eda.sch_Netlist.getNetlist();
if (!netlist) fail('getNetlist returned empty');
const text = typeof netlist === 'string' ? netlist : JSON.stringify(netlist);
let nl = null;
try { nl = JSON.parse(text); } catch (e) { /* keep raw */ }

// editor net per (component designator, pin number)
//
// The netlist JSON nests its pin records differently between editor
// versions, so the collector is structural rather than positional: any
// object that carries a pin identity AND a net field is a pin record.
// Whatever the nesting, the board is judged by what the editor says the
// pins are connected to.
const editorNet = {};
function collectPinRecords(node, out, depth) {
  if (!node || typeof node !== 'object' || depth > 6) return;
  if (Array.isArray(node)) { for (const x of node) collectPinRecords(x, out, depth + 1); return; }
  const num = node.number !== undefined ? node.number
             : (node.pinNumber !== undefined ? node.pinNumber : undefined);
  const nam = node.name !== undefined ? node.name
             : (node.pinName !== undefined ? node.pinName : undefined);
  if (num !== undefined || nam !== undefined) {
    if ('net' in node) {
      out.push({ number: num === undefined ? '' : String(num),
                 name: nam === undefined ? '' : String(nam),
                 net: node.net === undefined ? '' : String(node.net) });
    }
  }
  for (const k of Object.keys(node)) collectPinRecords(node[k], out, depth + 1);
}
if (nl && nl.components) {
  for (const cid of Object.keys(nl.components)) {
    const c = nl.components[cid];
    const props = c.props || {};
    const ref = String(props.Designator || '');
    const recs = [];
    collectPinRecords(c, recs, 0);
    for (const r of recs) {
      if (!ref) continue;
      if (r.name) editorNet[ref + '.' + r.name] = r.net;
      if (r.number) editorNet[ref + '.' + r.number] = r.net;
    }
  }
}
const mismatches = [];
for (const r of routed) {
  const key = r.ref + '.' + (r.name || r.pin);
  const got = editorNet[key];
  if (got !== r.net) {
    mismatches.push({ expect: r.net, got: got === undefined ? '(none)' : got, pin: key });
  }
}

return {
  ok: mismatches.length === 0,
  projectUuid: puuid,
  projectName: pname,
  schematicUuid: suuid,
  pageUuid: page.uuid,
  placedCount: placed.length,
  placed,
  routed,
  mismatches,
  netlistShape: nl ? { topKeys: Object.keys(nl), compKeys: nl.components ? Object.keys(nl.components)[0] : null } : null,
  netlistText: text,
  log
};
