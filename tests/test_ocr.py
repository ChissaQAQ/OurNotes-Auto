"""MaaOcr 每次识别后清掉 Tasker 记下的识别详情（#94）；清不了照常识别。"""

from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ournotes_auto.nav import ocr as ocr_module
from ournotes_auto.nav.ocr import MaaOcr
from ournotes_auto.result_reader import OcrItem

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "resource" / "model" / "ocr"
FIXTURES = Path(__file__).parent / "fixtures"


class FakeTasker:
    def __init__(self, clear=lambda: True):
        self.cleared = 0
        self._clear = clear

    def post_recognition(self, kind, param, image):
        reco = SimpleNamespace(all_results=[SimpleNamespace(text="LIVE", box=[10, 20, 30, 40], score=0.9)])
        detail = SimpleNamespace(nodes=[SimpleNamespace(recognition=reco)])
        return SimpleNamespace(wait=lambda: SimpleNamespace(get=lambda: detail))

    def clear_cache(self):
        self.cleared += 1
        return self._clear()


def _ocr(tasker) -> MaaOcr:
    ocr = MaaOcr.__new__(MaaOcr)  # 不加载模型
    ocr.model, ocr.design, ocr._text = "", (1280, 720), (lambda t: t)
    ocr._tasker = tasker
    ocr._clear_ok = True
    return ocr


IMAGE = np.zeros((720, 1280, 3), np.uint8)


def test_clears_cache_after_each_read():
    tasker = FakeTasker()
    ocr = _ocr(tasker)
    assert [i.text for i in ocr.read(IMAGE)] == ["LIVE"]
    assert ocr.read_text(IMAGE, (0, 0, 100, 50)) == "LIVE"
    assert tasker.cleared == 2


def _boom():
    raise RuntimeError("MaaTaskerClearCache")


@pytest.mark.parametrize("clear", [_boom, lambda: False])
def test_clear_failure_keeps_reading(clear):
    """清不了（出错或返回失败）：这次的结果照常返回，之后不再清。"""
    tasker = FakeTasker(clear)
    ocr = _ocr(tasker)
    assert [i.text for i in ocr.read(IMAGE)] == ["LIVE"]
    assert [i.text for i in ocr.read(IMAGE)] == ["LIVE"]
    assert tasker.cleared == 1


def test_read_reuses_only_identical_recent_pages(monkeypatch):
    clock = [1.0]
    monkeypatch.setattr(ocr_module, "perf_counter", lambda: clock[0])
    tasker = FakeTasker()
    ocr = _ocr(tasker)
    frame = IMAGE.copy()
    ocr.read(frame).clear()
    assert ocr.read(frame.copy())[0].text == "LIVE" and tasker.cleared == 1
    frame[-1, -1, 1] = 1
    ocr.read(frame)
    clock[0] += 2.1
    ocr.read(frame)
    ocr.read(frame, (0, 0, 50, 20))
    assert tasker.cleared == 4 and ocr.counters()[:3] == (4, 0, 1)


def test_cell_crop_is_scaled_bounded_and_refreshes_on_change(monkeypatch):
    ocr = _ocr(FakeTasker())
    frame = np.zeros((1080, 1920, 3), np.uint8)
    seen = []

    def detect(model, image, roi, only_rec):
        assert only_rec and image.flags.c_contiguous
        seen.append((image.shape, roi))
        return [SimpleNamespace(text=str(image[0, 0, 0]))], 1.0, 1.0

    monkeypatch.setattr(ocr, "_run_model", detect)
    roi = (10.5, 20, 100, 30)
    frame[30, 16, 0] = 9
    assert ocr.read_text(frame, roi) == "9"
    frame[29, 16] = 12  # 格外像素变化不影响局部识别
    assert ocr.read_text(frame, roi) == "9" and seen == [((45, 150, 3), None)]
    for i in range(60):
        frame[30, 16, 0] = i
        assert ocr.read_text(frame, roi) == str(i)
    assert len(ocr._memo.numbers) == 48 and ocr.counters()[2] == 2
    bad = (-5, 20, 100, 30)
    ocr.read_text(frame, bad)
    assert seen[-1] == (frame.shape, bad)  # 越界时仍交给 Maa 处理


def test_failed_read_clears_tasker_and_does_not_cache(monkeypatch):
    tasker = FakeTasker()
    ocr = _ocr(tasker)
    with monkeypatch.context() as patch:
        patch.setattr(tasker, "post_recognition", lambda *args: _boom())
        with pytest.raises(RuntimeError):
            ocr.read(IMAGE)
    assert ocr.read(IMAGE)[0].text == "LIVE" and tasker.cleared == 2


CELLS = [(100, 40, 40, 24), (180, 40, 40, 24), (100, 90, 40, 24), (180, 90, 40, 24)]


def _box(text, x, y, score=0.999):
    return SimpleNamespace(text=text, score=score, box=[x, y, 20, 18])


@pytest.mark.parametrize("scale", [1, 1.5])
def test_batch_maps_detections_to_the_original_cells(monkeypatch, scale):
    ocr = _ocr(FakeTasker())
    frame = np.zeros((int(720 * scale), int(1280 * scale), 3), np.uint8)
    for i, (x, y, _, _) in enumerate(CELLS):
        frame[int(y * scale), int(x * scale)] = i + 1

    def detect(model, image, roi, only_rec):
        assert not only_rec and roi is None and image.flags.c_contiguous
        assert image.shape == (88 * scale, 120 * scale, 3)
        detections = []
        for i, (left, top) in enumerate([(10, 10), (70, 10), (10, 54), (70, 54)]):
            assert image[int(top * scale), int(left * scale), 0] == i + 1
            box = _box(str(i), left + 8, top + 3)
            box.box = [round(v * scale) for v in box.box]
            detections.append(box)
        return detections[::-1], 1., 1.

    monkeypatch.setattr(ocr, "_run_model", detect)
    items = ocr.read_regions(frame, CELLS, digit_columns=2)
    assert [it.text for it in items] == ["0", "1", "2", "3"]
    for it, (x, y, _, _) in zip(items, CELLS):
        assert it.x == x + 8 and abs(it.y - y - 3) < 0.5


@pytest.mark.parametrize("bad", [
    [], [_box("1", 18, 13), _box("2", 18, 13)],  # 漏格、同一格多个框
    [_box("O", 18, 13)], [_box("01", 18, 13)], [_box("12345", 18, 13)], [_box("1", 18, 13, 0.85)],
    [_box("7", 50, 13)], [_box("7", -1, 13)],  # 中心在留白，或越界
])
def test_ambiguous_digits_force_retry_without_cache(monkeypatch, bad):
    ocr = _ocr(FakeTasker())
    monkeypatch.setattr(ocr, "_run_model", lambda *args: (bad, 1., 1.))
    assert ocr.read_regions(IMAGE, CELLS[:1], digit_columns=1) is None
    assert not ocr._memo.packed


def test_packed_cache_is_separate_bounded_and_uses_current_pixels(monkeypatch):
    ocr = _ocr(FakeTasker())
    clock = [10.]
    monkeypatch.setattr(ocr_module, "perf_counter", lambda: clock[0])
    page = ocr.read(IMAGE)
    seen = []

    def detect(model, image, roi, only_rec):
        seen.append(image.shape)
        return [_box(str(image[10, 10, 0]), 18, 13)], 1., 1.

    monkeypatch.setattr(ocr, "_run_model", detect)
    frame = IMAGE.copy()
    for digit_columns in (0, 1):
        ocr.read_regions(frame, CELLS[:1], digit_columns=digit_columns).clear()
    frame[0, 0] = 123
    for digit_columns in (0, 1):
        assert ocr.read_regions(frame, CELLS[:1], digit_columns=digit_columns)[0].text == "0"
    assert ocr.read(IMAGE) == page and len(seen) == 2
    # 同样的像素，位置和坐标变了不能沿用原来那格。
    assert ocr.read_regions(frame, CELLS[1:2])[0].x == 188
    clock[0] += 2.1
    assert ocr.read_regions(frame, CELLS[1:2])[0].x == 188 and len(seen) == 4
    for i in range(1, 60):
        frame[40, 100] = i
        assert ocr.read_regions(frame, CELLS[:1], digit_columns=1)[0].text == str(i)
    assert len(ocr._memo.packed) == 2


def test_invalid_grid_and_inference_error_fall_back(monkeypatch):
    tasker = FakeTasker()
    ocr = _ocr(tasker)
    for regions in ([], CELLS[:3], [(-1, 0, 40, 24), CELLS[0]], [(0, 0, 0, 10), CELLS[0]]):
        assert ocr.read_regions(IMAGE, regions, digit_columns=2) is None
    assert not tasker.cleared
    monkeypatch.setattr(tasker, "post_recognition", lambda *args: _boom())
    assert ocr.read_regions(IMAGE, CELLS, digit_columns=2) is None
    assert tasker.cleared == 1 and not ocr._memo.packed


def test_only_unchanged_regions_reuse_full_screen_text(monkeypatch):
    ocr = _ocr(FakeTasker())
    frame = IMAGE.copy()
    label = OcrItem(109, 41, 20, 16, "GREAT")
    other = OcrItem(1, 1, 12, 12, "无关")
    ocr.remember_regions(frame, CELLS[:1], [other, label])
    frame[0, 0] = 1
    assert ocr.read_regions(frame, CELLS[:1]) == [label]
    assert ocr.counters()[:3] == (0, 0, 1)
    monkeypatch.setattr(ocr, "_run_model", lambda *args: ([_box("0", 18, 13)], 1., 1.))
    assert ocr.read_regions(frame, CELLS[:1], digit_columns=1)[0].text == "0"
    assert ocr.read_regions(frame, CELLS[:1]) == [label]
    frame[40, 100, 0] = 1
    assert ocr.read_regions(frame, CELLS[:1])[0].text == "0"
    assert ocr.counters()[:3] == (2, 0, 2)


@pytest.mark.skipif(
    not all((MODEL_DIR / f).is_file() for f in ("det.onnx", "rec.onnx", "keys.txt")),
    reason="缺少 OCR 模型 resource/model/ocr",
)
def test_real_clear_cache_keeps_results():
    """真的 MaaFramework：清缓存成功，清过之后识别结果不变。"""
    ocr = MaaOcr(ROOT / "resource")
    img = cv2.imdecode(np.fromfile(FIXTURES / "results" / "totals_ap.jpg", np.uint8), cv2.IMREAD_COLOR)
    first = ocr.read(img)
    assert first and ocr._clear_ok
    ocr._memo.page = None  # 再跑一次真实推理，确认 Tasker 清缓存后仍能识别
    assert ocr.read(img) == first and ocr.counters()[0] == 2
