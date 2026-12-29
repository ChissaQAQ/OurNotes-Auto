<div align="center">

<img src="docs/ui/icon.png" alt="圖示" width="72">

# OurNotes-Auto

在 Windows 上用 MuMu 自動演奏《BanG Dream! Our Notes》，支援國際服與日服。

[![最新版本](https://img.shields.io/github/v/release/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)
[![下載量](https://img.shields.io/github/downloads/ChissaQAQ/OurNotes-Auto/total)](https://github.com/ChissaQAQ/OurNotes-Auto/releases)
[![Star](https://img.shields.io/github/stars/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/stargazers)
[![授權條款](https://img.shields.io/github/license/ChissaQAQ/OurNotes-Auto)](LICENSE)

[简体中文](README.md) | **繁體中文** | [English](README.en.md) | [日本語](README.ja.md) | [한국어](README.ko.md)

**[下載](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest) · [快速開始](#快速開始) · [使用說明](docs/zh-TW/usage.md) · [命令列](docs/zh-TW/cli.md) · [回報問題](https://github.com/ChissaQAQ/OurNotes-Auto/issues)**

</div>

> [!WARNING]
> **使用自動化工具很可能違反遊戲的服務條款，可能導致帳號遭到警告、限制或停權。後果由使用者自行承擔。**
> 請勿用於活動排名、競技等影響其他玩家的場合，也不要拿主力帳號冒險

本軟體免費開源，使用前請閱讀[使用者協議](TERMS_OF_SERVICE.md)（簡體中文）。如果你是花錢買到的，表示被轉賣了，可以要求退款並檢舉賣家。

<details>
<summary>⚠️ 風險聲明</summary>

- 本專案僅供學習與技術研究。與 Bushiroad、Craft Egg、bilibili 及遊戲的任何營運方無關，也未獲得其授權或認可
- 本工具不會主動消耗付費道具（星鑽），但介面辨識可能出錯。請留意彈窗與 LB 設定（見[遊戲內設定](docs/zh-TW/usage.md#遊戲內設定)）。只有開啟「LB 不足時用道具補充」時才會使用道具裡的 LIVE BOOST 飲料
- 作者不保證軟體能一直正常運作或符合你的所有需求。例如，遊戲更新後，工具可能無法辨識部分按鈕。

</details>

## 介面預覽

<p align="center">
  <a href="docs/ui/guide/mxu-tw.png"><img src="docs/ui/guide/mxu-tw.png" alt="MXU 任務佇列" width="560"></a><br>
  <sub>MXU 任務佇列範例，點選圖片可放大。</sub>
</p>

依譜面送出觸控，用第一個音符對齊節奏，再依結算畫面的 FAST/SLOW 調整後續演奏時機。無需錄音。

## 快速開始

**執行環境**　Windows x64 · MuMu 模擬器 12 · 建議 1280 × 720，60 FPS 以上。

1. **下載完整套件**　開啟 [最新版本](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)，選擇檔名以 `-win-x64-MXU.zip` 結尾的壓縮檔，解壓縮到獨立資料夾。已內建 Python。`-app.zip` 和 `update.json` 供自動更新程式使用。
2. **連接模擬器**　啟動 MuMu，先在遊戲裡登入一次。開啟 `mxu.exe`，閱讀初次使用說明，在連線設定裡選擇 MuMu 與對應執行個體。
3. **檢查遊戲設定**　節奏圖示速度設為 **5.00**，關閉 MV，使用深色靜態背景。預設自動辨識伺服器，韓文介面請手動選 **한국어**。[遊戲內設定](docs/zh-TW/usage.md#遊戲內設定)
4. **先試一局**　停在自由演出選曲畫面，選好歌曲與難度。新增「重複刷歌」，選擇目前曲目，局數設為 **1**，確認每局消耗的 LB 後再開始。

需要 [VC++ 2015–2022 可轉散發套件](https://aka.ms/vs/17/release/vc_redist.x64.exe) 和 WebView2（Windows 10/11 通常已內建）。

## 任務一覽

| 用途 | 在 MXU 中新增的任務 |
|---|---|
| 登入與切換 | [啟動遊戲](docs/zh-TW/usage.md#啟動遊戲) · [切換伺服器](docs/zh-TW/usage.md#切換伺服器) · [切換帳號](docs/zh-TW/usage.md#切換帳號) |
| 自由演出 | [重複刷歌](docs/zh-TW/usage.md#重複刷歌) · [清體力](docs/zh-TW/usage.md#清體力) · [掛機](docs/zh-TW/usage.md#掛機) · [AP補完](docs/zh-TW/usage.md#ap補完) |
| 限時活動 | [挑戰演出](docs/zh-TW/usage.md#挑戰演出) · [試煉演出](docs/zh-TW/usage.md#試煉演出) · [掛機（試煉演出）](docs/zh-TW/usage.md#掛機試煉演出) |
| 多人對戰 | [激奏演出](docs/zh-TW/usage.md#激奏演出) · [激奏舞台](docs/zh-TW/usage.md#激奏舞台) · [掛機（激奏舞台）](docs/zh-TW/usage.md#掛機激奏舞台) |
| 每日獎勵 | [領取日常](docs/zh-TW/usage.md#領取日常) · [看廣告](docs/zh-TW/usage.md#看廣告) |
| 工具與結束 | [關閉遊戲](docs/zh-TW/usage.md#關閉遊戲) · [開啟統計視窗](docs/zh-TW/usage.md#開啟統計視窗) · [推播測試](docs/zh-TW/usage.md#推播測試) |

**常用佇列**　清體力 → 領取日常 → 關閉遊戲。先完成演奏目標，再領取獎勵。不限局數的掛機任務請放在最後。

預設會自動啟動遊戲，不必在每個演奏與日常任務前新增「啟動遊戲」。若兩服都已安裝，建議在每組任務前新增「切換伺服器」。 [查看所有任務與選項](docs/zh-TW/usage.md#任務)

## 版本更新與移轉

預設在任務開始時檢查更新。到 MXU 的「設定 → 更新 → 版本狀態」查看進度。

- **熱更新**　閒置時替換檔案，下個任務生效，無需重新啟動 MXU。
- **需要重新啟動**　任務或介面選項有變動，重新啟動 MXU 後生效。
- **完整更新**　執行環境變動時下載完整套件。手動換版前請先在「統計與成就」匯出備份，保留舊資料夾。[備份與還原](docs/zh-TW/usage.md#備份與還原)

從 v0.2.x 升至 v0.3.x 需要完整套件。原 MFAA 使用者請改用 MXU，匯入紀錄後重新設定裝置與任務。

## 常見問題

| 遇到的問題 | 先檢查這裡 |
|---|---|
| 找不到模擬器 | 確認執行個體已啟動，再核對連線設定的[執行個體與 ADB 連接埠](docs/zh-TW/usage.md#連接模擬器)。 |
| 選錯伺服器或無法辨識按鈕 | 確認[遊戲語言與伺服器](docs/zh-TW/usage.md#環境需求)。兩服都已安裝時，先開啟目標伺服器或加入「切換伺服器」。 |
| 缺少譜面或封面 | 完整套件只內建部分曲目。缺少的內容會從 `assets.bdon.moe` 下載，請檢查網路或代理設定。[下載說明](docs/zh-TW/usage.md#譜面與網路) |
| 掉幀、經常斷連 | 先關閉 MV、降低演出特效，確認幀率穩定，再看[時間偏移](docs/zh-TW/usage.md#時間偏移與自動修正)。 |
| 自動更新失敗 | 查看 `data/update.log`，保留備份。遇到「拒絕存取」時先看[更新疑難排解](docs/zh-TW/usage.md#更新與疑難排解)。 |

## 實測效果與已知限制

- **模擬器幀率**　若連續出現 MISS，請先檢查幀率與背景特效。掉幀或觸控延遲會影響同步。
- 暫不支援協力演出。挑戰演出與試煉演出只在對應活動期間開放。
- 優先比對封面，必要時參考曲名與等級。資訊衝突時會放棄本次辨識。
- 首音符非常早的曲目（第一個音符在轉場結束前就已進入畫面）可能同步失敗，這時暫停重試本局
- 目前主要在 MuMu + 國際服、調低特效與演出等級的設定下驗證；日服只驗證過自由演出、AP補完和領取日常

<details>
<summary>展開歷史實測資料</summary>

**歷史紀錄 · 2026 年 10 月 4–8 日**　[提交紀錄](https://github.com/ChissaQAQ/OurNotes-Auto/commit/d609c5baba243a8868e21bb517665abe247b3f40) 時的專案版本為 v0.1.4。結果僅供參考，版本與裝置不同，表現也會不同。

實測（MuMu 6.6.4、Android 15 實例 4 核心 6GB 60 幀，不開擬人化）。EXPERT 按每局測到的遊戲幀率分開統計：

| 遊戲幀率 | 局數 | ALL PERFECT | FULL COMBO |
|---|---|---|---|
| 50 幀以上（流暢） | 1075 | 1056（98.2%） | 1060（98.6%） |
| 40~49 幀 | 202 | 187（92.6%） | 190（94.1%） |
| 不到 40 幀 | 126 | 111（88.1%） | 114（90.5%） |

流暢時打過的 48 張 EXPERT 譜面都打出過 ALL PERFECT，沒 AP 的局平均只差 1~2 個判定，多是偶爾一個 MISS。EASY、NORMAL、HARD 另有 154 局，ALL PERFECT 150 局（97%），FULL COMBO 152 局。

</details>

## 回報問題

在 [Issues](https://github.com/ChissaQAQ/OurNotes-Auto/issues) 提交，建議附上：

- 發生了什麼、你期望怎樣，以及大概的時間（日誌依時間找）
- 在整包目錄的 PowerShell 執行 `./python/python.exe -m ournotes_auto export-logs`，檢查後附上 `data` 內的診斷壓縮檔。請另附模擬器版本與解析度。原始日誌或 `debug` 目錄可能含推送密鑰與帳號，請勿公開。
- 日誌裡提到的截圖（報錯時會寫「截图 debug/nav/….png」）
- 打歌的問題：曲名、難度，最好有結算頁截圖
- 日誌和截圖裡可能有玩家暱稱、好友邀請碼，傳送前可以先打上馬賽克

## 授權條款

Copyright (C) 2026 ChissaQAQ

本專案依 [AGPL-3.0](LICENSE)（僅第 3 版）開源，另依 AGPL-3.0 第 7 條附加兩項條款：傳播時保留作者署名和「免費開源」聲明，修改版要標明已修改。詳見[使用者協議](TERMS_OF_SERVICE.md)（簡體中文）第 2 條。使用本軟體還需遵守使用者協議裡的社群規範與免責聲明。

發布包裡的第三方元件依各自的授權條款散布，見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

軟體圖示（`docs/ui/icon.png`、`docs/ui/logo.ico`）取自《BanG Dream! It's MyGO!!!!!》動畫官方網站，著作權歸 ©BanG Dream! Project 所有，**不在** AGPL-3.0 授權範圍內，見使用者協議 2.5。

## 致謝

- [autodori](https://github.com/EvATive7/autodori)：設計參考（GPLv3）。本專案沒有複製其程式碼
- [bdon.moe](https://bdon.moe/) 譜面站，[haneoka.org](https://haneoka.org/) 國際服曲名資料（隨套件附帶的曲名表整理自這裡，執行時不會連線）
- [MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 與 [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets)（OCR 模型）
- 圖形介面：[MXU](https://github.com/MaaXYZ/MXU)
