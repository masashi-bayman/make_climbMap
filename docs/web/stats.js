// 山行の統計（距離・累積標高・行動時間など）。climbmap/stats.py の移植。
//
// ポスター版の統計バーと標高プロファイルで使う。GPXの標高は細かく
// 上下に振れるため、累積標高は平滑化＋しきい値で数える。そのまま差分を
// 足すと実際よりかなり大きく出てしまう。

const EARTH_R_M = 6371000.0;

/** 2点間の距離（m） */
export function haversineM(lat1, lon1, lat2, lon2) {
  const rad = Math.PI / 180;
  const p1 = lat1 * rad;
  const p2 = lat2 * rad;
  const dp = (lat2 - lat1) * rad;
  const dl = (lon2 - lon1) * rad;
  const a = Math.sin(dp / 2) ** 2
    + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * EARTH_R_M * Math.asin(Math.sqrt(a));
}

/** 軌跡各点の累計距離（m） */
export function cumulativeDistanceM(lat, lon) {
  const out = new Array(lat.length).fill(0);
  for (let i = 1; i < lat.length; i += 1) {
    out[i] = out[i - 1] + haversineM(lat[i - 1], lon[i - 1], lat[i], lon[i]);
  }
  return out;
}

/** 移動平均。端は端の値で埋める（Python版の mode="edge" と同じ）。 */
function smooth(values, window) {
  if (window <= 1 || values.length < 3) return values.slice();
  let w = Math.min(window, values.length % 2 === 1
    ? values.length : values.length - 1);
  if (w < 3) return values.slice();
  if (w % 2 === 0) w -= 1;
  const half = Math.floor(w / 2);
  const out = new Array(values.length);
  for (let i = 0; i < values.length; i += 1) {
    let sum = 0;
    for (let k = -half; k <= half; k += 1) {
      const j = Math.min(Math.max(i + k, 0), values.length - 1);
      sum += values[j];
    }
    out[i] = sum / w;
  }
  return out;
}

/**
 * 累積の上り／下り（m）。しきい値未満の振れは数えない。
 * 基準点から thresholdM 以上動いたときだけ、その分を数えて基準を移す。
 * GPS標高の細かいノイズで水増しされるのを防ぐ定番の数え方。
 */
export function ascentDescentM(elevation, thresholdM = 3.0) {
  const elev0 = elevation.filter((v) => v !== null && v !== undefined
    && !Number.isNaN(v));
  if (elev0.length < 2) return [null, null];
  const elev = smooth(elev0, 5);
  let ascent = 0;
  let descent = 0;
  let base = elev[0];
  for (let i = 1; i < elev.length; i += 1) {
    const diff = elev[i] - base;
    if (diff >= thresholdM) {
      ascent += diff;
      base = elev[i];
    } else if (diff <= -thresholdM) {
      descent += -diff;
      base = elev[i];
    }
  }
  return [ascent, descent];
}

/** 欠けている標高を前後の値で埋める（Python の interpolate 相当） */
function fillGaps(values) {
  const out = values.slice();
  const known = [];
  out.forEach((v, i) => {
    if (v !== null && v !== undefined && !Number.isNaN(v)) known.push(i);
  });
  if (known.length === 0) return out.map(() => 0);
  for (let i = 0; i < out.length; i += 1) {
    if (out[i] !== null && out[i] !== undefined && !Number.isNaN(out[i])) continue;
    // 前後の分かっている点から線形に補う。端は最寄りの値で埋める。
    let prev = null;
    let next = null;
    for (const k of known) {
      if (k < i) prev = k;
      else { next = k; break; }
    }
    if (prev === null) out[i] = out[next];
    else if (next === null) out[i] = out[prev];
    else {
      const t = (i - prev) / (next - prev);
      out[i] = out[prev] + (out[next] - out[prev]) * t;
    }
  }
  return out;
}

/** parseGpx の track から統計を計算する */
export function computeStats(track) {
  const cum = cumulativeDistanceM(track.lat, track.lon);
  const distanceM = cum.length ? cum[cum.length - 1] : 0;

  const hasEle = track.ele.some((e) => e !== null && e !== undefined
    && !Number.isNaN(e));

  let ascentM = null;
  let descentM = null;
  let maxEleM = null;
  let minEleM = null;
  let profileEle = [];
  if (hasEle) {
    const elev = fillGaps(track.ele);
    [ascentM, descentM] = ascentDescentM(elev);
    maxEleM = Math.max(...elev);
    minEleM = Math.min(...elev);
    profileEle = smooth(elev, 5);
  }

  let durationSec = null;
  const times = track.timeMs.filter((v) => v !== null && !Number.isNaN(v));
  if (times.length >= 2) {
    const d = (times[times.length - 1] - times[0]) / 1000;
    durationSec = d < 0 ? null : d;
  }

  return {
    distanceM,
    ascentM,
    descentM,
    durationSec,
    maxEleM,
    minEleM,
    profileDistM: hasEle ? cum : [],
    profileEle,
    cumulativeM: cum,
  };
}

export function formatDistance(m) {
  if (m < 1000) return `${Math.round(m)} m`;
  return `${(m / 1000).toFixed(1)} km`;
}

export function formatDuration(sec) {
  if (sec === null || sec === undefined) return '--:--';
  const totalMin = Math.round(sec / 60);
  const mm = String(totalMin % 60).padStart(2, '0');
  return `${Math.floor(totalMin / 60)}:${mm}`;
}
