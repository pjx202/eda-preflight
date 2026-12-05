/*
 * Wire the live fixture using REAL pin coordinates from the editor.
 * Reuses the currently open preflight_live_* project. No hardcoded pin math.
 */
const log = [];
const puuid = __CLI__.args && __CLI__.args.projectUuid;
const all = await eda.dmt_Project.getAllProjectsUuid();
let target = puuid;
if (!target && Array.isArray(all)) {
  for (const id of all) {
    try {
      const info = await eda.dmt_Project.getProjectInfo(id);
      if (info && /^preflight_live_/.test(info.friendlyName || info.name || '')) { target = id; break; }
    } catch (e) { /* ignore */ }
  }
}
if (!target) throw new Error('no live project found');
if (!await eda.dmt_Project.openProject(target)) throw new Error('openProject failed');
if (!await eda.dmt_Project.waitForReady(target, 30000)) throw new Error('not ready');

const comps = await eda.sch_PrimitiveComponent.getAll();
log.push({ step: 'components', count: Array.isArray(comps) ? comps.length : 0 });
const netOf = { C1: 'VCC_3V3', C2: 'GND', R1: 'SDA', R2: 'SCL', U1: 'VCC_3V3', Q1: 'GND' };
const wired = [];
for (const c of (comps || [])) {
  const get = (fn, fallback) => { try { return typeof c[fn] === 'function' ? c[fn]() : fallback; } catch (e) { return fallback; } };
  const ref = get('getState_Designator', '?');
  const id = get('getState_PrimitiveId', null);
  const net = netOf[ref];
  if (!id || !net) continue;
  let pins = [];
  try { pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(id) || []; }
  catch (e) { log.push({ step: 'pins_error', ref, error: String(e) }); continue; }
  log.push({ step: 'pins', ref, count: pins.length, sample: pins[0] ? JSON.stringify(pins[0]).slice(0, 300) : null });
  if (!pins.length) continue;
  const p = pins[0];
  const px = p.x ?? p.startX ?? (p.position && p.position.x);
  const py = p.y ?? p.startY ?? (p.position && p.position.y);
  if (px == null || py == null) continue;
  try {
    const w = await eda.sch_PrimitiveWire.create([[px, py, px + 500, py]], net);
    wired.push({ ref, net, pin: p.pinNumber || p.number || '?', x: px, y: py, ok: !!w });
  } catch (e) { wired.push({ ref, net, error: String(e) }); }
}
log.push({ step: 'wired', wired });
await new Promise(r => setTimeout(r, 1000));
const netlist = await eda.sch_Netlist.getNetlist();
const text = typeof netlist === 'string' ? netlist : JSON.stringify(netlist);
const parsed = JSON.parse(text);
return { ok: true, projectUuid: target, wiredCount: wired.length, log, netlist: text,
         netCount: parsed.nets ? Object.keys(parsed.nets).length : 0,
         netsSample: parsed.nets ? JSON.stringify(parsed.nets).slice(0, 800) : null };
