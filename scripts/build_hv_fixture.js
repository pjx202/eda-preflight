/*
 * eda-preflight · multi-net copper fixture builder
 *
 * Runs INSIDE the real EasyEDA Pro editor via `lceda-pro invoke --code-file`.
 *
 * Why this exists: the earlier R07 fixture (the NFC board) turned out to have
 * exactly ONE net with copper (NFC_ANT). Every other net had no copper at
 * all, so a net-to-net creepage distance could never be measured there. This
 * builder creates a REAL board inside the REAL editor that has two nets with
 * real copper (HV and GND) whose clearance is deliberately too small for the
 * declared voltage, so R07 can be measured against a genuine cross-net pair.
 *
 * Nothing is fabricated: every coordinate below is written into the real
 * editor through eda.pcb_Primitive* APIs, and the .epcb2 on disk afterwards
 * is the editor's own output.
 */
const log = [];
const note = (name, value) => { log.push({ name, value }); return value; };

// --- 1. project ---
const pname = 'preflight_hv_' + Date.now();
const puuid = note('createProject', await eda.dmt_Project.createProject(
  pname, undefined, undefined, undefined, 'eda-preflight multi-net copper fixture'));
if (!puuid) throw new Error('createProject failed');
if (!note('openProject', await eda.dmt_Project.openProject(puuid))) throw new Error('openProject failed');
if (!note('waitForReady', await eda.dmt_Project.waitForReady(puuid, 30000))) throw new Error('project not ready');

// --- 2. PCB document ---
const pcbUuid = note('createPcb', await eda.dmt_Pcb.createPcb());
if (!pcbUuid) throw new Error('createPcb failed');
await new Promise(r => setTimeout(r, 2000));
const pcbInfo = await eda.dmt_Pcb.getPcbInfo(pcbUuid);
note('pcbInfo', pcbInfo);

const tab = note('openDocument', await eda.dmt_EditorControl.openDocument(pcbUuid));
if (!tab) throw new Error('openDocument failed');
if (!note('waitForDocumentReady', await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000)))
  throw new Error('pcb document not ready');

// --- 3. board outline (OUTLINE layer = 11) ---
// A 60mm x 40mm board in mil: 2362 x 1575, centred on the origin.
// The OUTLINE layer accepts polylines (closed), not plain lines.
const W = 2362, H = 1575;
const ox = -W / 2, oy = -H / 2;
const outlinePts = [
  ox, oy, 'L', ox + W, oy, 'L', ox + W, oy + H, 'L', ox, oy + H, 'L', ox, oy
];
let outlineOk = false;
try {
  const poly = eda.pcb_MathPolygon.createPolygon(outlinePts);
  const o = await eda.pcb_PrimitivePolyline.create('', 11, poly, 10, false);
  outlineOk = !!o;
} catch (e) { note('outline_error', String(e)); }
note('outline_created', outlineOk);

// --- 4. two nets with REAL copper on the top copper layer (layer 1) ---
// HV_BUS: a track running along the top of the board.
// GND:    a track running parallel just below it.
//
// Gap between the two copper EDGES is designed to be ~1.0mm (39 mil):
//   track centre separation 60 mil, each track 10 mil wide
//   -> edge-to-edge gap = 60 - 5 - 5 = 50 mil = 1.27mm
// For a declared 310V differential (IEC 60664-1, pollution degree 2,
// material group IIIa) the required creepage is >= 2.0mm, so this board
// genuinely violates it and R07 must report it from real geometry.
const HV_Y = 300, LV_Y = 360;
const X1 = -600, X2 = 600;
const tracks = [];
try {
  const hv = await eda.pcb_PrimitiveLine.create('HV_BUS', 1, X1, HV_Y, X2, HV_Y, 10, false);
  tracks.push({ net: 'HV_BUS', ok: !!hv });
} catch (e) { tracks.push({ net: 'HV_BUS', error: String(e) }); }
try {
  const lv = await eda.pcb_PrimitiveLine.create('GND', 1, X1, LV_Y, X2, LV_Y, 10, false);
  tracks.push({ net: 'GND', ok: !!lv });
} catch (e) { tracks.push({ net: 'GND', error: String(e) }); }

// --- 4b. negative control: a THIRD net far enough away ---
// HV_AUX sits 400 mil below GND, so the HV_AUX-to-GND edge gap is
// 400 - 5 - 5 = 390 mil = 9.9mm, comfortably above the 2.0mm required for
// 310V. This gives the auditor a real SAFE pair in the same file, so
// "insufficient clearance" is a measured discrimination, not a constant.
const AUX_Y = 760;
try {
  const aux = await eda.pcb_PrimitiveLine.create('HV_AUX', 1, X1, AUX_Y, X2, AUX_Y, 10, false);
  tracks.push({ net: 'HV_AUX', ok: !!aux });
} catch (e) { tracks.push({ net: 'HV_AUX', error: String(e) }); }
note('tracks', tracks);

// --- 5. pads of each net, so the nets are physically anchored ---
// A pad of HV_BUS far from the GND track, and a pad of GND far from the
// HV track: they must NOT create the shortest pair.
const pads = [];
try {
  const p1 = await eda.pcb_PrimitivePad.create(1, '1', X1 - 200, HV_Y, 0, ['ELLIPSE', 60, 60], 'HV_BUS', null, 0, 0, 0, false, 0);
  pads.push({ net: 'HV_BUS', ok: !!p1 });
} catch (e) { pads.push({ net: 'HV_BUS', error: String(e) }); }
try {
  const p2 = await eda.pcb_PrimitivePad.create(1, '2', X2 + 200, LV_Y, 0, ['ELLIPSE', 60, 60], 'GND', null, 0, 0, 0, false, 0);
  pads.push({ net: 'GND', ok: !!p2 });
} catch (e) { pads.push({ net: 'GND', error: String(e) }); }
note('pads', pads);

// --- 6. a via on GND, far from HV (must not win the minimum) ---
let viaOk = false;
try {
  const v = await eda.pcb_PrimitiveVia.create('GND', X2 + 200, LV_Y - 150, 20, 40);
  viaOk = !!v;
} catch (e) { note('via_error', String(e)); }
note('via', viaOk);

// --- 7. read back the REAL nets present on the board ---
let nets = [];
try { nets = await eda.pcb_Net.getAllNetsName(); } catch (e) { note('nets_error', String(e)); }
note('nets', nets);

// --- 8. read back the REAL primitives we created ---
const readback = { lines: [], pads: [], vias: [] };
try {
  const lines = await eda.pcb_PrimitiveLine.getAll();
  for (const l of (lines || []).slice(0, 50)) {
    readback.lines.push({
      net: l.getState_Net ? l.getState_Net() : '',
      layer: l.getState_Layer ? l.getState_Layer() : null,
      start: [l.getState_StartX(), l.getState_StartY()],
      end: [l.getState_EndX(), l.getState_EndY()],
      width: l.getState_LineWidth ? l.getState_LineWidth() : null
    });
  }
} catch (e) { note('readback_lines_error', String(e)); }
try {
  const ps = await eda.pcb_PrimitivePad.getAll();
  for (const p of (ps || []).slice(0, 50)) {
    readback.pads.push({
      net: p.getState_Net ? p.getState_Net() : '',
      x: p.getState_CenterX ? p.getState_CenterX() : null,
      y: p.getState_CenterY ? p.getState_CenterY() : null
    });
  }
} catch (e) { note('readback_pads_error', String(e)); }
try {
  const vs = await eda.pcb_PrimitiveVia.getAll();
  for (const v of (vs || []).slice(0, 50)) {
    readback.vias.push({
      net: v.getState_Net ? v.getState_Net() : '',
      x: v.getState_CenterX ? v.getState_CenterX() : null,
      y: v.getState_CenterY ? v.getState_CenterY() : null,
      diameter: v.getState_Diameter ? v.getState_Diameter() : null
    });
  }
} catch (e) { note('readback_vias_error', String(e)); }

await new Promise(r => setTimeout(r, 1500));

// --- 9. SAVE the PCB so the geometry lands on disk as a real .epcb2 ---
// Without this the editor keeps the primitives in memory only and the
// fixture file would be empty.
let saved = false;
try {
  saved = !!(await eda.pcb_Document.save());
} catch (e) { note('save_error', String(e)); }
note('saved', saved);
await new Promise(r => setTimeout(r, 1200));

return {
  ok: true,
  projectUuid: puuid,
  projectName: pname,
  pcbUuid,
  saved,
  design: {
    board_mil: { w: W, h: H },
    hv_track_y: HV_Y, lv_track_y: LV_Y, aux_track_y: AUX_Y,
    designed_edge_gap_mil: (LV_Y - HV_Y) - 10,
    designed_edge_gap_mm: Math.round(((LV_Y - HV_Y) - 10) * 0.0254 * 1000) / 1000,
    designed_safe_gap_mil: (AUX_Y - LV_Y) - 10,
    designed_safe_gap_mm: Math.round(((AUX_Y - LV_Y) - 10) * 0.0254 * 1000) / 1000
  },
  nets,
  readback,
  log
};
