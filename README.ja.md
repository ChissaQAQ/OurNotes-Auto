<div align="center">

<img src="docs/ui/icon.png" alt="アイコン" width="72">

# OurNotes-Auto

Windows の MuMu で『BanG Dream! Our Notes』を自動演奏。グローバル版と日本版に対応しています。

[![最新バージョン](https://img.shields.io/github/v/release/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)
[![ダウンロード数](https://img.shields.io/github/downloads/ChissaQAQ/OurNotes-Auto/total)](https://github.com/ChissaQAQ/OurNotes-Auto/releases)
[![Star](https://img.shields.io/github/stars/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/stargazers)
[![ライセンス](https://img.shields.io/github/license/ChissaQAQ/OurNotes-Auto)](LICENSE)

[简体中文](README.md) | [繁體中文](README.zh-TW.md) | [English](README.en.md) | **日本語** | [한국어](README.ko.md)

**[ダウンロード](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest) · [クイックスタート](#クイックスタート) · [使い方](docs/ja/usage.md) · [コマンドライン](docs/ja/cli.md) · [不具合の報告](https://github.com/ChissaQAQ/OurNotes-Auto/issues)**

</div>

> [!WARNING]
> **自動化ツールの使用はゲームの利用規約に違反する可能性が高く、アカウントの警告・制限・BAN につながるおそれがあります。その結果はすべて利用者の自己責任です。**
> イベントランキングや対戦など、他のプレイヤーに影響する場面では使わないでください。メインアカウントで危険を冒すのも避けてください

本ソフトウェアは無料のオープンソースです。使用前に[利用規約](TERMS_OF_SERVICE.md)（中国語）をお読みください。お金を払って入手した場合は転売されたものです。返金を求め、販売者を通報してください。

<details>
<summary>⚠️ リスクについて</summary>

- 本プロジェクトは学習と技術研究のみを目的としています。Bushiroad、Craft Egg、bilibili およびゲームのいかなる運営元とも無関係であり、その許可や承認も受けていません
- 本ツールが有料アイテム（スター）を自分から消費することはありませんが、画面の認識を誤る可能性はあります。ポップアップと LB の設定に注意してください（[ゲーム内設定](docs/ja/usage.md#ゲーム内設定)を参照）。アイテムのブーストドリンクを使うのは「LB不足時にアイテムで補充」をオンにしたときだけです
- 本ソフトが常に正常に動作することや、すべての要望を満たすことは保証できません。たとえば、ゲームの更新後に一部のボタンを認識できなくなることがあります。

</details>

## 画面イメージ

<p align="center">
  <a href="docs/ui/guide/mxu-ja.png"><img src="docs/ui/guide/mxu-ja.png" alt="MXU タスク一覧" width="560"></a><br>
  <sub>MXU のタスク一覧の例です。画像をクリックすると拡大できます。</sub>
</p>

譜面に沿ってタップし、最初のノーツでタイミングを合わせます。リザルトの FAST/SLOW を基に次回以降のズレを補正します。録音は不要です。

## クイックスタート

**動作環境**　Windows x64、MuMu Player 12。推奨解像度は 1280 × 720、フレームレートは 60 FPS 以上です。

1. **フルパッケージを入手する**　[最新版](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest) から末尾が `-win-x64-MXU.zip` のファイルを選び、専用フォルダーに展開します。Python は同梱されています。`-app.zip` と `update.json` は自動更新用です。
2. **接続する**　MuMu を起動し、ゲームに一度ログインします。`mxu.exe` を開き、初回の案内を読んでから接続設定で MuMu と対象のインスタンスを選びます。
3. **ゲームを設定する**　ノーツ速度を **5.00** にし、MV をオフにして暗い静止背景を使います。サーバーは自動判別されます。韓国語の場合は **한국어** を手動で選択してください。[ゲーム内設定](docs/ja/usage.md#ゲーム内設定)
4. **まず 1 回試す**　フリーライブの選曲画面で「繰り返しプレイ」を追加します。現在の曲と難易度を選び、回数を **1** に設定します。消費 LB を確認してから開始してください。

MXU には [VC++ 2015–2022 ランタイム](https://aka.ms/vs/17/release/vc_redist.x64.exe) と WebView2（Windows 10/11 には通常プリインストール済み） が必要です。

## タスク一覧

| 目的 | MXU で追加するタスク |
|---|---|
| 起動と切り替え | [ゲーム起動](docs/ja/usage.md#ゲーム起動) · [サーバー切替](docs/ja/usage.md#サーバー切替) · [アカウント切替](docs/ja/usage.md#アカウント切替) |
| フリーライブ | [繰り返しプレイ](docs/ja/usage.md#繰り返しプレイ) · [LB消化](docs/ja/usage.md#lb消化) · [放置周回](docs/ja/usage.md#放置周回) · [AP埋め](docs/ja/usage.md#ap埋め) |
| 期間限定イベント | [チャレンジライブ](docs/ja/usage.md#チャレンジライブ) · [トライアルライブ](docs/ja/usage.md#トライアルライブ) · [放置周回（トライアルライブ）](docs/ja/usage.md#放置周回トライアルライブ) |
| 対戦 | [撃奏ライブ](docs/ja/usage.md#撃奏ライブ) · [撃奏アリーナ](docs/ja/usage.md#撃奏アリーナ) · [放置周回（撃奏アリーナ）](docs/ja/usage.md#放置周回撃奏アリーナ) |
| デイリー報酬 | [デイリー受け取り](docs/ja/usage.md#デイリー受け取り) · [広告を見る](docs/ja/usage.md#広告を見る) |
| ツールと終了 | [ゲーム終了](docs/ja/usage.md#ゲーム終了) · [統計ウィンドウを開く](docs/ja/usage.md#統計ウィンドウを開く) · [通知テスト](docs/ja/usage.md#通知テスト) |

**設定例**　LB消化 → デイリー受け取り → ゲーム終了。演奏のミッションを達成してから報酬を受け取れます。回数無制限の放置タスクは最後に置いてください。

演奏やデイリーのタスクはゲームを自動で起動します。両方のアプリが入っている場合は、各グループの先頭に「サーバー切替」を追加してください。 [全タスクと設定項目](docs/ja/usage.md#タスク)

## 更新と移行

タスクの開始時に更新を確認します。MXU の設定画面で更新状況とバージョンを確認できます。

- **ホット更新**　待機中にファイルを更新します。MXU を再起動せずに次のタスクから反映されます。
- **再起動が必要な更新**　タスクや設定項目の変更は MXU の再起動後に反映されます。
- **フル更新**　実行環境が変わる場合はパッケージ全体を取得します。手動で移行する前に「統計と実績」で記録をエクスポートし、旧フォルダーを残してください。[バックアップと復元](docs/ja/usage.md#バックアップと復元)

v0.2.x から v0.3.x への移行にはフルパッケージが必要です。MFAA を使っていた場合は MXU に記録をインポートし、端末とタスクを設定し直してください。

## よくある質問

| 症状 | 確認すること |
|---|---|
| MuMu が見つからない | インスタンスを起動し、[接続先と ADB ポート](docs/ja/usage.md#エミュレーターへの接続)を確認します。 |
| 別のサーバーが開く、ボタンを認識しない | [ゲーム言語とサーバー](docs/ja/usage.md#動作環境)を確認してください。両方のアプリがある場合は、先に使いたい方を開くか「サーバー切替」を追加します。 |
| 譜面やジャケットがない | 同梱されていない曲のデータは `assets.bdon.moe` から取得します。[通信とプロキシ設定](docs/ja/usage.md#譜面と通信)を確認してください。 |
| フレーム落ちやコンボ切れ | MV をオフにして演出を軽くします。フレームレートが安定したら[タイミング補正](docs/ja/usage.md#タイミングオフセットと自動補正)を確認します。 |
| 更新に失敗した | バックアップを残し、`data/update.log` を確認します。[更新時の対処法](docs/ja/usage.md#更新とトラブル対処)もご覧ください。 |

## 実測結果と既知の制限

- **フレームレート**　MISS が続く場合はフレームレートと演出設定を確認してください。コマ落ちやタッチの遅延は同期に影響します。
- 協力ライブには未対応です。チャレンジライブとトライアルライブは対象イベント期間中のみ利用できます。
- ジャケットを優先し、曲名とレベルも照合します。結果が矛盾する場合は曲の特定を見送ります。
- 最初のノーツが非常に早い曲（画面切り替えが終わる前に最初のノーツが画面に入ってくる曲）は同期に失敗することがあり、その場合は一時停止してその回をリトライします
- 現時点で主に検証しているのは、MuMu + 国際版で、エフェクトと演出レベルを下げた設定です。日本版で検証済みなのはフリーライブ、AP埋め、デイリー受け取りのみです

<details>
<summary>過去の測定結果を表示</summary>

**過去の記録 · 2026 年 10 月 4〜8 日**　[記録追加時](https://github.com/ChissaQAQ/OurNotes-Auto/commit/d609c5baba243a8868e21bb517665abe247b3f40)のバージョンは v0.1.4 です。結果は端末やバージョンによって異なります。

実測（MuMu 6.6.4、Android 15 インスタンス 4 コア 6GB 60 fps、人間らしさ機能はオフ）。EXPERT は各回で測ったゲームのフレームレート別に集計しています：

| ゲームのフレームレート | 回数 | ALL PERFECT | FULL COMBO |
|---|---|---|---|
| 50 fps 以上（スムーズ） | 1075 | 1056（98.2%） | 1060（98.6%） |
| 40〜49 fps | 202 | 187（92.6%） | 190（94.1%） |
| 40 fps 未満 | 126 | 111（88.1%） | 114（90.5%） |

スムーズなときにプレイした EXPERT 48 譜面はすべて ALL PERFECT を達成しており、AP できなかった回も平均 1〜2 判定の取りこぼしで、多くはたまに出る MISS 1 つです。EASY・NORMAL・HARD は別に 154 回で、ALL PERFECT 150 回（97%）、FULL COMBO 152 回です。

</details>

## 問題の報告

[Issues](https://github.com/ChissaQAQ/OurNotes-Auto/issues) に投稿してください。以下を添えていただけると助かります：

- 何が起きたか、どうなってほしかったか、おおよその時刻（ログは時刻で探します）
- 配布フォルダーで PowerShell を開き、`./python/python.exe -m ournotes_auto export-logs` を実行してください。`data` に作成された診断 ZIP の内容を確認してから、エミュレーターのバージョンと解像度を添えてください。元のログや `debug` フォルダーには通知キーやアカウント情報が含まれる場合があるため、公開しないでください。
- ログに出てくるスクリーンショット（エラー時に「截图 debug/nav/….png」と書かれます）
- 演奏の問題：曲名、難易度、できればリザルト画面のスクリーンショット
- ログやスクリーンショットにはプレイヤー名やフレンド招待コードが含まれることがあるので、送る前に隠しても構いません

## ライセンス

Copyright (C) 2026 ChissaQAQ

本プロジェクトは [AGPL-3.0](LICENSE)（バージョン 3 のみ）でオープンソース化されており、AGPL-3.0 第 7 条に基づいて 2 つの条項を追加しています：頒布する際は作者の表示と「無料のオープンソース」である旨の表示を残すこと、改変版には改変したことを明記すること。詳しくは[利用規約](TERMS_OF_SERVICE.md)（中国語）の第 2 条を参照してください。本ソフトウェアを使用する際は、利用規約のコミュニティ規範と免責事項にも従う必要があります。

リリースパッケージに含まれるサードパーティのコンポーネントは、それぞれのライセンスで配布されています。[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照してください。

ソフトウェアのアイコン（`docs/ui/icon.png`、`docs/ui/logo.ico`）は『BanG Dream! It's MyGO!!!!!』アニメ公式サイトから取ったもので、著作権は ©BanG Dream! Project に帰属し、AGPL-3.0 の許諾範囲には**含まれません**。利用規約 2.5 を参照してください。

## 謝辞

- [autodori](https://github.com/EvATive7/autodori)：設計の参考（GPLv3）。本プロジェクトはそのコードをコピーしていません
- [bdon.moe](https://bdon.moe/) 譜面サイト、[haneoka.org](https://haneoka.org/) 国際版の曲名データ（同梱の曲名表はここから整理したもので、実行時にはアクセスしません）
- [MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) と [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets)（OCR モデル）
- GUI：[MXU](https://github.com/MaaXYZ/MXU)
