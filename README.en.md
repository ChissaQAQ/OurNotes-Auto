<div align="center">

<img src="docs/ui/icon.png" alt="Icon" width="72">

# OurNotes-Auto

Automate BanG Dream! Our Notes on Windows with MuMu. Supports the international and Japanese servers.

[![Latest Release](https://img.shields.io/github/v/release/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/ChissaQAQ/OurNotes-Auto/total)](https://github.com/ChissaQAQ/OurNotes-Auto/releases)
[![Stars](https://img.shields.io/github/stars/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/stargazers)
[![License](https://img.shields.io/github/license/ChissaQAQ/OurNotes-Auto)](LICENSE)

[简体中文](README.md) | [繁體中文](README.zh-TW.md) | **English** | [日本語](README.ja.md) | [한국어](README.ko.md)

**[Download](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest) · [Quick Start](#quick-start) · [User guide](docs/en/usage.md) · [Command line](docs/en/cli.md) · [Report an issue](https://github.com/ChissaQAQ/OurNotes-Auto/issues)**

</div>

> [!WARNING]
> **Using automation tools very likely violates the game's terms of service and may get your account warned, restricted or banned. You bear all consequences yourself.**
> Do not use it where it affects other players, such as event rankings or competitive play, and don't risk your main account

This software is free and open source; please read the [Terms of Service](TERMS_OF_SERVICE.md) (Chinese) before use. If you paid for it, it was resold to you: you can ask for a refund and report the seller.

<details>
<summary>⚠️ Risk Disclaimer</summary>

- This project is for learning and technical research only. It is not affiliated with Bushiroad, Craft Egg, bilibili or any operator of the game, nor authorized or endorsed by them
- This tool won't deliberately spend paid items (Stars), but screen recognition can make mistakes. Keep an eye on popups and LB settings (see [In-Game Settings](docs/en/usage.md#in-game-settings)). Boost Drinks from Items are used only when "Refill LB with Items When Low" is on
- The author cannot guarantee that the software will always work or meet all your needs. For example, the tool may fail to recognize some buttons after a game update.

</details>

## Interface preview

<p align="center">
  <a href="docs/ui/guide/mxu-en.png"><img src="docs/ui/guide/mxu-en.png" alt="MXU task queue" width="560"></a><br>
  <sub>Example MXU task queue. Click the image to enlarge it.</sub>
</p>

The player follows the chart, syncs to the first visible note and uses FAST/SLOW counts to adjust timing for later plays. No audio capture is needed.

## Quick Start

**Requirements**　Windows x64 and MuMu Player 12. Use 1280 × 720 at 60 FPS or higher.

1. **Download the full package.** In the [latest release](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest), choose the file ending in `-win-x64-MXU.zip` and extract it to its own folder. Python is included. The updater uses `-app.zip` and `update.json`.
2. **Connect MuMu.** Start the emulator and sign in to the game once. Open `mxu.exe`, read the welcome page, then select MuMu and your instance in the connection settings.
3. **Set up the game.** Set note speed to **5.00**, turn off music videos and use a dark, still background. Server detection is automatic. For Korean, select **한국어** manually. [Game settings](docs/en/usage.md#in-game-settings)
4. **Try one round.** Leave the game on the Free LIVE song list. Add **Repeat Play**, select the current song, set the difficulty and limit the run to **1** round. Check the LB cost before starting.

MXU requires [VC++ 2015–2022 Redistributable](https://aka.ms/vs/17/release/vc_redist.x64.exe) and WebView2 (usually preinstalled on Windows 10/11).

## Tasks

| Goal | Tasks to add in MXU |
|---|---|
| Game and accounts | [Start Game](docs/en/usage.md#start-game) · [Switch Server](docs/en/usage.md#switch-server) · [Switch Account](docs/en/usage.md#switch-account) |
| Free LIVE | [Repeat Play](docs/en/usage.md#repeat-play) · [Use Up LB](docs/en/usage.md#use-up-lb) · [AFK Farming](docs/en/usage.md#afk-farming) · [AP Completion](docs/en/usage.md#ap-completion) |
| Events | [Challenge LIVE](docs/en/usage.md#challenge-live) · [Trial LIVE](docs/en/usage.md#trial-live) · [AFK Farming (Trial LIVE)](docs/en/usage.md#afk-farming-trial-live) |
| Multiplayer | [Gekiso Live](docs/en/usage.md#gekiso-live) · [Arena](docs/en/usage.md#arena) · [AFK Farming (Arena)](docs/en/usage.md#afk-farming-arena) |
| Daily rewards | [Claim Dailies](docs/en/usage.md#claim-dailies) · [Watch Ads](docs/en/usage.md#watch-ads) |
| Tools and exit | [Quit Game](docs/en/usage.md#quit-game) · [Open Stats Window](docs/en/usage.md#open-stats-window) · [Test Notification](docs/en/usage.md#test-notification) |

**Example queue**　Use Up LB → Claim Dailies → Quit Game. This lets you finish play objectives before collecting rewards. Put unlimited farming tasks last.

Play and daily tasks start the game automatically. If both clients are installed, add **Switch Server** before each group of tasks. [All tasks and options](docs/en/usage.md#tasks)

## Updates and migration

MXU checks for updates when a task starts. See **Settings → Updates** for the current version and progress.

- **Hot update**　Files are replaced when idle. The next task uses the new version without restarting MXU.
- **Restart required**　Changes to tasks or UI options take effect after MXU restarts.
- **Full update**　Runtime changes require the full package. Before switching folders manually, export your records from Stats & Achievements and keep the old folder. [Backup and restore](docs/en/usage.md#backup--restore)

Upgrading from v0.2.x to v0.3.x requires the full package. If you used MFAA, switch to MXU, import your records and configure the device and tasks again.

## Troubleshooting

| Problem | What to check |
|---|---|
| MuMu not found | Start the instance and check its [ADB port in MXU](docs/en/usage.md#connecting-the-emulator). |
| Wrong server or missing buttons | Check the [game language and server](docs/en/usage.md#requirements). If both clients are installed, open the one you want first or add **Switch Server**. |
| Missing chart or cover | The full package includes a selection of songs. Missing files come from `assets.bdon.moe`. [Check connectivity and proxy settings](docs/en/usage.md#charts-and-network). |
| Low FPS or broken combos | Turn off videos and lower effects. Once FPS is stable, check [timing offsets](docs/en/usage.md#timing-offset-and-auto-correction). |
| Update failed | Keep your backup and inspect `data/update.log`. See [update troubleshooting](docs/en/usage.md#updates-and-troubleshooting) for access errors. |

## Measured Results and Known Limitations

- **Frame rate**　If you see repeated misses, check frame rate and visual effects. Dropped frames and touch latency affect synchronization.
- Co-op LIVE is unsupported. Challenge and Trial LIVE are available only during their respective events.
- Song recognition prioritizes the cover, then checks the title and level. Conflicting matches can stop recognition for that round.
- Songs whose first note comes very early (already on screen before the transition ends) may fail to sync; in that case the round is paused and retried
- So far mainly verified with MuMu + International server, with effect and performance levels turned down; on the Japanese server only Free LIVE, AP Completion and Claim Dailies have been verified

<details>
<summary>View historical results</summary>

**Historical results · October 4–8, 2026.** The project was at v0.1.4 when [these results were added](https://github.com/ChissaQAQ/OurNotes-Auto/commit/d609c5baba243a8868e21bb517665abe247b3f40). Performance varies by device and version.

Measured on MuMu 6.6.4 with an Android 15 instance (4 cores, 6GB, 60 fps), humanization off. EXPERT rounds are grouped by the game frame rate measured in each round:

| Game frame rate | Rounds | ALL PERFECT | FULL COMBO |
|---|---|---|---|
| 50 fps or more (smooth) | 1075 | 1056 (98.2%) | 1060 (98.6%) |
| 40–49 fps | 202 | 187 (92.6%) | 190 (94.1%) |
| Below 40 fps | 126 | 111 (88.1%) | 114 (90.5%) |

All 48 EXPERT charts played while running smoothly have been ALL PERFECT at least once; the non-AP rounds missed only 1–2 judgments on average, usually a single MISS. EASY, NORMAL and HARD add another 154 rounds: 150 ALL PERFECT (97%) and 152 FULL COMBO.

</details>

## Reporting Issues

Submit them at [Issues](https://github.com/ChissaQAQ/OurNotes-Auto/issues), ideally with:

- What happened, what you expected, and roughly when (logs are searched by time)
- Run `./python/python.exe -m ournotes_auto export-logs` in PowerShell from the package folder. Review the diagnostic ZIP in `data` before sharing it. Include your emulator version and resolution. Keep raw logs and the `debug` folder private because they may contain notification keys and account details.
- Screenshots mentioned in the log (on errors it writes "截图 debug/nav/….png")
- For play problems: the song title and difficulty, ideally with a screenshot of the result screen
- Logs and screenshots may contain player nicknames and friend invite codes; you may want to blur them before posting

## License

Copyright (C) 2026 ChissaQAQ

This project is open source under [AGPL-3.0](LICENSE) (version 3 only), with two additional terms under Section 7 of AGPL-3.0: keep the author attribution and the "free and open source" notice when distributing, and mark modified versions as modified. See Section 2 of the [Terms of Service](TERMS_OF_SERVICE.md) (Chinese) for details. Using this software also requires following the community guidelines and disclaimer in the Terms of Service.

Third-party components in the release package are distributed under their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

The software icon (`docs/ui/icon.png`, `docs/ui/logo.ico`) is taken from the official website of the *BanG Dream! It's MyGO!!!!!* anime. Its copyright belongs to ©BanG Dream! Project, and it is **not** covered by the AGPL-3.0 license; see Section 2.5 of the Terms of Service.

## Acknowledgements

- [autodori](https://github.com/EvATive7/autodori): design reference (GPLv3). This project does not copy its code
- [bdon.moe](https://bdon.moe/) chart site, [haneoka.org](https://haneoka.org/) International server song title data (the bundled title table was compiled from it; it isn't accessed at run time)
- [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) and [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets) (OCR models)
- GUI: [MXU](https://github.com/MaaXYZ/MXU)
