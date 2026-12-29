// 地図の描画（climbmap/rendering.py の移植）
//
// デスクトップ版は matplotlib の Figure を作って savefig している。
// こちらは Canvas に同じ絵を描く。レイアウトの規則は Python 版の出力を
// 実測して合わせてある（下の AVAIL_W / AVAIL_H / PAD を参照）。

import { rotatePoints } from './geometry.js';

// YouTube縦動画の右側配置用: 720x1280px相当（6 x 10.67インチ, dpi=120）
export const FIGSIZE = [6, 10.67];
export const DPI = 120;
const FIG_W = FIGSIZE[0] * DPI;        // 720
const FIG_H = FIGSIZE[1] * DPI;        // 1280.4

// matplotlib の tight_layout 後に使える領域。図のサイズが固定なので定数。
// 実測: 軸の箱は常に左右18pxずつ、上下18pxずつ内側に収まる。
const AVAIL_W = FIG_W - 36;            // 684
const AVAIL_H = FIG_H - 36;            // 1244.4
// savefig(bbox_inches="tight", pad_inches=0.1) が足す余白
const PAD = 0.1 * DPI;                 // 12

// 1ポイントあたりのピクセル数（dpi=120）
const PT = DPI / 72;

const COLORS = {
  background: 'rgba(105,105,105,0.70)',   // dimgray alpha 0.70
  track: '#FFFFFF',
  markerFace: '#00BFFF',                  // deepskyblue
  markerEdge: '#000080',                  // navy
  leader: '#FFA500',                      // orange
  labelText: '#FFA500',
  labelBox: 'rgba(0,0,0,0.6)',
  compass: '#FFFFFF',
};

/** 描画パラメータ（RenderSettings 相当） */
export function defaultSettings() {
  return {
    angleDeg: 0,
    topMargin: 2.5,
    bottomMargin: 2.5,
    leftMargin: 1.0,
    rightMargin: 1.0,
    arrow: null,          // {x, y, angleDeg}
    view: null,           // [xMin, xMax, yMin, yMax]
    showCompass: false,
    previewBackground: 'dark',   // 'transparent' | 'dark' | 'light'
  };
}

/**
 * 描画に必要な座標と大きさを計算する。
 *
 * @param {{track: object, waypoints: object[]}} data
 * @param {object} settings
 * @param {Map<number, [number, number]>} labelPositions ドラッグで動かしたラベル位置
 */
export function computeLayout(data, settings, labelPositions = new Map()) {
  const rot = rotatePoints(data.track.lon, data.track.lat, settings.angleDeg);
  const { xs, ys, center } = rot;

  // 地図に表示するスポットを同じ中心で回転（元のインデックスを保持）
  const spots = [];
  data.waypoints.forEach((wp, idx) => {
    if (!wp.showOnMap) return;
    const r = rotatePoints([wp.plotLon], [wp.plotLat], settings.angleDeg, center);
    spots.push({ index: idx, wp, x: r.xs[0], y: r.ys[0] });
  });

  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);
  const xRange = maxX - minX;
  const yRange = maxY - minY;
  const padX = xRange * 0.3;
  const padY = yRange * 0.3;

  let view;
  if (settings.view) {
    view = settings.view.slice();
  } else {
    view = [
      minX - padX * settings.leftMargin,
      maxX + padX * settings.rightMargin,
      minY - padY * settings.bottomMargin,
      maxY + padY * settings.topMargin,
    ];
  }
  const [xMin, xMax, yMin, yMax] = view;

  // 縦横比を保ったまま、使える領域に収める（matplotlib の aspect="equal" 相当）
  const scale = Math.min(AVAIL_W / (xMax - xMin), AVAIL_H / (yMax - yMin));
  const boxW = (xMax - xMin) * scale;
  const boxH = (yMax - yMin) * scale;

  // ラベルの既定位置は上余白のバンド。
  // 重なりを減らすため、X座標順で高い段・低い段に交互配置する。
  const labelBandTop = maxY + padY * (settings.topMargin - 0.5);
  const labelBandStep = padY * 0.7;
  const order = spots.map((_, i) => i).sort((a, b) => spots[a].x - spots[b].x);
  const bandRank = new Map();
  order.forEach((i, rank) => bandRank.set(i, rank));

  const labels = spots.map((s, i) => {
    const defaultY = labelBandTop - (bandRank.get(i) % 2) * labelBandStep;
    const pos = labelPositions.get(s.index);
    const [labelX, labelY] = pos || [s.x, defaultY];
    return {
      index: s.index,
      name: s.wp.name,
      arrivalTime: s.wp.arrivalTime,
      anchorX: s.x,
      anchorY: s.y,
      labelX,
      labelY,
    };
  });

  return {
    xs, ys, center, labels, view,
    xRange, yRange, scale, boxW, boxH,
    outW: boxW + PAD * 2,
    outH: boxH + PAD * 2,
    angleDeg: settings.angleDeg,
    arrow: settings.arrow,
    showCompass: settings.showCompass,
  };
}

/**
 * 出力画像の画素数。
 * matplotlib の savefig は端数を切り捨てるので floor を使う
 * （例: 1124.5 → 1124）。四捨五入にすると1px大きくなる。
 */
export function outputSize(layout) {
  return { w: Math.floor(layout.outW), h: Math.floor(layout.outH) };
}

/** データ座標 → 出力ピクセル座標 */
export function makeProjector(layout) {
  const [xMin, , , yMax] = layout.view;
  const { scale } = layout;
  return {
    x: (v) => PAD + (v - xMin) * scale,
    y: (v) => PAD + (yMax - v) * scale,
    // 逆変換（クリック位置からデータ座標へ）
    invX: (p) => xMin + (p - PAD) / scale,
    invY: (p) => yMax - (p - PAD) / scale,
  };
}

const LABEL_FONT = '"Hiragino Sans", "Yu Gothic", "Noto Sans JP", '
                 + '"IPAGothic", system-ui, sans-serif';

/** ラベルの箱の大きさを測る（当たり判定と描画で同じ値を使う） */
export function measureLabel(ctx, text) {
  ctx.font = `bold ${14 * PT}px ${LABEL_FONT}`;
  const m = ctx.measureText(text);
  const pad = 0.3 * 14 * PT;      // boxstyle="round,pad=0.3"（fontsizeに対する比）
  const ascent = m.actualBoundingBoxAscent || 14 * PT * 0.8;
  const descent = m.actualBoundingBoxDescent || 14 * PT * 0.2;
  return {
    width: m.width + pad * 2,
    height: ascent + descent + pad * 2,
    textWidth: m.width,
    ascent,
    descent,
    pad,
  };
}

/**
 * 地図を描く。
 *
 * @param {CanvasRenderingContext2D} ctx
 * @param {object} layout computeLayout の結果
 * @param {object} opts {background: 'none'|'transparent'|'dark'|'light'}
 */
export function drawMap(ctx, layout, opts = {}) {
  const background = opts.background || 'none';
  const p = makeProjector(layout);
  const { outW, outH, boxW, boxH } = layout;

  ctx.clearRect(0, 0, outW, outH);

  // プレビュー用の下地（保存時は 'none' にするので出力には残らない）
  if (background === 'dark' || background === 'light') {
    ctx.fillStyle = background === 'dark' ? '#2B2B2B' : '#FFFFFF';
    ctx.fillRect(0, 0, outW, outH);
  } else if (background === 'transparent') {
    drawChecker(ctx, outW, outH);
  }

  // 半透明の背景（動画に重ねたとき軌跡が見やすいように）
  ctx.fillStyle = COLORS.background;
  ctx.fillRect(PAD, PAD, boxW, boxH);

  // 箱の外にはみ出さないようにする
  ctx.save();
  ctx.beginPath();
  ctx.rect(PAD, PAD, boxW, boxH);
  ctx.clip();

  // 軌跡。アニメーションのときは途中までの座標が渡される。
  const anim = opts.anim || null;
  const xs = anim ? anim.xs : layout.xs;
  const ys = anim ? anim.ys : layout.ys;
  ctx.beginPath();
  for (let i = 0; i < xs.length; i += 1) {
    const x = p.x(xs[i]);
    const y = p.y(ys[i]);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.strokeStyle = COLORS.track;
  ctx.lineWidth = 3 * PT;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.stroke();

  // アニメーション中は、到着時刻になったスポットだけを出す
  const labels = anim
    ? layout.labels.filter((l) => anim.visible.has(l.index))
    : layout.labels;

  // 引き出し線 → マーカー → ラベルの順に重ねる
  // 破線の端は角（butt）にする。丸にすると隙間が埋まって実線に見えてしまう。
  ctx.lineCap = 'butt';
  ctx.setLineDash([3.7 * PT, 1.6 * PT]);   // matplotlib の "--" 相当
  ctx.strokeStyle = COLORS.leader;
  ctx.lineWidth = 1 * PT;
  for (const l of labels) {
    ctx.beginPath();
    ctx.moveTo(p.x(l.anchorX), p.y(l.anchorY));
    ctx.lineTo(p.x(l.labelX), p.y(l.labelY));
    ctx.stroke();
  }
  ctx.setLineDash([]);

  for (const l of labels) {
    // scatter(s=200) は面積なので直径は sqrt(200) ポイント
    const r = (Math.sqrt(200) / 2) * PT;
    ctx.beginPath();
    ctx.arc(p.x(l.anchorX), p.y(l.anchorY), r, 0, Math.PI * 2);
    ctx.fillStyle = COLORS.markerFace;
    ctx.fill();
    ctx.strokeStyle = COLORS.markerEdge;
    ctx.lineWidth = 1.5 * PT;
    ctx.stroke();
  }

  // 先端の印。描き終わったら消して、静止画と同じ見た目で終わる。
  if (anim && anim.head) {
    ctx.beginPath();
    ctx.arc(p.x(anim.head[0]), p.y(anim.head[1]), (Math.sqrt(90) / 2) * PT,
            0, Math.PI * 2);
    ctx.fillStyle = COLORS.track;
    ctx.fill();
    ctx.strokeStyle = '#696969';
    ctx.lineWidth = 1.5 * PT;
    ctx.stroke();
  }

  for (const l of labels) {
    drawLabel(ctx, p.x(l.labelX), p.y(l.labelY), l.name);
  }

  if (layout.arrow) drawArrow(ctx, p, layout);

  ctx.restore();

  // 現在時刻（箱の右上）
  if (anim && anim.clock) drawClock(ctx, layout, anim.clock);

  // 方位記号は箱の内側に固定で描く（クリップの外でも内側に収まる）
  if (layout.showCompass) drawCompass(ctx, layout);
}

/** ラベル（オレンジ文字＋黒い角丸の下地）。ha=center / va=bottom */
/**
 * アニメーション中の現在時刻を箱の右上に描く。
 * animation.py の clock（fontsize=15, 黒地 alpha 0.55）と同じ見た目。
 */
function drawClock(ctx, layout, text) {
  const pad = 0.35 * 15 * PT;           // matplotlib の boxstyle pad と同じ割合
  ctx.font = `bold ${15 * PT}px ${LABEL_FONT}`;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  const m = ctx.measureText(text);
  // 箱の高さは字の形ではなく書体の高さで決める（matplotlib と同じ）。
  // 字形で測ると「14:05」のように背の低い字ばかりのとき箱が縮んでしまう。
  const ascent = m.fontBoundingBoxAscent || 15 * PT * 0.9;
  const descent = m.fontBoundingBoxDescent || 15 * PT * 0.25;

  // Axes座標 (0.97, 0.985) は「文字」の右上。箱はそこから余白分はみ出す。
  const textRight = PAD + layout.boxW * 0.97;
  const textTop = PAD + layout.boxH * (1 - 0.985);
  const w = m.width + pad * 2;
  const h = ascent + descent + pad * 2;

  ctx.fillStyle = 'rgba(0,0,0,0.55)';
  ctx.beginPath();
  ctx.roundRect(textRight + pad - w, textTop - pad, w, h, pad);
  ctx.fill();
  ctx.fillStyle = COLORS.track;
  ctx.fillText(text, textRight - m.width, textTop + ascent);
}

function drawLabel(ctx, cx, bottomY, text) {
  const m = measureLabel(ctx, text);
  const bx = cx - m.width / 2;
  const by = bottomY - m.height;

  ctx.fillStyle = COLORS.labelBox;
  ctx.beginPath();
  ctx.roundRect(bx, by, m.width, m.height, m.pad);
  ctx.fill();

  ctx.fillStyle = COLORS.labelText;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'alphabetic';
  ctx.fillText(text, cx, by + m.pad + m.ascent);
}

/** 透過部分を表す市松模様（画面で見るためだけのもの） */
function drawChecker(ctx, w, h) {
  const cols = 16;
  const cell = w / cols;
  const rows = Math.ceil(h / cell);
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      ctx.fillStyle = (r + c) % 2 === 0 ? '#FFFFFF' : '#E5E5E5';
      ctx.fillRect(c * cell, r * cell, cell, cell);
    }
  }
}

/** 進行方向などを示す手動矢印 */
function drawArrow(ctx, p, layout) {
  const a = layout.arrow;
  const length = (layout.xRange + layout.yRange) * 0.02;
  const rad = (a.angleDeg * Math.PI) / 180;
  const dx = length * Math.cos(rad);
  const dy = length * Math.sin(rad);

  ctx.strokeStyle = COLORS.compass;
  ctx.lineWidth = 3 * PT;
  ctx.beginPath();
  ctx.moveTo(p.x(a.x), p.y(a.y));
  ctx.lineTo(p.x(a.x + dx * 0.6), p.y(a.y + dy * 0.6));
  ctx.stroke();

  // 先端の三角形
  const hx = p.x(a.x + dx * 0.7);
  const hy = p.y(a.y + dy * 0.7);
  const rPx = length * 0.4 * layout.scale;
  ctx.fillStyle = COLORS.compass;
  ctx.beginPath();
  for (let i = 0; i < 3; i += 1) {
    // 画面座標はYが下向きなので角度の符号を反転する
    const t = -rad + (i * 2 * Math.PI) / 3 - Math.PI / 2;
    const px = hx + rPx * Math.cos(t);
    const py = hy + rPx * Math.sin(t);
    if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
  }
  ctx.closePath();
  ctx.fill();
}

/** 地図左下の方位記号（N矢印）。地図の回転と同じだけ北も回る */
function drawCompass(ctx, layout) {
  const t = (layout.angleDeg * Math.PI) / 180;
  const dx = -Math.sin(t);
  const dy = Math.cos(t);
  // Axes座標 (0.08, 0.06) を出力ピクセルに直す
  const ax = PAD + 0.08 * layout.boxW;
  const ay = PAD + (1 - 0.06) * layout.boxH;
  const length = 26 * PT;

  // matplotlib の annotate は矢印の両端を既定で2ポイントずつ詰める
  // （arrowprops の shrinkA / shrinkB）。合わせないと尾が2ポイント長く出る。
  const SHRINK = 2 * PT;
  const ux = dx;        // 尾→先端の単位ベクトル（画面座標はYが下向き）
  const uy = -dy;

  const tailX = ax - length * dx + SHRINK * ux;
  const tailY = ay + length * dy + SHRINK * uy;
  const tipX = ax - SHRINK * ux;
  const tipY = ay - SHRINK * uy;

  ctx.strokeStyle = COLORS.compass;
  ctx.lineWidth = 2.5 * PT;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(tailX, tailY);
  ctx.lineTo(tipX, tipY);
  ctx.stroke();

  // 矢じり
  const headLen = 9 * PT;
  const ang = Math.atan2(uy, ux);
  ctx.fillStyle = COLORS.compass;
  ctx.beginPath();
  ctx.moveTo(tipX, tipY);
  ctx.lineTo(tipX - headLen * Math.cos(ang - 0.4), tipY - headLen * Math.sin(ang - 0.4));
  ctx.lineTo(tipX - headLen * Math.cos(ang + 0.4), tipY - headLen * Math.sin(ang + 0.4));
  ctx.closePath();
  ctx.fill();

  // N の文字（黒フチつき）
  const nx = ax + 13 * PT * dx;
  const ny = ay - 13 * PT * dy;
  ctx.font = `bold ${13 * PT}px ${LABEL_FONT}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineWidth = 3 * PT;
  ctx.strokeStyle = '#000000';
  ctx.lineJoin = 'round';
  ctx.strokeText('N', nx, ny);
  ctx.fillStyle = COLORS.compass;
  ctx.fillText('N', nx, ny);
}

/**
 * 透過PNGとして書き出す（動画編集ソフトでの重ね合わせ用）。
 * プレビュー用の背景は描かないので、どの背景を選んでいても出力は同じになる。
 */
export function renderToCanvas(layout) {
  const canvas = document.createElement('canvas');
  const size = outputSize(layout);
  canvas.width = size.w;
  canvas.height = size.h;
  const ctx = canvas.getContext('2d');
  drawMap(ctx, layout, { background: 'none' });
  return canvas;
}

export function exportPngBlob(layout) {
  return new Promise((resolve) => {
    renderToCanvas(layout).toBlob((blob) => resolve(blob), 'image/png');
  });
}
