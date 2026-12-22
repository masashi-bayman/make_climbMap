"""アプリ画面の配色とttkスタイル。

「山小屋の案内板」をイメージした配色。出力PNG（オレンジのラベル・空色の
マーカー・白い軌跡）と同じ色をアプリ画面にも使い、画面と成果物の
見た目をそろえている。

出力PNGのデザインには影響しない。ここで決めるのはアプリ画面の色だけ。
"""

import tkinter as tk
from tkinter import ttk

# --- カラーパレット -----------------------------------------------------
DEEP_PINE = "#0B3B4D"     # ヘッダー背景・見出し文字
TRAIL_ORANGE = "#F97316"  # 主ボタン・現在のステップ・アクセント
SKY_MARKER = "#0EA5E9"    # マーカー・リンク・副アクセント
PAPER = "#F7F5EF"         # アプリ背景（温かい紙色）
CARD = "#FFFFFF"          # パネル・カード背景
INK = "#1F2937"           # 本文
MUTED = "#6B7280"         # 補足文
BORDER = "#E5E0D5"        # 罫線
PREVIEW_DARK = "#2B2B2B"  # プレビュー背景（暗）
SUCCESS = "#15803D"       # 完了ステータス

# ヘッダー上の押し込み色（Deep Pineより少し明るい／暗い）
_PINE_HOVER = "#15506A"
_ORANGE_HOVER = "#EA6306"

# --- 文字サイズ ---------------------------------------------------------
SIZE_TITLE = 15
SIZE_HEADING = 11
SIZE_BODY = 10
SIZE_SMALL = 9


def font(family: str | None, size: int, bold: bool = False):
    """日本語フォント名（未検出ならNone）からttk用のフォント指定を作る"""
    spec = (family or "TkDefaultFont", size)
    return spec + ("bold",) if bold else spec


def apply(root: tk.Tk, family: str | None) -> ttk.Style:
    """ウィンドウ全体にテーマを適用し、カスタムスタイルを登録する。

    clamテーマを使うのは、OS標準テーマだと環境によってボタンの背景色が
    効かないため。色を素直に反映してくれるclamを基礎にする。
    """
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass  # clamが無い環境でも起動はできるようにする

    root.configure(bg=PAPER)

    body = font(family, SIZE_BODY)
    small = font(family, SIZE_SMALL)
    heading = font(family, SIZE_HEADING, bold=True)

    style.configure(".", background=PAPER, foreground=INK, font=body)
    style.configure("TFrame", background=PAPER)
    style.configure("TLabel", background=PAPER, foreground=INK, font=body)
    style.configure("Muted.TLabel", foreground=MUTED, font=small)
    style.configure("Heading.TLabel", foreground=DEEP_PINE, font=heading)
    style.configure("Card.TFrame", background=CARD)
    style.configure("Card.TLabel", background=CARD, foreground=INK)
    style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED,
                    font=small)

    # --- ボタン ---
    style.configure("TButton", font=body, padding=(10, 5),
                    background=CARD, foreground=INK,
                    bordercolor=BORDER, focuscolor=BORDER,
                    lightcolor=CARD, darkcolor=BORDER)
    style.map("TButton",
              background=[("pressed", BORDER), ("active", "#EFEADF"),
                          ("disabled", PAPER)],
              foreground=[("disabled", "#AFAFAF")])

    style.configure("Primary.TButton", font=font(family, SIZE_BODY, bold=True),
                    background=TRAIL_ORANGE, foreground="#FFFFFF",
                    bordercolor=TRAIL_ORANGE, lightcolor=TRAIL_ORANGE,
                    darkcolor=_ORANGE_HOVER, padding=(14, 6))
    style.map("Primary.TButton",
              background=[("pressed", _ORANGE_HOVER),
                          ("active", _ORANGE_HOVER),
                          ("disabled", "#E4DED2")],
              foreground=[("disabled", "#AFAFAF")])

    style.configure("Secondary.TButton", background=CARD, foreground=DEEP_PINE,
                    bordercolor=BORDER, lightcolor=CARD, darkcolor=BORDER)
    style.map("Secondary.TButton",
              background=[("pressed", BORDER), ("active", "#EFEADF"),
                          ("disabled", PAPER)],
              foreground=[("disabled", "#AFAFAF")])

    # ヘッダー（濃い地）の上に置く小さなボタン
    style.configure("OnPine.TButton", font=small, padding=(8, 3),
                    background=_PINE_HOVER, foreground="#FFFFFF",
                    bordercolor=_PINE_HOVER, lightcolor=_PINE_HOVER,
                    darkcolor=DEEP_PINE)
    style.map("OnPine.TButton",
              background=[("pressed", DEEP_PINE), ("active", "#1C6485"),
                          ("disabled", DEEP_PINE)],
              foreground=[("disabled", "#6D93A5")])

    # プレビュー上のフローティング風ツールバー
    style.configure("Tool.TFrame", background=CARD)
    style.configure("Tool.TButton", font=small, padding=(8, 3),
                    background=CARD, foreground=INK, bordercolor=BORDER,
                    lightcolor=CARD, darkcolor=BORDER)
    style.map("Tool.TButton",
              background=[("pressed", BORDER), ("active", "#EFEADF")])
    style.configure("Tool.TLabel", background=CARD, foreground=MUTED,
                    font=small)
    # 背景切替など「今これが選ばれている」ことを示すトグル
    style.configure("ToolOn.TButton", font=font(family, SIZE_SMALL, bold=True),
                    padding=(8, 3), background=DEEP_PINE, foreground="#FFFFFF",
                    bordercolor=DEEP_PINE, lightcolor=DEEP_PINE,
                    darkcolor=DEEP_PINE)
    style.map("ToolOn.TButton",
              background=[("pressed", DEEP_PINE), ("active", _PINE_HOVER)])

    # --- ステップバー ---
    # 現在地=オレンジ / 完了=緑 / 未到達=グレー
    style.configure("Step.TLabel", font=small, foreground=MUTED,
                    background=PAPER, padding=(8, 3))
    style.configure("StepCurrent.TLabel",
                    font=font(family, SIZE_SMALL, bold=True),
                    foreground="#FFFFFF", background=TRAIL_ORANGE,
                    padding=(8, 3))
    style.configure("StepDone.TLabel", font=small, foreground=SUCCESS,
                    background=PAPER, padding=(8, 3))
    style.configure("StepArrow.TLabel", font=small, foreground=BORDER,
                    background=PAPER, padding=(1, 3))

    # --- その他のウィジェット ---
    style.configure("TNotebook", background=PAPER, bordercolor=BORDER,
                    tabmargins=(2, 4, 2, 0))
    style.configure("TNotebook.Tab", font=body, padding=(14, 6),
                    background=PAPER, foreground=MUTED, bordercolor=BORDER)
    style.map("TNotebook.Tab",
              background=[("selected", CARD)],
              foreground=[("selected", DEEP_PINE)],
              expand=[("selected", (0, 0, 0, 1))])

    style.configure("TEntry", fieldbackground=CARD, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, padding=3)
    style.configure("TCheckbutton", background=CARD, foreground=INK)
    style.map("TCheckbutton", background=[("active", CARD)])
    # オンのときは枠内を空色で塗る。clamのチェック記号はX字で分かりにくいため、
    # 色でもオン・オフが判別できるようにする（空色は地図のマーカーと同じ色）。
    style.configure("Spot.TCheckbutton", background=CARD,
                    indicatorbackground=CARD, indicatorforeground=DEEP_PINE)
    style.map("Spot.TCheckbutton",
              background=[("active", CARD)],
              indicatorbackground=[("selected", SKY_MARKER),
                                   ("!selected", CARD)],
              indicatorforeground=[("selected", "#FFFFFF")])
    style.configure("TLabelframe", background=PAPER, bordercolor=BORDER,
                    lightcolor=PAPER, darkcolor=PAPER)
    style.configure("TLabelframe.Label", background=PAPER,
                    foreground=DEEP_PINE, font=heading)
    style.configure("TScrollbar", background=PAPER, bordercolor=BORDER,
                    troughcolor=PAPER, arrowcolor=MUTED)
    style.configure("Treeview", fieldbackground=CARD, background=CARD,
                    foreground=INK, bordercolor=BORDER, font=body)
    style.configure("Treeview.Heading", font=font(family, SIZE_BODY, bold=True),
                    background=PAPER, foreground=DEEP_PINE)
    style.configure("TSeparator", background=BORDER)

    return style
