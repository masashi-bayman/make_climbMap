"""軌跡を整える。

GPSのログは、木の下や谷あいだと数十メートル単位で跳ねることがある。
休憩して立ち止まっている間も、その場で点が散らばって「歩いた」ことに
なってしまう。そのまま地図にすると線がギザギザになり、山頂付近は
もつれた毛糸玉のようになる。

ここでは4つのことをする。

1. 手で指定した時間帯を取り除く（道を間違えた寄り道を消す用）
2. 歩きではありえない速さで飛んでいる点を落とす
3. 同じ場所に留まっていた区間を、その場の1点にまとめる
4. 残ったギザギザをならす

3までは「明らかに間違っている記録」を直すもので、距離も正しくなる。
4のならしは見た目のための処理で、角を丸めるぶん距離が短く出る。
そのため距離や標高は「ならす前」の軌跡から計算する。
CleanResult が track（描画用）と measure_track（計算用）を
分けて返すのはそのため。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .stats import haversine_m

# ならしの強さ（移動平均の窓の広さ）。0はならさない。
SMOOTH_WINDOWS = {0: 0, 1: 3, 2: 5}
SMOOTH_LABELS = {0: "なし", 1: "軽く", 2: "しっかり"}


@dataclass
class CleanSettings:
    """軌跡を整える設定。"""

    enabled: bool = False
    # 歩きではありえない速さの点を落とす
    drop_jumps: bool = True
    max_speed_kmh: float = 8.0
    # 立ち止まっていた区間をまとめる
    merge_stops: bool = True
    stop_radius_m: float = 25.0
    stop_min_sec: float = 300.0
    # ギザギザをならす強さ（SMOOTH_WINDOWS のキー）
    smooth_level: int = 1
    # 手で消す時間帯。('YYYY-MM-DD HH:MM:SS', 同) の並び。
    cuts: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class CleanResult:
    """整えた結果。"""

    track: pd.DataFrame
    """地図に描くための軌跡（ならし済み）。"""

    measure_track: pd.DataFrame
    """距離・標高を計算するための軌跡（ならす前）。"""

    cut_points: int = 0
    """手で消した時間帯で取り除いた点の数。"""

    jump_points: int = 0
    """ありえない速さとして落とした点の数。"""

    stop_spans: int = 0
    """まとめた立ち止まり区間の数。"""

    stop_points: int = 0
    """立ち止まりをまとめて減った点の数。"""

    @property
    def removed(self) -> int:
        return self.cut_points + self.jump_points + self.stop_points

    def summary(self) -> str:
        """画面に出す短い説明。"""
        if self.removed == 0:
            return "取り除くところはありませんでした"
        parts = []
        if self.cut_points:
            parts.append(f"寄り道 {self.cut_points}点")
        if self.jump_points:
            parts.append(f"とび {self.jump_points}点")
        if self.stop_spans:
            parts.append(f"立ち止まり {self.stop_spans}か所")
        return "整えました（" + "、".join(parts) + "）"


def _times(df: pd.DataFrame) -> pd.Series | None:
    """時刻の列を取り出す。時刻を持たないGPXでは None。"""
    if "time_jst" not in df.columns:
        return None
    t = df["time_jst"]
    return t if t.notna().all() else None


def _seconds(t: pd.Series) -> np.ndarray:
    """先頭からの経過秒。

    astype("int64") は使わない。pandas の datetime は
    ナノ秒とは限らず（このGPXはマイクロ秒）、固定の係数で割ると
    単位を取り違える。引き算してから total_seconds() を使えば
    どの単位でも正しく秒になる。
    """
    return (t - t.iloc[0]).dt.total_seconds().to_numpy(dtype=float)


def cut_ranges(df: pd.DataFrame,
               ranges: list[tuple[str, str]]) -> pd.DataFrame:
    """指定した時間帯の点を取り除く。

    道を間違えた寄り道を消すために使う。どこが間違いだったかは
    本人にしか分からないので、自動では判断しない。
    """
    if not ranges:
        return df
    t = _times(df)
    if t is None:
        return df
    s = df["time_jst_str"]
    keep = np.ones(len(df), dtype=bool)
    for a, b in ranges:
        lo, hi = (a, b) if a <= b else (b, a)
        keep &= ~((s >= lo) & (s <= hi)).to_numpy()
    out = df[keep]
    # 全部消してしまうと描けなくなるので、その場合は元のまま返す
    if len(out) < 2:
        return df
    return out.reset_index(drop=True)


def drop_jumps(df: pd.DataFrame, max_speed_kmh: float = 8.0) -> pd.DataFrame:
    """歩きではありえない速さで飛んでいる点を落とす。

    速さは「直前に残した点」から測る。飛んだ点を基準にしないので、
    1点だけ大きく飛んだときに後続まで巻き込まれることがない。
    """
    t = _times(df)
    if t is None or len(df) < 3:
        return df
    lat = df["latitude"].to_numpy()
    lon = df["longitude"].to_numpy()
    sec = _seconds(t)

    keep = [0]
    for i in range(1, len(df)):
        j = keep[-1]
        dt = sec[i] - sec[j]
        if dt <= 0:
            # 時刻が進んでいない点は距離を測れないので残す
            keep.append(i)
            continue
        d = haversine_m(lat[j], lon[j], lat[i], lon[i])
        if d / dt * 3.6 > max_speed_kmh:
            continue
        keep.append(i)

    # 最後の点は、たとえ飛んでいてもゴールなので残す
    if keep[-1] != len(df) - 1:
        keep.append(len(df) - 1)
    if len(keep) < 2:
        return df
    return df.iloc[keep].reset_index(drop=True)


def merge_stops(df: pd.DataFrame, radius_m: float = 25.0,
                min_sec: float = 300.0) -> tuple[pd.DataFrame, int]:
    """同じ場所に留まっていた区間を、その場の1点にまとめる。

    入った時刻と出た時刻の2点を残すので、止まっていた時間はそのまま
    残る。アニメーションでも先端がその場に留まって見える。

    Returns:
        (まとめた軌跡, まとめた区間の数)
    """
    t = _times(df)
    if t is None or len(df) < 3:
        return df, 0
    lat = df["latitude"].to_numpy()
    lon = df["longitude"].to_numpy()
    sec = _seconds(t)

    rows: list[int] = []
    overrides: dict[int, tuple[float, float]] = {}
    spans = 0
    i = 0
    while i < len(df):
        j = i
        while (j + 1 < len(df)
               and haversine_m(lat[i], lon[i], lat[j + 1], lon[j + 1]) < radius_m):
            j += 1
        if j > i and (sec[j] - sec[i]) >= min_sec:
            # 留まっていた場所の代表点。中央値にすると、
            # 大きく外れた点に引きずられにくい。
            clat = float(np.median(lat[i:j + 1]))
            clon = float(np.median(lon[i:j + 1]))
            for idx in (i, j):
                overrides[idx] = (clat, clon)
                rows.append(idx)
            spans += 1
            i = j + 1
        else:
            rows.append(i)
            i += 1

    if spans == 0:
        return df, 0
    out = df.iloc[rows].reset_index(drop=True)
    new_lat = out["latitude"].to_numpy().copy()
    new_lon = out["longitude"].to_numpy().copy()
    for pos, idx in enumerate(rows):
        if idx in overrides:
            new_lat[pos], new_lon[pos] = overrides[idx]
    out["latitude"] = new_lat
    out["longitude"] = new_lon
    return out, spans


def smooth(df: pd.DataFrame, window: int) -> pd.DataFrame:
    """座標の移動平均でギザギザをならす。

    スタートとゴールの位置はずらさない（家や登山口の位置が
    動いてしまうため）。
    """
    if window < 3 or len(df) < window:
        return df
    out = df.copy()
    for col in ("latitude", "longitude"):
        v = pd.Series(df[col].to_numpy(dtype=float))
        s = v.rolling(window, center=True,
                      min_periods=1).mean().to_numpy(dtype=float).copy()
        s[0] = v.iloc[0]
        s[-1] = v.iloc[-1]
        out[col] = s
    return out


def clean(df: pd.DataFrame, settings: CleanSettings) -> CleanResult:
    """設定に従って軌跡を整える。

    順番は、手で消す → とびを落とす → 立ち止まりをまとめる → ならす。
    先に明らかな誤りを取り除いてからならすことで、飛んだ点に
    引っぱられたままならされるのを防ぐ。
    """
    if not settings.enabled:
        return CleanResult(track=df, measure_track=df)

    n0 = len(df)
    work = cut_ranges(df, settings.cuts)
    cut_points = n0 - len(work)

    n1 = len(work)
    if settings.drop_jumps:
        work = drop_jumps(work, settings.max_speed_kmh)
    jump_points = n1 - len(work)

    n2 = len(work)
    spans = 0
    if settings.merge_stops:
        work, spans = merge_stops(work, settings.stop_radius_m,
                                  settings.stop_min_sec)
    stop_points = n2 - len(work)

    # 距離と標高は、ならす前のここまでの軌跡から計算する。
    # ならしは角を丸めるので距離が実際より短く出てしまう。
    measure = work

    window = SMOOTH_WINDOWS.get(settings.smooth_level, 0)
    track = smooth(work, window) if window else work

    return CleanResult(track=track, measure_track=measure,
                       cut_points=cut_points, jump_points=jump_points,
                       stop_spans=spans, stop_points=stop_points)


def find_stops(df: pd.DataFrame, radius_m: float = 40.0,
               min_sec: float = 600.0) -> list[dict]:
    """長く留まっていた区間を探して一覧にする（画面に出す用）。"""
    t = _times(df)
    if t is None or len(df) < 3:
        return []
    lat = df["latitude"].to_numpy()
    lon = df["longitude"].to_numpy()
    sec = _seconds(t)

    found = []
    i = 0
    while i < len(df):
        j = i
        while (j + 1 < len(df)
               and haversine_m(lat[i], lon[i], lat[j + 1], lon[j + 1]) < radius_m):
            j += 1
        if j > i and (sec[j] - sec[i]) >= min_sec:
            found.append({
                "start": df["time_jst_str"].iloc[i],
                "end": df["time_jst_str"].iloc[j],
                "minutes": (sec[j] - sec[i]) / 60.0,
                "points": j - i + 1,
            })
            i = j + 1
        else:
            i += 1
    return found
