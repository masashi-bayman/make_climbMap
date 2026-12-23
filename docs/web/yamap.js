// YAMAPのチェックポイント一覧からウェイポイントを作る（climbmap/yamap.py の移植）
//
// YAMAPの活動日記にあるチェックポイント（コースタイム）欄をコピーして
// 貼り付けたテキストを解析し、各スポットの通過時刻を取り出す。
// その時刻でGPXの軌跡を検索して座標を決めるため、
// ヤマレコで地名を付与しなくても地名入りの地図が作れる。
//
// 貼り付けテキストの例:
//
//     11:47
//     28
//     12:15
//     23
//     滝
//     落ヶ滝
//     ›
//
// `›` がスポットの区切り。1ブロックの中身は
// 「時刻（到着）／時刻（出発）／数値／カテゴリ／スポット名」の並びで、
// 数値や出発時刻は無い場合もある。

import { JST_OFFSET_MS, Waypoint, formatJst } from './gpx.js';

const TIME_RE = /^(\d{1,2}):(\d{2})$/;
const NUM_RE = /^[\d.,]+$/;
// スポット名の後ろに付くリンク矢印（ブロックの区切り）
const ARROW_CHARS = new Set(['›', '〉', '>', '＞', '»', '→']);

// 軌跡の時刻とこれ以上離れている場合は警告する（分）
export const DEFAULT_MAX_GAP_MINUTES = 30;

const DAY_MS = 24 * 60 * 60 * 1000;

/** 貼り付けテキストから読み取ったチェックポイント */
export class Checkpoint {
  constructor({ name, time = '', category = '' }) {
    this.name = name;
    this.time = time;        // "HH:MM"（読み取れなければ空）
    this.category = category; // 山頂 / 滝 / 登山口 など
  }
}

/** テキストを矢印で区切ってブロックに分ける */
function splitBlocks(text) {
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter((l) => l !== '');

  const blocks = [];
  let current = [];
  for (const line of lines) {
    if (ARROW_CHARS.has(line)) {
      blocks.push(current);
      current = [];
    } else {
      current.push(line);
    }
  }
  if (current.length > 0) blocks.push(current);
  return blocks;
}

function normalizeTime(text) {
  const m = TIME_RE.exec(text);
  const hour = parseInt(m[1], 10);
  const minute = parseInt(m[2], 10);
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
}

/** 貼り付けテキストからチェックポイントの一覧を取り出す */
export function parseCheckpoints(text) {
  const checkpoints = [];

  for (const block of splitBlocks(text)) {
    let times = [];        // [行番号, "HH:MM"]
    const numPositions = [];
    const texts = [];

    block.forEach((line, i) => {
      if (TIME_RE.test(line)) {
        times.push([i, normalizeTime(line)]);
      } else if (NUM_RE.test(line)) {
        numPositions.push(i);
      } else {
        texts.push(line);
      }
    });

    // 名前が無いブロック（山行の開始・終了時刻など）は読み飛ばす
    if (texts.length === 0) continue;

    // 2つの時刻の間に数値（所要時間）が挟まる場合、
    // 前の時刻は「ひとつ前の地点を出発した時刻」なので取り除く
    if (times.length >= 2) {
      const [i0] = times[0];
      const [i1] = times[1];
      if (numPositions.some((pos) => i0 < pos && pos < i1)) {
        times = times.slice(1);
      }
    }

    checkpoints.push(new Checkpoint({
      name: texts[texts.length - 1],                  // 最後のテキストがスポット名
      time: times.length > 0 ? times[0][1] : '',      // 残った先頭が到着時刻
      category: texts.length >= 2 ? texts[texts.length - 2] : '',
    }));
  }

  return checkpoints;
}

/** Pythonの書式 `f"{x:.0f}"` に合わせた丸め（偶数丸め） */
function formatMinutes(x) {
  const floor = Math.floor(x);
  const diff = x - floor;
  let n;
  if (diff > 0.5) n = floor + 1;
  else if (diff < 0.5) n = floor;
  else n = floor % 2 === 0 ? floor : floor + 1;   // ちょうど0.5は偶数側へ
  return String(n);
}

/**
 * チェックポイントの時刻でGPXの軌跡を検索し、ウェイポイントを作る。
 *
 * @param {{track: object}} data 解析済みGPXデータ（時刻付きの軌跡が必要）
 * @param {Checkpoint[]} checkpoints 貼り付けテキストから読み取ったチェックポイント
 * @param {number} maxGapMinutes 軌跡の時刻とこれ以上離れていたら警告する分数
 * @returns {{waypoints: Waypoint[], warnings: string[]}}
 * @throws {Error} 軌跡に時刻が入っていない場合
 */
export function buildWaypoints(data, checkpoints, maxGapMinutes = DEFAULT_MAX_GAP_MINUTES) {
  const { track } = data;
  if (!track.hasTime) {
    throw new Error('GPXの軌跡に時刻が入っていないため、時刻からスポットを作成できません');
  }

  // 基準日は軌跡の最初の点の日付（JST）
  const firstMs = track.timeMs.find((v) => v !== null && !Number.isNaN(v));
  const baseJst = new Date(firstMs + JST_OFFSET_MS);
  const baseY = baseJst.getUTCFullYear();
  const baseM = baseJst.getUTCMonth();
  const baseD = baseJst.getUTCDate();

  const waypoints = [];
  const warnings = [];
  let previous = null;

  for (const cp of checkpoints) {
    if (!cp.time) {
      warnings.push(`「${cp.name}」は時刻が読み取れなかったため作成しません`);
      continue;
    }

    const [hour, minute] = cp.time.split(':').map((v) => parseInt(v, 10));
    // JSTの壁時計時刻をエポックに直す（UTC+9固定）
    let moment = Date.UTC(baseY, baseM, baseD, hour, minute) - JST_OFFSET_MS;
    // 前のスポットより前の時刻になる場合は日をまたいだとみなす（泊まりの山行）
    while (previous !== null && moment < previous) {
      moment += DAY_MS;
    }
    previous = moment;

    let idx = 0;
    let bestGap = Infinity;
    for (let i = 0; i < track.timeMs.length; i += 1) {
      const t = track.timeMs[i];
      if (t === null || Number.isNaN(t)) continue;
      const gap = Math.abs(t - moment);
      if (gap < bestGap) {
        bestGap = gap;
        idx = i;
      }
    }

    const gapMinutes = bestGap / 60000;
    if (gapMinutes > maxGapMinutes) {
      warnings.push(
        `「${cp.name}」(${cp.time}) は軌跡の時刻から${formatMinutes(gapMinutes)}分離れています`,
      );
    }

    waypoints.push(new Waypoint({
      name: cp.name,
      lat: track.lat[idx],
      lon: track.lon[idx],
      arrivalTime: formatJst(moment),
    }));
  }

  return { waypoints, warnings };
}
