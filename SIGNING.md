# コードサイニングの進め方（無料）

## いま入れたもの（workflow.patch）

- GitHub Artifact Attestations: exeに「このリポジトリのこのコミット・
  このワークフローで作られた」来歴へSigstore署名。公開リポジトリは無料。
- `SHA256SUMS.txt` をリリースに同梱。
- リリースノートに検証方法を明記。

SmartScreenの警告はこれでは消えない。出所と改竄なしの証拠であり、
下のSignPath申請時の材料にもなる。

## 本命: SignPath Foundation への申請

条件の照合（2026-12-23確認、https://signpath.org/terms.html）:

| 条件 | 状態 |
|---|---|
| OSI承認ライセンス（商用デュアルなし） | MIT ✓ |
| 署名する形式で既にリリース済み | exeリリース済み ✓ |
| ダウンロードページに機能説明 | README・リリースノート ✓ |
| 独自コードのみ署名 | ✓（依存は同梱のみ） |
| 検証可能な自動ビルド | GitHub Actions ✓ |
| GitHubとSignPathのMFA | 要確認（choの作業） |
| Code signing policy の掲載 | 下書きあり。承認後にREADMEとリリースへ |
| exeのメタデータ（製品名・バージョン） | specとワークフロー検査で済み ✓ |
| 検証可能な評判 | **ここが懸念**。スター0・公開直後は保留の可能性あり |

申請先: https://about.signpath.io/product/open-source
（"Apply for Free Code Signing" から。masashi-bayman アカウントの持ち主が申請する）

申請文の下書き:

> make_climbMap is a free, open-source (MIT) desktop app that turns GPX tracks
> from YAMAP/yamareco into labeled hiking route map images (transparent PNG)
> and arrival-time text, mainly for overlaying on hiking videos. It also runs
> in the browser. The Windows executable is built by GitHub Actions from this
> repository and published on GitHub Releases, with build provenance
> attestations and SHA256 checksums. The app processes GPX files locally only
> and sends no data anywhere.
> Repository: https://github.com/masashi-bayman/make_climbMap

承認後にREADMEとリリースページへ載せる Code signing policy:

> ## Code signing policy
>
> Free code signing provided by [SignPath.io](https://about.signpath.io/),
> certificate by [SignPath Foundation](https://signpath.org/).
>
> - Committers and reviewers: the repository owner
> - Approvers: the repository owner
>
> This program will not transfer any information to other networked systems
> unless specifically requested by the user or the person installing or
> operating it.

承認後のワークフロー変更（そのときに実施）:

1. SignPath側でプロジェクト・artifact configuration（exe単体）・
   signing policy を作り、GitHubを trusted build system に登録する。
2. `SIGNPATH_API_TOKEN` をリポジトリのSecretsへ入れる。
3. ワークフローの upload-artifact の後に
   `signpath/github-action-submit-signing-request` を足し、
   署名済みexeをダウンロードしてから attestation・SHA256・リリース添付を行う。
   （attestationは署名後の最終バイナリに対して付けること）
4. リリースごとに SignPath 側で手動承認が要る。発行者表示は
   「SignPath Foundation」になる。署名直後でもSmartScreen警告は
   評判が貯まるまで出うる。

## 評判を貯めるために並行してやること

- READMEの作例をポスター版の実物画像に差し替える
- ブラウザ版への導線をリリースノートとREADME冒頭に置く（済み）
- 登山・動画編集のコミュニティで紹介する（利用実績が申請材料になる）
