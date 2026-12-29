"""軌跡が時間に沿って描かれていくアニメーションの書き出し。

静止画と同じ render_map で作った図をそのまま動かすので、回転・表示範囲・
ラベル位置・マーカーの移動など、画面で整えた内容がそのまま反映される。

軌跡は「点の数」ではなく「時刻」で進める。休憩して動いていない間は
先端の点もその場に留まり、実際の行動がそのまま出る。
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .rendering import DPI, MapRender, RenderSettings, render_map

# 書き出せる形式（拡張子 → 説明）
FORMATS = {
    ".mp4": "MP4（動画編集ソフト向け・背景は黒）",
    ".webm": "WebM（背景が透過のまま。対応ソフトが必要）",
    ".gif": "GIF（軽い確認用）",
    ".png": "連番PNG（透過のまま。どの編集ソフトでも読める）",
}


@dataclass
class AnimationSettings:
    """アニメーションの設定"""

    duration_sec: float = 12.0   # 描き進むのにかける長さ（秒）
    fps: int = 30
    hold_sec: float = 2.0        # 描き終わったあと、完成形を見せる長さ（秒）
    show_clock: bool = True      # 現在時刻を右上に出す
    show_head: bool = True       # 先端に印をつける

    @property
    def draw_frames(self) -> int:
        return max(2, int(round(self.duration_sec * self.fps)))

    @property
    def hold_frames(self) -> int:
        return max(0, int(round(self.hold_sec * self.fps)))

    @property
    def total_frames(self) -> int:
        return self.draw_frames + self.hold_frames


def find_ffmpeg() -> str | None:
    """使える ffmpeg の場所を返す（無ければ None）。

    まず OS に入っているものを探し、無ければ imageio-ffmpeg が
    同梱しているものを使う。
    """
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _progress_seconds(track: pd.DataFrame) -> np.ndarray:
    """各軌跡点の「開始からの経過秒」を返す。

    時刻が無いGPXでは等間隔に進める（点の数で割る）。
    """
    if "time_jst" in track.columns and track["time_jst"].notna().any():
        t = pd.to_datetime(track["time_jst"])
        secs = (t - t.iloc[0]).dt.total_seconds().to_numpy(dtype=float)
        # 時刻が巻き戻っている場合に備えて単調増加にそろえる
        secs = np.maximum.accumulate(secs)
        if secs[-1] > 0:
            return secs
    return np.linspace(0.0, 1.0, len(track))


def _arrival_seconds(data, elapsed: np.ndarray) -> list[float]:
    """各スポットが現れる時刻（開始からの経過秒）"""
    track = data.track
    out = []
    has_time = ("time_jst" in track.columns
                and track["time_jst"].notna().any())
    for wp in data.waypoints:
        if has_time and wp.arrival_time:
            t0 = pd.to_datetime(track["time_jst"]).iloc[0]
            try:
                t = pd.Timestamp(wp.arrival_time).tz_localize(t0.tz)
                out.append(float((t - t0).total_seconds()))
                continue
            except (ValueError, TypeError):
                pass
        # 時刻が無いときは、軌跡上で最も近い点の位置で代用する
        d = ((track["latitude"] - wp.lat) ** 2 +
             (track["longitude"] - wp.lon) ** 2)
        out.append(float(elapsed[int(np.argmin(d.to_numpy()))]))
    return out


class TrackAnimation:
    """アニメーションのフレームを作る。

    render_map の図を使い回し、フレームごとに
    「軌跡をどこまで描くか」「どのスポットを出すか」だけを差し替える。
    """

    def __init__(self, data, settings: RenderSettings,
                 font: str | None = None,
                 label_positions: dict | None = None,
                 anim: AnimationSettings | None = None):
        self.data = data
        self.anim = anim or AnimationSettings()
        self.render: MapRender = render_map(
            data, settings, font=font, label_positions=label_positions)

        # プレビュー用の背景は画面で見るためだけのものなので外す
        if self.render.preview_ax is not None:
            self.render.preview_ax.set_visible(False)

        self.xs, self.ys = self.render.track_xy
        self.elapsed = _progress_seconds(data.track)
        self.total_sec = float(self.elapsed[-1]) or 1.0
        self.arrivals = _arrival_seconds(data, self.elapsed)

        ax = self.render.ax
        # 先端の印（軌跡と同じ白。外側に少し濃い縁をつけて見失わないように）
        self.head = ax.scatter([], [], s=90, marker="o", c="white",
                               edgecolor="dimgray", linewidth=1.5,
                               zorder=2.5)
        self.clock = ax.text(
            0.97, 0.985, "", transform=ax.transAxes,
            color="white", fontsize=15, fontweight="bold",
            ha="right", va="top", zorder=6,
            bbox=dict(facecolor="black", alpha=0.55,
                      boxstyle="round,pad=0.35"),
        )
        self.clock.set_visible(False)
        # 時刻の文字は日本語を使わないので、フォント指定は要らない

        self._fixed_bbox = None

    # --- フレームの中身 ---

    def _seconds_at(self, frame: int) -> float:
        """このフレームで「何秒目まで」描くか"""
        if frame >= self.anim.draw_frames - 1:
            return self.total_sec
        ratio = frame / (self.anim.draw_frames - 1)
        return self.total_sec * ratio

    def set_frame(self, frame: int):
        """図の中身をそのフレームの状態にする"""
        sec = self._seconds_at(frame)

        # 軌跡を「経過秒」で切る。最後の一区間は点と点の間を比例配分して、
        # 先端がカクつかずに進むようにする。
        n = int(np.searchsorted(self.elapsed, sec, side="right"))
        n = max(1, min(n, len(self.xs)))
        xs, ys = self.xs[:n], self.ys[:n]
        head_x, head_y = xs[-1], ys[-1]

        if 0 < n < len(self.xs):
            t0, t1 = self.elapsed[n - 1], self.elapsed[n]
            if t1 > t0:
                r = (sec - t0) / (t1 - t0)
                head_x = self.xs[n - 1] + (self.xs[n] - self.xs[n - 1]) * r
                head_y = self.ys[n - 1] + (self.ys[n] - self.ys[n - 1]) * r
                xs = np.append(xs, head_x)
                ys = np.append(ys, head_y)

        self.render.track_line.set_data(xs, ys)

        if self.anim.show_head:
            # 描き終わったら先端の印は消す（静止画と同じ見た目で終わる）
            done = sec >= self.total_sec
            self.head.set_offsets(np.empty((0, 2)) if done
                                  else [[head_x, head_y]])

        # スポットは到着時刻になったら出す
        for item in self.render.labels:
            visible = self.arrivals[item.index] <= sec
            item.marker.set_visible(visible)
            item.line.set_visible(visible)
            item.text.set_visible(visible)

        if self.anim.show_clock:
            self.clock.set_visible(True)
            self.clock.set_text(self._clock_text(sec))

    def _clock_text(self, sec: float) -> str:
        track = self.data.track
        if "time_jst" in track.columns and track["time_jst"].notna().any():
            t = pd.to_datetime(track["time_jst"]).iloc[0] + \
                pd.Timedelta(seconds=float(sec))
            return t.strftime("%H:%M")
        # 時刻が無いGPXでは経過の割合を出す
        return f"{sec / self.total_sec * 100:.0f}%"

    # --- 書き出し ---

    def _bbox(self):
        """全フレーム共通の切り出し範囲。

        1フレームずつ bbox_inches="tight" で保存すると、スポットが
        増えるたびに大きさが変わって動画にならない。完成状態で一度だけ
        測り、その範囲を全フレームで使う。
        """
        if self._fixed_bbox is None:
            self.set_frame(self.anim.total_frames - 1)
            fig = self.render.figure
            # render_map は pyplot を使わず Figure を直接作るので、
            # 描画用のキャンバスが付いていない。範囲を測るために付ける。
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            canvas = FigureCanvasAgg(fig)
            canvas.draw()
            bbox = fig.get_tightbbox(canvas.get_renderer())
            self._fixed_bbox = bbox.padded(0.1)   # savefig の既定と同じ余白
        return self._fixed_bbox

    def save_frames(self, out_dir: str, progress=None) -> list[str]:
        """透過PNGの連番として書き出す"""
        os.makedirs(out_dir, exist_ok=True)
        bbox = self._bbox()
        paths = []
        for i in range(self.anim.total_frames):
            self.set_frame(i)
            path = os.path.join(out_dir, f"frame_{i:05d}.png")
            self.render.figure.savefig(
                path, dpi=DPI, bbox_inches=bbox, pad_inches=0,
                transparent=True)
            paths.append(path)
            if progress:
                progress(i + 1, self.anim.total_frames)
        return paths

    def save(self, path: str, progress=None) -> str:
        """拡張子に応じた形式で書き出す。

        .png を指定した場合は、その名前のフォルダに連番PNGを置く。
        """
        ext = os.path.splitext(path)[1].lower()
        if ext == ".png":
            out_dir = os.path.splitext(path)[0] + "_frames"
            self.save_frames(out_dir, progress)
            return out_dir

        ffmpeg = find_ffmpeg()
        if ffmpeg is None and ext != ".gif":
            raise RuntimeError(
                "MP4・WebM の書き出しには ffmpeg が必要です。"
                "GIF と連番PNG は ffmpeg 無しで書き出せます。")

        with tempfile.TemporaryDirectory() as tmp:
            frames = self.save_frames(tmp, progress)
            if ext == ".gif" and ffmpeg is None:
                # ffmpeg が無くても GIF なら Pillow だけで作れる
                _gif_with_pillow(frames, path, self.anim.fps)
            else:
                pattern = os.path.join(tmp, "frame_%05d.png")
                _encode(ffmpeg, pattern, path, self.anim.fps, ext)
        return path


def _gif_with_pillow(frames: list[str], path: str, fps: int):
    """連番PNGから透過GIFを作る（ffmpeg を使わない道）。

    色は最後のフレーム（全部出そろった状態）から一度だけ選び、
    それを全フレームで使う。フレームごとに選び直すと、
    色がちらついてしまうため。
    """
    from PIL import Image

    last = Image.open(frames[-1]).convert("RGBA")
    # 1色を透明用に空けておくので 255 色まで
    palette = last.convert("RGB").quantize(colors=255)
    transparent_index = 255

    images = []
    for p in frames:
        im = Image.open(p).convert("RGBA")
        q = im.convert("RGB").quantize(palette=palette, dither=Image.NONE)
        # 透けている画素を透明用の番号で塗りつぶす
        mask = im.getchannel("A").point(lambda a: 255 if a < 128 else 0)
        q.paste(transparent_index, mask)
        images.append(q)

    images[0].save(
        path, save_all=True, append_images=images[1:],
        duration=max(20, int(round(1000 / fps))), loop=0,
        transparency=transparent_index, disposal=2, optimize=False)


def _encode(ffmpeg: str, pattern: str, path: str, fps: int, ext: str):
    """連番PNGを動画にまとめる"""
    common = [ffmpeg, "-y", "-loglevel", "error",
              "-framerate", str(fps), "-i", pattern]

    if ext == ".webm":
        # VP9 なら透過を保ったまま動画にできる
        cmd = common + ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
                        "-b:v", "0", "-crf", "30", path]
    elif ext == ".gif":
        # 色数を減らしつつ、透過を保つ
        cmd = common + [
            "-vf", "split[a][b];[a]palettegen=reserve_transparent=1[p];"
                   "[b][p]paletteuse=alpha_threshold=128",
            "-loop", "0", path]
    else:
        # MP4 は透過を持てないので、黒地に重ねる。
        # 幅と高さは偶数でないとエンコードできないので切りそろえる。
        cmd = common + ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-crf", "18", path]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"動画の書き出しに失敗しました\n{result.stderr.strip()[:400]}")


def render_track_animation(data, settings: RenderSettings, path: str,
                           font: str | None = None,
                           label_positions: dict | None = None,
                           anim: AnimationSettings | None = None,
                           progress=None) -> str:
    """GPXデータから軌跡アニメーションを書き出す（入口）"""
    return TrackAnimation(data, settings, font=font,
                          label_positions=label_positions,
                          anim=anim).save(path, progress)
