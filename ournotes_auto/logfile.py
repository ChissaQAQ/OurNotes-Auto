"""日志文件（data/ournotes.log、data/agent.log）：一直追加，打开时太大就换掉。"""

from __future__ import annotations

import logging
import re
import time
import zipfile
from pathlib import Path

LOG_MAX_BYTES = 5 * 1024 * 1024
# 这个日志记录器的消息是一张截图的相对路径（相对于程序目录），MXU 的界面日志里显示成图片，别的界面不显示
IMAGE_LOGGER = "ournotes_auto.image"


def _diagnostic(line: str) -> str | None:
    """只重建已知事件，不复制自由文本、命令行、OCR 或异常详情。"""
    from .nav.screens import Screen

    match = re.fullmatch(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ([DIWEC]) ournotes_auto(?:\.\w+)*: (.*)", line.rstrip())
    if not match:
        return None
    stamp, level, msg = match.groups()
    if version := re.match(r"OurNotes-Auto (v?[\d.]+)", msg):
        event = f"OurNotes-Auto {version[1]}"
    elif msg.startswith("画面：") and (screen := msg[3:].split("（")[0]) in Screen._value2member_map_:
        event = f"画面 {Screen(screen).name}"
    elif click := re.fullmatch(r"点击 .* (\(\d{1,5},\d{1,5}\))", msg):
        event = f"点击 {click[1]}"
    elif msg.startswith("导航轨迹 "):
        steps = msg[5:].split(" > ")
        if not all(s in Screen.__members__ or re.fullmatch(r"\(\d{1,5},\d{1,5}\)", s) for s in steps):
            return None
        event = "导航轨迹 " + " > ".join(steps[-13:])
    elif level in "WEC":
        categories = ("切换账号", "连续失败", "换歌失败", "截图", "谱面", "服务器维护", "LB", "超时", "启动", "登录", "广告", "更新")
        event = next((key for key in categories if key in msg), "其他")
    else:
        return None
    return f"{stamp} {level} {event}\n"


def export_logs(data: Path) -> Path:
    """只读本工具当前的两份日志，输出到本地新文件。"""
    data.mkdir(parents=True, exist_ok=True)
    path = data / f"diagnostics-{time.time_ns()}.zip"
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in ("ournotes.log", "agent.log"):
            source = data / name
            if source.is_symlink() or not source.is_file():
                continue
            with source.open(encoding="utf-8", errors="replace") as stream, archive.open(name, "w") as dest:
                for line in stream:
                    if event := _diagnostic(line):
                        dest.write(event.encode("utf-8"))
    return path


def log_image(path: str | Path) -> None:
    logging.getLogger(IMAGE_LOGGER).info("%s", Path(path).as_posix())


def file_handler(path: str | Path) -> logging.FileHandler:
    """完整（DEBUG 级别）、带日期的文件日志，反馈问题时附上它。

    文件超过 :data:`LOG_MAX_BYTES` 时先改名为 ``*.old.log``，只留一份旧的；别的进程正开着它时改不了名，就接着追加。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        if p.stat().st_size > LOG_MAX_BYTES:
            p.replace(p.with_suffix(".old" + p.suffix))
    except OSError:
        pass
    fh = logging.FileHandler(p, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname).1s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    return fh
