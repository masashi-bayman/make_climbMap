// ポスター版（1枚絵）の描画。climbmap/poster.py の移植。
//
// 動画オーバーレイ用の透過PNG（render.js）とは別に、SNSやブログに
// そのまま貼れる1枚絵を作る。背景は地図タイルを使わず、手続き生成の
// 星空（ナイトテーマの背景）。種は山行ごとに変える。

import { computeStats, formatDistance, formatDuration } from './stats.js';

// 日本語が出る字体。render.js の LABEL_FONT と同じものを使う。
const FONT = '"Hiragino Sans", "Yu Gothic", "Noto Sans JP", '
           + '"IPAGothic", system-ui, sans-serif';

/**
 * 緯度経度を中心基準のメートル座標へ（poster.py の _project_m と同じ式）。
 * 緯度で割った分だけ東西が縮むので、日本付近の約1.22倍の伸びが直る。
 */
function projectM(lat, lon) {
  const lat0 = lat.reduce((a, b) => a + b, 0) / lat.length;
  const lon0 = lon.reduce((a, b) => a + b, 0) / lon.length;
  const k = Math.cos((lat0 * Math.PI) / 180) * 111320.0;
  return {
    xs: lon.map((v) => (v - lon0) * k),
    ys: lat.map((v) => (v - lat0) * 110540.0),
    lat0,
    lon0,
    kx: k,   // スポットを同じ座標系に置くときに使う
  };
}

/** メートル座標を原点まわりに回す（poster.py の _rotate と同じ） */
function rotate(xs, ys, angleDeg) {
  if (!angleDeg) return [xs.slice(), ys.slice()];
  const t = (angleDeg * Math.PI) / 180;
  const c = Math.cos(t);
  const s = Math.sin(t);
  return [
    xs.map((x, i) => x * c - ys[i] * s),
    xs.map((x, i) => x * s + ys[i] * c),
  ];
}

export const SIZE_PRESETS = {
  '1920x1080': [1920, 1080],   // YouTubeサムネ・16:9
  '1080x1350': [1080, 1350],   // Instagram 4:5
  '1080x1080': [1080, 1080],   // 正方形
};

// poster.py の THEMES と同じ色。キーだけ JS の書き方に合わせてある。
export const THEMES = {
  topo: {
    bgTop: '#F7F2E4', bgBottom: '#EEE5CD',
    title: '#3E3020', sub: '#78623C',
    track: '#C63428', casing: '#FFFCF4', gradient: false,
    labelFg: '#FFFFFF', labelBg: '#3E3020', labelAlpha: 0.92,
    summitBg: '#C63428',
    profile: '#C63428', profileFill: 'rgba(198,52,40,0.18)',
    panel: '#FFFFFF',
    frame: '#78623C',
  },
  night: {
    bgTop: '#050A1A', bgBottom: '#16263F',
    title: '#F0F7FF', sub: '#96BEEB',
    track: '#FFA040', casing: '#060C1C', gradient: true,
    labelFg: '#E6F5FF', labelBg: '#0A1830', labelAlpha: 0.88,
    summitBg: '#78370A',
    profile: '#FFAA50', profileFill: 'rgba(255,170,80,0.35)',
    panel: '#0A1830',
    frame: null,
  },
  photo: {
    bgTop: '#4678AF', bgBottom: '#2A4058',
    title: '#FFFFFF', sub: '#EBF2FA',
    track: '#FFC440', casing: '#141E28', gradient: false,
    labelFg: '#FFFFFF', labelBg: '#0F1926', labelAlpha: 0.88,
    summitBg: '#AA4614',
    profile: '#FFC440', profileFill: 'rgba(255,196,64,0.30)',
    panel: '#0F1926',
    frame: null,
  },
};
function drawStars(ctx, w, h, seedText = '') {
  let seed = 7;
  for (const ch of seedText) seed = (seed * 31 + ch.codePointAt(0)) % 2147483648;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    return seed / 2147483648;
  };
  const star = (x, y, r, alpha, color = '#FFFFFF') => {
    ctx.globalAlpha = alpha;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  };
  // 天の川: 斜めの帯に沿って細かい星を散らす
  for (let i = 0; i < 900; i += 1) {
    const t = rand();
    const x = t * w;
    const y = (0.02 + t * 0.55 + (rand() + rand() - 1) * 0.07) * h;
    if (y > 0 && y < h) star(x, y, 0.6 + rand() * 1.2, 0.10 + rand() * 0.35, '#DCE9FF');
  }
  const bright = [];
  for (let i = 0; i < 650; i += 1) {
    const x = rand() * w;
    const y = (1 - rand() ** 0.75) * h;   // 上ほど密に
    const r = 0.7 + rand() ** 2 * 2.4;
    const alpha = Math.min(0.35 + (1 - y / h) * 0.65, 1) * (0.55 + rand() * 0.45);
    star(x, y, r, alpha);
    if (i % 16 === 0) bright.push([x, y, r]);
  }
  // 明るい星には光のにじみを付ける
  bright.forEach(([x, y, r]) => {
    star(x, y, r * 4.5, 0.16, '#BFD8FF');
    star(x, y, r * 1.5, 0.95);
  });
  ctx.globalAlpha = 1;
}

function elevColor(u) {
  const stops = [[64, 200, 255], [127, 216, 168], [255, 210, 63], [255, 140, 58]];
  const x = Math.min(Math.max(u, 0), 1) * (stops.length - 1);
  const i = Math.min(Math.floor(x), stops.length - 2);
  const t = x - i;
  const c = stops[i].map((v, k) => Math.round(v + (stops[i + 1][k] - v) * t));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

/**
 * ポスター版を canvas に描く。
 * @param {object} data parseGpx の結果
 * @param {object} opts {theme, size, title, angleDeg, bgImage(HTMLImageElement|null)}
 */
export function drawPoster(canvas, data, opts = {}) {
  const theme = THEMES[opts.theme || 'topo'];
  const [W, H] = SIZE_PRESETS[opts.size || '1920x1080'];
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d');
  const portrait = H > W;
  // 距離や標高は measureTrack から計算する。軌跡を整えると
  // 描画用の track はならしで角が丸まり、線が実際より短くなるため。
  const stats = computeStats(data.measureTrack || data.track);
  const { track } = data;
  const ele = track.ele;
  const hasEle = ele.some((e) => e !== null && e !== undefined);
  const shown = data.waypoints.filter((wp) => wp.showOnMap);
  const spotElev = (wp) => {
    if (!hasEle) return null;
    let best = 0; let bestD = Infinity;
    track.lat.forEach((la, k) => {
      const d = (la - wp.lat) ** 2 + (track.lon[k] - wp.lon) ** 2;
      if (d < bestD) { bestD = d; best = k; }
    });
    return ele[best] ?? null;
  };
  const summit = shown.length
    ? shown.reduce((a, b) => ((spotElev(b) ?? -1e9) > (spotElev(a) ?? -1e9) ? b : a))
    : null;

  // 背景
  if ((opts.theme || 'topo') === 'photo' && opts.bgImage) {
    const img = opts.bgImage;
    const scale = Math.max(W / img.width, H / img.height);
    ctx.drawImage(img, (W - img.width * scale) / 2, (H - img.height * scale) / 2,
                  img.width * scale, img.height * scale);
  } else {
    const g = ctx.createLinearGradient(0, 0, 0, H);
    g.addColorStop(0, theme.bgTop);
    g.addColorStop(1, theme.bgBottom);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
    if ((opts.theme || 'topo') === 'night') drawStars(ctx, W, H, `${opts.title || ''}|${data.title || ''}`);
    if ((opts.theme || 'topo') === 'photo') {
      const ridges = [[0.42, '#6080A0'], [0.56, '#406080'], [0.72, '#263E54']];
      ridges.forEach(([base, color], k) => {
        ctx.fillStyle = color;
        ctx.globalAlpha = 0.9;
        ctx.beginPath();
        ctx.moveTo(0, H);
        for (let x = 0; x <= W; x += 8) {
          const y = H * base - Math.abs(Math.sin(x / W * 6 + k * 1.7)) * H * 0.14
                    - Math.sin(x / W * 18) * H * 0.03;
          ctx.lineTo(x, y);
        }
        ctx.lineTo(W, H);
        ctx.closePath();
        ctx.fill();
      });
      ctx.globalAlpha = 1;
    }
  }
  if ((opts.theme || 'topo') === 'photo') {
    const g = ctx.createLinearGradient(0, H * 0.35, 0, H);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(1, 'rgba(0,0,0,0.62)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
    if ((opts.theme || 'topo') === 'night') drawStars(ctx, W, H, `${opts.title || ''}|${data.title || ''}`);
  }
  if (theme.frame) {
    ctx.strokeStyle = theme.frame;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.roundRect(W * 0.018, H * 0.03, W * 0.964, H * 0.94, 18);
    ctx.stroke();
  }

  // ヘッダー（タイトルは空欄なら最高点のスポット名）
  const title = opts.title || data.title || (summit ? summit.name : '登山マップ');
  ctx.fillStyle = theme.title;
  ctx.font = `bold ${portrait ? 80 : 90}px ${FONT}`;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.fillText(title, W * 0.045, H * 0.055);
  const dateStr = track.timeJstStr && track.timeJstStr.find(Boolean)
    ? track.timeJstStr.find(Boolean).slice(0, 10) : '';
  if (dateStr) {
    ctx.fillStyle = theme.sub;
    ctx.font = `34px ${FONT}`;
    ctx.fillText(dateStr, W * 0.047, H * 0.112);
  }
  ctx.fillStyle = theme.title;
  ctx.font = `bold 38px ${FONT}`;
  ctx.textAlign = 'right';
  ctx.fillText('N ↑', W * 0.955, H * 0.055);

  // 地図（ヘッダーと下段の間を大きく使う）
  const proj = projectM(track.lat, track.lon);
  const [xs, ys] = rotate(proj.xs, proj.ys, opts.angleDeg || 0);
  const minX = Math.min(...xs); const maxX = Math.max(...xs);
  const minY = Math.min(...ys); const maxY = Math.max(...ys);
  const spanX = Math.max(maxX - minX, 1);
  const spanY = Math.max(maxY - minY, 1);
  const padX = Math.max(spanX * 0.10, 60);
  const padY = Math.max(spanY * 0.06, 60);
  const rect = portrait
    ? { x: W * 0.04, y: H * 0.165, w: W * 0.92, h: H * 0.50 }
    : { x: W * 0.04, y: H * 0.155, w: W * 0.92, h: H * 0.60 };
  const scale = Math.min(rect.w / (spanX + padX * 2),
                         rect.h / (spanY + padY * 2));
  const ox = rect.x + rect.w / 2 - (minX + maxX) / 2 * scale;
  const oy = rect.y + rect.h / 2 + (minY + maxY) / 2 * scale;
  const X = (v) => ox + v * scale;
  const Y = (v) => oy - v * scale;

  const tracePath = () => {
    ctx.beginPath();
    xs.forEach((x, i) => {
      if (i === 0) ctx.moveTo(X(x), Y(ys[i]));
      else ctx.lineTo(X(x), Y(ys[i]));
    });
  };
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  tracePath();
  ctx.strokeStyle = theme.casing;
  ctx.lineWidth = 17;
  ctx.stroke();
  if (theme.gradient && hasEle) {
    const vals = ele.filter((e) => e !== null && e !== undefined);
    const lo = Math.min(...vals);
    const hi = Math.max(...vals);
    ctx.lineWidth = 10;
    for (let i = 1; i < xs.length; i += 1) {
      const e = ele[i] ?? ele[i - 1] ?? lo;
      ctx.strokeStyle = elevColor(hi > lo ? (e - lo) / (hi - lo) : 0);
      ctx.beginPath();
      ctx.moveTo(X(xs[i - 1]), Y(ys[i - 1]));
      ctx.lineTo(X(xs[i]), Y(ys[i]));
      ctx.stroke();
    }
  } else {
    tracePath();
    ctx.strokeStyle = theme.track;
    ctx.lineWidth = 10;
    ctx.stroke();
  }

  // スポット。ラベルは左右に振り分け、同側では縦にずらして重なりを防ぐ
  const spots = shown.map((wp) => {
    let wx = (wp.plotLon - proj.lon0) * proj.kx;
    let wy = (wp.plotLat - proj.lat0) * 110540;
    [[wx], [wy]] = rotate([wx], [wy], opts.angleDeg || 0);
    return { wp, wx, wy, cx: X(wx), cy: Y(wy) };
  });
  spots.forEach(({ cx, cy }) => {
    ctx.beginPath();
    ctx.arc(cx, cy, 13, 0, Math.PI * 2);
    ctx.fillStyle = '#00BFFF';
    ctx.fill();
    ctx.strokeStyle = '#FFFFFF';
    ctx.lineWidth = 3;
    ctx.stroke();
  });
  ctx.font = `bold 32px ${FONT}`;
  const placed = { left: [], right: [] };
  [...spots].sort((a, b) => a.cy - b.cy).forEach(({ wp, wx, cx, cy }) => {
    let label = wp.name;
    const e = spotElev(wp);
    if (e !== null) label += ` ${Math.round(e)}m`;
    if (wp.arrivalTime) label += `  ${wp.arrivalTime.slice(-8, -3)}`;
    const tw = ctx.measureText(label).width;
    let side;
    if (spanX < spanY * 0.45) {
      side = placed.left.length <= placed.right.length ? 'left' : 'right';
    } else {
      side = wx < (minX + maxX) / 2 ? 'left' : 'right';
    }
    let ly = cy;
    placed[side].slice().sort((a, b) => a - b).forEach((other) => {
      if (Math.abs(ly - other) < 64) ly = other + 64;
    });
    placed[side].push(ly);
    let bx = side === 'left' ? cx - 24 - tw - 28 : cx + 24;
    bx = Math.max(8, Math.min(bx, W - 8 - tw - 28));
    const by = ly - 26;
    ctx.strokeStyle = theme.labelBg;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(side === 'left' ? bx + tw + 28 : bx, ly);
    ctx.stroke();
    ctx.fillStyle = wp === summit ? theme.summitBg : theme.labelBg;
    ctx.beginPath();
    ctx.roundRect(bx, by, tw + 28, 52, 12);
    ctx.fill();
    ctx.fillStyle = theme.labelFg;
    ctx.textAlign = 'left';
    ctx.fillText(label, bx + 14, ly + 1);
  });

  // スタート／ゴール
  [[xs[0], ys[0], '#2B6CB0'],
   [xs[xs.length - 1], ys[ys.length - 1], '#C63428']].forEach(([x, y, c]) => {
    ctx.beginPath();
    ctx.arc(X(x), Y(y), 11, 0, Math.PI * 2);
    ctx.fillStyle = c;
    ctx.fill();
    ctx.strokeStyle = '#FFFFFF';
    ctx.lineWidth = 3;
    ctx.stroke();
  });

  // スケールバー（地図の左下）
  const barM = [100, 200, 500, 1000, 2000, 5000, 10000]
    .find((c) => c >= 100 / scale) || 10000;
  const barX = rect.x + 8;
  const barY = rect.y + rect.h - 10;
  ctx.strokeStyle = theme.title;
  ctx.lineWidth = 5;
  ctx.lineCap = 'butt';
  ctx.beginPath();
  ctx.moveTo(barX, barY);
  ctx.lineTo(barX + barM * scale, barY);
  ctx.stroke();
  ctx.fillStyle = theme.title;
  ctx.font = `26px ${FONT}`;
  ctx.textAlign = 'center';
  ctx.fillText(barM >= 1000 ? `${barM / 1000} km` : `${barM} m`,
               barX + barM * scale / 2, barY - 24);

  // 下段: 標高プロファイル（左）＋統計パネル（右）
  if (stats.profileEle.length) {
    const pr = portrait
      ? { x: W * 0.075, y: H * 0.755, w: W * 0.85, h: H * 0.095 }
      : { x: W * 0.075, y: H * 0.82, w: W * 0.50, h: H * 0.110 };
    const pp = portrait
      ? { x: W * 0.04, y: H * 0.71, w: W * 0.92, h: H * 0.155 }
      : { x: W * 0.04, y: H * 0.78, w: W * 0.545, h: H * 0.175 };
    ctx.fillStyle = theme.panel;
    ctx.beginPath();
    ctx.roundRect(pp.x, pp.y, pp.w, pp.h, 18);
    ctx.fill();
    ctx.fillStyle = theme.sub;
    ctx.font = `bold 28px ${FONT}`;
    ctx.textAlign = 'left';
    ctx.fillText('標高プロファイル', pr.x, pp.y + 34);
    const eLo = Math.min(...stats.profileEle);
    const eHi = Math.max(...stats.profileEle);
    const padE = Math.max((eHi - eLo) * 0.12, 20);
    const lo = eLo - padE;
    const hi = eHi + padE;
    const total = stats.cumulativeM[stats.cumulativeM.length - 1] || 1;
    const px = (i) => pr.x + stats.cumulativeM[i] / total * pr.w;
    const py = (e) => pr.y + pr.h - (e - lo) / (hi - lo) * pr.h;
    ctx.font = `22px ${FONT}`;
    [eLo, (eLo + eHi) / 2, eHi].forEach((gv) => {
      ctx.strokeStyle = theme.sub;
      ctx.globalAlpha = 0.35;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(pr.x, py(gv));
      ctx.lineTo(pr.x + pr.w, py(gv));
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = theme.sub;
      ctx.textAlign = 'right';
      ctx.fillText(`${Math.round(gv)}m`, pr.x - 10, py(gv));
    });
    ctx.beginPath();
    stats.profileEle.forEach((e, i) => {
      if (i === 0) ctx.moveTo(px(i), py(e));
      else ctx.lineTo(px(i), py(e));
    });
    ctx.strokeStyle = theme.profile;
    ctx.lineWidth = 5;
    ctx.stroke();
    ctx.lineTo(pr.x + pr.w, pr.y + pr.h);
    ctx.lineTo(pr.x, pr.y + pr.h);
    ctx.closePath();
    ctx.fillStyle = theme.profileFill;
    ctx.fill();
    const k = stats.profileEle.indexOf(eHi);
    ctx.beginPath();
    ctx.arc(px(k), py(eHi), 8, 0, Math.PI * 2);
    ctx.fillStyle = theme.profile;
    ctx.fill();
    ctx.strokeStyle = '#FFFFFF';
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.fillStyle = theme.sub;
    ctx.textAlign = 'center';
    [0, total / 2000, total / 1000].forEach((dv) => {
      ctx.fillText(`${dv.toFixed(1)}km`,
                   pr.x + dv * 1000 / total * pr.w, pr.y + pr.h + 24);
    });
  }

  const items = [
    [formatDistance(stats.distanceM), '距離'],
    [stats.ascentM !== null ? `↑${Math.round(stats.ascentM)}m` : '--', '累積標高'],
    [formatDuration(stats.durationSec), '行動時間'],
    [stats.maxEleM !== null ? `${Math.round(stats.maxEleM)} m` : '--', '最高点'],
  ];
  const panel = portrait
    ? { x: W * 0.045, y: H * 0.885, w: W * 0.91, h: H * 0.095, cols: 4 }
    : { x: W * 0.615, y: H * 0.78, w: W * 0.34, h: H * 0.165, cols: 2 };
  ctx.fillStyle = theme.panel;
  ctx.beginPath();
  ctx.roundRect(panel.x, panel.y, panel.w, panel.h, 18);
  ctx.fill();
  const rows = Math.ceil(items.length / panel.cols);
  items.forEach(([value, key], i) => {
    const cx = panel.x + panel.w * ((i % panel.cols) + 0.5) / panel.cols;
    const cy = panel.y + panel.h * (Math.floor(i / panel.cols) + 0.5) / rows;
    ctx.fillStyle = theme.sub;
    ctx.font = `26px ${FONT}`;
    ctx.textAlign = 'center';
    ctx.fillText(key, cx, cy - panel.h / rows * 0.20);
    ctx.fillStyle = theme.title;
    ctx.font = `bold 52px ${FONT}`;
    ctx.fillText(value, cx, cy + panel.h / rows * 0.20);
  });
}

export function exportPosterBlob(data, opts = {}) {
  const canvas = document.createElement('canvas');
  drawPoster(canvas, data, opts);
  return new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
}
