// GPXファイルの解析（climbmap/gpx.py の移植）
//
// 軌跡（トラックポイント）と地名ウェイポイントを読み込み、
// 各スポットへの到着時刻（JST）を軌跡から推定する。
//
// ヤマレコで地名を付与したGPXは、地名が <wpt> タグ、または
// トラックポイントの name として入っているため、両方を拾う。

// 日本標準時は UTC+9 固定（1951年以降サマータイムは無い）。
// Python版は pytz の Asia/Tokyo を使っているが、山行の日付では同じ結果になる。
export const JST_OFFSET_MS = 9 * 60 * 60 * 1000;

// 座標がこの距離（度）未満のスポットは同一とみなす（往復時の重複除去）
export const DUPLICATE_THRESHOLD_DEG = 0.0001;

/** 地名スポット（GPX上のウェイポイント） */
export class Waypoint {
  constructor({ name, lat, lon, arrivalTime = '' }) {
    this.name = name;
    this.lat = lat;   // GPX上の実際の座標（到着時刻の算出に使用済み）
    this.lon = lon;
    this.arrivalTime = arrivalTime;   // 'YYYY-MM-DD HH:MM:SS' (JST)
    // 地図への表示と時刻テキストへの掲載は別々に切り替えられる。
    // 同じ場所を2度通った場合に、マーカーは1つだけにして
    // 通過時刻は両方残す、といった使い方ができる。
    this.showOnMap = true;
    this.showInText = true;
    // マーカーをドラッグで動かしたときの表示用座標（回転前の座標系）。
    // nullなら実際の座標に描画する。
    this.movedLat = null;
    this.movedLon = null;
  }

  get plotLat() { return this.movedLat === null ? this.lat : this.movedLat; }

  get plotLon() { return this.movedLon === null ? this.lon : this.movedLon; }

  get isMoved() { return this.movedLat !== null || this.movedLon !== null; }

  resetPosition() {
    this.movedLat = null;
    this.movedLon = null;
  }
}

/** スポット名から [かな] などの角括弧部分を除去する */
export function cleanSpotName(name) {
  return name.replace(/\s*\[.*?\]/g, '').trim();
}

/** エポックミリ秒を 'YYYY-MM-DD HH:MM:SS'（JST）にする */
export function formatJst(epochMs) {
  if (epochMs === null || epochMs === undefined || Number.isNaN(epochMs)) return '';
  const d = new Date(epochMs + JST_OFFSET_MS);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} `
       + `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}`;
}

/** 座標が近いスポットは最初の一つだけ残す（往復ルートで行きのみ採用） */
function mergeDuplicatesFirst(waypoints, threshold = DUPLICATE_THRESHOLD_DEG) {
  const uniq = [];
  for (const wp of waypoints) {
    const isDup = uniq.some((u) => Math.hypot(wp.lat - u.lat, wp.lon - u.lon) < threshold);
    if (!isDup) uniq.push(wp);
  }
  return uniq;
}

/** 子要素のテキストを取り出す（名前空間に依存しない） */
function childText(el, tag) {
  for (const child of el.children) {
    if (child.localName === tag) return child.textContent.trim();
  }
  return null;
}

/**
 * GPXのテキストを解析して軌跡とウェイポイント（到着時刻付き）を返す。
 *
 * @param {string} xmlText GPXファイルの中身
 * @returns {{track: object, waypoints: Waypoint[], title: string}}
 * @throws {Error} 軌跡ポイントが1つも含まれない場合
 */
export function parseGpx(xmlText) {
  const doc = new DOMParser().parseFromString(xmlText, 'application/xml');
  if (doc.getElementsByTagName('parsererror').length > 0) {
    throw new Error('GPXファイルを読み取れませんでした（XMLとして壊れています）');
  }

  // 軌跡
  const lat = [];
  const lon = [];
  const ele = [];
  const timeMs = [];
  const trkpts = doc.getElementsByTagNameNS('*', 'trkpt');
  const trackNames = [];

  for (const pt of trkpts) {
    lat.push(parseFloat(pt.getAttribute('lat')));
    lon.push(parseFloat(pt.getAttribute('lon')));
    const e = childText(pt, 'ele');
    ele.push(e === null ? null : parseFloat(e));
    const t = childText(pt, 'time');
    timeMs.push(t === null ? null : Date.parse(t));
    const n = childText(pt, 'name');
    if (n) {
      trackNames.push({
        name: cleanSpotName(n),
        lat: parseFloat(pt.getAttribute('lat')),
        lon: parseFloat(pt.getAttribute('lon')),
      });
    }
  }

  if (lat.length === 0) {
    throw new Error('GPXに軌跡ポイントが含まれていません');
  }

  const hasTime = timeMs.some((v) => v !== null && !Number.isNaN(v));
  const timeJstStr = timeMs.map((v) => (hasTime ? formatJst(v) : ''));

  const track = { lat, lon, ele, timeMs, timeJstStr, hasTime };

  // ウェイポイントを集める
  const waypoints = [];

  // <wpt> タグ（ヤマレコの地名付与はここに入る）
  for (const wpt of doc.getElementsByTagNameNS('*', 'wpt')) {
    const n = childText(wpt, 'name');
    if (n) {
      waypoints.push(new Waypoint({
        name: cleanSpotName(n),
        lat: parseFloat(wpt.getAttribute('lat')),
        lon: parseFloat(wpt.getAttribute('lon')),
      }));
    }
  }

  // トラックポイント内の name
  for (const t of trackNames) {
    waypoints.push(new Waypoint(t));
  }

  const uniq = mergeDuplicatesFirst(waypoints);

  // 各スポットの到着時刻 = 軌跡上で最も近いポイントの時刻
  for (const wp of uniq) {
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < lat.length; i += 1) {
      // Python版と同じユークリッド距離。最小が同値なら先に出た方を採る
      const d = Math.hypot(lat[i] - wp.lat, lon[i] - wp.lon);
      if (d < bestDist) {
        bestDist = d;
        best = i;
      }
    }
    wp.arrivalTime = timeJstStr[best];
  }

  // 山行タイトル: メタデータ名 → トラック名 の順で拾う
  let title = '';
  const metadata = doc.getElementsByTagNameNS('*', 'metadata')[0];
  if (metadata) title = childText(metadata, 'name') || '';
  if (!title) {
    const trk = doc.getElementsByTagNameNS('*', 'trk')[0];
    if (trk) title = childText(trk, 'name') || '';
  }

  return { track, waypoints: uniq, title };
}

/**
 * スポット到着時刻の一覧テキスト（動画説明欄などへのコピペ用）。
 * 時刻テキストへの掲載を外したスポットは含めない。
 */
export function formatWaypointTimes(waypoints) {
  const lines = [];
  let n = 0;
  for (const wp of waypoints) {
    if (!wp.showInText) continue;
    n += 1;
    const timeStr = wp.arrivalTime ? wp.arrivalTime.slice(-8) : '--:--:--';
    lines.push(`${n}. ${wp.name}：${timeStr}`);
  }
  return lines.join('\n');
}
