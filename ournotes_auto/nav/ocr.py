"""MaaFramework OCR：只借用它的识别能力，截图与点击仍走设备后端。

MaaFramework 的 Tasker 必须绑定控制器才能工作，这里绑定一个什么都不做的控制器，
再用 ``post_recognition`` 对传入的截图直接识别。
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from time import perf_counter

import numpy as np

from ..ocr_models import missing as missing_files
from ..result_reader import OcrItem
from .lang import HANGUL, localize
from .screens import Rect, in_roi

logger = logging.getLogger(__name__)

_NUMBER = re.compile(r"[\d\s/:,.%+-]*\d[\d\s/:,.%+-]*")
_KANA = re.compile(r"[\u3040-\u30ff]")
_PAGE_TTL_S = 2.0


class _OcrMemo:
    """全屏、局部文字、数字表各记上一次读数，另记少量单格数字。不持有截图或 Maa 的识别对象。"""

    def __init__(self):
        self.page = None
        self.packed: dict[bool, tuple] = {}
        self.numbers: dict[tuple, str] = {}
        self.pages = self.lines = self.hits = 0
        self.seconds = 0.0


def _fingerprint(image: np.ndarray) -> tuple:
    # 对连续数组原地取摘要，不额外创建整屏 bytes。按钮、数字有一个像素变化就不能复用。
    return image.shape, image.dtype.str, hashlib.sha256(image).digest()


def _scale_roi(roi, sx: float, sy: float) -> tuple[int, int, int, int]:
    x, y, w, h = roi
    return round(x * sx), round(y * sy), round(w * sx), round(h * sy)


@dataclass
class _PackedRegions:
    canvas: np.ndarray
    boxes: list[tuple[int, int, int, int]]
    offsets: list[tuple[int, int]]
    gap: int
    sx: float
    sy: float

    def key(self, model: str, digit_columns: int) -> tuple:
        return model, self.sx, self.sy, tuple(self.boxes), digit_columns, _fingerprint(self.canvas)

    def locate(self, box, text: str) -> tuple[int, OcrItem] | None:
        """按文字中心找回原来的框。检测框边缘能伸进留白，但不能跨格。"""
        bx, by, bw, bh = box
        pad = self.gap / 2
        for i, ((left, top), (x, y, w, h)) in enumerate(zip(self.offsets, self.boxes)):
            dx, dy = bx - left, by - top
            if not (0 <= dx + bw / 2 < w and 0 <= dy + bh / 2 < h):
                continue
            if bw <= 0 or bh <= 0 or dx < -pad or dy < -pad or dx + bw > w + pad or dy + bh > h + pad:
                return None
            return i, OcrItem((x + dx) / self.sx, (y + dy) / self.sy, bw / self.sx, bh / self.sy, text)
        return None


def _pack_regions(
    image: np.ndarray, design: tuple[int, int], regions: Sequence[Rect], columns: int,
) -> _PackedRegions | None:
    """各行可以不同高，块与块之间留出空隙，防止检测模型把两格读成一串数字。"""
    if image.ndim != 3 or image.shape[2] != 3 or not regions or columns < 1 or len(regions) % columns:
        return None
    h, w = image.shape[:2]
    sx, sy = w / design[0], h / design[1]
    boxes = [_scale_roi(r, sx, sy) for r in regions]
    gap = max(2, round(20 * min(sx, sy)))
    if any(not (0 <= x < x + rw <= w and 0 <= y < y + rh <= h) for x, y, rw, rh in boxes):
        return None
    stride = max(rw for _, _, rw, _ in boxes) + gap
    heights = [max(b[3] for b in boxes[i:i + columns]) + gap for i in range(0, len(boxes), columns)]
    canvas = np.zeros((sum(heights), stride * columns, 3), dtype=image.dtype)
    offsets = []
    top = 0
    for i, (x, y, rw, rh) in enumerate(boxes):
        row, col = divmod(i, columns)
        left = col * stride + (stride - rw) // 2
        y0 = top + (heights[row] - rh) // 2
        canvas[y0:y0 + rh, left:left + rw] = image[y:y + rh, x:x + rw]
        offsets.append((left, y0))
        if col == columns - 1:
            top += heights[row]
    return _PackedRegions(canvas, boxes, offsets, gap, sx, sy)


def _pick(main: str, extra: str, main_score: float = 0.0, extra_score: float = 0.0) -> str:
    """同一个框两个模型读到的字：默认模型读出假名（日文曲名）就用它，另一个模型读出韩文就用另一个，
    其余（数字、英文、符号）用默认模型的（韩文模型的字表里没有「/」「:」「,」，「2/10」会读成「210」）。
    默认模型读出的是数字（「0/5」）、又不比另一个短时也用它，韩文模型会读成「이5」这样（「1회남음」默认模型只读出「1」）。
    默认模型很有把握、韩文模型没把握时也用默认模型的：B 站登录界面不随游戏语言变，还是简中（「退出登录」1.00 对「原出끔志」0.32）。"""
    if _KANA.search(main) or not HANGUL.search(extra):
        return main
    if main_score >= 0.9 and main_score - extra_score >= 0.15:
        return main
    if _NUMBER.fullmatch(main) and len(main.replace(" ", "")) >= len(extra.replace(" ", "")):
        return main
    return extra


class OcrUnavailable(RuntimeError):
    pass


def _null_controller():
    from maa.controller import CustomController

    class NullController(CustomController):
        def connect(self) -> bool:
            return True

        def request_uuid(self) -> str:
            return "ournotes-null"

        def start_app(self, intent: str) -> bool:
            return False

        def stop_app(self, intent: str) -> bool:
            return False

        def screencap(self) -> np.ndarray:
            return np.zeros((720, 1280, 3), np.uint8)

        def click(self, x: int, y: int) -> bool:
            return False

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
            return False

        def touch_down(self, contact: int, x: int, y: int, pressure: int) -> bool:
            return False

        def touch_move(self, contact: int, x: int, y: int, pressure: int) -> bool:
            return False

        def touch_up(self, contact: int) -> bool:
            return False

        def click_key(self, keycode: int) -> bool:
            return False

        def input_text(self, text: str) -> bool:
            return False

        def key_down(self, keycode: int) -> bool:
            return False

        def key_up(self, keycode: int) -> bool:
            return False

    return NullController()


class MaaOcr:
    """``read`` 返回的坐标已换算到 ``design`` 尺寸（默认 1280x720），界面坐标表都按该尺寸书写。

    读到的文字经 :func:`~ournotes_auto.nav.lang.localize` 换成简中界面上的说法（``raw`` 时原样返回）。
    """

    def __init__(
        self,
        bundle: str | Path = "resource",
        model: str = "",
        design: tuple[int, int] = (1280, 720),
        raw: bool = False,
    ):
        from maa.resource import Resource
        from maa.tasker import Tasker

        for m in {"", model}:
            missing = missing_files(Path(bundle) / "model" / "ocr", m)
            if missing:
                model_dir = Path(bundle) / "model" / "ocr" / m
                raise OcrUnavailable(
                    f"缺少 OCR 模型 {model_dir}/{{{','.join(missing)}}}：请运行 python tools/fetch_ocr.py 下载"
                )
        # 指定了其他模型（如韩文）时两个模型都识别、逐框挑（见 _pick）；两个模型的检测模型相同，框一致
        self.model = model
        self.design = design
        self._text = (lambda t: t) if raw else localize
        self._resource = Resource()
        if not self._resource.post_bundle(Path(bundle)).wait().succeeded:
            raise OcrUnavailable(f"MaaFramework 加载资源 {bundle} 失败")
        self._controller = _null_controller()
        self._controller.post_connection().wait()
        self._tasker = Tasker()
        if not self._tasker.bind(self._resource, self._controller) or not self._tasker.inited:
            raise OcrUnavailable("MaaFramework Tasker 初始化失败")
        self._clear_ok = True  # 见 _clear_cache

    @cached_property
    def _memo(self) -> _OcrMemo:
        return _OcrMemo()

    def counters(self) -> tuple[int, int, int, float]:
        m = self._memo
        return m.pages, m.lines, m.hits, m.seconds

    def _run(self, image: np.ndarray, roi: tuple[int, int, int, int] | None, only_rec: bool):
        start = perf_counter()
        if only_rec:
            self._memo.lines += 1
        else:
            self._memo.pages += 1
        results, sx, sy = self._run_model("", image, roi, only_rec)
        if self.model:
            extra = {tuple(r.box): r for r in self._run_model(self.model, image, roi, only_rec)[0]}
            for r in results:
                if e := extra.get(tuple(r.box)):
                    r.text = _pick(r.text, e.text, r.score, e.score)
        self._memo.seconds += perf_counter() - start
        return results, sx, sy

    def _run_model(self, model: str, image: np.ndarray, roi: tuple[int, int, int, int] | None, only_rec: bool):
        from maa.pipeline import JOCR, JRecognitionType

        h, w = image.shape[:2]
        sx, sy = w / self.design[0], h / self.design[1]
        param = JOCR(threshold=0.0, model=model, only_rec=only_rec)
        if roi is not None:
            param.roi = _scale_roi(roi, sx, sy)
        try:
            job = self._tasker.post_recognition(JRecognitionType.OCR, param, np.ascontiguousarray(image)).wait()
            detail = job.get()
            reco = detail.nodes[0].recognition if detail and detail.nodes else None
            return reco.all_results if reco else [], sx, sy
        finally:
            self._clear_cache()

    def _clear_cache(self) -> None:
        """清掉 Tasker 记下的识别详情：不清的话每次识别都留一份，挂机越久占得越多（#94）。

        识别结果在这之前已经复制成 Python 对象，清掉不影响；清不了（旧版 MaaFramework 等）就不再清，照常识别。
        """
        if not self._clear_ok:
            return
        try:
            self._clear_ok = bool(self._tasker.clear_cache())
        except Exception as e:  # noqa: BLE001 - 只是省内存，不能影响识别
            self._clear_ok = False
            logger.debug("清理 OCR 缓存失败，不再清理：%s", e)
        else:
            if not self._clear_ok:
                logger.debug("清理 OCR 缓存失败，不再清理")

    def read(self, image: np.ndarray, roi: tuple[int, int, int, int] | None = None) -> list[OcrItem]:
        """检测并识别 BGR 截图中的全部文字；``roi`` 为设计尺寸下的 (x, y, w, h)。"""
        if roi is None:
            image = np.ascontiguousarray(image)
            key = self.model, self.design, _fingerprint(image)
            page = self._memo.page
            if page is not None and key == page[0] and perf_counter() - page[1] < _PAGE_TTL_S:
                self._memo.hits += 1
                return list(page[2])
        results, sx, sy = self._run(image, roi, only_rec=False)
        items = []
        for r in results:
            text = self._text(r.text.strip())
            if not text:
                continue
            bx, by, bw, bh = r.box
            items.append(OcrItem(bx / sx, by / sy, bw / sx, bh / sy, text))
        if roi is None:
            self._memo.page = (key, perf_counter(), tuple(items)) if items else None
        return items

    def remember_regions(self, image: np.ndarray, regions: Sequence[Rect], items: list[OcrItem]) -> None:
        """首次完整识别已确认画面。后续只变了背景时，保留这些区域的读数和原来的标签位置。"""
        packed = _pack_regions(image, self.design, regions, 1)
        if packed is not None:
            local = tuple(it for it in items if any(in_roi(it, roi) for roi in regions))
            if local:
                self._memo.packed[False] = (packed.key(self.model, 0), perf_counter(), local)

    def read_regions(
        self, image: np.ndarray, regions: Sequence[Rect], *, digit_columns: int = 0
    ) -> list[OcrItem] | None:
        """一次识别多个局部区域，返回原屏幕上的设计坐标。数字表严格按输入格子顺序返回。

        普通文字允许每块多行。数字表每格必须恰好有一串可信数字，否则由调用方逐格重读。
        """
        packed = _pack_regions(image, self.design, regions, digit_columns or 1)
        if packed is None:
            return None
        key = packed.key(self.model, digit_columns)
        # 局部识别不能挤掉全屏缓存。坐标、缩放或任一格的像素变了，都要重新识别。
        digits = bool(digit_columns)
        prev = self._memo.packed.get(digits)
        if prev and prev[0] == key and perf_counter() - prev[1] < _PAGE_TTL_S:
            self._memo.hits += 1
            return list(prev[2])
        try:
            results, _, _ = self._run(packed.canvas, None, only_rec=False)
        except RuntimeError as e:
            logger.debug("合并识别失败，按原方式重读：%s", e)
            return None
        groups: list[list[OcrItem]] = [[] for _ in regions]
        for r in results:
            text = r.text.strip()
            if digits:
                if not (r.score >= 0.97 and text.isdecimal() and len(text) <= 4 and (len(text) == 1 or text[0] != "0")):
                    return None
            elif not (text and r.score >= 0.9):
                continue
            located = packed.locate(r.box, text if digits else self._text(text))
            if located is None:
                return None
            index, item = located
            groups[index].append(item)
        if digits and any(len(group) != 1 for group in groups):
            return None
        items = [it for group in groups for it in group]
        if items:
            self._memo.packed[digits] = (key, perf_counter(), tuple(items))
        return items

    def read_text(self, image: np.ndarray, roi: tuple[int, int, int, int] | None = None) -> str:
        """把 ``roi``（省略时为整张图）整体当作一行文字识别（不做检测）。

        结算页上孤立的单个数字（如 0、2）经常被检测到却识别为空，逐格识别可靠得多。
        """
        key = None
        if roi is not None:
            # 整行识别只需要像素，不需要屏幕坐标。按 Maa 的同一套缩放和取整，避免每读一格传一张全屏。
            h, w = image.shape[:2]
            x, y, rw, rh = _scale_roi(roi, w / self.design[0], h / self.design[1])
            if 0 <= x < x + rw <= w and 0 <= y < y + rh <= h:
                image = np.ascontiguousarray(image[y:y + rh, x:x + rw])
                roi = None
                key = self.model, _fingerprint(image)
                if key in self._memo.numbers:
                    self._memo.hits += 1
                    return self._memo.numbers[key]
        results, _, _ = self._run(image, roi, only_rec=True)
        text = self._text(results[0].text.strip()) if results else ""
        if key is not None and text.isdecimal():
            numbers = self._memo.numbers
            if len(numbers) >= 48:
                numbers.pop(next(iter(numbers)))
            numbers[key] = text
        return text
