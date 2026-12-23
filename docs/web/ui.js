// お試しページの画面制御
//
// 地図の本格的な描画（透過PNG出力・ラベルのドラッグ配置・余白調整）は
// デスクトップ版の rendering.py 相当をこれから移植する。
// ここでは軌跡とスポット位置が正しいことを確かめるための簡易プレビューを描く。

import { parseGpx, formatWaypointTimes } from './gpx.js';
import { parseCheckpoints, buildWaypoints } from './yamap.js';

const COLORS = {
  track: '#FFFFFF',
  marker: '#0EA5E9',
  label: '#F97316',
  labelText: '#FFFFFF',
  backdrop: '#6F6F6F',
};

const state = {
  data: null,       // parseGpx の結果
  pending: null,    // 解析しただけでまだ作成していないスポット
  fileName: '',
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

// --- プレビュー描画 -------------------------------------------------------

function drawPreview() {
  const canvas = $('preview');
  const ctx = canvas.getContext('2d');
  const scale = window.devicePixelRatio || 1;
  const cssW = canvas.clientWidth;
  const cssH = canvas.clientHeight;
  canvas.width = Math.round(cssW * scale);
  canvas.height = Math.round(cssH * scale);
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);

  if (!state.data) return;

  const { lat, lon } = state.data.track;
  const minX = Math.min(...lon);
  const maxX = Math.max(...lon);
  const minY = Math.min(...lat);
  const maxY = Math.max(...lat);

  const pad = 56;
  const spanX = maxX - minX || 1e-6;
  const spanY = maxY - minY || 1e-6;
  const k = Math.min((cssW - pad * 2) / spanX, (cssH - pad * 2) / spanY);
  const offX = (cssW - spanX * k) / 2;
  const offY = (cssH - spanY * k) / 2;

  // 経度→X、緯度→Y（上が北になるよう反転）
  const px = (x) => offX + (x - minX) * k;
  const py = (y) => cssH - (offY + (y - minY) * k);

  ctx.fillStyle = COLORS.backdrop;
  ctx.fillRect(0, 0, cssW, cssH);

  // 軌跡
  ctx.beginPath();
  for (let i = 0; i < lat.length; i += 1) {
    const x = px(lon[i]);
    const y = py(lat[i]);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.strokeStyle = COLORS.track;
  ctx.lineWidth = 2.5;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.stroke();

  // スポット
  ctx.font = '600 13px system-ui, sans-serif';
  ctx.textBaseline = 'middle';
  for (const wp of state.data.waypoints) {
    if (!wp.showOnMap) continue;
    const x = px(wp.plotLon);
    const y = py(wp.plotLat);

    const text = wp.name;
    const w = ctx.measureText(text).width + 14;
    const h = 22;
    const bx = Math.min(Math.max(x - w / 2, 4), cssW - w - 4);
    const by = Math.max(y - 34, 4);

    ctx.fillStyle = COLORS.label;
    ctx.beginPath();
    ctx.roundRect(bx, by, w, h, 4);
    ctx.fill();
    ctx.fillStyle = COLORS.labelText;
    ctx.fillText(text, bx + 7, by + h / 2);

    ctx.beginPath();
    ctx.arc(x, y, 6, 0, Math.PI * 2);
    ctx.fillStyle = COLORS.marker;
    ctx.fill();
    ctx.strokeStyle = '#FFFFFF';
    ctx.lineWidth = 2;
    ctx.stroke();
  }
}

// --- スポット一覧 ---------------------------------------------------------

function renderSpots() {
  const tbody = $('spot-rows');
  tbody.innerHTML = '';
  const wps = state.data ? state.data.waypoints : [];

  $('spot-empty').hidden = wps.length > 0;

  wps.forEach((wp, i) => {
    const tr = document.createElement('tr');

    const mapTd = document.createElement('td');
    const mapBox = document.createElement('input');
    mapBox.type = 'checkbox';
    mapBox.checked = wp.showOnMap;
    mapBox.title = '地図にマーカーとラベルを表示する';
    mapBox.addEventListener('change', () => {
      wp.showOnMap = mapBox.checked;
      drawPreview();
    });
    mapTd.appendChild(mapBox);

    const textTd = document.createElement('td');
    const textBox = document.createElement('input');
    textBox.type = 'checkbox';
    textBox.checked = wp.showInText;
    textBox.title = '到着時刻テキストに載せる';
    textBox.addEventListener('change', () => {
      wp.showInText = textBox.checked;
      renderTimes();
    });
    textTd.appendChild(textBox);

    const nameTd = document.createElement('td');
    const nameInput = document.createElement('input');
    nameInput.type = 'text';
    nameInput.value = wp.name;
    nameInput.className = 'name';
    nameInput.addEventListener('input', () => {
      wp.name = nameInput.value;
      renderTimes();
      drawPreview();
    });
    nameTd.appendChild(nameInput);

    const timeTd = document.createElement('td');
    timeTd.className = 'time';
    timeTd.textContent = wp.arrivalTime ? wp.arrivalTime.slice(-8) : '--:--:--';

    tr.append(mapTd, textTd, nameTd, timeTd);
    tr.dataset.index = String(i);
    tbody.appendChild(tr);
  });
}

function renderTimes() {
  const wps = state.data ? state.data.waypoints : [];
  $('times').value = formatWaypointTimes(wps);
}

function refreshAll() {
  renderSpots();
  renderTimes();
  drawPreview();
}

// --- GPX読み込み ----------------------------------------------------------

async function loadGpxFile(file) {
  try {
    const text = await file.text();
    state.data = parseGpx(text);
    state.fileName = file.name;
    $('file-name').textContent = file.name;
    $('drop').hidden = true;
    $('preview-wrap').hidden = false;
    $('paste-area').disabled = false;
    $('parse-btn').disabled = false;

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
  state.data.waypoints = state.pending.waypoints;
  state.pending = null;
  $('parse-result').hidden = true;
  $('paste-area').value = '';
  refreshAll();
  setStep(3);
  setStatus(`${state.data.waypoints.length} 件のスポットを作成しました`, 'ok');
}

// --- 起動 -----------------------------------------------------------------

function init() {
  const drop = $('drop');
  const fileInput = $('file-input');

  $('open-btn').addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => {
    if (fileInput.files[0]) loadGpxFile(fileInput.files[0]);
  });

  ['dragenter', 'dragover'].forEach((ev) => {
    document.addEventListener(ev, (e) => {
      e.preventDefault();
      drop.classList.add('over');
    });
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

  $('parse-btn').addEventListener('click', doParse);
  $('apply-btn').addEventListener('click', doApply);
  $('cancel-btn').addEventListener('click', () => {
    state.pending = null;
    $('parse-result').hidden = true;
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

  window.addEventListener('resize', drawPreview);
  setStep(1);
}

init();
