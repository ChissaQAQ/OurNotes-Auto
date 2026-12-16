import zipfile

from ournotes_auto.cli import _masked, build_parser
from ournotes_auto.logfile import export_logs


def test_feedback_only_contains_known_events(tmp_path):
    header = "2026-12-15 03:00:00 D ournotes_auto.nav.navigator: "
    (tmp_path / "ournotes.log").write_text(
        "".join(header + line + "\n" for line in (
            "画面：未知", "点击 private-user (101,202)", "导航轨迹 HOME > (101,202) > UNKNOWN",
            "导航轨迹 private-user", "notify_target=https://ntfy.sh/private-topic",
            "登录账号 private-user", "OurNotes-Auto v0.2.8.8（python）：proxy=private:secret@host",
        )), encoding="utf-8",
    )
    (tmp_path / "agent.log").write_text(header.replace(" D ", " E ") + "切换账号 private-user", encoding="utf-8")
    (tmp_path / "debug.log").write_text("secret")
    (tmp_path / "shot.png").write_bytes(b"private")
    with zipfile.ZipFile(export_logs(tmp_path)) as archive:
        assert set(archive.namelist()) == {"ournotes.log", "agent.log"}
        content = b"".join(archive.read(name) for name in archive.namelist()).decode()
    assert "HOME > (101,202) > UNKNOWN" in content and "v0.2.8.8" in content and "切换账号" in content
    assert not any(s in content for s in ("private", "ntfy", "secret"))
    assert "private" not in _masked(["switch-account", "private"])
    assert build_parser().parse_args(["export-logs"]).command == "export-logs"
