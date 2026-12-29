"""谱面站压缩资源（.json.gz）和 4 项分块格式的回归测试（#174）。"""

import gzip
import hashlib
import json

import pytest
import requests

from ournotes_auto.charts import bdon
from ournotes_auto.charts.bdon import BdonClient
from ournotes_auto.config import ChartsConfig


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def response(body: bytes) -> requests.Response:
    r = requests.Response()
    r.status_code = 200
    r._content = body
    return r


class FakeHttp:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.urls = []
        self.headers = {}

    def get(self, url, timeout):
        self.urls.append(url)
        return self.outcomes.pop(0)


@pytest.fixture
def sleeps(monkeypatch):
    monkeypatch.setattr(bdon.time, "sleep", lambda _: None)
    monkeypatch.setattr(bdon, "_explained", set())
    monkeypatch.setattr(bdon, "route", lambda url: "直连")
    monkeypatch.delenv(bdon.LAUNCHED_ENV, raising=False)


def client(tmp_path, *outcomes) -> BdonClient:
    return BdonClient(ChartsConfig(cache_dir=str(tmp_path)), session=FakeHttp(*outcomes))


def test_gzipped_asset_and_parts(tmp_path, sleeps):
    """谱面站把较大的 JSON 资源压成 assets/<sha256>.json.gz（分块每项多一个压缩后大小 stored）：文件名是解压后内容的
    sha256，下载后解压校验，缓存留站点原样的压缩文件；清单里的 size 仍是解压后大小。"""
    a, b = b'"f"', b'[1, 2]'
    gz_a, gz_b = gzip.compress(a), gzip.compress(b)
    score = {
        "parts": [
            ["format", f"assets/{sha(a)}.json.gz", len(a), len(gz_a)],
            ["notes", f"assets/{sha(b)}.json.gz", len(b), len(gz_b)],
        ],
        "size": len(a) + len(b),
    }
    manifest = json.dumps({"files": {"score/0001_03.notes.json": score}}).encode()
    c = client(tmp_path, response(manifest), response(gz_a), response(gz_b))
    assert c.notes_bytes(7, "expert") == b'{"format":"f","notes":[1, 2]}'
    assert c.notes_raw(7, "expert") == {"format": "f", "notes": [1, 2]}
    assert (tmp_path / f"assets/{sha(a)}.json.gz").read_bytes() == gz_a
    assert c.notes_raw(7, "expert") == {"format": "f", "notes": [1, 2]} and len(c.http.urls) == 3

    notes = b'{"notes":[]}'
    gz = gzip.compress(notes)
    single = json.dumps({"files": {"score/0001_03.notes.json": {"asset": f"assets/{sha(notes)}.json.gz", "size": len(notes), "stored": len(gz)}}}).encode()
    c = client(tmp_path / "single", response(single), response(gz))
    assert c.notes_raw(7, "expert") == {"notes": []}


def test_gzipped_asset_bad(tmp_path):
    """压缩资源不是 gzip、或解压后内容和文件名对不上：报错且不写进缓存。"""
    notes = b'{"notes":[]}'
    single = json.dumps({"files": {"score/0001_03.notes.json": {"asset": f"assets/{sha(notes)}.json.gz", "size": len(notes), "stored": 3}}}).encode()
    for i, bad in enumerate((b"not gzip", gzip.compress(b'{"notes":[1]}'))):
        cache = tmp_path / str(i)
        c = client(cache, response(single), response(bad))
        with pytest.raises(ConnectionError, match="下载内容无效"):
            c.notes_bytes(7, "expert")
        assert not (cache / f"assets/{sha(notes)}.json.gz").exists()
