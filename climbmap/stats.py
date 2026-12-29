"""山行の統計（距離・累積標高・行動時間など）の計算。

ポスター版の統計バーと標高プロファイルで使う。GPXの標高は細かく
上下に振れるため、累積標高は平滑化＋ヒステリシス（しきい値）で数える。
そのまま差分を足すと実際よりかなり大きく出てしまう。
"""

import math
from dataclasses import dataclass

import numpy as np

EARTH_R_M = 6_371_000.0


@dataclass
class TrackStats:
    distance_m: float
    ascent_m: float | None      # 標高が無いGPXでは None
    descent_m: float | None
    duration_sec: float | None  # 時刻が無いGPXでは None
    max_elevation_m: float | None
    min_elevation_m: float | None
    # 標高プロファイル用（距離m, 標高m）。標高が無ければ空。
    profile_dist_m: np.ndarray
    profile_elev_m: np.ndarray
    # 軌跡各点の累計距離（m）
    cumulative_m: np.ndarray


def haversine_m(lat1, lon1, lat2, lon2):
    """2点間の距離（m）。配列でも使える。"""
    p1 = np.radians(lat1)
    p2 = np.radians(lat2)
    dp = np.radians(np.asarray(lat2) - np.asarray(lat1))
    dl = np.radians(np.asarray(lon2) - np.asarray(lon1))
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * EARTH_R_M * np.arcsin(np.sqrt(a))


def cumulative_distance_m(lat, lon) -> np.ndarray:
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    if len(lat) == 0:
        return np.zeros(0)
    seg = haversine_m(lat[:-1], lon[:-1], lat[1:], lon[1:])
    return np.concatenate([[0.0], np.cumsum(seg)])


def _smooth(values: np.ndarray, window: int) -> np.ndarray:
    if window <= 1 or len(values) < 3:
        return values.copy()
    window = min(window, len(values) if len(values) % 2 == 1 else len(values) - 1)
    if window < 3:
        return values.copy()
    kernel = np.ones(window) / window
    padded = np.pad(values, window // 2, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def ascent_descent_m(elevation, threshold_m: float = 3.0):
    """累積の上り／下り（m）。しきい値未満の振れは数えない。

    基準点から threshold_m 以上動いたときだけ、その分を数えて基準を移す。
    GPS標高の細かいノイズで水増しされるのを防ぐ定番の数え方。
    """
    elev = np.asarray(elevation, dtype=float)
    elev = elev[~np.isnan(elev)]
    if len(elev) < 2:
        return None, None
    elev = _smooth(elev, window=5)
    ascent = descent = 0.0
    base = elev[0]
    for e in elev[1:]:
        diff = e - base
        if diff >= threshold_m:
            ascent += diff
            base = e
        elif diff <= -threshold_m:
            descent += -diff
            base = e
    return ascent, descent


def compute_stats(track) -> TrackStats:
    """GpxData.track（DataFrame）から統計を計算する。"""
    lat = track["latitude"].to_numpy(dtype=float)
    lon = track["longitude"].to_numpy(dtype=float)
    cum = cumulative_distance_m(lat, lon)
    distance = float(cum[-1]) if len(cum) else 0.0

    elev_raw = track["elevation"]
    has_elev = elev_raw.notna().any()
    if has_elev:
        elev = elev_raw.interpolate(limit_direction="both").to_numpy(dtype=float)
        ascent, descent = ascent_descent_m(elev)
        max_elev = float(np.nanmax(elev))
        min_elev = float(np.nanmin(elev))
        profile_elev = _smooth(elev, window=5)
    else:
        ascent = descent = max_elev = min_elev = None
        profile_elev = np.zeros(0)

    duration = None
    times = track["time"]
    if times.notna().any():
        t = times.dropna()
        duration = float((t.iloc[-1] - t.iloc[0]).total_seconds())
        if duration < 0:
            duration = None

    return TrackStats(
        distance_m=distance,
        ascent_m=ascent,
        descent_m=descent,
        duration_sec=duration,
        max_elevation_m=max_elev,
        min_elevation_m=min_elev,
        profile_dist_m=cum if has_elev else np.zeros(0),
        profile_elev_m=profile_elev,
        cumulative_m=cum,
    )


def format_distance(m: float) -> str:
    if m < 1000:
        return f"{m:.0f} m"
    return f"{m / 1000:.1f} km"


def format_duration(sec: float | None) -> str:
    if sec is None:
        return "--:--"
    total_min = int(round(sec / 60))
    return f"{total_min // 60}:{total_min % 60:02d}"


def nearest_track_index(track, lat: float, lon: float) -> int:
    """スポットに最も近い軌跡点のインデックス（標高・時刻の参照用）。"""
    dlat = track["latitude"].to_numpy(dtype=float) - lat
    dlon = track["longitude"].to_numpy(dtype=float) - lon
    return int(np.argmin(dlat ** 2 + dlon ** 2))
