#!/usr/bin/env bash
# 初回セットアップ: venvを作成して依存パッケージをインストールする
#
# tkinter と venv は pip では入らない（OSのパッケージ）。
# 足りないまま進むと、起動時に「ModuleNotFoundError: tkinter」という
# 原因の分かりにくいエラーになるので、先に確認して止める。
#
# 別のPythonを使いたいときは PYTHON で指定できる:
#   PYTHON=/usr/bin/python3.11 ./setup.sh
set -e
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"

if ! command -v "$PY" > /dev/null 2>&1; then
    echo "エラー: $PY が見つかりません。Python 3.10以降をインストールしてください。"
    exit 1
fi

echo "使用するPython: $("$PY" -V 2>&1) ($(command -v "$PY"))"

# --- OS側に必要なものが揃っているか確認 ---
missing_apt=""
missing_name=""
if ! "$PY" -c "import tkinter" > /dev/null 2>&1; then
    missing_apt="$missing_apt python3-tk"
    missing_name="$missing_name tkinter(GUI)"
fi
if ! "$PY" -c "import venv" > /dev/null 2>&1; then
    missing_apt="$missing_apt python3-venv"
    missing_name="$missing_name venv"
fi

if [ -n "$missing_apt" ]; then
    echo
    echo "セットアップできません。次のものがOS側に足りません:$missing_name"
    echo "これらは pip では入りません。OSのパッケージとして入れてください。"
    echo
    if command -v apt-get > /dev/null 2>&1; then
        echo "  Raspberry Pi OS / Debian / Ubuntu:"
        echo "    sudo apt update && sudo apt install -y$missing_apt"
    elif command -v dnf > /dev/null 2>&1; then
        echo "  Fedora: sudo dnf install -y python3-tkinter"
    elif command -v pacman > /dev/null 2>&1; then
        echo "  Arch:   sudo pacman -S --needed tk"
    elif [ "$(uname)" = "Darwin" ]; then
        echo "  macOS:  brew install python-tk"
        echo "          （python.org版のPythonならtkinterは同梱されています）"
    fi
    echo
    echo "入れ終わったら、もう一度 ./setup.sh を実行してください。"
    exit 1
fi

# --- venvと依存パッケージ ---
if [ ! -d .venv ]; then
    echo "venvを作成しています..."
    "$PY" -m venv .venv
fi

echo "依存パッケージをインストールしています..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

# --- 日本語フォントの確認（無くても起動はできるので警告のみ） ---
if ! .venv/bin/python -c "
import sys
sys.path.insert(0, '.')
from climbmap.fonts import find_japanese_font
sys.exit(0 if find_japanese_font() else 1)
" > /dev/null 2>&1; then
    echo
    echo "注意: 日本語フォントが見つかりませんでした。"
    echo "このままだと地図の地名が豆腐（□）になります。"
    if command -v apt-get > /dev/null 2>&1; then
        echo "  sudo apt install -y fonts-noto-cjk"
    elif command -v dnf > /dev/null 2>&1; then
        echo "  sudo dnf install -y google-noto-sans-cjk-fonts"
    fi
fi

echo
echo "セットアップ完了！ ./run.sh でアプリを起動できます。"
