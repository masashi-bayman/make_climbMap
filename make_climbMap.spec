# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller のビルド設定。

使い方:
    pip install pyinstaller
    pyinstaller make_climbMap.spec

dist/ に実行ファイルが1つだけできる。Windowsなら make_climbMap.exe で、
Pythonの入っていないPCにコピーしてもそのまま動く。
"""

import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH)
IS_WINDOWS = sys.platform == "win32"


def read_version() -> str:
    """climbmap/__init__.py の __version__ を読む（版番号の出どころを1つにする）"""
    text = (ROOT / "climbmap" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "0.0.0"


VERSION = read_version()


def make_version_file() -> str | None:
    """Windowsの「プロパティ」に出る情報を書いたファイルを作る。

    これが無いと、発行元も説明も空欄の実行ファイルになる。
    Windows以外では使わないので None を返す。
    """
    if not IS_WINDOWS:
        return None
    nums = [int(x) for x in VERSION.split(".")][:3]
    while len(nums) < 4:
        nums.append(0)
    quad = ", ".join(str(n) for n in nums)
    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({quad}), prodvers=({quad}),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('041104b0', [
        StringStruct('CompanyName', 'cho'),
        StringStruct('FileDescription', 'make_climbMap - 登山マップ作成ツール'),
        StringStruct('FileVersion', '{VERSION}'),
        StringStruct('InternalName', 'make_climbMap'),
        StringStruct('LegalCopyright', 'Copyright (c) 2026 cho. MIT License.'),
        StringStruct('OriginalFilename', 'make_climbMap.exe'),
        StringStruct('ProductName', 'make_climbMap'),
        StringStruct('ProductVersion', '{VERSION}'),
      ])
    ]),
    # 041104b0 = 日本語 / Unicode
    VarFileInfo([VarStruct('Translation', [0x0411, 1200])])
  ]
)
"""
    path = ROOT / "build" / "version_info.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return str(path)


# 同梱するファイル。アイコンは実行時に sys._MEIPASS/assets へ展開される
# （climbmap/app.py の _assets_dir がその場所を見る）。
datas = [(str(ROOT / "assets"), "assets")]

# 使っていない重いライブラリを外す。入れたままだと実行ファイルが
# 数十MB大きくなり、起動も遅くなる。
excludes = [
    "PyQt5", "PyQt6", "PySide2", "PySide6", "wx",   # 他のGUIツールキット
    "IPython", "jupyter", "notebook", "nbconvert",  # 対話環境
    "pytest", "sphinx",                             # 開発用
    "matplotlib.tests", "pandas.tests", "numpy.tests",
    "tornado", "zmq",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="make_climbMap",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX圧縮は使わない。ウイルス対策ソフトに誤検知されやすいわりに、
    # 縮むのは数MB程度で割に合わない。
    upx=False,
    runtime_tmpdir=None,
    # コンソールを出さない。出すとGUIの裏に黒い窓が居座る。
    console=False,
    icon=str(ROOT / "assets" / "icon.ico") if IS_WINDOWS else None,
    version=make_version_file(),
)
