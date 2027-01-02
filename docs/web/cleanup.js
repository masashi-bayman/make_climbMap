// 軌跡を整える（climbmap/cleanup.py の移植）
//
// GPSのログは、木の下や谷あいだと数十メートル単位で跳ねることがある。
// 休憩して立ち止まっている間も、その場で点が散らばって「歩いた」ことに
// なってしまう。そのまま地図にすると線がギザギザになり、山頂付近は
// もつれた毛糸玉のようになる。
//
// 3番までは「明らかに間違っている記録」を直すもので、距離も正しくなる。
// 4のならしは見た目のための処理で、角を丸めるぶん距離が短く出る。
// そのため距離や標高は「ならす前」の軌跡 (measureTrack) から計算する。

import { haversineM } from './stats.js';

// ならしの強さ（移動平均の窓の広さ）。0はならさない。
export const SMOOTH_WINDOWS = { 0: 0, 1: 3, 2: 5 };

export function defaultCleanSettings() {
  return {
    enabled: false,
    dropJumps: true,
    maxSpeedKmh: 8.0,
    mergeStops: true,
    stopRadiusM: 25.0,
    stopMinSec: 300.0,
    smoothLevel: 1,
    cuts: [],          // [[開始, 終了], ...]（'YYYY-MM-DD HH:MM:SS'）
  };
}

/** 添字の配列だけを抜き出した軌跡を作る */
function pick(track, idx) {
  const out = {
    lat: new Array(idx.length),
    lon: new Array(idx.length),
    ele: new Array(idx.length),
    timeMs: new Array(idx.length),
    timeJstStr: new Array(idx.length),
    hasTime: track.hasTime,
  };
  for (let k = 0; k < idx.length; k += 1) {
    const i = idx[k];
    out.lat[k] = track.lat[i];
    out.lon[k] = track.lon[i];
    out.ele[k] = track.ele[i];
    out.timeMs[k] = track.timeMs[i];
    out.timeJstStr[k] = track.timeJstStr[i];
  }
  return out;
}

/**
 * 指定した時間帯の点を取り除く。
 * 道を間違えた寄り道を消すために使う。どこが間違いだったかは
 * 本人にしか分からないので、自動では判断しない。
 */
export function cutRanges(track, ranges) {
  if (!ranges || ranges.length === 0 || !track.hasTime) return track;
  const keep = [];
  for (let i = 0; i < track.lat.length; i += 1) {
    const s = track.timeJstStr[i];
    let drop = false;
    for (const [a, b] of ranges) {
      const lo = a <= b ? a : b;
      const hi = a <= b ? b : a;
      if (s >= lo && s <= hi) { drop = true; break; }
    }
    if (!drop) keep.push(i);
  }
  // 全部消してしまうと描けなくなるので、その場合は元のまま返す
  if (keep.length < 2) return track;
  return pick(track, keep);
}

/**
 * 歩きではありえない速さで飛んでいる点を落とす。
 * 速さは「直前に残した点」から測る。飛んだ点を基準にしないので、
 * 1点だけ大きく飛んだときに後続まで巻き込まれることがない。
 */
export function dropJumps(track, maxSpeedKmh = 8.0) {
  const n = track.lat.length;
  if (!track.hasTime || n < 3) return track;
  const keep = [0];
  for (let i = 1; i < n; i += 1) {
    const j = keep[keep.length - 1];
    const dt = (track.timeMs[i] - track.timeMs[j]) / 1000;
    if (!(dt > 0)) {
      // 時刻が進んでいない点は距離を測れないので残す
      keep.push(i);
      continue;
    }
    const d = haversineM(track.lat[j], track.lon[j], track.lat[i], track.lon[i]);
    if ((d / dt) * 3.6 > maxSpeedKmh) continue;
    keep.push(i);
  }
  // 最後の点は、たとえ飛んでいてもゴールなので残す
  if (keep[keep.length - 1] !== n - 1) keep.push(n - 1);
  if (keep.length < 2) return track;
  return pick(track, keep);
}

function median(values) {
  const s = [...values].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

/**
 * 同じ場所に留まっていた区間を、その場の1点にまとめる。
 * 入った時刻と出た時刻の2点を残すので、止まっていた時間はそのまま残る。
 * @returns {{track: object, spans: number}}
 */
export function mergeStops(track, radiusM = 25.0, minSec = 300.0) {
  const n = track.lat.length;
  if (!track.hasTime || n < 3) return { track, spans: 0 };
  const rows = [];
  const overrides = new Map();
  let spans = 0;
  let i = 0;
  while (i < n) {
    let j = i;
    while (j + 1 < n
      && haversineM(track.lat[i], track.lon[i],
        track.lat[j + 1], track.lon[j + 1]) < radiusM) {
      j += 1;
    }
    if (j > i && (track.timeMs[j] - track.timeMs[i]) / 1000 >= minSec) {
      // 留まっていた場所の代表点。中央値にすると、
      // 大きく外れた点に引きずられにくい。
      const cLat = median(track.lat.slice(i, j + 1));
      const cLon = median(track.lon.slice(i, j + 1));
      for (const idx of [i, j]) {
        overrides.set(rows.length, [cLat, cLon]);
        rows.push(idx);
      }
      spans += 1;
      i = j + 1;
    } else {
      rows.push(i);
      i += 1;
    }
  }
  if (spans === 0) return { track, spans: 0 };
  const out = pick(track, rows);
  overrides.forEach(([la, lo], pos) => {
    out.lat[pos] = la;
    out.lon[pos] = lo;
  });
  return { track: out, spans };
}

/**
 * 座標の移動平均でギザギザをならす。
 * スタートとゴールの位置はずらさない（登山口の位置が動いてしまうため）。
 */
export function smooth(track, window) {
  const n = track.lat.length;
  if (window < 3 || n < window) return track;
  const half = Math.floor(window / 2);
  const out = pick(track, [...Array(n).keys()]);
  for (const key of ['lat', 'lon']) {
    const src = track[key];
    for (let i = 0; i < n; i += 1) {
      const a = Math.max(0, i - half);
      const b = Math.min(n - 1, i + half);
      let sum = 0;
      for (let k = a; k <= b; k += 1) sum += src[k];
      out[key][i] = sum / (b - a + 1);
    }
    out[key][0] = src[0];
    out[key][n - 1] = src[n - 1];
  }
  return out;
}

/**
 * 設定に従って軌跡を整える。
 * 順番は、手で消す → とびを落とす → 立ち止まりをまとめる → ならす。
 * @returns {{track, measureTrack, cutPoints, jumpPoints, stopSpans, stopPoints}}
 */
export function clean(track, settings) {
  if (!settings.enabled) {
    return {
      track, measureTrack: track, cutPoints: 0, jumpPoints: 0,
      stopSpans: 0, stopPoints: 0,
    };
  }
  const n0 = track.lat.length;
  let work = cutRanges(track, settings.cuts);
  const cutPoints = n0 - work.lat.length;

  const n1 = work.lat.length;
  if (settings.dropJumps) work = dropJumps(work, settings.maxSpeedKmh);
  const jumpPoints = n1 - work.lat.length;

  const n2 = work.lat.length;
  let spans = 0;
  if (settings.mergeStops) {
    const r = mergeStops(work, settings.stopRadiusM, settings.stopMinSec);
    work = r.track;
    spans = r.spans;
  }
  const stopPoints = n2 - work.lat.length;

  // 距離と標高は、ならす前のここまでの軌跡から計算する。
  // ならしは角を丸めるので距離が実際より短く出てしまう。
  const measureTrack = work;
  const win = SMOOTH_WINDOWS[settings.smoothLevel] || 0;
  const out = win ? smooth(work, win) : work;

  return {
    track: out, measureTrack, cutPoints, jumpPoints, stopSpans: spans, stopPoints,
  };
}

/** 画面に出す短い説明 */
export function cleanSummary(r) {
  if (r.cutPoints + r.jumpPoints + r.stopPoints === 0) {
    return '取り除くところはありませんでした';
  }
  const parts = [];
  if (r.cutPoints) parts.push(`寄り道 ${r.cutPoints}点`);
  if (r.jumpPoints) parts.push(`とび ${r.jumpPoints}点`);
  if (r.stopSpans) parts.push(`立ち止まり ${r.stopSpans}か所`);
  return `整えました（${parts.join('、')}）`;
}
