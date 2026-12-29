<div align="center">

<img src="docs/ui/icon.png" alt="아이콘" width="72">

# OurNotes-Auto

Windows에서 MuMu로 《BanG Dream! Our Notes》를 자동 연주합니다. 글로벌 서버와 일본 서버를 지원합니다.

[![최신 버전](https://img.shields.io/github/v/release/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)
[![다운로드 수](https://img.shields.io/github/downloads/ChissaQAQ/OurNotes-Auto/total)](https://github.com/ChissaQAQ/OurNotes-Auto/releases)
[![스타](https://img.shields.io/github/stars/ChissaQAQ/OurNotes-Auto)](https://github.com/ChissaQAQ/OurNotes-Auto/stargazers)
[![라이선스](https://img.shields.io/github/license/ChissaQAQ/OurNotes-Auto)](LICENSE)

[简体中文](README.md) | [繁體中文](README.zh-TW.md) | [English](README.en.md) | [日本語](README.ja.md) | **한국어**

**[다운로드](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest) · [빠른 시작](#빠른-시작) · [사용 설명서](docs/ko/usage.md) · [명령줄](docs/ko/cli.md) · [문제 신고](https://github.com/ChissaQAQ/OurNotes-Auto/issues)**

</div>

> [!WARNING]
> **자동화 도구를 사용하는 것은 게임의 서비스 약관을 위반할 가능성이 높으며, 계정이 경고, 제한 또는 정지될 수 있습니다. 그 결과는 사용자 본인이 책임집니다.**
> 이벤트 랭킹, 경쟁 등 다른 플레이어에게 영향을 주는 곳에 사용하지 말고, 주력 계정으로 위험을 감수하지도 마세요

이 소프트웨어는 무료 오픈 소스입니다. 사용하기 전에 [이용 약관](TERMS_OF_SERVICE.md)(중국어)을 읽어 주세요. 돈을 주고 샀다면 되팔기를 당한 것이니 환불을 요구하고 판매자를 신고할 수 있습니다.

<details>
<summary>⚠️ 위험 고지</summary>

- 이 프로젝트는 학습과 기술 연구 목적으로만 제공됩니다. Bushiroad, Craft Egg, bilibili 및 게임의 어떤 운영사와도 관련이 없으며, 이들의 허가나 승인을 받지 않았습니다
- 이 도구는 스스로 유료 아이템(스타)을 소모하지 않지만, 화면 인식이 틀릴 수 있습니다. 팝업과 LB 설정에 주의하세요([게임 내 설정](docs/ko/usage.md#게임-내-설정) 참고). 「LB 부족 시 아이템으로 보충」을 켰을 때만 아이템의 부스트 드링크를 사용합니다
- 프로그램이 항상 정상적으로 작동하거나 모든 요구 사항을 충족한다고 보장할 수는 없습니다. 예를 들어 게임 업데이트 후에 이전에는 인식하던 버튼을 찾지 못할 수 있습니다.

</details>

## 화면 미리보기

<p align="center">
  <a href="docs/ui/guide/mxu-ko.png"><img src="docs/ui/guide/mxu-ko.png" alt="MXU 작업 목록" width="560"></a><br>
  <sub>MXU 작업 목록 예시입니다. 이미지를 클릭하면 확대됩니다.</sub>
</p>

채보에 따라 터치하고 첫 노트에 맞춰 연주를 시작합니다. 결과 화면의 FAST/SLOW를 바탕으로 다음 연주의 타이밍을 보정합니다. 오디오 녹음은 필요 없습니다.

## 빠른 시작

**실행 환경**　Windows x64와 MuMu Player 12가 필요합니다. 1280 × 720 해상도와 60 FPS 이상을 권장합니다.

1. **전체 패키지 받기**　[최신 릴리스](https://github.com/ChissaQAQ/OurNotes-Auto/releases/latest)에서 이름이 `-win-x64-MXU.zip`으로 끝나는 파일을 받아 별도 폴더에 압축을 풉니다. Python이 포함되어 있습니다. `-app.zip`과 `update.json`은 자동 업데이트용입니다.
2. **연결하기**　MuMu를 켜고 게임에 한 번 로그인합니다. `mxu.exe`를 실행해 첫 안내를 읽고 연결 설정에서 MuMu와 사용할 인스턴스를 선택합니다.
3. **게임 설정하기**　노트 속도를 **5.00**으로 맞추고 MV를 끈 뒤 어두운 정지 배경을 사용합니다. 서버는 자동으로 감지합니다. 한국어로 플레이할 때는 게임 언어에서 **한국어**를 직접 선택하세요. [게임 내 설정](docs/ko/usage.md#게임-내-설정)
4. **한 판 테스트하기**　자유 라이브 선곡 화면에서 **반복 플레이** 작업을 추가합니다. 현재 곡과 난이도를 선택하고 횟수를 **1**로 설정합니다. 시작하기 전에 판당 LB 소모량을 확인하세요.

MXU에는 [VC++ 2015–2022 런타임](https://aka.ms/vs/17/release/vc_redist.x64.exe)과 WebView2(Windows 10/11에는 보통 기본 포함)가 필요합니다.

## 작업 목록

| 목적 | MXU에서 추가할 작업 |
|---|---|
| 실행 및 전환 | [게임 시작](docs/ko/usage.md#게임-시작) · [서버 전환](docs/ko/usage.md#서버-전환) · [계정 전환](docs/ko/usage.md#계정-전환) |
| 자유 라이브 | [반복 플레이](docs/ko/usage.md#반복-플레이) · [LB 소진](docs/ko/usage.md#lb-소진) · [방치 플레이](docs/ko/usage.md#방치-플레이) · [AP 채우기](docs/ko/usage.md#ap-채우기) |
| 기간 한정 이벤트 | [챌린지 라이브](docs/ko/usage.md#챌린지-라이브) · [트라이얼 라이브](docs/ko/usage.md#트라이얼-라이브) · [방치 플레이(트라이얼 라이브)](docs/ko/usage.md#방치-플레이트라이얼-라이브) |
| 멀티 플레이 | [격주 라이브](docs/ko/usage.md#격주-라이브) · [격주 스테이지](docs/ko/usage.md#격주-스테이지) · [방치 플레이(격주 스테이지)](docs/ko/usage.md#방치-플레이격주-스테이지) |
| 일일 보상 | [데일리 수령](docs/ko/usage.md#데일리-수령) · [광고 보기](docs/ko/usage.md#광고-보기) |
| 도구 및 종료 | [게임 종료](docs/ko/usage.md#게임-종료) · [통계 창 열기](docs/ko/usage.md#통계-창-열기) · [알림 테스트](docs/ko/usage.md#알림-테스트) |

**작업 순서 예시**　LB 소진 → 데일리 수령 → 게임 종료. 연주 미션을 마친 뒤 보상을 받을 수 있습니다. 횟수 제한이 없는 방치 작업은 마지막에 두세요.

연주 및 일일 작업은 자동으로 게임을 실행합니다. 두 서버의 앱을 모두 설치했다면 각 작업 그룹 앞에 「서버 전환」 작업을 추가하세요. [모든 작업 및 옵션](docs/ko/usage.md#작업)

## 업데이트 및 이전

작업 시작 시 업데이트를 확인합니다. MXU 설정의 업데이트 항목에서 버전과 진행 상황을 확인할 수 있습니다.

- **무중단 업데이트**　유휴 상태에서 파일을 교체합니다. MXU를 다시 시작하지 않아도 다음 작업부터 적용됩니다.
- **재시작 필요**　작업이나 화면 설정이 변경된 경우 MXU 재시작 후 적용됩니다.
- **전체 업데이트**　실행 환경이 바뀌면 전체 패키지를 받습니다. 수동으로 이전하기 전에 통계 및 업적에서 기록을 내보내고 기존 폴더를 보관하세요. [백업 및 복원](docs/ko/usage.md#백업-및-복원)

v0.2.x에서 v0.3.x로 이전하려면 전체 패키지가 필요합니다. MFAA 사용자는 MXU에서 기록을 가져온 뒤 기기와 작업을 다시 설정하세요.

## 자주 묻는 질문

| 증상 | 확인할 사항 |
|---|---|
| MuMu를 찾을 수 없음 | 인스턴스를 켜고 [연결 설정과 ADB 포트](docs/ko/usage.md#에뮬레이터-연결)를 확인하세요. |
| 다른 서버가 열리거나 버튼 인식 실패 | [게임 언어와 서버](docs/ko/usage.md#환경-요구-사항)를 확인하세요. 두 버전이 모두 설치되어 있다면 원하는 버전을 먼저 열거나 「서버 전환」 작업을 추가하세요. |
| 채보나 커버 누락 | 일부 곡만 기본 제공됩니다. 누락된 파일은 `assets.bdon.moe`에서 받습니다. [네트워크와 프록시 설정](docs/ko/usage.md#채보-및-네트워크)을 확인하세요. |
| 프레임 저하 또는 콤보 끊김 | MV를 끄고 효과를 낮추세요. 프레임이 안정되면 [타이밍 보정](docs/ko/usage.md#시간-오프셋과-자동-보정)을 확인하세요. |
| 자동 업데이트 실패 | 백업을 보관하고 `data/update.log`를 확인하세요. [업데이트 문제 해결](docs/ko/usage.md#업데이트-및-문제-해결)을 참고하세요. |

## 실측 결과와 알려진 제한

- **프레임**　MISS가 이어지면 프레임과 효과 설정을 확인하세요. 프레임 저하와 터치 지연은 동기화에 영향을 줍니다.
- 협동 라이브는 지원하지 않습니다. 챌린지 라이브와 트라이얼 라이브는 해당 이벤트 기간에만 이용할 수 있습니다.
- 커버를 먼저 확인한 뒤 곡명과 레벨을 대조합니다. 정보가 서로 맞지 않으면 해당 판의 곡 판별을 중단합니다.
- 첫 노트가 아주 이른 곡(첫 노트가 화면 전환이 끝나기 전에 이미 화면에 들어오는 곡)은 동기화에 실패할 수 있으며, 이때는 일시정지하고 그 판을 재시도합니다
- 지금까지는 주로 MuMu + 국제 서버, 이펙트와 연출 레벨을 낮춘 설정에서 검증했습니다. 일본 서버에서는 프리 라이브, AP 채우기, 데일리 수령만 검증했습니다

<details>
<summary>과거 측정 결과 보기</summary>

**과거 측정 결과 · 2026년 10월 4~8일**　[기록을 추가한 시점](https://github.com/ChissaQAQ/OurNotes-Auto/commit/d609c5baba243a8868e21bb517665abe247b3f40)의 버전은 v0.1.4입니다. 기기와 버전에 따라 결과가 달라집니다.

실측(MuMu 6.6.4, Android 15 인스턴스 4코어 6GB 60프레임, 사람처럼 치기 끔). EXPERT는 판마다 잰 게임 프레임레이트별로 나눠 집계했습니다:

| 게임 프레임레이트 | 판 수 | ALL PERFECT | FULL COMBO |
|---|---|---|---|
| 50프레임 이상(원활) | 1075 | 1056(98.2%) | 1060(98.6%) |
| 40~49프레임 | 202 | 187(92.6%) | 190(94.1%) |
| 40프레임 미만 | 126 | 111(88.1%) | 114(90.5%) |

원활할 때 플레이한 EXPERT 채보 48개는 모두 ALL PERFECT를 달성한 적이 있고, AP를 못 한 판도 평균 1~2개 판정만 놓쳤으며 대부분 가끔 나오는 MISS 하나입니다. EASY, NORMAL, HARD는 따로 154판이며 ALL PERFECT 150판(97%), FULL COMBO 152판입니다.

</details>

## 문제 보고

[Issues](https://github.com/ChissaQAQ/OurNotes-Auto/issues)에 올려 주세요. 다음을 첨부하면 좋습니다:

- 무슨 일이 있었는지, 어떻게 되기를 기대했는지, 그리고 대략적인 시각(로그를 시간으로 찾습니다)
- 배포 폴더에서 PowerShell로 `./python/python.exe -m ournotes_auto export-logs`를 실행하세요. `data`에 생성된 진단 ZIP을 확인한 후 에뮬레이터 버전과 해상도와 함께 첨부하세요. 원본 로그와 `debug` 폴더에는 알림 키나 계정 정보가 있을 수 있으므로 공개하지 마세요.
- 로그에 언급된 스크린샷(오류가 나면 로그에 「截图 debug/nav/….png」라고 기록됩니다)
- 곡 플레이 문제: 곡명, 난이도, 가능하면 결과 화면 스크린샷
- 로그와 스크린샷에는 플레이어 닉네임, 친구 초대 코드가 들어 있을 수 있으니 올리기 전에 가려도 됩니다

## 라이선스

Copyright (C) 2026 ChissaQAQ

이 프로젝트는 [AGPL-3.0](LICENSE)(버전 3만 해당)으로 공개되며, AGPL-3.0 제7조에 따라 두 가지 추가 조항이 있습니다: 배포할 때 작성자 표시와 「무료 오픈 소스」 고지를 유지할 것, 수정판에는 수정했음을 표시할 것. 자세한 내용은 [이용 약관](TERMS_OF_SERVICE.md)(중국어) 제2조를 참고하세요. 이 소프트웨어를 사용하려면 이용 약관의 커뮤니티 규범과 면책 조항도 지켜야 합니다.

배포 패키지의 서드파티 구성 요소는 각자의 라이선스에 따라 배포됩니다. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)를 참고하세요.

소프트웨어 아이콘(`docs/ui/icon.png`, `docs/ui/logo.ico`)은 《BanG Dream! It's MyGO!!!!!》 애니메이션 공식 사이트에서 가져온 것으로, 저작권은 ©BanG Dream! Project에 있으며 AGPL-3.0 허가 범위에 **포함되지 않습니다**. 이용 약관 2.5를 참고하세요.

## 감사의 말

- [autodori](https://github.com/EvATive7/autodori): 설계 참고(GPLv3). 이 프로젝트는 그 코드를 복사하지 않았습니다
- [bdon.moe](https://bdon.moe/) 채보 사이트, [haneoka.org](https://haneoka.org/) 국제 서버 곡명 데이터(함께 들어 있는 곡명표는 여기서 정리한 것이며, 실행 중에는 접속하지 않습니다)
- [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)과 [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets)(OCR 모델)
- GUI: [MXU](https://github.com/MaaXYZ/MXU)
