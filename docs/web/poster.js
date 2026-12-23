// ポスター版（1枚絵）の描画。climbmap/poster.py の移植。
//
// 動画オーバーレイ用の透過PNG（render.js）とは別に、SNSやブログに
// そのまま貼れる1枚絵を作る。背景は地図タイルを使わず、手続き生成の
// 疑似等高線か、利用者自身の山行写真を使う。ネットワーク送信はしない。

export const SIZE_PRESETS = {
  '1920x1080': [1920, 1080],
  '1080x1350': [1080, 1350],
  '1080x1080': [1080, 1080],
};

export const THEMES = {
  topo: {
    bgTop: '#F7F2E4', bgBottom: '#EEE5CD', contour: 'rgba(176,152,105,0.42)',
    title: '#3E3020', sub: '#78623C', track: '#C63428', casing: '#FFFCF4',
    gradient: false, labelFg: '#FFFFFF', labelBg: 'rgba(62,48,32,0.92)',
    summitBg: 'rgba(198,52,40,0.95)', profile: '#C63428',
    profileFill: 'rgba(198,52,40,0.18)', frame: '#78623C',
    panel: 'rgba(255,255,255,0.55)',
  },
  night: {
    bgTop: '#0A1226', bgBottom: '#182A4A', contour: 'rgba(120,170,230,0.18)',
    title: '#F0F7FF', sub: '#96BEEB', track: '#FFA040', casing: '#060C1C',
    gradient: true, labelFg: '#E6F5FF', labelBg: 'rgba(10,24,48,0.88)',
    summitBg: 'rgba(120,55,10,0.95)', profile: '#FFAA50',
    profileFill: 'rgba(255,170,80,0.35)', frame: null,
    panel: 'rgba(10,24,48,0.55)',
  },
  photo: {
    bgTop: '#4678AF', bgBottom: '#2A4058', contour: null,
    title: '#FFFFFF', sub: '#EBF2FA', track: '#FFC440', casing: '#141E28',
    gradient: false, labelFg: '#FFFFFF', labelBg: 'rgba(15,25,38,0.88)',
    summitBg: 'rgba(170,70,20,0.95)', profile: '#FFC440',
    profileFill: 'rgba(255,196,64,0.30)', frame: null,
    panel: 'rgba(15,25,38,0.55)',
  },
};

const FONT = '"Hiragino Sans", "Yu Gothic", "Noto Sans JP", system-ui, sans-serif';
const EARTH_R = 6371000;

// --- 統計（climbmap/stats.py と同じ数え方） ---

export function computeStats(track) {
  const { lat, lon, ele, timeMs } = track;
  const cum = [0];
  for (let i = 1; i < lat.length; i += 1) {
    const p1 = lat[i - 1] * Math.PI / 180;
    const p2 = lat[i] * Math.PI / 180;
    const dp = (lat[i] - lat[i - 1]) * Math.PI / 180;
    const dl = (lon[i] - lon[i - 1]) * Math.PI / 180;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    cum.push(cum[i - 1] + 2 * EARTH_R * Math.asin(Math.sqrt(a)));
  }
  const hasEle = ele.some((e) => e !== null && e !== undefined);
  let ascent = null;
  let descent = null;
  let maxEle = null;
  let profile = [];
  if (hasEle) {
    // 欠損を補間してから平滑化
    const filled = ele.slice();
    let last = filled.find((e) => e !== null && e !== undefined) || 0;
    for (let i = 0; i < filled.length; i += 1) {
      if (filled[i] === null || filled[i] === undefined) filled[i] = last;
      else last = filled[i];
    }
    const smooth = filled.map((_, i) => {
      const s = filled.slice(Math.max(0, i - 2), i + 3);
      return s.reduce((a, b) => a + b, 0) / s.length;
    });
    profile = smooth;
    maxEle = Math.max(...filled);
    // ヒステリシス（3m未満の振れは数えない）でGPSノイズの水増しを防ぐ
    ascent = 0; descent = 0;
    let base = smooth[0];
    for (const e of smooth.slice(1)) {
      if (e - base >= 3) { ascent += e - base; base = e; }
      else if (e - base <= -3) { descent += base - e; base = e; }
    }
  }
  const times = (timeMs || []).filter((t) => t !== null && t !== undefined);
  const durationSec = times.length > 1
    ? (times[times.length - 1] - times[0]) / 1000 : null;
  return {
    distanceM: cum[cum.length - 1] || 0,
    ascentM: ascent, descentM: descent, durationSec, maxEleM: maxEle,
    cumulativeM: cum, profileEle: profile,
  };
}

function formatDistance(m) {
  return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1)} km`;
}

function formatDuration(sec) {
  if (sec === null) return '--:--';
  const min = Math.round(sec / 60);
  return `${Math.floor(min / 60)}:${String(min % 60).padStart(2, '0')}`;
}

// --- 描画 ---

function projectM(lat, lon) {
  const lat0 = lat.reduce((a, b) => a + b, 0) / lat.length;
  const lon0 = lon.reduce((a, b) => a + b, 0) / lon.length;
  const kx = Math.cos(lat0 * Math.PI / 180) * 111320;
  return {
    xs: lon.map((v) => (v - lon0) * kx),
    ys: lat.map((v) => (v - lat0) * 110540),
    lat0, lon0, kx,
  };
}

function rotate(xs, ys, angleDeg) {
  if (!angleDeg) return [xs, ys];
  const t = angleDeg * Math.PI / 180;
  const c = Math.cos(t);
  const s = Math.sin(t);
  return [xs.map((x, i) => x * c - ys[i] * s),
          xs.map((x, i) => x * s + ys[i] * c)];
}

// 疑似等高線（マーチングスクエア）。実在の地形ではない装飾。
function drawContours(ctx, w, h, color) {
  const gx = 90;
  const gy = 60;
  // 決定的な疑似乱数（Python版と同じ見た目にはならないが、毎回同じ絵になる）
  let seed = 11;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    return seed / 2147483648;
  };
  const field = new Float64Array(gx * gy);
  for (let k = 0; k < 14; k += 1) {
    const cx = rand(); const cy = rand();
    const amp = 0.5 + rand() * 0.9;
    const sig = 0.12 + rand() * 0.28;
    for (let j = 0; j < gy; j += 1) {
      for (let i = 0; i < gx; i += 1) {
        const dx = i / (gx - 1) - cx;
        const dy = j / (gy - 1) - cy;
        field[j * gx + i] += amp * Math.exp(-(dx * dx + dy * dy) / (2 * sig * sig));
      }
    }
  }
  for (let j = 0; j < gy; j += 1) {
    for (let i = 0; i < gx; i += 1) field[j * gx + i] += 0.8 * i / (gx - 1);
  }
  const min = Math.min(...field);
  const max = Math.max(...field);
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.4;
  const px = (i) => i / (gx - 1) * w;
  const py = (j) => j / (gy - 1) * h;
  for (let level = 1; level < 16; level += 1) {
    const v = min + (max - min) * level / 16;
    ctx.beginPath();
    for (let j = 0; j < gy - 1; j += 1) {
      for (let i = 0; i < gx - 1; i += 1) {
        const a = field[j * gx + i];
        const b = field[j * gx + i + 1];
        const c = field[(j + 1) * gx + i + 1];
        const d = field[(j + 1) * gx + i];
        // 各辺で等値線が横切る位置を線形補間し、交点同士を結ぶ
        const pts = [];
        const edge = (v1, v2, x1, y1, x2, y2) => {
          if ((v1 < v) !== (v2 < v)) {
            const t = (v - v1) / (v2 - v1);
            pts.push([x1 + (x2 - x1) * t, y1 + (y2 - y1) * t]);
          }
        };
        edge(a, b, px(i), py(j), px(i + 1), py(j));
        edge(b, c, px(i + 1), py(j), px(i + 1), py(j + 1));
        edge(d, c, px(i), py(j + 1), px(i + 1), py(j + 1));
        edge(a, d, px(i), py(j), px(i), py(j + 1));
        if (pts.length >= 2) {
          ctx.moveTo(pts[0][0], pts[0][1]);
          ctx.lineTo(pts[1][0], pts[1][1]);
          if (pts.length === 4) {
            ctx.moveTo(pts[2][0], pts[2][1]);
            ctx.lineTo(pts[3][0], pts[3][1]);
          }
        }
      }
    }
    ctx.stroke();
  }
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
  const stats = computeStats(data.track);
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
    if (theme.contour) drawContours(ctx, W, H, theme.contour);
  }
  if ((opts.theme || 'topo') === 'photo') {
    const g = ctx.createLinearGradient(0, H * 0.35, 0, H);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(1, 'rgba(0,0,0,0.62)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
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
      ? { x: W * 0.075, y: H * 0.725, w: W * 0.85, h: H * 0.115 }
      : { x: W * 0.075, y: H * 0.80, w: W * 0.50, h: H * 0.125 };
    ctx.fillStyle = theme.sub;
    ctx.font = `bold 28px ${FONT}`;
    ctx.textAlign = 'left';
    ctx.fillText('標高プロファイル', pr.x, pr.y - 30);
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
