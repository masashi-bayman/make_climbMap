// 座標回転ユーティリティ（climbmap/geometry.py の移植）

/**
 * 点列を指定角度（度・反時計回り）で回転する。
 *
 * @param {number[]} xs 座標X
 * @param {number[]} ys 座標Y
 * @param {number} angleDeg 回転角（度、反時計回り）
 * @param {[number, number]|null} center 回転中心。nullなら点列のバウンディングボックス中心
 * @returns {{xs: number[], ys: number[], center: [number, number]}}
 */
export function rotatePoints(xs, ys, angleDeg, center = null) {
  let cx;
  let cy;
  if (center === null) {
    cx = (Math.max(...xs) + Math.min(...xs)) / 2;
    cy = (Math.max(...ys) + Math.min(...ys)) / 2;
  } else {
    [cx, cy] = center;
  }

  const rad = (angleDeg * Math.PI) / 180;
  const cos = Math.cos(rad);
  const sin = Math.sin(rad);

  const xs2 = new Array(xs.length);
  const ys2 = new Array(ys.length);
  for (let i = 0; i < xs.length; i += 1) {
    const dx = xs[i] - cx;
    const dy = ys[i] - cy;
    xs2[i] = dx * cos - dy * sin + cx;
    ys2[i] = dx * sin + dy * cos + cy;
  }
  return { xs: xs2, ys: ys2, center: [cx, cy] };
}
