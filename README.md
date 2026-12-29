<div align="center">

<img src="docs/ui/icon.png" alt="图标" width="72">

# OurNotes-Auto

在 Windows 上用 MuMu 自动演奏《BanG Dream! Our Notes》，支持国际服和日服。

[![最新版本](https://img.shields.io/github/v/release/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)
[![下载量](https://img.shields.io/github/downloads/ChissaQAQ/OurNotes-Auto/total)](https://github.com/ChissaQAQ/OurNotes-Auto/releases)
[![Star](https://img.shields.io/github/stars/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/stargazers)
[![许可证](https://img.shields.io/github/license/ChissaQAQ/OurNotes-Auto)](LICENSE)

**简体中文** | [繁體中文](README.zh-TW.md) | [English](README.en.md) | [日本語](README.ja.md) | [한국어](README.ko.md)

**[下载](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest) · [快速开始](#快速开始) · [使用说明](docs/使用说明.md) · [命令行](docs/命令行.md) · [反馈问题](https://github.com/ChissaQAQ/OurNotes-Auto/issues)**

</div>

> [!WARNING]
> **使用自动化工具很可能违反游戏的服务条款，可能导致账号被警告、限制或封禁。后果由使用者自行承担。**
> 请勿用于活动排名、竞技等影响其他玩家的场合，也不要拿主力账号冒险

本软件免费开源，使用前请阅读[用户协议](TERMS_OF_SERVICE.md)。如果你是花钱买到的，说明被倒卖了，可以要求退款并举报卖家。

<details>
<summary>⚠️ 风险声明</summary>

- 本项目仅供学习与技术研究。与 Bushiroad、Craft Egg、bilibili 及游戏的任何运营方无关，也未获得其授权或认可
- 本工具不会主动消耗付费道具（星钻），但界面识别可能出错。请留意弹窗与 LB 设置（见[游戏内设置](docs/使用说明.md#游戏内设置)）。只有打开「LB 不足时用道具补充」时才会使用道具里的 LIVE BOOST 饮料
- 作者不保证软件能一直正常运行或满足你的所有需求。例如，游戏更新后，工具可能无法识别某些按钮。

</details>

## 界面预览

<p align="center">
  <a href="docs/ui/guide/mxu-zh.png"><img src="docs/ui/guide/mxu-zh.png" alt="MXU 任务队列" width="560"></a><br>
  <sub>MXU 任务队列示例，点击图片可放大。</sub>
</p>

按谱面发送触控，用首个音符对齐节奏，再根据结算页的 FAST/SLOW 调整后续演奏的时机。无需录音。

## 快速开始

**运行环境**　Windows x64 · MuMu 模拟器 12 · 推荐 1280 × 720，60 FPS 或更高。

1. **下载完整包**　打开 [最新版本](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)，选择文件名以 `-win-x64-MXU.zip` 结尾的压缩包，解压到独立目录。已内置 Python。`-app.zip` 和 `update.json` 供自动更新器使用。
2. **连接模拟器**　启动 MuMu，先在游戏里登录一次。打开 `mxu.exe`，阅读首次使用说明，在连接设置里选择「MuMu 模拟器」和对应实例。
3. **检查游戏设置**　节奏图示速度设为 **5.00**，关闭 MV，使用静态深色背景。默认自动识别服务器，韩语界面请手动选 **한국어**。[游戏内设置](docs/使用说明.md#游戏内设置)
4. **先试一局**　停在自由演出选曲页，选好歌曲和难度。添加「重复刷歌」，选择当前曲目，局数设为 **1**，确认每局消耗的 LB 后再开始。

需要 [VC++ 2015–2022 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe) 和 WebView2（Windows 10/11 一般自带）。

## 任务一览

| 用途 | 在 MXU 中添加的任务 |
|---|---|
| 登录与切换 | [启动游戏](docs/使用说明.md#启动游戏) · [切换服务器](docs/使用说明.md#切换服务器) · [切换账号](docs/使用说明.md#切换账号) |
| 自由演出 | [重复刷歌](docs/使用说明.md#重复刷歌) · [清体力](docs/使用说明.md#清体力) · [挂机](docs/使用说明.md#挂机) · [AP补完](docs/使用说明.md#ap补完) |
| 限时活动 | [挑战演出](docs/使用说明.md#挑战演出) · [试炼演出](docs/使用说明.md#试炼演出) · [挂机（试炼演出）](docs/使用说明.md#挂机试炼演出) |
| 多人对局 | [激奏演出](docs/使用说明.md#激奏演出) · [激奏舞台](docs/使用说明.md#激奏舞台) · [挂机（激奏舞台）](docs/使用说明.md#挂机激奏舞台) |
| 每日奖励 | [领取日常](docs/使用说明.md#领取日常) · [看广告](docs/使用说明.md#看广告) |
| 工具与退出 | [退出游戏](docs/使用说明.md#退出游戏) · [打开统计窗口](docs/使用说明.md#打开统计窗口) · [推送测试](docs/使用说明.md#推送测试) |

**常用队列**　清体力 → 领取日常 → 退出游戏。这样可以先完成演奏目标，再领取奖励。不限局数的挂机任务请放在最后。

按默认设置自动启动游戏，无需在每个演奏和日常任务前添加「启动游戏」。若两服都已安装，建议在每组任务前添加「切换服务器」。 [查看全部任务和选项](docs/使用说明.md#任务)

## 版本更新与迁移

默认在任务开始时检查更新。到 MXU 的「设置 → 更新 → 版本状态」查看进度。

- **热更新**　空闲时替换文件，下个任务生效，无需重启 MXU。
- **需重启**　任务或界面选项有变化，重启 MXU 后生效。
- **整包更新**　运行环境变化时下载完整包。手动换包前先在「统计与成就」导出备份，保留旧目录。[备份与恢复](docs/使用说明.md#备份与恢复)

从 v0.2.x 升到 v0.3.x 需要完整包。原 MFAA 用户请改用 MXU，导入记录后重新设置设备和任务。

## 常见问题

| 遇到的问题 | 先检查这里 |
|---|---|
| 找不到模拟器 | 确认实例已启动，再核对连接设置中的[实例和 ADB 端口](docs/使用说明.md#连接模拟器)。 |
| 选错服或识别不到按钮 | 核对[游戏语言和服务器](docs/使用说明.md#环境要求)。同时装了两服时，先打开目标服或添加「切换服务器」。 |
| 缺谱面或封面 | 整包只内置部分曲目。缺少的内容从 `assets.bdon.moe` 下载，检查网络或代理。[下载说明](docs/使用说明.md#谱面与网络) |
| 掉帧、经常断连 | 先关闭 MV、降低演出特效，确认帧率稳定，再看[时间偏移](docs/使用说明.md#时间偏移与自动修正)。 |
| 自动更新失败 | 查看 `data/update.log`，保留备份。遇到「拒绝访问」时先看[更新排查](docs/使用说明.md#更新与故障排查)。 |

## 实测效果与已知限制

- **模拟器帧率**　如果连续出现 MISS，先检查帧率和背景特效。掉帧或触控延迟会影响同步。
- 暂不支持协力演出。挑战演出和试炼演出仅在对应活动期间开放。
- 优先匹配封面，必要时结合曲名和等级判断。信息冲突时会放弃本次识曲。
- 首音符非常早的曲目（第一个音符在转场结束前就已进入画面）可能同步失败，这时暂停重试本局
- 目前主要在 MuMu + 国际服、调低特效与演出等级的设置下验证；日服只验证过自由演出、AP补完和领取日常

<details>
<summary>展开历史实测数据</summary>

**历史记录 · 2026 年 10 月 4–8 日**　[记录提交](https://github.com/ChissaQAQ/OurNotes-Auto/commit/d609c5baba243a8868e21bb517665abe247b3f40) 时的项目版本为 v0.1.4。结果仅供参考，当前版本和其他设备的表现会有差异。

实测（MuMu 6.6.4、Android 15 实例 4 核 6GB 60 帧，不开拟人化）。EXPERT 按每局测到的游戏帧率分开统计：

| 游戏帧率 | 局数 | ALL PERFECT | FULL COMBO |
|---|---|---|---|
| 50 帧以上（流畅） | 1075 | 1056（98.2%） | 1060（98.6%） |
| 40~49 帧 | 202 | 187（92.6%） | 190（94.1%） |
| 不到 40 帧 | 126 | 111（88.1%） | 114（90.5%） |

流畅时打过的 48 张 EXPERT 谱面都打出过 ALL PERFECT，没 AP 的局平均只差 1~2 个判定，多是偶尔一个 MISS。EASY、NORMAL、HARD 另有 154 局，ALL PERFECT 150 局（97%），FULL COMBO 152 局。

</details>

## 反馈问题

在 [Issues](https://github.com/ChissaQAQ/OurNotes-Auto/issues) 提交，建议附上：

- 发生了什么、你期望怎样，以及大概的时间（日志按时间找）
- 在整包目录的 PowerShell 运行 `.\python\python.exe -m ournotes_auto export-logs`，检查后附上 `data` 下生成的诊断压缩包。只提取本工具日志中的时间、版本、画面变化、点击坐标和错误类别，命令不会上传文件。另请写明模拟器版本和分辨率
- 日志里提到的截图（报错时会写「截图 debug/nav/….png」）
- 打歌的问题：曲名、难度，最好有结算页截图
- 请勿公开原始日志和整个 `debug` 目录，里面可能有推送密钥、代理或账号信息。单独附图前请遮住昵称、账号和邀请码

## 许可证

Copyright (C) 2026 ChissaQAQ

本项目按 [AGPL-3.0](LICENSE)（仅第 3 版）开源，另按 AGPL-3.0 第 7 条附加两项条款：传播时保留作者署名和「免费开源」声明，修改版要标明已修改。详见[用户协议](TERMS_OF_SERVICE.md)第 2 条。使用本软件还需遵守用户协议里的社区规范与免责声明。

发布包里的第三方组件按各自的许可证分发，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

软件图标（`docs/ui/icon.png`、`docs/ui/logo.ico`）取自《BanG Dream! It's MyGO!!!!!》动画官网，版权归 ©BanG Dream! Project，**不在** AGPL-3.0 授权范围内，见用户协议 2.5。

## 致谢

- [autodori](https://github.com/EvATive7/autodori)：设计参考（GPLv3）。本项目没有复制其代码
- [bdon.moe](https://bdon.moe/) 谱面站，[haneoka.org](https://haneoka.org/) 国际服曲名数据（随包附带的曲名表整理自这里，运行时不访问）
- [MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 与 [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets)（OCR 模型）
- 图形界面：[MXU](https://github.com/MaaXYZ/MXU)
