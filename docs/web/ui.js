// お試しページの画面制御

import {
  parseGpx, formatWaypointTimes, makeWaypointAt, sortByArrival,
} from './gpx.js';
import { parseCheckpoints, buildWaypoints } from './yamap.js';
import { rotatePoints } from './geometry.js';
import {
  computeLayout, drawMap, defaultSettings, makeProjector,
  measureLabel, exportPngBlob, outputSize,
} from './render.js';
import { drawPoster, exportPosterBlob } from './poster.js';
import { TrackAnimation, recordWebm } from './animation.js';
import {
  clean, cleanSummary, defaultCleanSettings,
} from './cleanup.js';
import { nearestTrackIndex } from './gpx.js';

// デスクトップ版と同じ操作感にするための定数
const SNAP_RATIO = 0.005;     // マーカーの真上に近づいたらX座標をスナップ
const MARKER_GRAB_PX = 14;    // マーカーをつかめる距離
const EDGE_GRAB_PX = 14;      // 余白をつかめる距離

const state = {
  data: null,
  pending: null,
  settings: defaultSettings(),
  labelPositions: new Map(),   // waypointインデックス → [x, y]（回転後の座標）
  layout: null,
  drag: null,
  posterBgImage: null,   // ポスター版フォトテーマの背景写真
  addingSpot: false,     // スポット追加のクリック待ち中か
  playing: null,         // アニメーション再生中の状態
  // 読み込んだままの軌跡。「整える」はいつでもやり直せるよう、
  // 元をここに取っておき、描画用は毎回ここから作り直す。
  rawTrack: null,
  clean: defaultCleanSettings(),
  pickingCut: false,     // 寄り道の範囲をクリックで指定している最中か
  cutFirst: null,        // 1点目に選ばれた時刻
};

const $ = (id) => document.getElementById(id);

function setStatus(text, kind = 'info') {
  const el = $('status');
  el.textContent = text;
  el.dataset.kind = kind;
}

function setStep(n) {
  document.querySelectorAll('.step').forEach((el) => {
    const i = Number(el.dataset.step);
    el.classList.toggle('current', i === n);
    el.classList.toggle('done', i < n);
  });
}

// --- 描画 -----------------------------------------------------------------

function redraw() {
  if (!state.data) return;
  // 地図を描き直す場面（ドラッグ・回転・スポット編集）では再生を止める
  stopPlay();
  const canvas = $('preview');
  state.layout = computeLayout(state.data, state.settings, state.labelPositions);

  const size = outputSize(state.layout);
  canvas.width = size.w;
  canvas.height = size.h;
  const ctx = canvas.getContext('2d');
  drawMap(ctx, state.layout, { background: state.settings.previewBackground });
  $('out-size').textContent = `${canvas.width} × ${canvas.height} px`;
  schedulePosterPreview();
}

// ポスターのプレビュー。等高線の生成が重いので、ドラッグ中など
// redraw が連続する場面では少し待ってから描く。
let posterPreviewTimer = null;
function schedulePosterPreview() {
  clearTimeout(posterPreviewTimer);
  posterPreviewTimer = setTimeout(drawPosterPreview, 350);
}

function drawPosterPreview() {
  if (!state.data) return;
  drawPoster($('poster-preview'), state.data, {
    theme: $('poster-theme').value,
    size: $('poster-size').value,
    title: $('poster-title').value.trim(),
    angleDeg: state.settings.angleDeg,
    bgImage: state.posterBgImage,
  });
}

/** 画面上のマウス位置 → 出力ピクセル座標 */
function toOutputPx(ev) {
  const canvas = $('preview');
  const rect = canvas.getBoundingClientRect();
  return {
    x: ((ev.clientX - rect.left) / rect.width) * canvas.width,
    y: ((ev.clientY - rect.top) / rect.height) * canvas.height,
  };
}

/** 画面上の距離 → 出力ピクセルの距離 */
function pxRatio() {
  const canvas = $('preview');
  return canvas.width / canvas.getBoundingClientRect().width;
}

// --- 当たり判定 -----------------------------------------------------------

function labelAt(px) {
  const ctx = $('preview').getContext('2d');
  const p = makeProjector(state.layout);
  // 後ろに描いたものを優先してつかむ
  for (let i = state.layout.labels.length - 1; i >= 0; i -= 1) {
    const l = state.layout.labels[i];
    const m = measureLabel(ctx, l.name);
    const cx = p.x(l.labelX);
    const bottomY = p.y(l.labelY);
    if (px.x >= cx - m.width / 2 && px.x <= cx + m.width / 2
        && px.y >= bottomY - m.height && px.y <= bottomY) {
      return l;
    }
  }
  return null;
}

function markerAt(px) {
  const p = makeProjector(state.layout);
  const grab = MARKER_GRAB_PX * pxRatio();
  let best = null;
  let bestD = grab * grab;
  for (const l of state.layout.labels) {
    const dx = px.x - p.x(l.anchorX);
    const dy = px.y - p.y(l.anchorY);
    const d = dx * dx + dy * dy;
    if (d <= bestD) { bestD = d; best = l; }
  }
  return best;
}

function edgesAt(px) {
  const { boxW, boxH, outW, outH } = state.layout;
  const t = EDGE_GRAB_PX * pxRatio();
  const x0 = (outW - boxW) / 2;
  const y0 = (outH - boxH) / 2;
  const edges = new Set();
  if (px.x < x0 || px.x > x0 + boxW || px.y < y0 || px.y > y0 + boxH) return edges;
  if (Math.abs(px.x - x0) < t) edges.add('left');
  if (Math.abs(px.x - (x0 + boxW)) < t) edges.add('right');
  if (Math.abs(px.y - y0) < t) edges.add('top');
  if (Math.abs(px.y - (y0 + boxH)) < t) edges.add('bottom');
  return edges;
}

function cursorFor(px) {
  const e = edgesAt(px);
  const h = e.has('left') || e.has('right');
  const v = e.has('top') || e.has('bottom');
  if (h && v) return 'nwse-resize';
  if (h) return 'ew-resize';
  if (v) return 'ns-resize';
  if (labelAt(px)) return 'grab';
  if (markerAt(px)) return 'pointer';
  return 'default';
}

// --- 操作 -----------------------------------------------------------------

function currentView() {
  return state.layout.view.slice();
}

function onPointerDown(ev) {
  if (!state.data || !state.layout) return;
  const px = toOutputPx(ev);

  // クリック待ち中は、その場所にスポットを作る（ドラッグは始めない）
  if (state.addingSpot) {
    finishAddSpot(px);
    return;
  }
  // 消す区間の指定待ち中も、ドラッグは始めない
  if (state.pickingCut) {
    pickCutPoint(px);
    return;
  }

  $('preview').setPointerCapture(ev.pointerId);

  const edges = edgesAt(px);
  if (edges.size > 0) {
    state.drag = { kind: 'edge', edges, view: currentView() };
    return;
  }
  const label = labelAt(px);
  if (label) {
    state.drag = { kind: 'label', index: label.index };
    return;
  }
  const marker = markerAt(px);
  if (marker) {
    state.drag = { kind: 'marker', index: marker.index };
    return;
  }
  state.drag = { kind: 'pan', start: px, view: currentView() };
}

function onPointerMove(ev) {
  if (!state.data || !state.layout) return;
  const px = toOutputPx(ev);

  if (!state.drag) {
    $('preview').style.cursor = cursorFor(px);
    return;
  }

  const p = makeProjector(state.layout);
  const d = state.drag;

  if (d.kind === 'label') {
    let x = p.invX(px.x);
    const y = p.invY(px.y);
    const l = state.layout.labels.find((v) => v.index === d.index);
    if (l) {
      // マーカーの真上に近づいたらX座標をスナップ（引き出し線が垂直になる）
      const [xMin, xMax] = state.layout.view;
      const snap = (xMax - xMin) * SNAP_RATIO;
      if (Math.abs(x - l.anchorX) < snap) x = l.anchorX;
      state.labelPositions.set(d.index, [x, y]);
      redraw();
    }
    return;
  }

  if (d.kind === 'marker') {
    // 回転後の座標を回転前に戻して保持する（回転角を変えても移動が保たれる）
    const r = rotatePoints([p.invX(px.x)], [p.invY(px.y)],
      -state.settings.angleDeg, state.layout.center);
    const wp = state.data.waypoints[d.index];
    wp.movedLon = r.xs[0];
    wp.movedLat = r.ys[0];
    redraw();
    return;
  }

  if (d.kind === 'pan') {
    const [xMin, xMax, yMin, yMax] = d.view;
    const { scale } = state.layout;
    const dx = (px.x - d.start.x) / scale;
    const dy = (px.y - d.start.y) / scale;
    state.settings.view = [xMin - dx, xMax - dx, yMin + dy, yMax + dy];
    redraw();
    return;
  }

  if (d.kind === 'edge') {
    const [xMin, xMax, yMin, yMax] = d.view;
    const dataX = p.invX(px.x);
    const dataY = p.invY(px.y);
    const minW = (xMax - xMin) * 0.05;
    const minH = (yMax - yMin) * 0.05;
    let nx0 = xMin; let nx1 = xMax; let ny0 = yMin; let ny1 = yMax;
    if (d.edges.has('left')) nx0 = Math.min(dataX, xMax - minW);
    if (d.edges.has('right')) nx1 = Math.max(dataX, xMin + minW);
    if (d.edges.has('bottom')) ny0 = Math.min(dataY, yMax - minH);
    if (d.edges.has('top')) ny1 = Math.max(dataY, yMin + minH);
    state.settings.view = [nx0, nx1, ny0, ny1];
    redraw();
  }
}

function onPointerUp(ev) {
  if (state.drag) {
    const kind = state.drag.kind;
    state.drag = null;
    if (kind === 'marker') {
      setStatus('マーカーを移動しました（「マーカー位置を全て戻す」で元に戻せます）', 'ok');
    }
  }
  try { $('preview').releasePointerCapture(ev.pointerId); } catch { /* 無視 */ }
}

function onWheel(ev) {
  if (!state.data || !state.layout) return;
  ev.preventDefault();
  const px = toOutputPx(ev);
  const p = makeProjector(state.layout);
  const cx = p.invX(px.x);
  const cy = p.invY(px.y);
  const factor = ev.deltaY < 0 ? 0.9 : 1.1;
  const [xMin, xMax, yMin, yMax] = currentView();
  state.settings.view = [
    cx + (xMin - cx) * factor, cx + (xMax - cx) * factor,
    cy + (yMin - cy) * factor, cy + (yMax - cy) * factor,
  ];
  redraw();
}

// --- 保存の共通処理 -------------------------------------------------------

/** 日時をファイル名に使う形で返す（YYYYMMDD_HHMMSS） */
function stamp() {
  const now = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}`
       + `_${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}`;
}

function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

// --- アニメーション -------------------------------------------------------

function animSettings() {
  const d = Number($('anim-duration').value);
  return {
    durationSec: Number.isFinite(d) ? Math.max(3, Math.min(120, d)) : 12,
    fps: Number($('anim-fps').value),
    showClock: $('anim-clock').checked,
  };
}

function makeAnimation() {
  return new TrackAnimation(state.data, state.layout, animSettings());
}

/**
 * 再生を止める。画面を元に戻すのは呼び出し側（redraw）の役目にしてある。
 * ここで redraw を呼ぶと、redraw 側の停止処理と呼び合ってしまうため。
 */
function stopPlay(message) {
  if (!state.playing) return;
  cancelAnimationFrame(state.playing.raf);
  state.playing = null;
  $('anim-play').textContent = '▶ 再生';
  if (message) setStatus(message);
}

function togglePlay() {
  if (state.playing) {
    stopPlay('再生を止めました');
    redraw();
    return;
  }
  if (!state.data || !state.layout) return;

  const animation = makeAnimation();
  const canvas = $('preview');
  const ctx = canvas.getContext('2d');
  const startedAt = performance.now();
  const totalMs = (animation.totalFrames / animation.anim.fps) * 1000;

  $('anim-play').textContent = '■ 停止';
  setStatus('再生中…', 'info');

  const tick = (now) => {
    // 実時間で進める。描画が間に合わなくてもコマを飛ばすだけで、
    // 全体の長さは指定どおりになる。
    const t = Math.min((now - startedAt) / totalMs, 1);
    const frame = Math.min(Math.round(t * (animation.totalFrames - 1)),
      animation.totalFrames - 1);
    animation.drawFrame(ctx, frame, state.settings.previewBackground);
    if (t >= 1) {
      stopPlay('再生が終わりました');
      redraw();
      return;
    }
    state.playing.raf = requestAnimationFrame(tick);
  };
  state.playing = { raf: requestAnimationFrame(tick) };
}

async function saveAnimation() {
  if (!state.data || !state.layout) return;
  stopPlay();
  const btn = $('anim-save');
  btn.disabled = true;
  const label = btn.textContent;
  try {
    const animation = makeAnimation();
    const blob = await recordWebm(animation, {
      background: state.settings.previewBackground === 'transparent'
        ? 'dark' : state.settings.previewBackground,
      onProgress: (done, total) => {
        btn.textContent = `書き出し中… ${done}/${total}`;
      },
    });
    downloadBlob(blob, `climbmap_animation_${stamp()}.webm`);
    setStatus(`アニメーションを保存しました（${Math.round(blob.size / 1024)} KB）`, 'ok');
  } catch (e) {
    setStatus(`書き出しに失敗しました: ${e.message}`, 'error');
  } finally {
    btn.textContent = label;
    btn.disabled = false;
  }
}

// --- スポットの手動追加・削除・並べ替え -----------------------------------

// --- 軌跡を整える ---------------------------------------------------------

/**
 * 読み込んだままの軌跡から、整えた軌跡を作り直す。
 * 元の軌跡 (rawTrack) は書き換えない。チェックを外せばいつでも元に戻せる。
 */
function applyCleanup(redrawAfter = true) {
  if (!state.data || !state.rawTrack) return;
  const r = clean(state.rawTrack, state.clean);
  state.data.track = r.track;
  // ならすと線が短くなるので、距離はならす前のものから計算する
  state.data.measureTrack = r.measureTrack === r.track ? null : r.measureTrack;

  const note = $('clean-note');
  if (note) {
    note.textContent = state.clean.enabled
      ? `${cleanSummary(r)}／${state.rawTrack.lat.length}点 → ${r.track.lat.length}点`
      : '';
  }
  // 軌跡が変わるとラベルの手動調整位置がずれるので自動配置に戻す
  state.labelPositions.clear();
  if (redrawAfter) refreshAll();
}

function syncCleanControls() {
  $('clean-enabled').checked = state.clean.enabled;
  $('clean-jumps').checked = state.clean.dropJumps;
  $('clean-stops').checked = state.clean.mergeStops;
  $('clean-smooth').value = String(state.clean.smoothLevel);
}

function startPickCut() {
  if (!state.data) {
    setStatus('先にGPXファイルを読み込んでください', 'warn');
    return;
  }
  if (state.pickingCut) {      // もう一度押したら取り消し
    cancelPickCut();
    return;
  }
  cancelAddSpot();
  state.pickingCut = true;
  state.cutFirst = null;
  $('cut-btn').textContent = '指定をやめる';
  $('preview').style.cursor = 'crosshair';
  setStatus('消したい区間の【始め】を軌跡の上でクリックしてください', 'info');
}

function cancelPickCut() {
  if (!state.pickingCut) return;
  state.pickingCut = false;
  state.cutFirst = null;
  $('cut-btn').textContent = '範囲をクリックで指定';
  $('preview').style.cursor = '';
}

/**
 * クリックされた点を軌跡に当てて、区間の始め／終わりを決める。
 * 消す範囲は「今表示している軌跡」ではなく元の軌跡で決める。
 * 整え方を変えても、消した区間がずれないようにするため。
 */
function pickCutPoint(px) {
  const p = makeProjector(state.layout);
  const r = rotatePoints([p.invX(px.x)], [p.invY(px.y)],
    -state.settings.angleDeg, state.layout.center);
  const i = nearestTrackIndex(state.rawTrack, r.ys[0], r.xs[0]);
  const stampAt = state.rawTrack.timeJstStr[i];
  if (!stampAt) {
    setStatus('この軌跡には時刻が無いので、区間を指定できません', 'warn');
    cancelPickCut();
    return;
  }
  if (state.cutFirst === null) {
    state.cutFirst = stampAt;
    setStatus(`始め ${stampAt.slice(11, 16)} ／ 次に【終わり】をクリックしてください`);
    return;
  }
  const [a, b] = [state.cutFirst, stampAt].sort();
  cancelPickCut();
  if (a === b) {
    setStatus('同じ場所が2回選ばれました。指定しなおしてください', 'warn');
    return;
  }
  state.clean.cuts.push([a, b]);
  // 区間を消すのは「整える」の一部なので、切っていなければ入れておく
  if (!state.clean.enabled) {
    state.clean.enabled = true;
    syncCleanControls();
  }
  renderCuts();
  applyCleanup();
  setStatus(`${a.slice(11, 16)}〜${b.slice(11, 16)} の記録を取り除きました`, 'ok');
}

function removeCut(index) {
  const [a, b] = state.clean.cuts[index] || [];
  state.clean.cuts.splice(index, 1);
  renderCuts();
  applyCleanup();
  if (a) setStatus(`${a.slice(11, 16)}〜${b.slice(11, 16)} を元に戻しました`);
}

function clearCuts() {
  if (state.clean.cuts.length === 0) {
    setStatus('消している区間はありません');
    return;
  }
  const n = state.clean.cuts.length;
  state.clean.cuts = [];
  renderCuts();
  applyCleanup();
  setStatus(`${n}件の区間を元に戻しました`);
}

function renderCuts() {
  const box = $('cut-list');
  box.innerHTML = '';
  state.clean.cuts.forEach(([a, b], i) => {
    const row = document.createElement('div');
    row.className = 'cut-row';
    const label = document.createElement('span');
    label.textContent = `${a.slice(11, 16)} 〜 ${b.slice(11, 16)}`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ghost';
    btn.textContent = '戻す';
    btn.addEventListener('click', () => removeCut(i));
    row.append(label, btn);
    box.appendChild(row);
  });
}

function startAddSpot() {
  if (!state.data) {
    setStatus('先にGPXファイルを読み込んでください', 'warn');
    return;
  }
  if (state.addingSpot) {   // もう一度押したら取り消し
    cancelAddSpot();
    return;
  }
  cancelPickCut();
  state.addingSpot = true;
  $('add-spot-btn').textContent = '地図をクリック（取消はもう一度）';
  $('preview').style.cursor = 'crosshair';
  setStatus('スポットを置きたい場所を地図上でクリックしてください', 'info');
}

function cancelAddSpot() {
  if (!state.addingSpot) return;
  state.addingSpot = false;
  $('add-spot-btn').textContent = '＋ スポットを追加';
  $('preview').style.cursor = '';
  setStatus('スポットの追加をやめました');
}

function finishAddSpot(px) {
  cancelAddSpot();
  const p = makeProjector(state.layout);
  // クリック位置は回転後の座標なので、回転前に戻してから軌跡に吸着させる
  const r = rotatePoints([p.invX(px.x)], [p.invY(px.y)],
    -state.settings.angleDeg, state.layout.center);
  const wp = makeWaypointAt(state.data, r.ys[0], r.xs[0], '新しいスポット');
  state.data.waypoints.push(wp);

  refreshAll();
  // 名前をすぐ書き換えられるようにする。クリックの既定動作があとから
  // フォーカスを移すので、それが済んでから当てる。
  setTimeout(() => {
    const input = $('spot-rows').querySelector('tr:last-child input.name');
    if (input) { input.focus(); input.select(); }
  }, 0);
  const t = wp.arrivalTime ? wp.arrivalTime.slice(-8) : '--:--:--';
  setStatus(`スポットを追加しました（到着 ${t}）。名前を入れてください`, 'ok');
}

/**
 * labelPositions はスポットの添字で引いているため、削除や並べ替えの
 * あとに直さないと、別のスポットのラベルが動いてしまう。
 */
function remapLabelPositions(oldToNew) {
  const next = new Map();
  state.labelPositions.forEach((pos, i) => {
    if (oldToNew.has(i)) next.set(oldToNew.get(i), pos);
  });
  state.labelPositions = next;
}

function deleteSpot(index) {
  const name = state.data.waypoints[index].name;
  state.data.waypoints.splice(index, 1);

  const oldToNew = new Map();
  for (let i = 0; i < state.data.waypoints.length + 1; i += 1) {
    if (i < index) oldToNew.set(i, i);
    else if (i > index) oldToNew.set(i, i - 1);
  }
  remapLabelPositions(oldToNew);

  refreshAll();
  setStatus(`「${name}」を削除しました`, 'ok');
}

function sortSpots() {
  if (!state.data || state.data.waypoints.length < 2) return;
  const order = sortByArrival(state.data.waypoints);
  if (order.every((v, i) => v === i)) {
    setStatus('すでに到着時刻の順に並んでいます');
    return;
  }
  state.data.waypoints = order.map((i) => state.data.waypoints[i]);
  remapLabelPositions(new Map(order.map((old, now) => [old, now])));
  refreshAll();
  setStatus('スポットを到着時刻の順に並べ替えました', 'ok');
}

// --- スポット一覧 ---------------------------------------------------------

function renderSpots() {
  const tbody = $('spot-rows');
  tbody.innerHTML = '';
  const wps = state.data ? state.data.waypoints : [];
  $('spot-empty').hidden = wps.length > 0;

  wps.forEach((wp, i) => {
    const tr = document.createElement('tr');

    const mk = (checked, title, onChange) => {
      const td = document.createElement('td');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = checked;
      box.title = title;
      box.addEventListener('change', () => onChange(box.checked));
      td.appendChild(box);
      return td;
    };

    const mapTd = mk(wp.showOnMap, '地図にマーカーとラベルを表示する', (v) => {
      wp.showOnMap = v;
      redraw();
    });
    const textTd = mk(wp.showInText, '到着時刻テキストに載せる', (v) => {
      wp.showInText = v;
      renderTimes();
    });

    const nameTd = document.createElement('td');
    const nameInput = document.createElement('input');
    nameInput.type = 'text';
    nameInput.value = wp.name;
    nameInput.className = 'name';
    nameInput.addEventListener('input', () => {
      wp.name = nameInput.value;
      renderTimes();
      redraw();
    });
    nameTd.appendChild(nameInput);

    const timeTd = document.createElement('td');
    timeTd.className = 'time';
    timeTd.textContent = wp.arrivalTime ? wp.arrivalTime.slice(-8) : '--:--:--';

    const delTd = document.createElement('td');
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.textContent = '×';
    delBtn.className = 'del';
    delBtn.title = 'このスポットを削除する';
    delBtn.addEventListener('click', () => deleteSpot(i));
    delTd.appendChild(delBtn);

    tr.append(mapTd, textTd, nameTd, timeTd, delTd);
    tr.dataset.index = String(i);
    tbody.appendChild(tr);
  });
}

function renderTimes() {
  $('times').value = formatWaypointTimes(state.data ? state.data.waypoints : []);
}

function refreshAll() {
  renderSpots();
  renderTimes();
  redraw();
}

// --- GPX読み込み ----------------------------------------------------------

async function loadGpxFile(file) {
  try {
    const text = await file.text();
    cancelAddSpot();
    state.data = parseGpx(text);
    state.labelPositions.clear();
    state.settings = defaultSettings();
    syncControls();

    // 読み込んだままの軌跡を取っておく。整える設定を変えるたびに
    // ここから作り直すので、何度でもやり直せる。
    state.rawTrack = state.data.track;
    state.clean.cuts = [];
    cancelPickCut();
    renderCuts();
    syncCleanControls();
    applyCleanup(false);

    $('file-name').textContent = file.name;
    $('drop').hidden = true;
    $('preview-wrap').hidden = false;
    $('paste-area').disabled = false;
    $('parse-btn').disabled = false;
    $('save-btn').disabled = false;
    $('poster-btn').disabled = false;
    $('anim-play').disabled = false;
    $('anim-save').disabled = false;

    const n = state.data.waypoints.length;
    refreshAll();
    setStep(n > 0 ? 3 : 2);
    if (n > 0) {
      setStatus(`${file.name} を読み込みました（地名スポット ${n} 件）`, 'ok');
    } else {
      setStatus(
        `${file.name} を読み込みました。地名が入っていないので、`
        + 'YAMAPのチェックポイントを貼り付けてスポットを作成してください',
        'warn',
      );
    }
  } catch (err) {
    setStatus(String(err.message || err), 'error');
  }
}

// --- チェックポイントからスポット作成 --------------------------------------

function doParse() {
  const text = $('paste-area').value;
  if (!text.trim()) {
    setStatus('チェックポイントの内容を貼り付けてください', 'warn');
    return;
  }
  try {
    const cps = parseCheckpoints(text);
    if (cps.length === 0) {
      setStatus('チェックポイントを読み取れませんでした', 'warn');
      return;
    }
    const built = buildWaypoints(state.data, cps);
    state.pending = built;

    const tbody = $('preview-rows');
    tbody.innerHTML = '';
    built.waypoints.forEach((wp) => {
      const tr = document.createElement('tr');
      const t = document.createElement('td');
      t.textContent = wp.arrivalTime.slice(-8, -3);
      const n = document.createElement('td');
      n.textContent = wp.name;
      tr.append(t, n);
      tbody.appendChild(tr);
    });

    $('parse-result').hidden = false;
    $('warnings').textContent = built.warnings.join('\n');
    $('warnings').hidden = built.warnings.length === 0;
    $('apply-btn').disabled = built.waypoints.length === 0;
    setStatus(`${built.waypoints.length} 件のスポットを作成できます`, 'ok');
  } catch (err) {
    setStatus(String(err.message || err), 'error');
  }
}

function doApply() {
  if (!state.pending) return;
  cancelAddSpot();
  state.data.waypoints = state.pending.waypoints;
  state.pending = null;
  state.labelPositions.clear();
  $('parse-result').hidden = true;
  $('paste-area').value = '';
  refreshAll();
  setStep(3);
  setStatus(`${state.data.waypoints.length} 件のスポットを作成しました`, 'ok');
}

// --- コントロール ---------------------------------------------------------

function syncControls() {
  $('angle').value = String(state.settings.angleDeg);
  $('compass').checked = state.settings.showCompass;
  document.querySelectorAll('[data-bg]').forEach((b) => {
    b.classList.toggle('on', b.dataset.bg === state.settings.previewBackground);
  });
}

function setAngle(deg) {
  state.settings.angleDeg = deg;
  state.settings.view = null;      // 回転したら表示範囲を取り直す
  state.labelPositions.clear();
  $('angle').value = String(deg);
  redraw();
}

async function savePng() {
  if (!state.layout) return;
  try {
    const blob = await exportPngBlob(state.layout);
    const now = new Date();
    const p = (n) => String(n).padStart(2, '0');
    const name = `hiking_track_map_${now.getFullYear()}${p(now.getMonth() + 1)}`
               + `${p(now.getDate())}_${p(now.getHours())}${p(now.getMinutes())}`
               + `${p(now.getSeconds())}.png`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    setStatus(`${name} を保存しました（背景は透過です）`, 'ok');
    setStep(3);
  } catch (err) {
    setStatus(String(err.message || err), 'error');
  }
}

async function savePoster() {
  if (!state.data) return;
  try {
    const blob = await exportPosterBlob(state.data, {
      theme: $('poster-theme').value,
      size: $('poster-size').value,
      title: $('poster-title').value.trim(),
      angleDeg: state.settings.angleDeg,
      bgImage: state.posterBgImage,
    });
    const now = new Date();
    const p = (n) => String(n).padStart(2, '0');
    const name = `poster_${$('poster-theme').value}_`
               + `${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}_`
               + `${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}.png`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    setStatus(`${name} を保存しました（1枚絵ポスター版）`, 'ok');
  } catch (err) {
    setStatus(String(err.message || err), 'error');
  }
}

// --- 起動 -----------------------------------------------------------------

function init() {
  const drop = $('drop');
  const fileInput = $('file-input');
  const canvas = $('preview');

  $('open-btn').addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => {
    if (fileInput.files[0]) loadGpxFile(fileInput.files[0]);
  });

  ['dragenter', 'dragover'].forEach((ev) => {
    document.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); });
  });
  ['dragleave', 'drop'].forEach((ev) => {
    document.addEventListener(ev, (e) => {
      e.preventDefault();
      if (ev === 'dragleave' && e.relatedTarget) return;
      drop.classList.remove('over');
    });
  });
  document.addEventListener('drop', (e) => {
    const file = e.dataTransfer && e.dataTransfer.files[0];
    if (file) loadGpxFile(file);
  });

  $('add-spot-btn').addEventListener('click', startAddSpot);
  $('sort-spots-btn').addEventListener('click', sortSpots);

  // 軌跡を整える
  const cleanFields = [
    ['clean-enabled', 'enabled'],
    ['clean-jumps', 'dropJumps'],
    ['clean-stops', 'mergeStops'],
  ];
  cleanFields.forEach(([id, key]) => {
    $(id).addEventListener('change', () => {
      state.clean[key] = $(id).checked;
      applyCleanup();
    });
  });
  $('clean-smooth').addEventListener('change', () => {
    state.clean.smoothLevel = Number($('clean-smooth').value);
    applyCleanup();
  });
  $('cut-btn').addEventListener('click', startPickCut);
  $('cut-clear-btn').addEventListener('click', clearCuts);
  $('anim-play').addEventListener('click', togglePlay);
  $('anim-save').addEventListener('click', saveAnimation);

  $('parse-btn').addEventListener('click', doParse);
  $('apply-btn').addEventListener('click', doApply);
  $('cancel-btn').addEventListener('click', () => {
    state.pending = null;
    $('parse-result').hidden = true;
  });

  canvas.addEventListener('pointerdown', onPointerDown);
  canvas.addEventListener('pointermove', onPointerMove);
  canvas.addEventListener('pointerup', onPointerUp);
  canvas.addEventListener('pointercancel', onPointerUp);
  canvas.addEventListener('wheel', onWheel, { passive: false });

  document.querySelectorAll('[data-angle]').forEach((b) => {
    b.addEventListener('click', () => setAngle(Number(b.dataset.angle)));
  });
  $('apply-angle').addEventListener('click', () => {
    const v = Number($('angle').value);
    if (Number.isNaN(v)) {
      setStatus('回転は数値で指定してください', 'error');
      return;
    }
    setAngle(v);
  });
  $('reset-view').addEventListener('click', () => {
    state.settings.view = null;
    redraw();
    setStatus('表示範囲を初期状態に戻しました', 'ok');
  });
  $('reset-markers').addEventListener('click', () => {
    if (!state.data) return;
    state.data.waypoints.forEach((wp) => wp.resetPosition());
    redraw();
    setStatus('すべてのマーカー位置を元に戻しました', 'ok');
  });
  $('compass').addEventListener('change', () => {
    state.settings.showCompass = $('compass').checked;
    redraw();
  });
  document.querySelectorAll('[data-bg]').forEach((b) => {
    b.addEventListener('click', () => {
      state.settings.previewBackground = b.dataset.bg;
      syncControls();
      redraw();
    });
  });
  $('save-btn').addEventListener('click', savePng);
  $('poster-btn').addEventListener('click', savePoster);
  $('poster-theme').addEventListener('change', drawPosterPreview);
  $('poster-size').addEventListener('change', drawPosterPreview);
  $('poster-title').addEventListener('input', schedulePosterPreview);
  $('poster-photo-btn').addEventListener('click', () => $('poster-photo').click());
  $('poster-photo').addEventListener('change', () => {
    const file = $('poster-photo').files[0];
    if (!file) return;
    const img = new Image();
    img.onload = () => {
      state.posterBgImage = img;
      $('poster-theme').value = 'photo';
      drawPosterPreview();
      setStatus(`背景写真「${file.name}」を設定しました`, 'ok');
    };
    img.src = URL.createObjectURL(file);
  });

  $('copy-btn').addEventListener('click', async () => {
    const text = $('times').value;
    if (!text) {
      setStatus('コピーする内容がありません', 'warn');
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setStatus('到着時刻をコピーしました', 'ok');
    } catch {
      $('times').select();
      setStatus('コピーできませんでした。選択状態にしたので Ctrl+C を押してください', 'warn');
    }
  });

  syncControls();
  setStep(1);

  // 自動テストから表示範囲やラベル位置を確認するためのフック
  window.__state = state;
  window.__mods = { rotatePoints, makeProjector };
}

init();
