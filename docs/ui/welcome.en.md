# What's New in v0.3.2

Updating from v0.3.1.2 requires an MXU restart.

- Pre-download Charts checks all difficulties before Arena and downloads only missing or updated files (#174).
- Specified Band Rotation starts with the current band if checked, otherwise with the first checked band in game order (#167).
- Claim Dailies can now collect daily and normal Event Missions together. Server-wide events without a story button skip the story step.
- Improved mission, pass and studio reward detection. With both schedules enabled, AFK farming checks for unclaimed mission rewards after collecting studio rewards.
- Automatic LB use in AFK farming waits for the highest unlocked regular cost. Slow transitions are less likely to trigger a skip prompt or a wait for results before play starts.
- Adjusted consecutive flicks in DIVINE on EXPERT (#178). Fixed missing FC credit when GOOD judgments kept the combo intact.

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.3.2

# What's New in v0.3.1.2

- Added support for the chart server's new compression format, fixing failures to download or read some charts (#174).
- When Arena maintenance is detected, the game returns home and the queue skips to the next task.
- Results are read in batches. Uncertain readings are checked again one cell at a time.
- Reduced redundant work during MuMu screen capture, first-note synchronization and stats updates.

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.3.1.2

# What's New in v0.3.1.1

- Fixed tasks stopping too early when the game was slow to appear in the foreground on startup (#172).
- Fixed the game restarting on the studio practice reward screen after a long ad.
- Fixed a stall when character dialogue on the home screen went unrecognized.
- On unrecognized screens, recovery taps and Back now wait for the game window to regain focus and skip detected ads and store pages.

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.3.1.1

# What's New in v0.3.1

- New configurations detect the International or Japanese client automatically. Saved choices are preserved. For Korean, select 한국어 manually.
- Add Switch Server before each group of tasks to run both servers in one queue.
- Finish Song on Stop waits only during play. Stopping during setup, matchmaking or results is immediate. Unsaved results may be lost.

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.3.1

# What's New in v0.3.0

**This upgrade requires a full download and restart. Hot updates are unavailable for this release.** Only MXU builds will be available going forward. MFAA users should export a backup from Stats & Achievements before migrating and set up their device and tasks again.

- Play Gekiso Live Free Battles with your current lineup.
- In Arena, choose Specified Band Rotation and expand the list to select multiple bands.
- Updated MXU to v2.13.1 and MaaFramework to v6.0.0. Shortened task and option descriptions.
- Improved event banner detection and recovery from unfamiliar screens. Fewer diagnostic screenshots are saved.
- Fixed Arena results getting stuck after promotions or demotions and false failures at the daily reset.
- Use `--start-mumu` on the command line to start MuMu automatically. Off by default.

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.3.0

# What's New in v0.2.8.9

- If an account switch fails, subsequent tasks for that account are skipped. Playlists now check the song and difficulty before playing or skipping.
- Drink refills respect unlocked LB costs. AFK farming keeps the remaining allowance across daily resets and hot updates. Refills stop if the result is unclear.
- Fixed interrupted runs being reported as complete. Improved emergency stops, multi-instance saves and stats refreshes. Use `export-logs` to create a redacted diagnostic summary.

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.9

# What's New in v0.2.8.8

- Fixed a stall on the EX Trial Goals screen after a LIVE.
- Added AFK Farming (Trial LIVE). Wait for LB to recover or play with a fixed cost of 0 LB (#164).

See https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.8

# What's New in v0.2.8.7

- Fixed recognition of the 「トライ楽曲」 entry on the Japanese LIVE top page (#161).
- Added an optional Boost Drink refill for Trial LIVE. It is off by default.

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.7

# What's New in v0.2.8.6

- Added Trial LIVE as a separate task. It uses the Clear LB options and defaults to 3 LB per round.
- Fixed trial result pop-ups blocking score reading and a crash when opening event stories from daily tasks.
- Fixed ad recruitment getting stuck on a ticket banner while looking for the watch-ad banner.

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.6

# What's New in v0.2.8.5

- Fixed recognition of the Mewtype logo in the Japanese version of Arena (#156).
- Fixed recognition of Symbol II : 🜁 in Arena when an emote covers part of the jacket (#157).
- Fixed the day-five LIVE Stamp reward dialog stalling when no reward was preselected. The default setting now selects Stars before confirming when needed (#132).

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.5

# What's New in v0.2.8.4

- Fixed the daily activity story task skipping Challenge LIVE events when the Activity Story button appeared lower on the page. The earlier layout is still supported

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.4

# What's New in v0.2.8.3

- Fixed the game failing with "not installed" when the installed international version could not be determined (slow adb, package query timing out) and the configured package was missing (#151). If launching reports the package is missing, the other international package is tried now
- Fixed invisible guide lines that are judged only at their head being held until their end; several overlapping ones took up every touch contact and real notes right after them were dropped (#152, e.g. 7 gestures dropped around 0:59 in 100119 EXPERT). Such guide lines now release right after the head judgement

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.3

# What's New in v0.2.8.2

- Fixed the daily bonus popup shown to accounts with a Premium pass (a list of items already received, with only an OK button) not being recognized, which left the tool stuck until it restarted the game (#148). It is now handled like the other reward popups: OK is tapped. Based on the screenshot in the report; not yet verified on a real device
- Watch Ads: when the gacha page opens on a gacha that uses tickets (the top right shows the ticket count instead of Stars), CM gacha ended in an error. The CM gacha banner on the left is now selected first
- Watch Ads: when Studio Practice rewards have not been claimed, tapping a band logo only brings up a message asking to claim them first, and Studio Practice SKIP ended in an error. "Claim All" is now tapped first
- New songs: Dramaturgy, Kaisou and Reflection Implies a Contradiction come with their titles, jackets and charts bundled; they are ready to play after the update without downloading anything extra

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.2

# What's New in v0.2.8.1

- Watch Ads: when the game account has a perk that skips ads (a pass, for example), choosing to watch an ad plays no ad and grants the reward right away; previously the tool waited 25 seconds, reported that the ad did not show up, and treated the item as not obtained (#146). It now recognizes that the reward has already been granted and carries on. Recover LIVE BOOST follows the log in the report; CM gacha and Studio Practice SKIP have not been verified on a real device yet

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8.1

# What's New in v0.2.8

- New task "Quit Game" (#144): closes the game without closing the emulator. Put it at the end of the task list and the game is closed once the tasks before it have finished
- New global option "LIVE Stamp Reward" (#139): for the LIVE Stamp reward dialog on the first live of the 5th day each week you can choose Stars, Miracle Crystal, SP Skill Enhancement Ticket or Hope Prism; by default nothing is changed (the game preselects Stars). If the row cannot be selected or the dialog is not recognized, it takes whatever the game has selected and does not get stuck. The dialog only appears once a week and has so far only been checked against screenshots of the Simplified Chinese game
- Fixed the first live of the 5th day each week showing more popups over the result screen than the tool would close, which ended in an error and left that live out of the stats (#132)
- Challenge LIVE: "Challenge Pts per Round" adds "Auto (by CP held)": each round uses the largest amount you can afford (1600 first, then 800, 400, 200) until even 200 is not enough
- Watch Ads: when the game says the ad could not be loaded (the daily count is not used up), that item is set aside, the rest carries on, and it is tried again 1 and 2 minutes after the others are done; if it still fails, a later "AFK Farming" run on the same day retries it after a while (30 minutes, then 1, 2 and 4 hours)
- When the live screen is not right (the first note still never shows up after a pause-and-retry), the game is restarted and playing carries on; if it happens again before a single live has been completed, the task stops instead of wasting LB
- "Finish Current Song on Stop": when the current song can no longer be completed (retries used up, the live screen is not right, or the game is no longer running), it stops right away instead of waiting
- When Skip on a full-screen video (such as a band anniversary video) brings up a confirmation asking whether to skip the video, OK is tapped; previously the confirmation was not recognized, so the tool had to wait for the video to end and restarted the game along the way. For now it is only recognized with the game in Simplified Chinese
- When a gacha pull stops on the showcase of a newly pulled member (a full-screen illustration with no buttons), the upper part of the screen is tapped after a few seconds to move on; previously the tool waited until it timed out and ended up restarting the game. Not yet verified on a real device; if the tap does not get past it, it behaves as before
- An unresponsive emulator or adb when a task exits is no longer reported as an "unexpected error"

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.8

# What's New in v0.2.7

- New task "Watch Ads" (#140): watches the in-game ads for the daily rewards — the CM gacha (3 pulls a day), LIVE BOOST recovery (twice a day) and the Studio Practice SKIP (once a day); each can be turned off individually. The game has to be able to show ads (the Google Play version), and for now only Simplified Chinese is recognized. It only taps the watch-ad buttons, never taps anything inside an ad, and never touches Stars or items
- Fixed fresh installs failing to download song titles and jackets and so not recognizing songs (#142): the title table and the jackets used to recognize songs now come bundled instead of being downloaded from another site. A freshly downloaded package also ships with every chart available at release time, so those songs can be played even when the chart site is unreachable
- Charts that were changed on the chart site are downloaded again instead of being served from the old cache forever
- "Stats & Achievements" adds a "招募记录" (gacha log) tab for browsing past gacha result screenshots, "今天的日常" (today's dailies), Arena placement and per-band stats, a per-task summary of the run history, and 18 achievements (Arena, ads, gacha)
- MXU Settings gains an "Updates" group; "Version Status" at the top shows the current version, the latest version and how far a pending update has got. When an update check fails, the log says why. A check is skipped only if one ran in the last 10 minutes (was 6 hours)
- Claim Dailies: if opening an entry runs into the date change and the game has to log in again, it carries on after logging in instead of skipping that item

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.7

# What's New in v0.2.6

- New global option "Humanize: Natural Actions" (off by default): keeps the same habits for the whole game day, varies tap holds, flicks and menu dwell, and takes breaks — 30–90 seconds about every 8 plays, occasionally longer, plus a 10–30 minute break after about 75 minutes of playing. When song selection isn't aiming for AP, it also plays a random 1%–5% of GREATs per round and at least ±8ms timing variation even if Random GREAT is off
- "Humanize: Random GREAT" adds "Random 1%–5% per round" and "Random 1%–10% per round"
- New global option "Daily Play Limit" (unlimited by default): maximum hours of play per game day (the date changes at 3:00); tasks end when it's reached, and AFK Farming waits for the next game day
- In MXU Settings, the humanize options now have their own "Humanize" group
- None of these options guarantee your account won't be banned; see the ban risk notice in v0.2.5

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.6

# What's New in v0.2.5

- **⚠️ Ban risk**: On Nov 6 the international server's official team published an anti-cheat announcement that lists "using automation scripts in place of normal play" as a violation, and this tool is an automation script. Using it puts your account at risk of being banned, with no guarantee that it won't be. You bear the consequences, so please weigh the risk yourself
- New "Difficulty" option for Arena and AFK Farming (Arena) (#134): EXPERT (default), HARD, NORMAL or EASY. That difficulty is picked on the difficulty selection screen, and the song and chart are looked up for it. Pick HARD if you want to save your first EXPERT FC for yourself. Lower difficulties score lower, so placements and rank points may drop

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.5

# What's New in v0.2.4.3

- When the game shows the previous event's exchange reminder after launch ("the reward claim period ends on …"), it now taps Close (never "Go to Exchange") instead of getting stuck (#131)
- Connection error retries: during long Arena runs that never return to the home screen, a few occasional disconnects used to make every later connection error fail at once, stopping after 5 failures within seconds. The count now resets once back in the game, and each error waits a while and logs in again (#130)
- Arena: when the first-note sync is doubtful only because the game dropped frames, it now plays the song anyway instead of sitting out the match (#130). Such plays are not used to adjust the offset

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.4.3

# What's New in v0.2.4.2

- Claim Dailies' free gacha pull: for gachas that give a bonus gift (such as birthday gachas), the gift popup that appears after skipping the animation is now closed with OK, instead of getting stuck for 90 seconds and reporting an error (#128). The gift goes to the gift box either way

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.4.2

# What's New in v0.2.4.1

- When MuMu screenshots fail (the game crashed, the emulator froze, etc.), it now retries and then reconnects, and carries on if that works; if it still fails, the log explains that MuMu can't be connected or its screenshots keep failing and asks you to restart MuMu, instead of reporting an unexpected error with a long traceback (#119)
- A few charts whose opening notes cover both sides of the lanes (such as 潜在表明 EXPERT) can't be checked for bar lines during sync, so with the game's "Bar line display" on the whole round runs early and life hits zero. When life hits zero on such a chart, the log now suggests turning "Bar line display" off (#123)

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.4.1

# What's New in v0.2.4

- New global option "Finish Current Song on Stop" (off by default, #115): when on, clicking Stop during a song waits until that song finishes, its result is recorded and the result screen is left before stopping (up to 10 minutes), so the LB (Challenge Pts in CHALLENGE LIVE) already spent on it isn't wasted. When no song is being played (choosing songs, waiting for LB, Arena matchmaking, claiming dailies, etc.) it still stops right away; to stop right away while this is on, exit the UI (minimizing to the tray doesn't count)

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.4

# What's New in v0.2.3.3

- Flick notes (including flicks at the start and end of long notes) used to land twenty-some milliseconds later than taps, so results leaned SLOW. Flicks now press and swipe 24 ms early by default (#114). Auto-correction had pulled the overall offset a bit earlier to make up for the late flicks; it moves back by itself after a few rounds, so there's no need to change any settings
- With the game's "Bar line display" on, a few charts whose first notes cover both sides of the lanes (such as 壱雫空 EXPERT) mistook a bar line for the first note, so the whole round was about 1 second early and life quickly hit zero. Fixed (#120)

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.3.3

# What's New in v0.2.3.2

- Arena: when a 5-minute matching attempt finds no match (maybe nobody is playing at this hour), it no longer counts as a failure, and the log counts these separately. If there's still no match 1 hour after the first miss, it goes back to the Home screen and ends the task (as a normal finish), and the tasks after it run (#113). If it's already in a matching room but the round doesn't start, that still counts as a failure
- Arena: when the "Pre-LIVE Option Settings" popup (「ライブ前オプション設定」 on the Japanese server, #111) appears after tapping Ready, it now taps "LIVE" like in Free LIVE (「ライブ」 on the Japanese server) instead of waiting for the popup to go away; if the button text can't be recognized, it waits as before

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.3.2

# What's New in v0.2.3.1

- Arena now recognizes the "match failed" (no opponent found) and "match error" popups, taps Close and matches again, instead of not recognizing them and restarting the game after two and a half minutes (#113, #116). Each attempt matches for up to 5 minutes; if there's still no match, it counts as one failure and the log says how many times matching failed. If it's already in a matching room (members gathered, can't cancel) by then, it waits up to 90 more seconds but doesn't start a new match
- Japanese-server Arena: the 「ライブ前オプション設定」 popup that appears after tapping 「準備完了」 is no longer canceled (canceling withdraws your ready, #111); 「難易度選択」 and 「準備完了」 are now recognized by their text
- If the International song list has never been downloaded and a download has already failed since you opened the program, later tasks try only once (#108). The log explains how this affects song recognition and what to do
- Retries when adb can't connect to the emulator. When other programs have used up this PC's network ports and adb can't start, the log names the program with the most connections
- An adb error while restarting the game now counts as one failure and the task continues (it still stops after 5 failures in a row), instead of stopping the whole task right away
- Challenge LIVE: when the selected song is already AP (the "ALL" badge left of the title), switching songs and checking for AP no longer go wrong

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.3.1

# What's New in v0.2.3

> **Note**: The Arena (new in v0.2.1) hasn't been fully tested yet, and it hasn't actually been played on the Japanese server. You may run into all kinds of problems. Please report problems in the GitHub Issues.

- New option "Rerun Earlier Tasks Each Day" for AFK Farming and AFK Farming (Arena) (off by default): after the game's daily reset, the tasks before AFK Farming (such as Start Game, Claim Dailies, Use Up LB) run again in the same order with the same options, then AFK Farming continues
- Arena now identifies the song by the jacket on the right of the difficulty page first, and falls back to the title only when the jacket can't be recognized (#107): long titles and titles with symbols no longer rely on text recognition alone
- Arena now uses at least ±16ms of "Humanize: Timing Drift" (even when it's set to off), so you no longer get far more JUSTs than a human player would (#110). Expect fewer JUSTs after updating; this is intentional
- Fixed the Japanese-server Arena getting stuck on 「マッチング確認」 when the 撃奏 rotation is on COMBO or JUST (#111). If the difficulty page isn't recognized and the round starts anyway two rounds in a row, the task now stops instead of wasting LB
- Less waiting when the chart site can't be reached (#108): with an old cache it tries only once, and after a failure it uses the old cache and skips missing jackets until the next time you open the program. The log explains why the connection failed

Full release notes: https://github.com/ChissaQAQ/OurNotes-Auto/releases/tag/v0.2.3

---

# ⚠️ Read Before Use

This software is developed by ChissaQAQ and is free and open source under AGPL-3.0. Source code: https://github.com/ChissaQAQ/OurNotes-Auto

If you paid for it, it was resold to you: you can ask for a refund and report the seller. Using this software means you agree to the Terms of Service (`TERMS_OF_SERVICE.md` in the release package, Chinese only).

**Using automation tools very likely violates the game's terms of service and may get your account warned, restricted or banned. You bear all consequences yourself.**

- This project is for learning and technical research only. It is not affiliated with Bushiroad, Craft Egg, bilibili or any operator of the game, nor authorized or endorsed by them
- Do not use it where it affects other players, such as event rankings or competitive play, and don't risk your main account
- This tool won't deliberately spend paid items, but screen recognition can make mistakes. Keep an eye on popups and LB settings
- Provided "as is", without any warranty

## Requirements

- MuMu Emulator 12, resolution 1280×720, frame rate at least 60
- International server, with the game language set to 简体中文, 繁體中文, English or 한국어 (for 한국어, set "Game Language" in the task settings to 한국어; navigation relies on recognizing on-screen text, so buttons on other servers can't be recognized); or the Japanese server (auto-detection is supported, and the client must be installed from Google Play, and Switch Account is International server only)
- Keep the in-game "Notes Speed" at 5.00. It's checked before each round; a mismatch only produces a warning in the log, and press timing will be shifted overall. With "Random GREAT" on, the shift turns GREATs into GOODs, so be sure to keep 5.00 (other speeds need recalibrating from the command line first)
- Turn off the in-game MV / background, or switch to a dark, static background. A constantly moving background makes sync at the start fail or be inaccurate
- Effect and performance levels aren't enforced, but so far it has only been tested with them turned down. On a weaker PC, turning them down is recommended for a steadier emulator frame rate
- After switching PCs or reinstalling, play one or two songs on a low difficulty first and check the log for sync failures or speed warnings
- If the game isn't open, check "Start Game" (put it first); other tasks start from the Home screen, the Free LIVE Select Song screen or the LIVE Result screen
- "AP Completion" temporarily changes the category and filter on the Select Song screen and restores them after finishing normally. If stopped midway they aren't restored; you can change them back manually, and the next "Random" song selection will also reset the play status filter to "No Preference" automatically
