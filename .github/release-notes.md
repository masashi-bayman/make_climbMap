YAMAPのGPXとチェックポイントから、地名入りの登山マップ画像（透過PNG）と
到着時刻テキストを作るデスクトップアプリです。

## ダウンロード

下の **Assets** から `make_climbMap.exe` をダウンロードしてください。
Pythonのインストールは不要です。ダブルクリックで起動します。

インストール不要で試せる[**ブラウザ版**](https://masashi-bayman.github.io/make_climbMap/)もあります。

## ⚠ 初回起動時の警告について

「**WindowsによってPCが保護されました**」と表示されることがあります。

**ウイルスが検出されたわけではありません。**
コードサイニング証明書（有料）を付けていないため、Windowsが
「発行元が不明なアプリ」として扱うためです。

起動するには:

1. 「**詳細情報**」をクリック
2. 「**実行**」をクリック

気になる場合は、[ソースコード](https://github.com/masashi-bayman/make_climbMap)から
直接動かすこともできます。手順はREADMEに書いてあります。

## exeの出所を確かめる方法

配布しているexeは、このリポジトリのソースからGitHub Actionsで自動ビルドされ、
来歴証明（attestation）が付いています。改竄されていないことは次のどちらでも
確かめられます。

- SHA256: 同梱の `SHA256SUMS.txt` と、PowerShellの
  `Get-FileHash make_climbMap.exe` の結果を比べる
- 来歴証明: [GitHub CLI](https://cli.github.com/) で
  `gh attestation verify make_climbMap.exe -R masashi-bayman/make_climbMap`

## できること

- YAMAPのGPXと**チェックポイントの貼り付け**だけで地名入りの地図を作成
  （ヤマレコでの地名付与も引き続き利用可能）
- 地名ラベル・スポットのマーカーを**ドラッグで自由に配置**
- 地図の移動・拡大縮小・余白調整を**すべてマウス操作**で
- 動画編集ソフトに重ねられる**透過PNG**と、説明欄に貼れる**到着時刻テキスト**を出力

## プライバシー

本ツールは利用者のデータを外部に送信しません。
GPXの読み込み、地図の描画、ファイルの保存はすべて手元のPCの中だけで行われます。

---

使い方の詳細は [README](https://github.com/masashi-bayman/make_climbMap#readme) をご覧ください。
