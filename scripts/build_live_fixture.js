/*
 * eda-preflight · live fixture builder
 * Runs INSIDE the real EasyEDA Pro editor via `lceda-pro invoke --code-file`.
 * Creates a real .eprj3 project with real library components and real nets,
 * then exports the editor's own netlist JSON. No preset data, no file writes
 * into the project directory from outside.
 */
const log = [];
const note = (name, value) => { log.push({ name, value }); return value; };

// --- 1. create + open project (openProject is REQUIRED before createSchematic) ---
const pname = 'preflight_live_' + Date.now();
const puuid = note('createProject', await eda.dmt_Project.createProject(
  pname, undefined, undefined, undefined, 'eda-preflight live verification fixture'));
if (!puuid) throw new Error('createProject failed');
if (!note('openProject', await eda.dmt_Project.openProject(puuid))) throw new Error('openProject failed');
if (!note('waitForReady', await eda.dmt_Project.waitForReady(puuid, 30000))) throw new Error('project not ready');

// --- 2. create schematic + open its PAGE (page uuid, not schematic uuid) ---
const suuid = note('createSchematic', await eda.dmt_Schematic.createSchematic());
if (!suuid) throw new Error('createSchematic failed');
await new Promise(r => setTimeout(r, 1800));
const sinfo = await eda.dmt_Schematic.getSchematicInfo(suuid);
const page = (sinfo && sinfo.page && sinfo.page[0]) || null;
if (!page || !page.uuid) throw new Error('no schematic page: ' + JSON.stringify(sinfo));
const tab = note('openDocument', await eda.dmt_EditorControl.openDocument(page.uuid));
if (!tab) throw new Error('openDocument failed');
if (!note('waitForDocumentReady', await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000)))
  throw new Error('document not ready');

// --- 3. pick real library devices by keyword ---
async function findDevice(keys, fallbackIdx) {
  let all = [];
  for (const k of keys) {
    try {
      const r = await eda.lib_Device.search(k, undefined, undefined, undefined, 40, 1);
      if (Array.isArray(r) && r.length) { all = r; break; }
    } catch (e) { /* try next keyword */ }
  }
  if (!all.length) {
    all = await eda.lib_Device.search('', undefined, undefined, undefined, 40, 1);
  }
  return all[Math.min(fallbackIdx, all.length - 1)];
}

const wanted = [
  { ref: 'C1', keys: ['MLCC 100nF', '电容 100nF', '电容'], idx: 0 },
  { ref: 'C2', keys: ['MLCC 10uF', '电容 10uF', '电容'], idx: 1 },
  { ref: 'R1', keys: ['电阻 10k', '电阻'], idx: 0 },
  { ref: 'R2', keys: ['电阻 100k', '电阻'], idx: 1 },
  { ref: 'U1', keys: ['STM32', 'MCU', '芯片'], idx: 0 },
  { ref: 'Q1', keys: ['MOS', '场效应管'], idx: 0 }
];

const placed = [];
for (let i = 0; i < wanted.length; i++) {
  const w = wanted[i];
  const dev = await findDevice(w.keys, w.idx);
  if (!dev) continue;
  const x = 2400 + (i % 3) * 900;
  const y = 2400 + Math.floor(i / 3) * 900;
  let comp = null;
  try {
    comp = await eda.sch_PrimitiveComponent.create(dev, x, y, undefined, 0, false, true, true);
  } catch (e) { note('create_' + w.ref + '_error', String(e)); continue; }
  if (!comp) { note('create_' + w.ref + '_error', 'falsy'); continue; }
  const id = comp.getState_PrimitiveId ? comp.getState_PrimitiveId() : comp.id;
  try { await eda.sch_PrimitiveComponent.modify(id, { designator: w.ref }); }
  catch (e) { note('modify_' + w.ref + '_error', String(e)); }
  placed.push({ ref: w.ref, id, device: dev.name, data: JSON.stringify(dev).slice(0, 300) });
}
note('placed', placed);
if (placed.length < 3) throw new Error('too few components placed: ' + placed.length);

// --- 4. create real wires with explicit net names (netlist will carry them) ---
const netSpecs = [
  { net: 'VCC_3V3', x: 2200, y: 2000 },
  { net: 'GND', x: 2200, y: 2100 },
  { net: 'SDA', x: 2200, y: 2200 },
  { net: 'SCL', x: 2200, y: 2300 }
];
const wires = [];
for (const s of netSpecs) {
  try {
    const w = await eda.sch_PrimitiveWire.create([[s.x, s.y, s.x + 600, s.y]], s.net);
    wires.push({ net: s.net, ok: !!w });
  } catch (e) { wires.push({ net: s.net, error: String(e) }); }
}
note('wires', wires);

// --- 5. export the editor's OWN netlist JSON (this is the evidence) ---
await new Promise(r => setTimeout(r, 800));
const netlist = await eda.sch_Netlist.getNetlist();
if (!netlist) throw new Error('getNetlist returned empty');
const text = typeof netlist === 'string' ? netlist : JSON.stringify(netlist);

return {
  ok: true,
  projectUuid: puuid,
  projectName: pname,
  schematicUuid: suuid,
  pageUuid: page.uuid,
  placedCount: placed.length,
  log,
  netlist: text
};
