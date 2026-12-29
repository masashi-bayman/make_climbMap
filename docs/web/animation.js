// 軌跡が時間に沿って描かれていくアニメーション。climbmap/animation.py の移植。
//
// 静止画と同じレイアウトをそのまま使うので、回転・表示範囲・ラベル位置を
// 画面で整えた結果がそっくり反映される。
//
// 軌跡は「点の数」ではなく「時刻」で進める。休憩して動いていない間は
// 先端の印もその場に留まり、実際の行動がそのまま出る。

import { drawMap, outputSize } from './render.js';

export const DEFAULT_ANIM = {
  durationSec: 12,   // 描き進むのにかける長さ
  fps: 30,
  holdSec: 2,        // 描き終わったあと、完成形を見せる長さ
  showClock: true,
  showHead: true,
};

/** 各軌跡点の「開始からの経過秒」。時刻が無いGPXでは等間隔に進める。 */
export function progressSeconds(track) {
  const n = track.lat.length;
  const ok = track.timeMs.every((v) => v !== null && !Number.isNaN(v));
  if (track.hasTime && ok && n > 1) {
    const t0 = track.timeMs[0];
    const out = new Array(n);
    let prev = 0;
    for (let i = 0; i < n; i += 1) {
      // 時刻が巻き戻っている場合に備えて単調増加にそろえる
      prev = Math.max(prev, (track.timeMs[i] - t0) / 1000);
      out[i] = prev;
    }
    if (out[n - 1] > 0) return out;
  }
  return Array.from({ length: n }, (_, i) => (n > 1 ? i / (n - 1) : 0));
}

/** 各スポットが現れる時刻（開始からの経過秒） */
export function arrivalSeconds(data, elapsed) {
  const { track } = data;
  const hasTime = track.hasTime && track.timeMs[0] !== null;
  return data.waypoints.map((wp) => {
    if (hasTime && wp.arrivalTime) {
      // 'YYYY-MM-DD HH:MM:SS' は JST。GPXの時刻と同じ基準にそろえる。
      const ms = Date.parse(`${wp.arrivalTime.replace(' ', 'T')}+09:00`);
      if (!Number.isNaN(ms)) return (ms - track.timeMs[0]) / 1000;
    }
    // 時刻が無いときは、軌跡上で最も近い点の位置で代用する
    let best = 0;
    let bestD = Infinity;
    for (let i = 0; i < track.lat.length; i += 1) {
      const d = (track.lat[i] - wp.lat) ** 2 + (track.lon[i] - wp.lon) ** 2;
      if (d < bestD) { bestD = d; best = i; }
    }
    return elapsed[best];
  });
}

export class TrackAnimation {
  /**
   * @param {object} data parseGpx の結果
   * @param {object} layout computeLayout の結果（静止画と同じもの）
   * @param {object} anim DEFAULT_ANIM の上書き
   */
  constructor(data, layout, anim = {}) {
    this.data = data;
    this.layout = layout;
    this.anim = { ...DEFAULT_ANIM, ...anim };
    this.elapsed = progressSeconds(data.track);
    this.totalSec = this.elapsed[this.elapsed.length - 1] || 1;
    this.arrivals = arrivalSeconds(data, this.elapsed);
    this.size = outputSize(layout);
  }

  get drawFrames() {
    return Math.max(2, Math.round(this.anim.durationSec * this.anim.fps));
  }

  get holdFrames() {
    return Math.max(0, Math.round(this.anim.holdSec * this.anim.fps));
  }

  get totalFrames() {
    return this.drawFrames + this.holdFrames;
  }

  /** このフレームで「何秒目まで」描くか */
  secondsAt(frame) {
    if (frame >= this.drawFrames - 1) return this.totalSec;
    return (this.totalSec * frame) / (this.drawFrames - 1);
  }

  /** そのフレームの描画内容を組み立てる */
  frameState(frame) {
    const sec = this.secondsAt(frame);
    const { xs, ys } = this.layout;

    // 軌跡を「経過秒」で切る。最後の一区間は点と点の間を比例配分して、
    // 先端がカクつかずに進むようにする。
    let n = 0;
    while (n < this.elapsed.length && this.elapsed[n] <= sec) n += 1;
    n = Math.max(1, Math.min(n, xs.length));

    const px = xs.slice(0, n);
    const py = ys.slice(0, n);
    let headX = px[px.length - 1];
    let headY = py[py.length - 1];

    if (n > 0 && n < xs.length) {
      const t0 = this.elapsed[n - 1];
      const t1 = this.elapsed[n];
      if (t1 > t0) {
        const r = (sec - t0) / (t1 - t0);
        headX = xs[n - 1] + (xs[n] - xs[n - 1]) * r;
        headY = ys[n - 1] + (ys[n] - ys[n - 1]) * r;
        px.push(headX);
        py.push(headY);
      }
    }

    const visible = new Set();
    this.arrivals.forEach((a, i) => { if (a <= sec) visible.add(i); });

    const done = sec >= this.totalSec;
    return {
      xs: px,
      ys: py,
      visible,
      head: this.anim.showHead && !done ? [headX, headY] : null,
      clock: this.anim.showClock ? this.clockText(sec) : null,
    };
  }

  clockText(sec) {
    const { track } = this.data;
    if (track.hasTime && track.timeMs[0] !== null) {
      // JSTで表示する（GPXの時刻はUTC基準で入っている）
      const d = new Date(track.timeMs[0] + sec * 1000 + 9 * 3600 * 1000);
      const hh = String(d.getUTCHours()).padStart(2, '0');
      const mm = String(d.getUTCMinutes()).padStart(2, '0');
      return `${hh}:${mm}`;
    }
    return `${Math.round((sec / this.totalSec) * 100)}%`;
  }

  /** 1フレームを canvas に描く */
  drawFrame(ctx, frame, background = 'none') {
    drawMap(ctx, this.layout, { background, anim: this.frameState(frame) });
  }
}

/**
 * アニメーションを動画（WebM）として書き出す。
 *
 * ブラウザだけで作れる代わりに、背景は透過にできない（MediaRecorder が
 * 透過を保てないため）。透過のまま欲しい場合はデスクトップ版を使う。
 *
 * @returns {Promise<Blob>}
 */
export function recordWebm(animation, { background = 'dark', onProgress } = {}) {
  return new Promise((resolve, reject) => {
    if (typeof MediaRecorder === 'undefined') {
      reject(new Error('このブラウザは動画の書き出しに対応していません'));
      return;
    }
    const { w, h } = animation.size;
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');

    const mime = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm']
      .find((m) => MediaRecorder.isTypeSupported(m));
    if (!mime) {
      reject(new Error('このブラウザは WebM の書き出しに対応していません'));
      return;
    }

    const stream = canvas.captureStream(0);
    const track = stream.getVideoTracks()[0];
    const rec = new MediaRecorder(stream, { mimeType: mime,
      videoBitsPerSecond: 8_000_000 });
    const chunks = [];
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onerror = (e) => reject(e.error || new Error('書き出しに失敗しました'));
    rec.onstop = () => resolve(new Blob(chunks, { type: 'video/webm' }));
    rec.start();

    // captureStream(0) は requestFrame で1枚ずつ送る方式。
    // 実時間で待たずに済むので、長い動画でも早く書き出せる。
    const total = animation.totalFrames;
    let i = 0;
    const step = () => {
      if (i >= total) {
        track.stop();
        rec.stop();
        return;
      }
      animation.drawFrame(ctx, i, background);
      if (track.requestFrame) track.requestFrame();
      i += 1;
      if (onProgress) onProgress(i, total);
      // 画面を固めないように、1枚ずつ間を空ける
      setTimeout(step, 0);
    };
    step();
  });
}
