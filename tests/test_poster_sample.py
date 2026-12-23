"""ポスター版の動作確認用サンプル生成（合成GPX相当データ）。

実リポジトリのコードは読み込まず、stats/poster だけを単体で検証する。
実行: python3 tests/test_poster_sample.py <出力先フォルダ>
"""
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
pkg = types.ModuleType("climbmap")
pkg.__path__ = [str(ROOT / "climbmap")]
sys.modules["climbmap"] = pkg

from climbmap.poster import PosterSettings, render_poster, save_poster  # noqa: E402
from climbmap.stats import compute_stats  # noqa: E402


def synthetic_data():
    rng = np.random.default_rng(3)
    n = 600
    t = np.linspace(0, 1, n)
    # 登山口から東へ進み、途中で南へ回り込む岩湧山風の形
    lon = 135.55 + 0.055 * t + 0.0015 * np.sin(t * 25)
    lat = 34.42 + 0.010 * np.sin(t * np.pi * 0.9) - 0.012 * np.exp(-((t - 0.18) / 0.07) ** 2) \
        + 0.0007 * np.sin(t * 40)
    elev = 300 + 597 * t ** 1.35 + rng.normal(0, 2.5, n)  # GPSノイズ入り
    start = datetime(2026, 11, 26, 9, 30, tzinfo=timezone.utc)
    times = [start + timedelta(seconds=float(s)) for s in t * 3.7 * 3600]
    track = pd.DataFrame({
        "latitude": lat, "longitude": lon, "elevation": elev,
        "time": pd.to_datetime(times),
    })

    def wp(name, frac, arrival):
        i = int(frac * (n - 1))
        return SimpleNamespace(
            name=name, lat=float(lat[i]), lon=float(lon[i]),
            plot_lat=float(lat[i]), plot_lon=float(lon[i]),
            arrival_time=arrival, show_on_map=True, show_in_text=True)

    waypoints = [
        wp("岩湧山登山口入口", 0.0, "2026-11-26 09:30:00"),
        wp("岩湧山", 1.0, "2026-11-26 13:12:00"),
    ]
    return SimpleNamespace(track=track, waypoints=waypoints)


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    data = synthetic_data()
    stats = compute_stats(data.track)
    print(f"distance={stats.distance_m/1000:.2f}km ascent={stats.ascent_m:.0f}m "
          f"descent={stats.descent_m:.0f}m duration={stats.duration_sec/3600:.2f}h "
          f"max={stats.max_elevation_m:.0f}m")
    assert 4 < stats.distance_m / 1000 < 9
    assert 540 < stats.ascent_m < 680, "ノイズで累積標高が水増しされている"
    for theme in ("topo", "night", "photo"):
        fig = render_poster(data, PosterSettings(theme=theme),
                            font="Noto Sans CJK JP")
        save_poster(fig, str(out / f"poster_{theme}.png"))
        print("wrote", out / f"poster_{theme}.png")
    fig = render_poster(data, PosterSettings(theme="night", size="1080x1350"),
                        font="Noto Sans CJK JP")
    save_poster(fig, str(out / "poster_night_portrait.png"))
    print("wrote", out / "poster_night_portrait.png")


if __name__ == "__main__":
    main()
