"""ポスター版（1枚絵）の描画。

動画オーバーレイ用の透過PNG（rendering.py）とは別に、SNSやブログに
そのまま貼れる1枚絵を作る。背景は地図タイルを使わず、
グラデーションか利用者自身の山行写真を使う。ネットワーク送信はしない
（READMEのプライバシー方針を守るため）。

テーマは3つだけに絞る:
  topo  地形図風（生成りの紙＋朱の軌跡）
  night ナイト（標高グラデーションの軌跡＋発光）
  photo フォト（自分の写真を背景に敷く。写真が無ければ稜線シルエット）
"""

import math
from dataclasses import dataclass

import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure

from .stats import compute_stats, format_distance, format_duration, nearest_track_index

SIZE_PRESETS = {
    "1920x1080": (1920, 1080),   # YouTubeサムネ・16:9
    "1080x1350": (1080, 1350),   # Instagram 4:5
    "1080x1080": (1080, 1080),   # 正方形
}

THEMES = {
    "topo": {
        "bg_top": "#F7F2E4", "bg_bottom": "#EEE5CD",
        "title": "#3E3020", "sub": "#78623C",
        "track": "#C63428", "track_casing": "#FFFCF4", "gradient": False,
        "label_fg": "#FFFFFF", "label_bg": "#3E3020", "label_alpha": 0.92,
        "summit_bg": "#C63428",
        "profile": "#C63428", "profile_fill_alpha": 0.18,
        "panel": "#FFFFFF",
        "frame": "#78623C",
    },
    "night": {
        "bg_top": "#050A1A", "bg_bottom": "#16263F",
        "title": "#F0F7FF", "sub": "#96BEEB",
        "track": "#FFA040", "track_casing": "#060C1C", "gradient": True,
        "label_fg": "#E6F5FF", "label_bg": "#0A1830", "label_alpha": 0.88,
        "summit_bg": "#78370A",
        "profile": "#FFAA50", "profile_fill_alpha": 0.35,
        "panel": "#0A1830",
        "frame": None,
    },
    "photo": {
        "bg_top": "#4678AF", "bg_bottom": "#2A4058",
        "title": "#FFFFFF", "sub": "#EBF2FA",
        "track": "#FFC440", "track_casing": "#141E28", "gradient": False,
        "label_fg": "#FFFFFF", "label_bg": "#0F1926", "label_alpha": 0.88,
        "summit_bg": "#AA4614",
        "profile": "#FFC440", "profile_fill_alpha": 0.30,
        "panel": "#0F1926",
        "frame": None,
    },
}

# 標高グラデーション（低=青 → 高=橙）
ELEV_CMAP = LinearSegmentedColormap.from_list(
    "elev", ["#40C8FF", "#7FD8A8", "#FFD23F", "#FF8C3A"])


@dataclass
class PosterSettings:
    theme: str = "topo"                 # topo / night / photo
    size: str = "1920x1080"             # SIZE_PRESETS のキー
    title: str = ""                     # 空ならGPXタイトル→最高点スポット名
    angle_deg: float = 0.0              # 軌跡全体の回転（オーバーレイ版と共通）
    background_image: str | None = None  # photoテーマの背景写真パス
    show_profile: bool = True
    show_stats: bool = True


def _project_m(lat, lon):
    """緯度経度を中心基準のメートル座標へ。東西の伸び（約1.22倍）を直す。"""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    lat0 = float(np.mean(lat))
    lon0 = float(np.mean(lon))
    x = (lon - lon0) * math.cos(math.radians(lat0)) * 111_320.0
    y = (lat - lat0) * 110_540.0
    return x, y, lat0, lon0


def _rotate(x, y, angle_deg):
    if not angle_deg:
        return x, y
    t = math.radians(angle_deg)
    return x * math.cos(t) - y * math.sin(t), x * math.sin(t) + y * math.cos(t)


def _gradient_bg(ax, top_hex, bottom_hex):
    top = np.array([int(top_hex[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    bottom = np.array([int(bottom_hex[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    t = np.linspace(0, 1, 256)[:, None]
    img = top[None, None, :] * (1 - t[:, :, None]) + bottom[None, None, :] * t[:, :, None]
    ax.imshow(img, extent=(0, 1, 0, 1), aspect="auto", origin="upper", zorder=0)


def _stars(bg, seed=7):
    """星空（ナイトテーマの背景）。種は山行ごとに変える。"""
    rng = np.random.default_rng(seed)
    n = 650
    xs = rng.uniform(0, 1, n)
    ys = rng.uniform(0, 1, n) ** 0.75          # 上ほど密に
    sizes = rng.uniform(0.8, 4.2, n) ** 2      # 小さい星が大半
    alphas = np.clip(0.35 + ys * 0.65, 0, 1) * rng.uniform(0.55, 1.0, n)
    bg.scatter(xs, ys, s=sizes, c="white", alpha=alphas,
               linewidths=0, zorder=1)
    # 明るい星には光のにじみを付ける
    k = rng.choice(n, 40, replace=False)
    bg.scatter(xs[k], ys[k], s=sizes[k] * 14, c="#BFD8FF", alpha=0.16,
               linewidths=0, zorder=1)
    bg.scatter(xs[k], ys[k], s=sizes[k] * 2.2, c="white", alpha=0.95,
               linewidths=0, zorder=1)
    # 天の川: 斜めの帯に沿って細かい星を散らす
    m = 700
    t = rng.uniform(0, 1, m)
    bx = t
    by = 0.98 - t * 0.55 + rng.normal(0, 0.045, m)
    keep = (by > 0) & (by < 1)
    bg.scatter(bx[keep], by[keep], s=rng.uniform(0.4, 2.0, keep.sum()),
               c="#DCE9FF", alpha=rng.uniform(0.10, 0.45, keep.sum()),
               linewidths=0, zorder=1)


def _photo_bg(ax, path, fig_w, fig_h):
    """写真を全面に敷き（cover）、下部を暗くして文字と軌跡を読ませる。"""
    if path:
        import matplotlib.image as mpimg
        img = mpimg.imread(path)
        ih, iw = img.shape[:2]
        scale = max(fig_w / iw, fig_h / ih)
        w, h = iw * scale / fig_w, ih * scale / fig_h
        ax.imshow(img, extent=((1 - w) / 2, (1 + w) / 2, (1 - h) / 2, (1 + h) / 2),
                  aspect="auto", zorder=0)
    else:
        _gradient_bg(ax, "#4678AF", "#D7BE96")
        rng = np.random.default_rng(5)
        xs = np.linspace(0, 1, 240)
        for base, amp, color in [(0.58, 0.14, "#6080A0"), (0.44, 0.17, "#406080"),
                                 (0.28, 0.16, "#263E54")]:
            ys = base + np.abs(np.sin(xs * 6 + rng.uniform(0, 3))) * amp \
                + np.sin(xs * 18) * 0.03
            ax.fill_between(xs, 0, ys, color=color, alpha=0.9, zorder=1)
    # 下部グラデーションの暗転
    alpha = np.zeros((256, 1))
    alpha[90:, 0] = np.linspace(0, 0.62, 256 - 90)
    rgba = np.zeros((256, 1, 4))
    rgba[:, :, 3] = alpha
    ax.imshow(rgba, extent=(0, 1, 0, 1), aspect="auto", origin="upper", zorder=2)


def _nice_scale_bar(extent_m: float) -> float:
    for cand in (100, 200, 500, 1000, 2000, 5000, 10000):
        if cand >= extent_m / 6:
            return float(cand)
    return 10000.0


def render_poster(data, settings: PosterSettings, font: str | None = None) -> Figure:
    """GPXデータからポスター版のFigureを作る。"""
    theme = THEMES[settings.theme]
    fig_w, fig_h = SIZE_PRESETS[settings.size]
    dpi = 100
    fig = Figure(figsize=(fig_w / dpi, fig_h / dpi), dpi=dpi)
    font_kw = {"fontname": font} if font else {}
    portrait = fig_h > fig_w
    # 距離や標高は measure_track から計算する。軌跡を整えると
    # 描画用の track はならしで角が丸まり、線が実際より短くなるため。
    stats = compute_stats(data.measure_track)
    track = data.track
    elev = track["elevation"].interpolate(limit_direction="both").to_numpy(dtype=float) \
        if track["elevation"].notna().any() else None
    shown = [wp for wp in data.waypoints if wp.show_on_map]

    def spot_elev(wp):
        if elev is None:
            return None
        return float(elev[nearest_track_index(track, wp.lat, wp.lon)])

    summit = max(shown, key=lambda wp: spot_elev(wp) or -1e9) if shown else None

    # --- 背景 ---
    bg = fig.add_axes([0, 0, 1, 1])
    bg.set_xlim(0, 1)
    bg.set_ylim(0, 1)
    bg.axis("off")
    if settings.theme == "photo":
        _photo_bg(bg, settings.background_image, fig_w, fig_h)
    else:
        _gradient_bg(bg, theme["bg_top"], theme["bg_bottom"])
        if settings.theme == "night":
            import hashlib
            seed_src = f"{settings.title}|{getattr(data, 'title', '')}"
            seed = int(hashlib.md5(seed_src.encode()).hexdigest()[:8], 16)
            _stars(bg, seed=seed)
    if theme["frame"]:
        from matplotlib.patches import FancyBboxPatch
        bg.add_patch(FancyBboxPatch(
            (0.018, 0.03), 0.964, 0.94,
            boxstyle="round,pad=0,rounding_size=0.012",
            fill=False, edgecolor=theme["frame"], linewidth=2, zorder=3))

    # --- ヘッダー（タイトル・日付・方位） ---
    title = settings.title or getattr(data, "title", "") \
        or (summit.name if summit else "登山マップ")
    date_str = ""
    if track["time"].notna().any():
        first = track["time"].dropna().iloc[0]
        try:
            import pytz
            date_str = first.astimezone(pytz.timezone("Asia/Tokyo")).strftime("%Y-%m-%d")
        except Exception:
            date_str = str(first)[:10]
    bg.text(0.045, 0.945, title, fontsize=46 if portrait else 52,
            fontweight="bold", color=theme["title"], va="center", zorder=5,
            **font_kw)
    if date_str:
        bg.text(0.047, 0.888, date_str, fontsize=20, color=theme["sub"],
                va="center", zorder=5, **font_kw)
    t = math.radians(settings.angle_deg)
    bg.annotate("N ↑", xy=(0.955, 0.945), fontsize=22, fontweight="bold",
                color=theme["title"], ha="right", va="center", zorder=5,
                rotation=math.degrees(math.atan2(math.cos(t), -math.sin(t))) - 90
                if settings.angle_deg else 0, **font_kw)

    # --- 地図（ヘッダーと下段の間を大きく使う） ---
    map_rect = [0.04, 0.335, 0.92, 0.50] if portrait else [0.04, 0.245, 0.92, 0.60]
    ax = fig.add_axes(map_rect)
    ax.axis("off")
    ax.set_aspect("equal")

    x, y, lat0, lon0 = _project_m(track["latitude"], track["longitude"])
    x, y = _rotate(x, y, settings.angle_deg)
    span_x = max(x.max() - x.min(), 1.0)
    span_y = max(y.max() - y.min(), 1.0)
    pad_x = max(span_x * 0.10, 60)
    pad_y = max(span_y * 0.06, 60)
    ax.set_xlim(x.min() - pad_x, x.max() + pad_x)
    ax.set_ylim(y.min() - pad_y, y.max() + pad_y)

    # 軌跡（縁取り → 本線。nightは標高グラデーション）
    ax.plot(x, y, color=theme["track_casing"], linewidth=11, zorder=3,
            solid_capstyle="round", solid_joinstyle="round")
    if theme["gradient"] and elev is not None and np.ptp(elev) > 0:
        pts = np.column_stack([x, y]).reshape(-1, 1, 2)
        segs = np.concatenate([pts[:-1], pts[1:]], axis=1)
        norm = (elev[:-1] - elev.min()) / np.ptp(elev)
        lc = LineCollection(segs, cmap=ELEV_CMAP, linewidth=6, zorder=4,
                            capstyle="round", joinstyle="round")
        lc.set_array(norm)
        ax.add_collection(lc)
    else:
        ax.plot(x, y, color=theme["track"], linewidth=6, zorder=4,
                solid_capstyle="round", solid_joinstyle="round")

    # スタート／ゴール
    ax.scatter([x[0]], [y[0]], s=170, c="#2B6CB0", edgecolors="white",
               linewidths=2.5, zorder=8)
    ax.scatter([x[-1]], [y[-1]], s=190, c="#C63428", edgecolors="white",
               linewidths=2.5, zorder=8)

    # スポット。ラベルは左右に振り分け、同側では縦にずらして重なりを防ぐ
    spots = []
    for wp in shown:
        wx = (wp.plot_lon - lon0) * math.cos(math.radians(lat0)) * 111_320.0
        wy = (wp.plot_lat - lat0) * 110_540.0
        wx, wy = _rotate(np.array([wx]), np.array([wy]), settings.angle_deg)
        spots.append((wp, float(wx[0]), float(wy[0])))
    for wp, wx, wy in spots:
        ax.scatter([wx], [wy], s=200, c="#00BFFF", edgecolors="white",
                   linewidths=2, zorder=6)
    # 表示スケール（メートル→図の割合）を概算してラベル間隔を決める
    rect_w_m = (span_x + pad_x * 2)
    rect_h_m = (span_y + pad_y * 2)
    scale = min(map_rect[2] * fig_w / rect_w_m, map_rect[3] * fig_h / rect_h_m)
    label_step_m = 64 / scale          # ラベル1段ぶん（約64px）
    x_mid = (x.min() + x.max()) / 2
    placed = {"left": [], "right": []}  # 同側の既存ラベル中心y（メートル）
    for wp, wx, wy in sorted(spots, key=lambda s: -s[2]):
        label = wp.name
        e = spot_elev(wp)
        if e is not None:
            label += f" {e:.0f}m"
        if wp.arrival_time:
            label += f"  {wp.arrival_time[-8:-3]}"
        # 軌跡が細いときは左右交互、広いときは中心から見た外側へ
        if span_x < span_y * 0.45:
            side = "left" if len(placed["left"]) <= len(placed["right"]) else "right"
        else:
            side = "left" if wx < x_mid else "right"
        ly = wy
        for other in sorted(placed[side], reverse=True):
            if abs(ly - other) < label_step_m:
                ly = other - label_step_m
        placed[side].append(ly)
        ha = "right" if side == "left" else "left"
        lx = wx - max(span_x * 0.03, 30) if side == "left" \
            else wx + max(span_x * 0.03, 30)
        # ラベルが図の端からはみ出さないよう寄せる（幅は文字数で概算）
        est_w_m = len(label) * 27 / scale
        half_w_m = map_rect[2] * fig_w / 2 / scale
        if side == "right":
            lx = min(lx, x_mid + half_w_m - est_w_m)
        else:
            lx = max(lx, x_mid - half_w_m + est_w_m)
        ax.annotate(
            label, xy=(wx, wy), xytext=(lx, ly),
            fontsize=19, fontweight="bold", color=theme["label_fg"],
            ha=ha, va="center", zorder=7,
            bbox=dict(facecolor=theme["summit_bg"] if wp is summit
                      else theme["label_bg"],
                      alpha=theme["label_alpha"], boxstyle="round,pad=0.45",
                      edgecolor="none"),
            arrowprops=dict(arrowstyle="-", color=theme["label_bg"],
                            alpha=0.65, linewidth=1.4,
                            shrinkA=2, shrinkB=6),
            **font_kw)

    # スケールバー（地図領域の左下、図座標で固定）
    bar_m = _nice_scale_bar(600 / scale)  # 約100pxになる長さ
    bar_frac = bar_m * scale / fig_w
    bx, by = 0.045, map_rect[1] + 0.012
    bg.plot([bx, bx + bar_frac], [by, by], color=theme["title"],
            linewidth=3.5, zorder=6, solid_capstyle="butt")
    bg.text(bx + bar_frac / 2, by + 0.008,
            f"{bar_m / 1000:g} km" if bar_m >= 1000 else f"{bar_m:.0f} m",
            fontsize=15, color=theme["title"], ha="center", va="bottom",
            zorder=6, **font_kw)

    # --- 下段: 標高プロファイル（左）＋統計パネル（右） ---
    if settings.show_profile and len(stats.profile_elev_m):
        from matplotlib.patches import FancyBboxPatch as _FBP
        panel = [0.04, 0.135, 0.92, 0.155] if portrait else [0.04, 0.045, 0.545, 0.175]
        bg.add_patch(_FBP(
            (panel[0], panel[1]), panel[2], panel[3],
            boxstyle="round,pad=0,rounding_size=0.012",
            facecolor=theme["panel"], alpha=0.55, edgecolor="none", zorder=4))
        prect = [0.075, 0.165, 0.85, 0.095] if portrait else [0.075, 0.070, 0.50, 0.110]
        pax = fig.add_axes(prect)
        pax.axis("off")
        d_km = stats.profile_dist_m / 1000
        e_lo = float(stats.profile_elev_m.min())
        e_hi = float(stats.profile_elev_m.max())
        pad_e = max((e_hi - e_lo) * 0.12, 20)
        pax.set_xlim(d_km.min(), d_km.max())
        pax.set_ylim(e_lo - pad_e, e_hi + pad_e)
        for gv in (e_lo, (e_lo + e_hi) / 2, e_hi):
            pax.axhline(gv, color=theme["sub"], alpha=0.35, linewidth=1)
            pax.text(d_km.min(), gv, f"{gv:.0f}m", fontsize=13,
                     color=theme["sub"], ha="right", va="center",
                     zorder=5, **font_kw)
        pax.fill_between(d_km, stats.profile_elev_m, e_lo - pad_e,
                         color=theme["profile"], alpha=theme["profile_fill_alpha"])
        pax.plot(d_km, stats.profile_elev_m, color=theme["profile"], linewidth=3)
        # 最高点マーカー
        k = int(np.argmax(stats.profile_elev_m))
        pax.scatter([d_km[k]], [stats.profile_elev_m[k]], s=90,
                    c=theme["profile"], edgecolors="white", linewidths=2, zorder=6)
        for dv in (0.0, float(d_km.max()) / 2, float(d_km.max())):
            from matplotlib.transforms import blended_transform_factory
            pax.text(dv, -0.10, f"{dv:.1f}km", fontsize=13,
                     color=theme["sub"], ha="center", va="top", zorder=5,
                     transform=blended_transform_factory(
                         pax.transData, pax.transAxes), **font_kw)
        bg.text(prect[0], panel[1] + panel[3] - 0.026, "標高プロファイル",
                fontsize=16, fontweight="bold", color=theme["sub"],
                zorder=5, **font_kw)

    if settings.show_stats:
        items = [
            (format_distance(stats.distance_m), "距離"),
            (f"↑{stats.ascent_m:.0f}m" if stats.ascent_m is not None else "--",
             "累積標高"),
            (format_duration(stats.duration_sec), "行動時間"),
            (f"{stats.max_elevation_m:.0f} m"
             if stats.max_elevation_m is not None else "--", "最高点"),
        ]
        from matplotlib.patches import FancyBboxPatch
        if portrait:
            px, py, pw, ph = 0.045, 0.035, 0.91, 0.095
            cols = 4
        else:
            px, py, pw, ph = 0.615, 0.055, 0.34, 0.165
            cols = 2
        bg.add_patch(FancyBboxPatch(
            (px, py), pw, ph,
            boxstyle="round,pad=0,rounding_size=0.012",
            facecolor=theme["panel"], alpha=0.55, edgecolor="none", zorder=4))
        rows = (len(items) + cols - 1) // cols
        for i, (value, key) in enumerate(items):
            cx = px + pw * ((i % cols) + 0.5) / cols
            cy = py + ph * (1 - (i // cols + 0.5) / rows)
            bg.text(cx, cy + ph / rows * 0.20, key, fontsize=15,
                    color=theme["sub"], ha="center", va="center", zorder=5,
                    **font_kw)
            bg.text(cx, cy - ph / rows * 0.18, value, fontsize=30,
                    fontweight="bold", color=theme["title"], ha="center",
                    va="center", zorder=5, **font_kw)

    return fig


def save_poster(fig: Figure, path: str):
    """ポスターPNGとして保存する（透過なし・プリセットの画素数どおり）。"""
    fig.savefig(path, dpi=100)
