"""Board checks are recorded once and replayed: a miss is an error, titles are never stored."""

from pathlib import Path

import pytest

from odyssean.agents.board_recording import (
    BoardMissError,
    RecordingVerifier,
    board_key,
    load_recordings,
    recordings_sha256,
)
from odyssean.agents.discovery_verify import BoardCheck


class _Inner:
    def __init__(self) -> None:
        self.calls = 0

    async def verify(self, ats_vendor: str, board_slug: str) -> BoardCheck:
        self.calls += 1
        return BoardCheck(
            ats_vendor=ats_vendor,
            board_slug=board_slug,
            status="ok",
            postings=5,
            uk_postings=2,
            reported_name="Acme",
            name_source="vendor",
            sample_titles=("Machine Learning Engineer", "Data Scientist"),
        )


async def test_record_then_replay_without_titles(tmp_path: Path) -> None:
    path = tmp_path / "boards.json"
    inner = _Inner()
    recorder = RecordingVerifier(path, inner)
    first = await recorder.verify("Greenhouse", "ACME")
    await recorder.verify("greenhouse", "acme")  # same board: served from the recording
    recorder.flush()
    assert (inner.calls, recorder.recorded) == (1, 1)
    assert first.sample_titles == ()
    assert "Engineer" not in path.read_text(encoding="utf-8")
    replay = RecordingVerifier(path)
    assert await replay.verify("greenhouse", "acme") == first
    assert recordings_sha256(path) == recordings_sha256(path) != ""
    assert board_key(" Lever ", "X") == "lever/x"
    assert set(load_recordings(path)) == {"greenhouse/acme"}


async def test_replay_miss_raises_and_is_noted(tmp_path: Path) -> None:
    replay = RecordingVerifier(tmp_path / "none.json")
    with pytest.raises(BoardMissError):
        await replay.verify("ashby", "nothing")
    assert replay.misses == ["ashby/nothing"]
    replay.flush()  # nothing recorded, nothing written
    assert not (tmp_path / "none.json").exists()


def test_unreadable_recording_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "boards.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(BoardMissError):
        load_recordings(path)
