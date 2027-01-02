"""Tkinter GUI アプリケーション。

使い方の流れ:
    1. 「GPXを開く」でGPXを読み込む
    2. 「YAMAPのチェックポイントから作成」でスポットを作る
       （ヤマレコで地名を入れたGPXなら、この手順は不要）
    3. 右の「スポット」タブで名前の編集や表示の切り替えをする
    4. 回転を調整し、地図のドラッグ移動・ホイール拡縮で構図を決める
    5. 地名ラベルとマーカーをドラッグして位置を微調整
    6. 必要なら「整える」タブで方向矢印を配置
    7. 「保存」で透過PNGと到着時刻テキストを出力
"""

import os
import queue
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import matplotlib

matplotlib.use("Agg")  # Tkへの描画は FigureCanvasTkAgg 経由で行う

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

from . import theme
from .animation import AnimationSettings, TrackAnimation, find_ffmpeg
from .cleanup import CleanSettings, clean
from .fonts import setup_japanese_font
from .gpx import (GpxData, format_waypoint_times, make_waypoint_at,
                  nearest_track_index, parse_gpx, sort_by_arrival)
from .geometry import rotate_points
from .poster import PosterSettings, render_poster, save_poster
from .rendering import Arrow, RenderSettings, render_map, save_png
from .settings import load_settings, save_settings
from .yamap import build_waypoints, parse_checkpoints

# ラベルドラッグ時、マーカーのX座標にスナップする距離（表示幅に対する比率）
SNAP_RATIO = 0.005

# マーカー（青丸）をつかめる距離（ピクセル）
MARKER_GRAB_PX = 14


def _assets_dir() -> Path:
    """アイコンなどの画像置き場を返す。

    通常はリポジトリ直下の assets/ を使う。PyInstaller で固めた実行
    ファイルでは、同梱したファイルが起動時に一時フォルダへ展開され、
    その場所が sys._MEIPASS に入るので、そちらを見る。
    """
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir:
        return Path(bundle_dir) / "assets"
    return Path(__file__).resolve().parent.parent / "assets"


ASSETS_DIR = _assets_dir()

# スポット一覧のチェック列の幅（見出しと行をそろえるため固定）
COL_CHECK_PX = 34


def reveal_in_file_manager(path: str):
    """ファイルマネージャでパスを開く。

    ファイルを指定した場合、可能ならそのファイルを選択した状態で開く
    （Windowsのエクスプローラー、macOSのFinder）。
    """
    path = os.path.normpath(os.path.abspath(path))
    is_file = os.path.isfile(path)

    if sys.platform == "win32":
        if is_file:
            # explorer は成功時も終了コード1を返すため、結果は判定しない
            subprocess.run(f'explorer /select,"{path}"')
        else:
            os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.run(["open", "-R", path] if is_file else ["open", path],
                       check=True)
    else:
        target = os.path.dirname(path) if is_file else path
        subprocess.run(["xdg-open", target], check=True)


def _load_icons():
    """アプリアイコンを読み込む。

    Tk 8.6 はPNGを直接読めるので追加の依存は要らない。縮小は、使えるなら
    Pillow（matplotlibが依存しているので通常は入っている）で滑らかに、
    無ければTk標準のsubsampleで行う。見つからなければ全てNoneを返す。

    Returns:
        (タスクバー用, ヘッダー用32px, 空状態用72px)
    """
    path = ASSETS_DIR / "icon.png"
    if not path.exists():
        return None, None, None
    try:
        full = tk.PhotoImage(file=str(path))
    except tk.TclError:
        return None, None, None

    try:
        from PIL import Image, ImageTk

        src = Image.open(path).convert("RGBA")
        small = ImageTk.PhotoImage(src.resize((32, 32), Image.LANCZOS))
        large = ImageTk.PhotoImage(src.resize((72, 72), Image.LANCZOS))
    except Exception:
        # Pillowが無い/失敗した場合でもアイコンは出す（粗いが実用上問題ない）
        small = full.subsample(max(1, full.width() // 32))
        large = full.subsample(max(1, full.width() // 72))
    return full, small, large


class ClimbMapApp:
    def __init__(self, root: tk.Tk, gpx_path: str | None = None):
        self.root = root
        self.root.title("make_climbMap - 登山マップ作成")
        self.root.geometry("1200x1000")
        self.root.minsize(980, 720)

        self.font_name = setup_japanese_font()
        self.settings = load_settings()
        self.icon_photo, self.icon_small, self.icon_large = _load_icons()

        # データ・描画状態
        self.gpx_data: GpxData | None = None
        self.gpx_path: str | None = None
        self.last_saved_path: str | None = None   # 直近に保存した画像のパス
        self.render = None                    # MapRender
        self.canvas_tk = None                 # FigureCanvasTkAgg
        self.label_positions: dict[int, tuple[float, float]] = {}
        # スポット追加のクリック待ち中だけ、matplotlibの接続IDが入る
        self._add_spot_cid = None
        # 読み込んだままの軌跡。「整える」はいつでもやり直せるよう、
        # 元をここに取っておき、描画用は毎回ここから作り直す。
        self.raw_track = None
        # 手で消した時間帯 [(開始, 終了), ...]（'YYYY-MM-DD HH:MM:SS'）
        self.clean_cuts: list[tuple[str, str]] = []
        # 寄り道の範囲をクリックで指定している最中の状態
        self._cut_cid = None
        self._cut_first = None
        self.spot_rows: list[dict] = []       # スポット一覧の行ウィジェット情報
        # 表示範囲 (x_min, x_max, y_min, y_max)。Noneなら自動
        self.view: tuple[float, float, float, float] | None = None
        # プレビュー背景（画面上の見た目だけ。保存される透過PNGは変わらない）
        self.preview_background = "dark"

        # ドラッグ状態（ラベル移動／マーカー移動／地図の移動／端での余白調整）
        self._drag_item = None
        self._drag_offset = (0.0, 0.0)
        self._marker_item = None  # ドラッグ中のマーカー
        self._pan_start = None    # (px, py, xlim, ylim)
        self._edge_drag = None    # (edges, lims, bbox) 端ドラッグ中の情報

        # 設定変数
        self.rotation_var = tk.IntVar(master=root, value=0)
        self.compass_var = tk.BooleanVar(master=root, value=False)
        self.arrow_x_var = tk.StringVar(master=root, value="")
        self.arrow_y_var = tk.StringVar(master=root, value="")
        self.arrow_angle_var = tk.StringVar(master=root, value="0")
        # 軌跡を整える設定
        self.clean_enabled_var = tk.BooleanVar(master=root, value=False)
        self.clean_jumps_var = tk.BooleanVar(master=root, value=True)
        self.clean_stops_var = tk.BooleanVar(master=root, value=True)
        self.clean_smooth_var = tk.IntVar(master=root, value=1)
        # ポスター版（1枚絵）の設定
        self.output_mode_var = tk.StringVar(master=root, value="overlay")
        self.anim_duration_var = tk.StringVar(master=root, value="12")
        self.anim_fps_var = tk.StringVar(master=root, value="30")
        self.anim_format_var = tk.StringVar(master=root, value="MP4（黒背景）")
        self.anim_clock_var = tk.BooleanVar(master=root, value=True)
        self._anim_running = False
        self.poster_theme_var = tk.StringVar(master=root, value="地形図風")
        self.poster_size_var = tk.StringVar(master=root, value="1920x1080")
        self.poster_title_var = tk.StringVar(master=root, value="")
        self.poster_photo_path: str | None = None

        self._build_ui()

        if self.font_name is None:
            self.set_status("日本語フォントが見つかりません。"
                            "地名が正しく表示されない可能性があります。", "warn")

        if gpx_path:
            self.root.after(100, lambda: self.load_gpx(gpx_path))

    # ===== UI構築 =====

    def _build_ui(self):
        self.style = theme.apply(self.root, self.font_name)
        self._apply_window_icon()

        self._build_header()
        self._build_step_bar()
        self._build_status_bar()      # 下端を先に確保しておく
        self._build_center()
        self._build_spot_list()
        self._update_step_bar()

    # --- ヘッダー（濃い地のタイトルバー） ---

    def _build_header(self):
        header = tk.Frame(self.root, bg=theme.DEEP_PINE)
        header.pack(side="top", fill="x")
        inner = tk.Frame(header, bg=theme.DEEP_PINE, padx=12, pady=8)
        inner.pack(fill="x")

        if self.icon_small is not None:
            tk.Label(inner, image=self.icon_small, bg=theme.DEEP_PINE
                     ).pack(side="left", padx=(0, 8))

        tk.Label(inner, text="make_climbMap", bg=theme.DEEP_PINE, fg="#FFFFFF",
                 font=theme.font(self.font_name, theme.SIZE_TITLE, bold=True)
                 ).pack(side="left")

        # 右端から順に: 保存 → 保存先 → サイトリンク
        self.btn_save = ttk.Button(inner, text="保存", style="Primary.TButton",
                                   command=self.save_outputs, state="disabled")
        self.btn_save.pack(side="right", padx=(6, 0))

        self.btn_open_folder = ttk.Button(inner, text="保存先を開く",
                                          style="OnPine.TButton",
                                          command=self.open_output_folder,
                                          state="disabled")
        self.btn_open_folder.pack(side="right", padx=3)

        tk.Frame(inner, width=1, bg="#1C6485").pack(side="right", fill="y",
                                                    padx=8)

        for text, key in (("URL設定", None), ("ヤマレコ", "yamareco_url"),
                          ("YAMAP", "yamap_url")):
            cmd = (self.edit_links if key is None
                   else (lambda k=key: self.open_url(k)))
            ttk.Button(inner, text=text, style="OnPine.TButton", command=cmd
                       ).pack(side="right", padx=2)

        # 読み込み中のファイル名（アプリ名の右隣）
        self.lbl_file = tk.Label(inner, text="GPX未読み込み", bg=theme.DEEP_PINE,
                                 fg="#9FC2D1",
                                 font=theme.font(self.font_name,
                                                 theme.SIZE_SMALL))
        self.lbl_file.pack(side="left", padx=(12, 0))

    # --- ステップバー（作業の順番を示す） ---

    def _build_step_bar(self):
        bar = ttk.Frame(self.root, padding=(12, 6, 12, 6))
        bar.pack(side="top", fill="x")

        self.step_labels = []
        steps = ("① GPX読み込み", "② スポット作成", "③ 地図を整える", "④ 保存")
        for i, text in enumerate(steps):
            if i:
                ttk.Label(bar, text="›", style="StepArrow.TLabel"
                          ).pack(side="left", padx=2)
            lbl = ttk.Label(bar, text=text, style="Step.TLabel")
            lbl.pack(side="left")
            self.step_labels.append((lbl, text))

        # ステップ①②の実行ボタンは同じ行の右端に置く
        self.btn_yamap = ttk.Button(
            bar, text="YAMAPのチェックポイントから作成",
            command=self.open_yamap_import, state="disabled")
        self.btn_yamap.pack(side="right", padx=(6, 0))
        ttk.Button(bar, text="GPXを開く", style="Secondary.TButton",
                   command=self.open_gpx).pack(side="right")

        ttk.Separator(self.root, orient="horizontal").pack(side="top", fill="x")

    def _current_step(self) -> int:
        """今どの段階か（1〜4）。ステップバーの強調に使う。"""
        if self.gpx_data is None:
            return 1
        if not self.gpx_data.waypoints:
            return 2
        return 4 if self.last_saved_path else 3

    def _update_step_bar(self):
        current = self._current_step()
        for i, (lbl, text) in enumerate(self.step_labels, start=1):
            if i < current or (i == 4 and self.last_saved_path):
                lbl.configure(style="StepDone.TLabel", text="✓" + text[1:])
            elif i == current:
                lbl.configure(style="StepCurrent.TLabel", text=text)
            else:
                lbl.configure(style="Step.TLabel", text=text)

        loaded = "normal" if self.gpx_data is not None else "disabled"
        self.btn_yamap.configure(state=loaded)
        self.btn_save.configure(state=loaded)
        self.btn_save_output.configure(state=loaded)
        self.btn_open_folder.configure(
            state="normal" if self.last_saved_path else "disabled")

    # --- ステータスバー ---

    def _build_status_bar(self):
        bar = ttk.Frame(self.root, padding=(12, 4))
        bar.pack(side="bottom", fill="x")
        ttk.Separator(self.root, orient="horizontal").pack(side="bottom",
                                                           fill="x")

        self.lbl_dot = ttk.Label(bar, text="●", style="Muted.TLabel")
        self.lbl_dot.pack(side="left", padx=(0, 6))
        self.lbl_status = ttk.Label(bar, text="GPXファイルを開いてください",
                                    anchor="w", style="Muted.TLabel")
        self.lbl_status.pack(side="left", fill="x", expand=True)

    # --- 中央: プレビュー（左）＋タブパネル（右） ---

    def _build_center(self):
        center = ttk.Frame(self.root, padding=(12, 8))
        center.pack(fill="both", expand=True)

        # タブパネルは先に幅を確保する（地図はexpandで伸びるため）
        self._build_side_panel(center)

        preview = ttk.Frame(center)
        preview.pack(side="left", fill="both", expand=True, padx=(0, 10))

        self._build_preview_toolbar(preview)
        # 地図はexpandで伸びるため、下に置くものを先に確保してから置く
        ttk.Label(preview, style="Muted.TLabel", anchor="w",
                  text="ラベル・青丸: ドラッグで移動　余白: 端をドラッグ"
                       "　地図: ドラッグで移動・ホイールで拡大縮小"
                  ).pack(side="bottom", fill="x", pady=(4, 0))
        self._build_view_toolbar(preview)
        self._build_preview_area(preview)

    def _build_preview_toolbar(self, parent):
        """プレビュー上部: 背景の切替（見た目だけ。保存結果は変わらない）"""
        bar = ttk.Frame(parent)
        bar.pack(side="top", fill="x", pady=(0, 6))

        ttk.Label(bar, text="プレビュー", style="Heading.TLabel").pack(side="left")

        self.bg_buttons = {}
        for mode, text in (("light", "明"), ("dark", "暗"),
                           ("transparent", "透過")):
            btn = ttk.Button(bar, text=text, width=4, style="Tool.TButton",
                             command=lambda m=mode: self.set_preview_background(m))
            btn.pack(side="right", padx=1)
            self.bg_buttons[mode] = btn
        ttk.Label(bar, text="背景", style="Tool.TLabel").pack(side="right",
                                                              padx=(0, 4))
        self._refresh_bg_buttons()

    def _build_preview_area(self, parent):
        """地図キャンバスと、GPX未読込時の空状態を重ねて置く枠"""
        self.preview_holder = tk.Frame(parent, bg=theme.BORDER)
        self.preview_holder.pack(side="top", fill="both", expand=True)

        self.panel_img = tk.Frame(self.preview_holder, bg=theme.PREVIEW_DARK)

        # --- 空状態（GPX未読込） ---
        self.empty_frame = tk.Frame(self.preview_holder, bg=theme.CARD)
        inner = tk.Frame(self.empty_frame, bg=theme.CARD)
        inner.place(relx=0.5, rely=0.5, anchor="center")

        if self.icon_large is not None:
            tk.Label(inner, image=self.icon_large, bg=theme.CARD
                     ).pack(pady=(0, 14))
        tk.Label(inner, text="GPXファイルを開いてください", bg=theme.CARD,
                 fg=theme.DEEP_PINE,
                 font=theme.font(self.font_name, theme.SIZE_HEADING, bold=True)
                 ).pack()
        tk.Label(inner,
                 text="YAMAPの活動日記からダウンロードしたGPXを選んでください",
                 bg=theme.CARD, fg=theme.MUTED,
                 font=theme.font(self.font_name, theme.SIZE_SMALL)
                 ).pack(pady=(4, 14))
        ttk.Button(inner, text="GPXを開く", style="Primary.TButton",
                   command=self.open_gpx).pack()

        self.empty_frame.pack(fill="both", expand=True)

    def _build_view_toolbar(self, parent):
        """プレビュー下部: 表示範囲・回転・方位記号と、操作のヒント"""
        bar = ttk.Frame(parent, style="Tool.TFrame", padding=(8, 5))
        bar.pack(side="bottom", fill="x", pady=(6, 0))

        ttk.Button(bar, text="表示リセット", style="Tool.TButton",
                   command=self.reset_view).pack(side="left")

        ttk.Label(bar, text="回転", style="Tool.TLabel").pack(side="left",
                                                              padx=(10, 4))
        for ang in (0, 90, 180, 270):
            ttk.Button(bar, text=f"{ang}°", width=4, style="Tool.TButton",
                       command=lambda a=ang: self.set_rotation(a)
                       ).pack(side="left", padx=1)

        self.entry_rotation = ttk.Entry(bar, width=4)
        self.entry_rotation.insert(0, "0")
        self.entry_rotation.pack(side="left", padx=(6, 2))
        self.entry_rotation.bind("<Return>", lambda e: self.apply_custom_rotation())
        ttk.Button(bar, text="適用", style="Tool.TButton",
                   command=self.apply_custom_rotation).pack(side="left")

        ttk.Checkbutton(bar, text="方位記号(N)", variable=self.compass_var,
                        style="Spot.TCheckbutton",
                        command=self.redraw).pack(side="left", padx=(10, 0))

    # --- 右のタブパネル ---

    def _build_side_panel(self, parent):
        self.notebook = ttk.Notebook(parent, width=380)
        self.notebook.pack(side="right", fill="y")
        self.notebook.pack_propagate(False)

        self._build_tab_spots()
        self._build_tab_adjust()
        self._build_tab_output()

    def _build_tab_spots(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=10)
        self.notebook.add(tab, text="スポット")

        # 追加・並べ替えは使う頻度が高いので上段に置く
        bar = ttk.Frame(tab, style="Card.TFrame")
        bar.pack(side="top", fill="x", pady=(0, 6))
        self.add_spot_btn = ttk.Button(
            bar, text="＋ スポットを追加", style="Secondary.TButton",
            command=self.start_add_spot)
        self.add_spot_btn.pack(side="left")
        ttk.Button(bar, text="時刻順に並べ替え", style="Tool.TButton",
                   command=self.sort_spots_by_time).pack(side="left", padx=4)

        ttk.Button(tab, text="マーカー位置を全て戻す", style="Secondary.TButton",
                   command=self.reset_all_marker_positions
                   ).pack(side="top", anchor="w", pady=(0, 8))

        # 列見出し（チェックが何を指すかを一目で分かるように）
        head = ttk.Frame(tab, style="Card.TFrame")
        head.pack(side="top", fill="x")
        for text in ("地図", "時刻"):
            cell = self._fixed_cell(head, COL_CHECK_PX)
            ttk.Label(cell, text=text, style="CardMuted.TLabel",
                      anchor="center").pack(expand=True)
        ttk.Label(head, text="到着", style="CardMuted.TLabel", width=9,
                  anchor="e").pack(side="right")
        ttk.Label(head, text="スポット名", style="CardMuted.TLabel", anchor="w"
                  ).pack(side="left", fill="x", expand=True, padx=(2, 4))
        ttk.Separator(tab, orient="horizontal").pack(side="top", fill="x",
                                                     pady=(3, 0))

        body = ttk.Frame(tab, style="Card.TFrame")
        body.pack(side="top", fill="both", expand=True)

        self.spot_canvas = tk.Canvas(body, width=340, highlightthickness=0,
                                     bg=theme.CARD)
        scrollbar = ttk.Scrollbar(body, orient="vertical",
                                  command=self.spot_canvas.yview)
        self.spot_canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.spot_canvas.pack(side="left", fill="both", expand=True)

        self.spot_list_frame = ttk.Frame(self.spot_canvas, style="Card.TFrame")
        self._spot_window = self.spot_canvas.create_window(
            (0, 0), window=self.spot_list_frame, anchor="nw")
        self.spot_list_frame.bind(
            "<Configure>",
            lambda e: self.spot_canvas.configure(
                scrollregion=self.spot_canvas.bbox("all")))
        self.spot_canvas.bind(
            "<Configure>",
            lambda e: self.spot_canvas.itemconfigure(
                self._spot_window, width=e.width))

        # マウスホイールでスクロール（Windows / macOS / Linux）
        def _on_mousewheel(event):
            if event.num == 4 or event.delta > 0:
                self.spot_canvas.yview_scroll(-1, "units")
            elif event.num == 5 or event.delta < 0:
                self.spot_canvas.yview_scroll(1, "units")
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.spot_canvas.bind(seq, _on_mousewheel)
            self.spot_list_frame.bind(seq, _on_mousewheel)

    @staticmethod
    def _fixed_cell(parent, width_px: int):
        """見出しと行のチェックの左右位置をそろえるための固定幅の枠。

        中身はこの枠を親にして作ること。別の親のウィジェットを in_ で
        入れると、枠の方が上に重なって見えなくなる。
        高さは fill="y" で行の高さに合わせる。
        """
        cell = tk.Frame(parent, width=width_px, height=1, bg=theme.CARD)
        cell.pack_propagate(False)
        cell.pack(side="left", fill="y")
        return cell

    def _build_tab_adjust(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=10)
        self.notebook.add(tab, text="整える")

        ttk.Label(tab, text="軌跡", style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w")
        ttk.Label(tab, style="CardMuted.TLabel", justify="left", wraplength=330,
                  text="GPSが跳ねたところや、休憩中にその場で点が散らばった"
                       "ところを取り除いて、線を見やすくします。"
                  ).pack(anchor="w", pady=(2, 6))

        ttk.Checkbutton(tab, text="軌跡を整える", style="Spot.TCheckbutton",
                        variable=self.clean_enabled_var,
                        command=self.apply_cleanup).pack(anchor="w")

        opts = ttk.Frame(tab, style="Card.TFrame")
        opts.pack(anchor="w", fill="x", padx=(16, 0))
        ttk.Checkbutton(opts, text="ありえない速さのとびを取り除く",
                        style="Spot.TCheckbutton", variable=self.clean_jumps_var,
                        command=self.apply_cleanup).pack(anchor="w")
        ttk.Checkbutton(opts, text="立ち止まっていた所をまとめる",
                        style="Spot.TCheckbutton", variable=self.clean_stops_var,
                        command=self.apply_cleanup).pack(anchor="w")

        sm = ttk.Frame(opts, style="Card.TFrame")
        sm.pack(anchor="w", pady=(4, 0))
        ttk.Label(sm, text="ギザギザをならす", style="CardMuted.TLabel"
                  ).pack(side="left", padx=(0, 6))
        for label, lv in (("なし", 0), ("軽く", 1), ("しっかり", 2)):
            ttk.Radiobutton(sm, text=label, value=lv,
                            variable=self.clean_smooth_var,
                            command=self.apply_cleanup).pack(side="left")

        self.lbl_clean = ttk.Label(tab, style="CardMuted.TLabel", justify="left",
                                   wraplength=330, text="")
        self.lbl_clean.pack(anchor="w", pady=(6, 0))

        ttk.Label(tab, text="寄り道を消す", style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w", pady=(14, 0))
        ttk.Label(tab, style="CardMuted.TLabel", justify="left", wraplength=330,
                  text="道を間違えた区間など、消したいところの始めと終わりを"
                       "地図上でクリックしてください。間の記録を取り除きます。"
                  ).pack(anchor="w", pady=(2, 6))

        cut_row = ttk.Frame(tab, style="Card.TFrame")
        cut_row.pack(anchor="w")
        self.cut_btn = ttk.Button(cut_row, text="範囲をクリックで指定",
                                  style="Secondary.TButton",
                                  command=self.start_pick_cut)
        self.cut_btn.pack(side="left")
        ttk.Button(cut_row, text="すべて戻す", style="Secondary.TButton",
                   command=self.clear_cuts).pack(side="left", padx=(6, 0))

        self.cut_list = ttk.Frame(tab, style="Card.TFrame")
        self.cut_list.pack(anchor="w", fill="x", pady=(6, 0))

        ttk.Separator(tab, orient="horizontal").pack(fill="x", pady=14)

        ttk.Label(tab, text="方向矢印", style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w")
        ttk.Label(tab, style="CardMuted.TLabel", justify="left", wraplength=330,
                  text="進行方向などを示す矢印を地図に置けます。"
                       "位置を指定してから向きを選んでください。"
                  ).pack(anchor="w", pady=(2, 8))

        ttk.Button(tab, text="位置をクリックで指定", style="Secondary.TButton",
                   command=self.pick_arrow_position).pack(anchor="w")

        dirs = ttk.Frame(tab, style="Card.TFrame")
        dirs.pack(anchor="w", pady=8)
        ttk.Label(dirs, text="向き", style="CardMuted.TLabel").pack(side="left",
                                                                    padx=(0, 6))
        for label, ang in (("→", 0), ("↑", 90), ("←", 180), ("↓", 270)):
            ttk.Button(dirs, text=label, width=3, style="Tool.TButton",
                       command=lambda a=ang: self.set_arrow_angle(a)
                       ).pack(side="left", padx=1)

        angle = ttk.Frame(tab, style="Card.TFrame")
        angle.pack(anchor="w")
        ttk.Label(angle, text="角度", style="CardMuted.TLabel").pack(side="left",
                                                                     padx=(0, 6))
        entry_angle = ttk.Entry(angle, width=6,
                                textvariable=self.arrow_angle_var)
        entry_angle.pack(side="left")
        entry_angle.bind("<Return>", lambda e: self.redraw())
        ttk.Label(angle, text="度（反時計回り）", style="CardMuted.TLabel"
                  ).pack(side="left", padx=(4, 0))

        ttk.Button(tab, text="矢印を消去", style="Secondary.TButton",
                   command=self.clear_arrow).pack(anchor="w", pady=(10, 0))

    def _build_tab_output(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=10)
        self.notebook.add(tab, text="出力")

        ttk.Label(tab, text="保存", style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w")
        # 3つ横並びにすると幅に収まらないので2行に分ける
        mode_row = ttk.Frame(tab, style="Card.TFrame")
        mode_row.pack(anchor="w", pady=(4, 0))
        ttk.Radiobutton(mode_row, text="透過PNG＋時刻テキスト",
                        variable=self.output_mode_var, value="overlay",
                        command=self._on_output_mode_change,
                        ).pack(side="left")
        ttk.Radiobutton(mode_row, text="ポスター（1枚絵）",
                        variable=self.output_mode_var, value="poster",
                        command=self._on_output_mode_change,
                        ).pack(side="left", padx=(12, 0))
        mode_row2 = ttk.Frame(tab, style="Card.TFrame")
        mode_row2.pack(anchor="w", pady=(0, 6))
        ttk.Radiobutton(mode_row2, text="アニメーション（動画）",
                        variable=self.output_mode_var, value="anim",
                        command=self._on_output_mode_change,
                        ).pack(side="left")

        # 透過PNG＋時刻テキスト（既定）
        self.frame_overlay = ttk.Frame(tab, style="Card.TFrame")
        self.frame_overlay.pack(anchor="w", fill="x")
        ttk.Label(self.frame_overlay, style="CardMuted.TLabel",
                  justify="left", wraplength=330,
                  text="透過PNGと到着時刻テキストを保存します。"
                  ).pack(anchor="w")

        # ポスター（1枚絵）
        self.frame_poster = ttk.Frame(tab, style="Card.TFrame")
        ttk.Label(self.frame_poster, style="CardMuted.TLabel",
                  justify="left", wraplength=330,
                  text="SNSやブログにそのまま貼れる1枚絵を保存します。"
                       "距離・累積標高・標高プロファイル入りです。"
                  ).pack(anchor="w", pady=(0, 6))

        row = ttk.Frame(self.frame_poster, style="Card.TFrame")
        row.pack(anchor="w", pady=(0, 6))
        ttk.Label(row, text="テーマ", style="CardMuted.TLabel").pack(
            side="left", padx=(0, 6))
        ttk.Combobox(row, textvariable=self.poster_theme_var, width=10,
                     state="readonly",
                     values=("地形図風", "ナイト", "フォト")).pack(side="left")
        ttk.Label(row, text="サイズ", style="CardMuted.TLabel").pack(
            side="left", padx=(10, 6))
        ttk.Combobox(row, textvariable=self.poster_size_var, width=11,
                     state="readonly",
                     values=("1920x1080", "1080x1350", "1080x1080")).pack(side="left")

        row2 = ttk.Frame(self.frame_poster, style="Card.TFrame")
        row2.pack(anchor="w", pady=(0, 6))
        ttk.Label(row2, text="タイトル", style="CardMuted.TLabel").pack(
            side="left", padx=(0, 6))
        ttk.Entry(row2, textvariable=self.poster_title_var, width=22).pack(side="left")
        ttk.Label(self.frame_poster, style="CardMuted.TLabel",
                  justify="left", wraplength=330,
                  text="空欄ならGPXのタイトル、無ければ最高点のスポット名を使います。"
                  ).pack(anchor="w", pady=(0, 6))

        ttk.Button(self.frame_poster, text="背景写真を選ぶ（フォト用）",
                   style="Secondary.TButton",
                   command=self.pick_poster_photo).pack(anchor="w")
        self.lbl_poster_photo = ttk.Label(
            self.frame_poster, style="CardMuted.TLabel",
            text="背景写真: なし（稜線シルエット）")
        self.lbl_poster_photo.pack(anchor="w", pady=(4, 0))

        ttk.Label(self.frame_poster, text="プレビュー",
                  style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w", pady=(10, 2))
        self.lbl_poster_preview = ttk.Label(
            self.frame_poster, style="CardMuted.TLabel",
            text="GPXを読み込むと、保存される絵のプレビューが出ます。")
        self.lbl_poster_preview.pack(anchor="w")
        self._poster_preview_img = None
        self._poster_preview_job = None
        for var in (self.poster_theme_var, self.poster_size_var,
                    self.poster_title_var):
            var.trace_add("write", lambda *a: self._schedule_poster_preview())

        # アニメーション（軌跡が時間に沿って描かれる動画）
        self.frame_anim = ttk.Frame(tab, style="Card.TFrame")
        ttk.Label(self.frame_anim, style="CardMuted.TLabel",
                  justify="left", wraplength=330,
                  text="軌跡が時間に沿って描かれていく動画を保存します。"
                       "休憩で止まっていた時間もそのまま出ます。"
                       "今のプレビュー（回転・表示範囲・ラベル位置）が"
                       "そのまま使われます。"
                  ).pack(anchor="w", pady=(0, 6))

        arow = ttk.Frame(self.frame_anim, style="Card.TFrame")
        arow.pack(anchor="w", pady=(0, 6))
        ttk.Label(arow, text="長さ", style="CardMuted.TLabel").pack(
            side="left", padx=(0, 4))
        ttk.Spinbox(arow, from_=3, to=120, width=4, increment=1,
                    textvariable=self.anim_duration_var).pack(side="left")
        ttk.Label(arow, text="秒", style="CardMuted.TLabel").pack(
            side="left", padx=(2, 10))
        ttk.Label(arow, text="形式", style="CardMuted.TLabel").pack(
            side="left", padx=(0, 4))
        ttk.Combobox(arow, textvariable=self.anim_format_var, width=12,
                     state="readonly",
                     values=("MP4（黒背景）", "連番PNG（透過）",
                             "WebM（透過）", "GIF")).pack(side="left")

        arow2 = ttk.Frame(self.frame_anim, style="Card.TFrame")
        arow2.pack(anchor="w", pady=(0, 6))
        ttk.Checkbutton(arow2, text="時刻を表示",
                        variable=self.anim_clock_var).pack(side="left")
        ttk.Label(arow2, text="fps", style="CardMuted.TLabel").pack(
            side="left", padx=(12, 4))
        ttk.Combobox(arow2, textvariable=self.anim_fps_var, width=4,
                     state="readonly",
                     values=("15", "24", "30")).pack(side="left")

        self.lbl_anim_note = ttk.Label(
            self.frame_anim, style="CardMuted.TLabel",
            justify="left", wraplength=330, text="")
        self.lbl_anim_note.pack(anchor="w")

        self.btn_save_output = ttk.Button(
            tab, text="保存", style="Primary.TButton",
            command=self.save_selected_output, state="disabled")
        self.btn_save_output.pack(anchor="w", pady=(10, 0))

        ttk.Separator(tab, orient="horizontal").pack(fill="x", pady=12)

        ttk.Label(tab, text="スポット到着時刻", style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w")
        ttk.Label(tab, style="CardMuted.TLabel", justify="left", wraplength=330,
                  text="動画の説明欄などに貼り付けられます。"
                       "スポットを編集すると自動で更新されます。"
                  ).pack(anchor="w", pady=(2, 6))

        font = theme.font(self.font_name, theme.SIZE_BODY)
        self.text_box = tk.Text(tab, height=12, width=30, font=font,
                                relief="solid", borderwidth=1,
                                highlightthickness=0)
        self.text_box.pack(fill="both", expand=True)

        ttk.Button(tab, text="クリップボードにコピー", style="Secondary.TButton",
                   command=self.copy_times_text).pack(anchor="w", pady=(8, 0))

        ttk.Separator(tab, orient="horizontal").pack(fill="x", pady=12)

        ttk.Label(tab, text="保存先", style="Heading.TLabel",
                  background=theme.CARD).pack(anchor="w")
        self.lbl_saved_path = ttk.Label(tab, style="CardMuted.TLabel",
                                        justify="left", wraplength=330,
                                        text="まだ保存していません")
        self.lbl_saved_path.pack(anchor="w", pady=(2, 6))
        ttk.Button(tab, text="保存先のフォルダを開く", style="Secondary.TButton",
                   command=self.open_output_folder).pack(anchor="w")

    def _on_output_mode_change(self):
        """保存形式の切替。選んだ方の設定欄だけ出す。"""
        mode = self.output_mode_var.get()
        for frame in (self.frame_overlay, self.frame_poster, self.frame_anim):
            frame.pack_forget()

        if mode == "poster":
            self.frame_poster.pack(anchor="w", fill="x",
                                   before=self.btn_save_output)
            self._schedule_poster_preview()
        elif mode == "anim":
            self.frame_anim.pack(anchor="w", fill="x",
                                 before=self.btn_save_output)
            self._update_anim_note()
        else:
            self.frame_overlay.pack(anchor="w", fill="x",
                                    before=self.btn_save_output)

    def _update_anim_note(self):
        """動画が書き出せる環境かを案内する"""
        if find_ffmpeg() is not None:
            self.lbl_anim_note.configure(text="")
            return
        # ffmpeg が無くても GIF と連番PNG は書き出せるので、そちらに誘導する
        if self.anim_format_var.get() in ("MP4（黒背景）", "WebM（透過）"):
            self.anim_format_var.set("GIF")
        self.lbl_anim_note.configure(
            text="※ この環境には ffmpeg が無いため、MP4・WebM は"
                 "書き出せません。GIF と連番PNG はそのまま保存できます"
                 "（どちらも背景は透過のままです）。")

    def save_selected_output(self):
        """選んでいる形式で保存する。"""
        mode = self.output_mode_var.get()
        if mode == "poster":
            self.save_poster_image()
        elif mode == "anim":
            self.save_animation()
        else:
            self.save_outputs()

    # --- アイコン ---

    def _apply_window_icon(self):
        """ウィンドウとタスクバーのアイコンを設定する（無ければ何もしない）"""
        if self.icon_photo is not None:
            try:
                self.root.iconphoto(True, self.icon_photo)
            except tk.TclError:
                pass
        ico = ASSETS_DIR / "icon.ico"
        if sys.platform == "win32" and ico.exists():
            try:
                self.root.iconbitmap(str(ico))
            except tk.TclError:
                pass

    def set_status(self, text: str, kind: str = "info"):
        """下端のステータスバーに1行で状況を出す。

        kind: "info"（通常）/ "ok"（完了）/ "warn"（注意）/ "error"（失敗）
        先頭の点の色を変えて、ひと目で種類が分かるようにする。
        """
        colors = {"info": theme.MUTED, "ok": theme.SUCCESS,
                  "warn": theme.TRAIL_ORANGE, "error": "#DC2626"}
        self.lbl_dot.configure(foreground=colors.get(kind, theme.MUTED))
        self.lbl_status.config(text=text)

    def copy_times_text(self):
        """到着時刻テキストをクリップボードへコピーする"""
        text = self.text_box.get("1.0", tk.END).strip()
        if not text:
            self.set_status("コピーする到着時刻がありません", "warn")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.set_status("到着時刻をクリップボードにコピーしました", "ok")

    def set_preview_background(self, mode: str):
        """プレビューの背景を切り替える（保存される透過PNGは変わらない）"""
        if mode == self.preview_background:
            return
        self.preview_background = mode
        self._refresh_bg_buttons()
        if self.gpx_data is not None:
            self.redraw()

    def _refresh_bg_buttons(self):
        for mode, btn in self.bg_buttons.items():
            btn.configure(style="ToolOn.TButton"
                          if mode == self.preview_background
                          else "Tool.TButton")

    # ===== 外部サイトへのリンク =====

    def open_url(self, key: str):
        """設定されたURLを既定のブラウザで開く"""
        url = self.settings.get(key, "").strip()
        if not url:
            messagebox.showinfo("情報", "URLが設定されていません。「URL設定」から入力してください。")
            return
        webbrowser.open(url)
        self.set_status(f"ブラウザで開きました: {url}")

    def edit_links(self):
        """YAMAP / ヤマレコのリンク先URLを編集して保存する"""
        dialog = tk.Toplevel(self.root)
        dialog.title("リンクURLの設定")
        dialog.transient(self.root)
        dialog.resizable(False, False)

        ttk.Label(
            dialog,
            text="各ボタンで開くURLを設定します。\n"
                 "自分のマイページや活動日記のURLを貼り付けてください。",
            justify="left",
        ).grid(row=0, column=0, columnspan=2, padx=10, pady=(10, 6), sticky="w")

        yamap_var = tk.StringVar(master=dialog, value=self.settings["yamap_url"])
        yamareco_var = tk.StringVar(master=dialog,
                                    value=self.settings["yamareco_url"])

        for i, (label, var) in enumerate((("YAMAP", yamap_var),
                                          ("ヤマレコ", yamareco_var)), start=1):
            ttk.Label(dialog, text=label).grid(row=i, column=0,
                                               padx=(10, 4), pady=3, sticky="e")
            ttk.Entry(dialog, textvariable=var, width=55).grid(
                row=i, column=1, padx=(0, 10), pady=3)

        buttons = ttk.Frame(dialog)
        buttons.grid(row=3, column=0, columnspan=2, pady=(6, 10))

        def apply_and_close():
            self.settings["yamap_url"] = yamap_var.get().strip()
            self.settings["yamareco_url"] = yamareco_var.get().strip()
            save_settings(self.settings)
            dialog.destroy()
            self.set_status("リンクURLを保存しました")

        def restore_defaults():
            from .settings import DEFAULTS
            yamap_var.set(DEFAULTS["yamap_url"])
            yamareco_var.set(DEFAULTS["yamareco_url"])

        ttk.Button(buttons, text="保存", command=apply_and_close
                   ).pack(side="left", padx=4)
        ttk.Button(buttons, text="初期値に戻す", command=restore_defaults
                   ).pack(side="left", padx=4)
        ttk.Button(buttons, text="キャンセル", command=dialog.destroy
                   ).pack(side="left", padx=4)

        dialog.grab_set()

    # ===== GPX読み込み =====

    def open_gpx(self):
        initial_dir = os.path.dirname(self.gpx_path) if self.gpx_path else None
        path = filedialog.askopenfilename(
            filetypes=[("GPX files", "*.gpx"), ("All files", "*.*")],
            initialdir=initial_dir,
        )
        if path:
            self.load_gpx(path)

    def load_gpx(self, path: str):
        try:
            data = parse_gpx(path)
        except Exception as e:
            messagebox.showerror("エラー", f"GPXの読み込みに失敗しました\n{e}")
            self.set_status(f"読み込みに失敗しました: {os.path.basename(path)}",
                            "error")
            return

        self.gpx_data = data
        self.gpx_path = path
        self.label_positions = {}
        self.view = None
        self.last_saved_path = None

        # 読み込んだままの軌跡を取っておく。整える設定を変えるたびに
        # ここから作り直すので、何度でもやり直せる。
        self.raw_track = data.track
        self.clean_cuts.clear()
        self._build_cut_list()
        self.apply_cleanup(redraw=False)

        self.lbl_file.config(text=os.path.basename(path))
        self.lbl_saved_path.config(text="まだ保存していません")

        self._build_spot_list()
        self.redraw()
        self._refresh_times_text()
        self._update_step_bar()

        if data.waypoints:
            self.set_status(
                f"スポット {len(data.waypoints)} 件を読み込みました"
                " — 右の「スポット」タブで名前編集、地図上でラベルと青丸をドラッグ調整",
                "ok",
            )
        else:
            # YAMAPから直接ダウンロードしたGPXには地名が入っていない。
            # チェックポイントの貼り付けか、ヤマレコ経由の地名付与で作成できる。
            self.set_status(
                "地名のないGPXです — 「YAMAPのチェックポイントから作成」で"
                "スポットを追加してください"
            )

    # ===== YAMAPのチェックポイントからスポットを作成 =====

    def open_yamap_import(self):
        """貼り付けたチェックポイントからスポットを作るダイアログを開く"""
        if self.gpx_data is None:
            messagebox.showinfo("情報", "先にGPXファイルを開いてください")
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("YAMAPのチェックポイントからスポットを作成")
        dialog.transient(self.root)
        dialog.geometry("720x620")

        ttk.Label(
            dialog, justify="left",
            text="YAMAPの活動日記にあるチェックポイント（コースタイム）欄を\n"
                 "そのままコピーして、下の欄に貼り付けてください。\n"
                 "時刻をもとにGPXの軌跡から座標を割り出してスポットを作ります。",
        ).pack(anchor="w", padx=10, pady=(10, 6))

        paste_font = (self.font_name, 10) if self.font_name else (None, 10)
        text_input = tk.Text(dialog, height=10, font=paste_font)
        text_input.pack(fill="both", expand=True, padx=10)
        text_input.focus_set()

        ttk.Button(dialog, text="解析する",
                   command=lambda: run_parse()).pack(anchor="w", padx=10, pady=6)

        preview_frame = ttk.LabelFrame(dialog, text="作成されるスポット", padding=5)
        preview_frame.pack(fill="both", expand=True, padx=10)

        columns = ("time", "category", "name")
        tree = ttk.Treeview(preview_frame, columns=columns, show="headings",
                            height=8)
        for col, title, width in (("time", "時刻", 70),
                                  ("category", "種別", 80),
                                  ("name", "スポット名", 400)):
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="w")
        tree_scroll = ttk.Scrollbar(preview_frame, orient="vertical",
                                    command=tree.yview)
        tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

        lbl_result = ttk.Label(dialog, text="", anchor="w", justify="left")
        lbl_result.pack(fill="x", padx=10, pady=4)

        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=10, pady=(0, 10))

        parsed: dict = {"waypoints": []}

        def run_parse():
            text = text_input.get("1.0", tk.END)
            checkpoints = parse_checkpoints(text)
            tree.delete(*tree.get_children())
            parsed["waypoints"] = []

            if not checkpoints:
                lbl_result.config(
                    text="チェックポイントを読み取れませんでした。"
                         "時刻とスポット名を含む形でコピーしてください。")
                return

            try:
                waypoints, warnings = build_waypoints(self.gpx_data, checkpoints)
            except ValueError as e:
                lbl_result.config(text=str(e))
                return

            for wp in waypoints:
                tree.insert("", "end", values=(wp.arrival_time[-8:-3], "", wp.name))
            # 種別は解析結果から補う（作成対象と同じ並び）
            named = [cp for cp in checkpoints if cp.time]
            for item, cp in zip(tree.get_children(), named):
                tree.set(item, "category", cp.category)

            parsed["waypoints"] = waypoints
            message = f"{len(waypoints)} 件のスポットを作成できます。"
            if warnings:
                message += "\n注意: " + " / ".join(warnings)
            lbl_result.config(text=message)

        def apply(replace: bool):
            waypoints = parsed["waypoints"]
            if not waypoints:
                messagebox.showinfo("情報", "先に「解析する」を押してください",
                                    parent=dialog)
                return
            if replace:
                self.gpx_data.waypoints = list(waypoints)
            else:
                self.gpx_data.waypoints.extend(waypoints)

            self.label_positions = {}
            self._build_spot_list()
            self.redraw()
            self._refresh_times_text()
            self._update_step_bar()
            dialog.destroy()
            self.set_status(
                f"YAMAPのチェックポイントから {len(waypoints)} 件のスポットを作成しました",
                "ok")

        ttk.Button(buttons, text="置き換えて作成",
                   command=lambda: apply(True)).pack(side="left", padx=4)
        ttk.Button(buttons, text="今のスポットに追加",
                   command=lambda: apply(False)).pack(side="left", padx=4)
        ttk.Button(buttons, text="キャンセル",
                   command=dialog.destroy).pack(side="left", padx=4)

        dialog.grab_set()

    # ===== スポット一覧パネル =====

    def _build_spot_list(self):
        """スポット一覧の行を作り直す"""
        for child in self.spot_list_frame.winfo_children():
            child.destroy()
        self.spot_rows = []

        if self.gpx_data is None or not self.gpx_data.waypoints:
            hint = ("GPXを開くとスポットがここに並びます。"
                    if self.gpx_data is None else
                    "スポットがありません。\n"
                    "「YAMAPのチェックポイントから作成」でまとめて作るか、\n"
                    "「＋ スポットを追加」で地図から1つずつ追加できます。")
            ttk.Label(self.spot_list_frame, style="CardMuted.TLabel",
                      justify="left", text=hint).pack(anchor="w", pady=8)
            return

        for idx, wp in enumerate(self.gpx_data.waypoints):
            if idx:
                ttk.Separator(self.spot_list_frame, orient="horizontal"
                              ).pack(fill="x")

            row = ttk.Frame(self.spot_list_frame, style="Card.TFrame",
                            padding=(0, 3))
            row.pack(fill="x")

            # チェックは見出し（地図／時刻）と同じ固定幅の枠に入れてそろえる
            map_var = tk.BooleanVar(master=self.root, value=wp.show_on_map)
            cell_map = self._fixed_cell(row, COL_CHECK_PX)
            ttk.Checkbutton(
                cell_map, variable=map_var, style="Spot.TCheckbutton",
                command=lambda i=idx: self._on_spot_map_toggle(i)
            ).pack(expand=True)

            text_var = tk.BooleanVar(master=self.root, value=wp.show_in_text)
            cell_text = self._fixed_cell(row, COL_CHECK_PX)
            ttk.Checkbutton(
                cell_text, variable=text_var, style="Spot.TCheckbutton",
                command=lambda i=idx: self._on_spot_text_toggle(i)
            ).pack(expand=True)

            # 時刻・削除・「戻す」は、名前欄より先に場所を確保する。
            # 名前欄は expand で残り幅を占めるため、後から詰めると押し出される。
            # side="right" は先に詰めたものほど右端に来るので、×が一番右。
            ttk.Button(row, text="×", width=2, style="Tool.TButton",
                       command=lambda i=idx: self.delete_spot(i)
                       ).pack(side="right", padx=(2, 0))

            time_str = wp.arrival_time[-8:] if wp.arrival_time else ""
            ttk.Label(row, text=time_str, width=9, anchor="e",
                      style="Card.TLabel").pack(side="right")

            # マーカーを動かしたときだけ「戻す」ボタンを出す
            reset_btn = ttk.Button(
                row, text="戻す", width=5, style="Tool.TButton",
                command=lambda i=idx: self.reset_marker_position(i))

            name_var = tk.StringVar(master=self.root, value=wp.name)
            entry = ttk.Entry(row, textvariable=name_var, width=16)
            entry.pack(side="left", fill="x", expand=True, padx=(2, 4))
            entry.bind("<Return>", lambda e, i=idx: self._on_spot_rename(i))
            entry.bind("<FocusOut>", lambda e, i=idx: self._on_spot_rename(i))

            self.spot_rows.append({
                "map_var": map_var,
                "text_var": text_var,
                "name_var": name_var,
                "reset_btn": reset_btn,
                "entry": entry,
            })
            self._update_spot_row_state(idx)

    def _update_spot_row_state(self, idx: int):
        """行の「戻す」ボタンの表示を、マーカー移動の有無に合わせる"""
        if idx >= len(self.spot_rows):
            return
        btn = self.spot_rows[idx]["reset_btn"]
        if self.gpx_data.waypoints[idx].is_moved:
            # 名前欄より前に詰めて、押し出されないようにする
            btn.pack(side="right", padx=(2, 4),
                     before=self.spot_rows[idx]["entry"])
        else:
            btn.pack_forget()

    def _on_spot_map_toggle(self, idx: int):
        """地図にマーカーを表示するかの切り替え"""
        self.gpx_data.waypoints[idx].show_on_map = self.spot_rows[idx]["map_var"].get()
        self.redraw()

    def _on_spot_text_toggle(self, idx: int):
        """時刻テキストに掲載するかの切り替え"""
        self.gpx_data.waypoints[idx].show_in_text = self.spot_rows[idx]["text_var"].get()
        self._refresh_times_text()

    def _on_spot_rename(self, idx: int):
        wp = self.gpx_data.waypoints[idx]
        new_name = self.spot_rows[idx]["name_var"].get().strip()
        if not new_name or new_name == wp.name:
            return
        wp.name = new_name
        self.redraw()
        self._refresh_times_text()

    # ===== 軌跡を整える =====

    def _clean_settings(self) -> CleanSettings:
        return CleanSettings(
            enabled=self.clean_enabled_var.get(),
            drop_jumps=self.clean_jumps_var.get(),
            merge_stops=self.clean_stops_var.get(),
            smooth_level=self.clean_smooth_var.get(),
            cuts=list(self.clean_cuts),
        )

    def apply_cleanup(self, redraw: bool = True):
        """読み込んだままの軌跡から、整えた軌跡を作り直す。

        元の軌跡 (raw_track) は書き換えない。チェックを外せば
        いつでも元に戻せるようにするため。
        """
        if self.gpx_data is None or self.raw_track is None:
            return
        result = clean(self.raw_track, self._clean_settings())
        self.gpx_data.track = result.track
        # ならすと線が短くなるので、距離はならす前のものから計算する
        self.gpx_data.stats_track = (
            None if result.measure_track is result.track else result.measure_track)

        if self.clean_enabled_var.get():
            self.lbl_clean.config(
                text=f"{result.summary()}／{len(self.raw_track)}点 → "
                     f"{len(result.track)}点")
        else:
            self.lbl_clean.config(text="")

        # 軌跡が変わるとラベルの手動調整位置がずれるので、
        # 表示範囲だけ残してラベルは自動配置に戻す
        self.label_positions = {}
        if redraw:
            self.redraw()

    def start_pick_cut(self):
        """消したい区間を地図上の2クリックで指定する"""
        if self.render is None or self.gpx_data is None:
            self.set_status("先にGPXを読み込んでください")
            return
        if self._cut_cid is not None:          # 二重に押されたら取り消す
            self.cancel_pick_cut()
            return

        self._cut_first = None
        self.cut_btn.configure(text="指定をやめる")
        self.set_status("消したい区間の【始め】を軌跡の上でクリックしてください")

        def on_click(event):
            if event.inaxes is None or event.xdata is None or event.ydata is None:
                return
            self._pick_cut_point(event.xdata, event.ydata)

        self._cut_cid = self.render.figure.canvas.mpl_connect(
            "button_press_event", on_click)

    def cancel_pick_cut(self):
        """区間指定のクリック待ちを解除する"""
        if self._cut_cid is None:
            return
        if self.render is not None:
            self.render.figure.canvas.mpl_disconnect(self._cut_cid)
        self._cut_cid = None
        self._cut_first = None
        self.cut_btn.configure(text="範囲をクリックで指定")

    def _pick_cut_point(self, x: float, y: float):
        """クリックされた点を軌跡に当てて、区間の始め／終わりを決める。

        x, y は回転後の座標なので、回転前に戻してから軌跡に吸着させる。
        消す範囲は「今表示している軌跡」ではなく元の軌跡で決める。
        整え方を変えても、消した区間がずれないようにするため。
        """
        lons, lats, _ = rotate_points(
            [x], [y], -self.render.angle_deg, center=self.render.center)
        idx = nearest_track_index(self.raw_track, lats[0], lons[0])
        stamp = self.raw_track["time_jst_str"].loc[idx]
        if not stamp:
            self.set_status("この軌跡には時刻が無いので、区間を指定できません",
                            "error")
            self.cancel_pick_cut()
            return

        if self._cut_first is None:
            self._cut_first = stamp
            self.set_status(f"始め {stamp[11:16]} ／ 次に【終わり】を"
                            "クリックしてください")
            return

        a, b = sorted([self._cut_first, stamp])
        self.cancel_pick_cut()
        if a == b:
            self.set_status("同じ場所が2回選ばれました。区間を指定しなおしてください")
            return

        self.clean_cuts.append((a, b))
        # 区間を消すのは「整える」の一部なので、切っていなければ入れておく
        if not self.clean_enabled_var.get():
            self.clean_enabled_var.set(True)
        self._build_cut_list()
        self.apply_cleanup()
        self.set_status(f"{a[11:16]}〜{b[11:16]} の記録を取り除きました")

    def remove_cut(self, idx: int):
        """消した区間を1つ戻す"""
        if idx >= len(self.clean_cuts):
            return
        a, b = self.clean_cuts.pop(idx)
        self._build_cut_list()
        self.apply_cleanup()
        self.set_status(f"{a[11:16]}〜{b[11:16]} を元に戻しました")

    def clear_cuts(self):
        """消した区間をすべて戻す"""
        if not self.clean_cuts:
            self.set_status("消している区間はありません")
            return
        n = len(self.clean_cuts)
        self.clean_cuts.clear()
        self._build_cut_list()
        self.apply_cleanup()
        self.set_status(f"{n}件の区間を元に戻しました")

    def _build_cut_list(self):
        """消した区間の一覧を作り直す"""
        for child in self.cut_list.winfo_children():
            child.destroy()
        for i, (a, b) in enumerate(self.clean_cuts):
            row = ttk.Frame(self.cut_list, style="Card.TFrame")
            row.pack(anchor="w", fill="x", pady=1)
            ttk.Label(row, text=f"{a[11:16]} 〜 {b[11:16]}",
                      style="CardMuted.TLabel").pack(side="left")
            ttk.Button(row, text="戻す", width=5, style="Tool.TButton",
                       command=lambda k=i: self.remove_cut(k)
                       ).pack(side="left", padx=(8, 0))

    # ===== スポットの追加・削除・並べ替え =====

    def start_add_spot(self):
        """地図をクリックしてスポットを追加する（クリック待ちに入る）"""
        if self.render is None or self.gpx_data is None:
            self.set_status("先にGPXを読み込んでください")
            return
        if self._add_spot_cid is not None:      # 二重に押されたら取り消す
            self.cancel_add_spot()
            return

        canvas = self.render.figure.canvas
        self.add_spot_btn.configure(text="追加をやめる")
        self.set_status(
            "地図上でスポットにしたい場所をクリックしてください"
            "（軌跡の上に吸着します。もう一度ボタンを押すと取り消し）")

        def on_click(event):
            if event.inaxes is None:
                return
            if event.xdata is None or event.ydata is None:
                return
            self._finish_add_spot(event.xdata, event.ydata)

        self._add_spot_cid = canvas.mpl_connect("button_press_event", on_click)

    def cancel_add_spot(self):
        """スポット追加のクリック待ちを解除する"""
        if self._add_spot_cid is None:
            return
        if self.render is not None:
            self.render.figure.canvas.mpl_disconnect(self._add_spot_cid)
        self._add_spot_cid = None
        self.add_spot_btn.configure(text="＋ スポットを追加")

    def _finish_add_spot(self, x: float, y: float):
        """クリックされた位置にスポットを作る。

        x, y は回転後の座標なので、回転前に戻してから軌跡に吸着させる。
        """
        self.cancel_add_spot()
        lons, lats, _ = rotate_points(
            [x], [y], -self.render.angle_deg, center=self.render.center)

        wp = make_waypoint_at(self.gpx_data, lats[0], lons[0], "新しいスポット")
        self.gpx_data.waypoints.append(wp)
        idx = len(self.gpx_data.waypoints) - 1

        self._build_spot_list()
        self._refresh_times_text()
        self.redraw()

        # 名前はすぐ打ち替えたいので、入力欄を選択状態にしておく
        entry = self.spot_rows[idx]["entry"]
        entry.focus_set()
        entry.select_range(0, tk.END)

        time_str = wp.arrival_time[-8:] if wp.arrival_time else "時刻なし"
        self.set_status(
            f"スポットを追加しました（到着 {time_str}）— 名前を入力してください")

    def delete_spot(self, idx: int):
        """スポットを1件消す"""
        if self.gpx_data is None or idx >= len(self.gpx_data.waypoints):
            return
        name = self.gpx_data.waypoints[idx].name
        del self.gpx_data.waypoints[idx]

        # 消した位置より後ろは1つずつ前に詰まる
        count = len(self.gpx_data.waypoints) + 1
        self._remap_label_positions(
            {i: (i if i < idx else i - 1) for i in range(count) if i != idx})

        self._build_spot_list()
        self._refresh_times_text()
        self.redraw()
        self.set_status(f"「{name}」を削除しました"
                        "（GPXを開き直すと元に戻ります）")

    def sort_spots_by_time(self):
        """スポットを到着時刻の早い順に並べ替える"""
        if self.gpx_data is None or not self.gpx_data.waypoints:
            return
        order = sort_by_arrival(self.gpx_data.waypoints)
        if order == list(range(len(order))):
            self.set_status("すでに時刻順に並んでいます")
            return

        self.gpx_data.waypoints = [self.gpx_data.waypoints[i] for i in order]
        self._remap_label_positions({old: new for new, old in enumerate(order)})

        self._build_spot_list()
        self._refresh_times_text()
        self.redraw()
        self.set_status("スポットを到着時刻の順に並べ替えました")

    def _remap_label_positions(self, old_to_new: dict[int, int]):
        """スポットの並びが変わったとき、ラベル位置の対応をつけ直す。

        label_positions はスポットの添字で引いているため、削除や
        並べ替えのあとに直さないと、別のスポットのラベルが動いてしまう。
        """
        self.label_positions = {
            old_to_new[i]: pos
            for i, pos in self.label_positions.items()
            if i in old_to_new
        }

    def _refresh_times_text(self):
        if self.gpx_data is None:
            return
        self.text_box.delete("1.0", tk.END)
        self.text_box.insert(tk.END, format_waypoint_times(self.gpx_data.waypoints))

    # ===== 描画 =====

    def _current_settings(self) -> RenderSettings:
        return RenderSettings(
            angle_deg=self.rotation_var.get(),
            arrow=self._current_arrow(),
            view=self.view,
            show_compass=self.compass_var.get(),
            preview_background=self.preview_background,
        )

    def _current_arrow(self) -> Arrow | None:
        x_str = self.arrow_x_var.get().strip()
        y_str = self.arrow_y_var.get().strip()
        if not x_str or not y_str:
            return None
        try:
            return Arrow(
                x=float(x_str),
                y=float(y_str),
                angle_deg=float(self.arrow_angle_var.get() or 0),
            )
        except ValueError:
            return None

    def redraw(self):
        """現在の設定で再描画する。ドラッグ調整したラベル位置は維持される。"""
        if self.gpx_data is None:
            self.set_status("先にGPXファイルを開いてください")
            return

        try:
            settings = self._current_settings()
        except (tk.TclError, ValueError):
            messagebox.showerror("エラー", "回転は数値で指定してください")
            return

        # 古いキャンバスへのドラッグ状態を引きずらない。
        # 再描画でキャンバスを作り直すため、スポット追加のクリック待ちも
        # ここで解除する（接続先のキャンバスが消えてしまうため）。
        self._drag_item = None
        self._marker_item = None
        self._pan_start = None
        self._edge_drag = None
        self.cancel_add_spot()
        self.cancel_pick_cut()

        self.render = render_map(
            self.gpx_data, settings,
            font=self.font_name,
            label_positions=self.label_positions,
        )
        self._mount_canvas()
        self._schedule_poster_preview()

    def _mount_canvas(self):
        if self.canvas_tk is not None:
            self.canvas_tk.get_tk_widget().destroy()
            self.canvas_tk = None

        # GPXを読み込んだら空状態を地図プレビューに差し替える。
        # winfo_ismapped() はウィンドウが表示される前だと0を返すので、
        # 配置されているかは winfo_manager() で判定する。
        self.empty_frame.pack_forget()
        if not self.panel_img.winfo_manager():
            self.panel_img.pack(fill="both", expand=True)

        self.canvas_tk = FigureCanvasTkAgg(self.render.figure,
                                           master=self.panel_img)
        self.canvas_tk.draw()
        self.canvas_tk.get_tk_widget().pack(fill="both", expand=True)

        canvas = self.render.figure.canvas
        canvas.mpl_connect("button_press_event", self._on_press)
        canvas.mpl_connect("motion_notify_event", self._on_motion)
        canvas.mpl_connect("button_release_event", self._on_release)
        canvas.mpl_connect("scroll_event", self._on_scroll)

    # ===== 回転・表示範囲 =====

    def set_rotation(self, angle: int):
        angle = angle % 360
        if angle != self.rotation_var.get():
            # 回転すると座標系が変わるため、ラベルの手動調整と表示範囲はリセット
            self.label_positions = {}
            self.view = None
        self.rotation_var.set(angle)
        self.entry_rotation.delete(0, tk.END)
        self.entry_rotation.insert(0, str(angle))
        self.redraw()

    def apply_custom_rotation(self):
        try:
            angle = int(self.entry_rotation.get())
        except ValueError:
            messagebox.showerror("エラー", "回転角は整数（度）で指定してください")
            return
        self.set_rotation(angle)

    def reset_view(self):
        """表示範囲を初期状態（自動計算）に戻す"""
        self.view = None
        if self.gpx_data is not None:
            self.redraw()

    def _save_current_view(self):
        """現在の表示範囲を記録し、再描画後も維持されるようにする"""
        ax = self.render.ax
        x_min, x_max = ax.get_xlim()
        y_min, y_max = ax.get_ylim()
        self.view = (x_min, x_max, y_min, y_max)

    # ===== マウス操作（ラベルのドラッグ／地図の移動・拡縮） =====

    # キャンバス端の「つかめる」幅（ピクセル）
    EDGE_GRAB_PX = 14

    def _edges_at(self, event) -> set:
        """カーソルがキャンバスのどの端の近くにあるかを返す"""
        if self.render is None or event.x is None or event.y is None:
            return set()
        bb = self.render.ax.bbox
        t = self.EDGE_GRAB_PX
        if not (bb.x0 - t <= event.x <= bb.x1 + t and
                bb.y0 - t <= event.y <= bb.y1 + t):
            return set()
        edges = set()
        if abs(event.x - bb.x0) < t:
            edges.add("left")
        if abs(event.x - bb.x1) < t:
            edges.add("right")
        if abs(event.y - bb.y0) < t:
            edges.add("bottom")
        if abs(event.y - bb.y1) < t:
            edges.add("top")
        return edges

    def _on_press(self, event):
        if self.render is None:
            return
        if event.x is None or event.y is None:
            return
        # スポット追加のクリック待ち中は、ドラッグ操作を始めさせない
        if self._add_spot_cid is not None:
            return

        # キャンバスの端なら余白調整ドラッグ（軸の外側でもつかめる）
        edges = self._edges_at(event)
        if edges:
            ax = self.render.ax
            bb = ax.bbox
            self._edge_drag = (
                edges,
                (*ax.get_xlim(), *ax.get_ylim()),
                (bb.x0, bb.x1, bb.y0, bb.y1),
            )
            return

        if event.inaxes is None:
            return

        # ラベルへのヒットを判定（ラベルのドラッグを優先）
        renderer = event.canvas.get_renderer()
        for item in self.render.labels:
            bbox = item.text.get_window_extent(renderer)
            if bbox.contains(event.x, event.y):
                if event.xdata is None or event.ydata is None:
                    return
                x0, y0 = item.text.get_position()
                self._drag_item = item
                self._drag_offset = (x0 - event.xdata, y0 - event.ydata)
                return

        # マーカー（青丸）をつかんだら位置の移動
        marker = self._marker_at(event)
        if marker is not None:
            self._marker_item = marker
            return

        # どれでもなければ地図の移動（パン）
        ax = self.render.ax
        self._pan_start = (event.x, event.y, ax.get_xlim(), ax.get_ylim())

    def _marker_at(self, event):
        """カーソル位置にあるマーカーを返す（無ければ None）"""
        if self.render is None or event.x is None or event.y is None:
            return None
        hit = None
        best = MARKER_GRAB_PX ** 2
        for item in self.render.labels:
            px, py = self.render.ax.transData.transform(
                (item.anchor_x, item.anchor_y))
            d2 = (px - event.x) ** 2 + (py - event.y) ** 2
            if d2 <= best:
                best = d2
                hit = item
        return hit

    def _on_motion(self, event):
        if self._drag_item is not None:
            self._move_label(event)
        elif self._marker_item is not None:
            self._move_marker(event)
        elif self._edge_drag is not None:
            self._resize_edges(event)
        elif self._pan_start is not None:
            self._pan_map(event)
        else:
            self._update_cursor(event)

    def _update_cursor(self, event):
        """端の近くではリサイズカーソルにして、つかめることを示す"""
        if self.canvas_tk is None:
            return
        edges = self._edges_at(event)
        if {"left", "right"} & edges and {"top", "bottom"} & edges:
            cursor = "sizing"
        elif {"left", "right"} & edges:
            cursor = "sb_h_double_arrow"
        elif {"top", "bottom"} & edges:
            cursor = "sb_v_double_arrow"
        elif self._marker_at(event) is not None:
            cursor = "hand2"
        else:
            cursor = ""
        widget = self.canvas_tk.get_tk_widget()
        if widget.cget("cursor") != cursor:
            widget.config(cursor=cursor)

    def _resize_edges(self, event):
        """キャンバス端のドラッグで表示範囲（余白）を調整する"""
        if event.x is None or event.y is None:
            return
        edges, (x_min, x_max, y_min, y_max), (bx0, bx1, by0, by1) = self._edge_drag
        ax = self.render.ax

        # ドラッグ開始時の座標系でピクセル→データ座標に変換
        data_x = x_min + (event.x - bx0) * (x_max - x_min) / (bx1 - bx0)
        data_y = y_min + (event.y - by0) * (y_max - y_min) / (by1 - by0)

        min_w = (x_max - x_min) * 0.05
        min_h = (y_max - y_min) * 0.05

        new_x_min, new_x_max = x_min, x_max
        new_y_min, new_y_max = y_min, y_max
        if "left" in edges:
            new_x_min = min(data_x, x_max - min_w)
        if "right" in edges:
            new_x_max = max(data_x, x_min + min_w)
        if "bottom" in edges:
            new_y_min = min(data_y, y_max - min_h)
        if "top" in edges:
            new_y_max = max(data_y, y_min + min_h)

        ax.set_xlim(new_x_min, new_x_max)
        ax.set_ylim(new_y_min, new_y_max)
        event.canvas.draw_idle()

    def _move_label(self, event):
        item = self._drag_item
        if event.inaxes is None:
            return
        if event.xdata is None or event.ydata is None:
            return

        new_x = event.xdata + self._drag_offset[0]
        new_y = event.ydata + self._drag_offset[1]

        # マーカーの真上に近づいたらX座標をスナップ（引き出し線が垂直になる）
        ax = self.render.ax
        snap_threshold = (ax.get_xlim()[1] - ax.get_xlim()[0]) * SNAP_RATIO
        if abs(new_x - item.anchor_x) < snap_threshold:
            new_x = item.anchor_x

        item.text.set_position((new_x, new_y))
        item.line.set_data([item.anchor_x, new_x], [item.anchor_y, new_y])
        event.canvas.draw_idle()

    def _move_marker(self, event):
        """マーカー（青丸）をドラッグで移動し、引き出し線を追従させる"""
        item = self._marker_item
        if event.inaxes is None:
            return
        if event.xdata is None or event.ydata is None:
            return

        item.anchor_x = event.xdata
        item.anchor_y = event.ydata
        item.marker.set_offsets([[item.anchor_x, item.anchor_y]])

        label_x, label_y = item.text.get_position()
        item.line.set_data([item.anchor_x, label_x], [item.anchor_y, label_y])
        event.canvas.draw_idle()

    def _pan_map(self, event):
        if event.x is None or event.y is None:
            return
        px0, py0, (x_min, x_max), (y_min, y_max) = self._pan_start
        ax = self.render.ax

        # ピクセル移動量をデータ座標に換算して表示範囲をずらす
        dx = (event.x - px0) * (x_max - x_min) / ax.bbox.width
        dy = (event.y - py0) * (y_max - y_min) / ax.bbox.height
        ax.set_xlim(x_min - dx, x_max - dx)
        ax.set_ylim(y_min - dy, y_max - dy)
        event.canvas.draw_idle()

    def _on_release(self, event):
        if self._drag_item is not None:
            # 位置を記録して、再描画後も維持する
            x, y = self._drag_item.text.get_position()
            self.label_positions[self._drag_item.index] = (x, y)
            self._drag_item = None
        if self._marker_item is not None:
            self._store_marker_position(self._marker_item)
            self._marker_item = None
        if self._pan_start is not None:
            self._pan_start = None
            self._save_current_view()
        if self._edge_drag is not None:
            self._edge_drag = None
            self._save_current_view()

    def _store_marker_position(self, item):
        """マーカーの表示位置を回転前の座標に戻して記録する。

        回転前の座標系で持つことで、回転角を変えても移動が保たれる。
        """
        lons, lats, _ = rotate_points(
            [item.anchor_x], [item.anchor_y],
            -self.render.angle_deg, center=self.render.center,
        )
        wp = self.gpx_data.waypoints[item.index]
        wp.moved_lon = lons[0]
        wp.moved_lat = lats[0]
        self._update_spot_row_state(item.index)
        self.set_status(
            f"「{wp.name}」のマーカーを移動しました"
            "（一覧の「戻す」で元の位置に復帰）"
        )

    def reset_marker_position(self, idx: int):
        """1件のマーカー位置をGPX上の座標に戻す"""
        self.gpx_data.waypoints[idx].reset_position()
        self._update_spot_row_state(idx)
        self.redraw()

    def reset_all_marker_positions(self):
        """すべてのマーカー位置をGPX上の座標に戻す"""
        if self.gpx_data is None:
            return
        for idx, wp in enumerate(self.gpx_data.waypoints):
            wp.reset_position()
            self._update_spot_row_state(idx)
        self.redraw()
        self.set_status("すべてのマーカー位置を元に戻しました")

    def _on_scroll(self, event):
        """マウスホイールで拡大縮小（カーソル位置を中心に）"""
        if self.render is None or event.inaxes is None:
            return
        if event.xdata is None or event.ydata is None:
            return

        factor = 0.9 if event.button == "up" else 1.1
        ax = self.render.ax
        x_min, x_max = ax.get_xlim()
        y_min, y_max = ax.get_ylim()
        cx, cy = event.xdata, event.ydata

        ax.set_xlim(cx + (x_min - cx) * factor, cx + (x_max - cx) * factor)
        ax.set_ylim(cy + (y_min - cy) * factor, cy + (y_max - cy) * factor)
        self._save_current_view()
        event.canvas.draw_idle()

    # ===== 矢印 =====

    def pick_arrow_position(self):
        if self.render is None:
            messagebox.showinfo("情報", "先にGPXを読み込んでください")
            return

        canvas = self.render.figure.canvas
        self.set_status("地図上でクリックして矢印の位置を指定してください")

        def on_click(event):
            if event.inaxes and event.xdata is not None and event.ydata is not None:
                self.arrow_x_var.set(f"{event.xdata:.4f}")
                self.arrow_y_var.set(f"{event.ydata:.4f}")
                canvas.mpl_disconnect(cid)
                self.redraw()
                self.set_status(
                    f"矢印を配置しました（X={event.xdata:.4f}, Y={event.ydata:.4f}）"
                    " — 角度を変えて「描画」で向きを調整できます"
                )

        cid = canvas.mpl_connect("button_press_event", on_click)

    def set_arrow_angle(self, angle: int):
        """↑↓←→ボタンから矢印の向きを設定する"""
        self.arrow_angle_var.set(str(angle))
        if self._current_arrow() is not None:
            self.redraw()
        else:
            self.set_status(
                "矢印の位置が未指定です。「位置をクリックで指定」を押して地図をクリックしてください")

    def clear_arrow(self):
        self.arrow_x_var.set("")
        self.arrow_y_var.set("")
        if self.gpx_data is not None:
            self.redraw()

    # ===== 保存 =====

    def save_outputs(self):
        if self.render is None or self.gpx_data is None:
            messagebox.showinfo("情報", "先にGPXファイルを開いてください")
            return

        # 出力先はGPXファイルと同じ場所の output_YYYYMMDD フォルダ
        base_dir = os.path.dirname(os.path.abspath(self.gpx_path))
        output_dir = os.path.join(
            base_dir, f"output_{datetime.now().strftime('%Y%m%d')}"
        )
        os.makedirs(output_dir, exist_ok=True)

        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        img_path = os.path.join(output_dir, f"hiking_track_map_{now_str}.png")
        text_path = os.path.join(output_dir, f"spot_times_{now_str}.txt")

        try:
            save_png(self.render, img_path)
            with open(text_path, "w", encoding="utf-8") as f:
                f.write(self.text_box.get("1.0", tk.END).strip())
        except Exception as e:
            messagebox.showerror("エラー", f"保存中に問題が発生しました\n{e}")
            self.set_status("保存に失敗しました", "error")
            return

        self.last_saved_path = img_path
        self.lbl_saved_path.config(text=f"{img_path}\n{text_path}")
        self._update_step_bar()
        self.set_status(f"保存しました: {os.path.basename(img_path)}", "ok")

        if messagebox.askyesno(
            "保存完了",
            f"画像: {img_path}\nテキスト: {text_path}\n\n保存先のフォルダを開きますか？",
        ):
            self.open_output_folder()

    def pick_poster_photo(self):
        """ポスター版フォトテーマの背景写真を選ぶ。"""
        path = filedialog.askopenfilename(
            title="背景写真を選ぶ",
            filetypes=[("画像", "*.jpg *.jpeg *.png"), ("すべてのファイル", "*.*")])
        if path:
            self.poster_photo_path = path
            self.poster_theme_var.set("フォト")
            self._schedule_poster_preview()
            self.lbl_poster_photo.config(
                text=f"背景写真: {os.path.basename(path)}")

    def _schedule_poster_preview(self):
        """ポスタープレビューの更新を予約する（連続操作では最後だけ描く）。"""
        if self.gpx_data is None:
            return
        if self._poster_preview_job is not None:
            self.root.after_cancel(self._poster_preview_job)
        self._poster_preview_job = self.root.after(
            500, self._draw_poster_preview)

    def _draw_poster_preview(self):
        self._poster_preview_job = None
        if self.gpx_data is None:
            return
        try:
            import io
            from PIL import Image, ImageTk
            themes = {"地形図風": "topo", "ナイト": "night", "フォト": "photo"}
            fig = render_poster(
                self.gpx_data,
                PosterSettings(
                    theme=themes.get(self.poster_theme_var.get(), "topo"),
                    size=self.poster_size_var.get(),
                    title=self.poster_title_var.get().strip(),
                    angle_deg=self._current_settings().angle_deg,
                    background_image=self.poster_photo_path,
                ),
                font=self.font_name,
            )
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=60)
            buf.seek(0)
            img = Image.open(buf).convert("RGB")
            img.thumbnail((330, 330), Image.LANCZOS)
            self._poster_preview_img = ImageTk.PhotoImage(img)
            self.lbl_poster_preview.config(
                image=self._poster_preview_img, text="")
        except Exception:
            # プレビューが描けなくても本体は止めない
            self.lbl_poster_preview.config(
                image="", text="プレビューを描けませんでした。")

    def save_poster_image(self):
        """ポスター版（1枚絵）を保存する。"""
        if self.gpx_data is None:
            messagebox.showinfo("情報", "先にGPXファイルを開いてください")
            return
        themes = {"地形図風": "topo", "ナイト": "night", "フォト": "photo"}
        theme_key = themes.get(self.poster_theme_var.get(), "topo")
        base_dir = os.path.dirname(os.path.abspath(self.gpx_path))
        output_dir = os.path.join(
            base_dir, f"output_{datetime.now().strftime('%Y%m%d')}")
        os.makedirs(output_dir, exist_ok=True)
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        img_path = os.path.join(
            output_dir, f"poster_{theme_key}_{now_str}.png")
        try:
            fig = render_poster(
                self.gpx_data,
                PosterSettings(
                    theme=theme_key,
                    size=self.poster_size_var.get(),
                    title=self.poster_title_var.get().strip(),
                    angle_deg=self.rotation_var.get(),
                    background_image=self.poster_photo_path,
                ),
                font=self.font_name,
            )
            save_poster(fig, img_path)
        except Exception as e:
            messagebox.showerror("エラー", f"保存中に問題が発生しました\n{e}")
            self.set_status("ポスター版の保存に失敗しました", "error")
            return
        self.last_saved_path = img_path
        self.lbl_saved_path.config(text=img_path)
        self._update_step_bar()
        self.set_status(f"保存しました: {os.path.basename(img_path)}", "ok")

    # --- アニメーション ---

    def save_animation(self):
        """軌跡が時間に沿って描かれる動画を書き出す。

        書き出しには数十秒かかるので、別スレッドで走らせて画面が
        固まらないようにする。Tkinter は他スレッドから触れないので、
        進み具合の表示は root.after で本来のスレッドに戻してから行う。
        """
        if self.gpx_data is None:
            messagebox.showinfo("情報", "先にGPXファイルを開いてください")
            return
        if self._anim_running:
            return

        exts = {"MP4（黒背景）": ".mp4", "連番PNG（透過）": ".png",
                "WebM（透過）": ".webm", "GIF": ".gif"}
        ext = exts.get(self.anim_format_var.get(), ".mp4")

        if ext in (".mp4", ".webm") and find_ffmpeg() is None:
            messagebox.showinfo(
                "情報",
                "MP4・WebM の書き出しには ffmpeg が必要ですが、"
                "見つかりませんでした。\n"
                "「GIF」か「連番PNG（透過）」なら、そのまま書き出せます。")
            return

        try:
            duration = max(3.0, min(120.0, float(self.anim_duration_var.get())))
            fps = int(self.anim_fps_var.get())
        except ValueError:
            messagebox.showinfo("情報", "長さは数字で入れてください")
            return

        base_dir = os.path.dirname(os.path.abspath(self.gpx_path))
        output_dir = os.path.join(
            base_dir, f"output_{datetime.now().strftime('%Y%m%d')}")
        os.makedirs(output_dir, exist_ok=True)
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(output_dir, f"animation_{now_str}{ext}")

        anim = AnimationSettings(
            duration_sec=duration, fps=fps,
            show_clock=self.anim_clock_var.get())

        # 今のプレビューと同じ見え方にする（表示範囲・ラベル位置を引き継ぐ）
        try:
            settings = self._current_settings()
        except (tk.TclError, ValueError):
            messagebox.showerror("エラー", "回転は数値で指定してください")
            return
        label_positions = dict(self.label_positions)

        self._anim_running = True
        self.btn_save_output.config(state="disabled", text="書き出し中…")
        self.set_status("アニメーションを書き出しています…", "info")

        # 別スレッドから Tkinter を直接触ると固まることがあるので、
        # 進み具合も結果もキューに入れるだけにして、画面の更新は
        # 本来のスレッド側（_anim_poll）でまとめて行う。
        self._anim_queue = queue.Queue()

        def report(done: int, total: int):
            self._anim_queue.put(("progress", done, total))

        def work():
            try:
                t = TrackAnimation(self.gpx_data, settings,
                                   font=self.font_name,
                                   label_positions=label_positions,
                                   anim=anim)
                path = t.save(out_path, progress=report)
            except Exception as e:
                self._anim_queue.put(("error", e))
            else:
                self._anim_queue.put(("done", path))

        threading.Thread(target=work, daemon=True).start()
        self._anim_poll()

    def _anim_poll(self):
        """書き出しスレッドからの報せを受け取って画面に出す"""
        last_progress = None
        try:
            while True:
                msg = self._anim_queue.get_nowait()
                if msg[0] == "progress":
                    last_progress = msg
                elif msg[0] == "done":
                    self._anim_done(msg[1], None)
                    return
                else:
                    self._anim_done(None, msg[1])
                    return
        except queue.Empty:
            pass

        if last_progress is not None:
            _, done, total = last_progress
            self.set_status(
                f"アニメーションを書き出しています… {done}/{total} フレーム",
                "info")
        self.root.after(100, self._anim_poll)

    def _anim_done(self, path: str | None, error: Exception | None):
        """書き出しが終わったときの後始末（本来のスレッドで呼ぶ）"""
        self._anim_running = False
        self.btn_save_output.config(state="normal", text="保存")
        if error is not None:
            messagebox.showerror("エラー", f"書き出しに失敗しました\n{error}")
            self.set_status("アニメーションの書き出しに失敗しました", "error")
            return
        self.last_saved_path = path
        self.lbl_saved_path.config(text=path)
        self._update_step_bar()
        self.set_status(f"保存しました: {os.path.basename(path)}", "ok")

    def open_output_folder(self):
        """保存先フォルダをファイルマネージャで開く。

        保存済みならその画像を選択した状態で、未保存ならGPXのある場所を開く。
        """
        target = self.last_saved_path
        if target is None or not os.path.exists(target):
            if self.gpx_path is None:
                messagebox.showinfo(
                    "情報", "先にGPXファイルを開くか、画像を保存してください")
                return
            target = os.path.dirname(os.path.abspath(self.gpx_path))

        try:
            reveal_in_file_manager(target)
        except Exception as e:
            messagebox.showerror("エラー", f"フォルダを開けませんでした\n{e}")
            return
        self.set_status(f"フォルダを開きました: {target}")


def main():
    gpx_path = sys.argv[1] if len(sys.argv) > 1 else None
    root = tk.Tk()
    ClimbMapApp(root, gpx_path=gpx_path)
    root.mainloop()


if __name__ == "__main__":
    main()
