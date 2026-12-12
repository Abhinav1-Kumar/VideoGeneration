"""Real clips are joined with ffmpeg (bundled by imageio-ffmpeg); mock clips get the JSON manifest stand-in."""

import subprocess

import pytest

from vidgen.media.assembly import MANIFEST_MIME, ClipInput, FfmpegAssembler, find_ffmpeg, pick_assembler

FFMPEG = find_ffmpeg()
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="no ffmpeg")


def _clip(path, seconds, audio=False):
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=24:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-shortest"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@pytest.mark.parametrize("with_audio", [False, True])
def test_ffmpeg_joins_real_clips(tmp_path, with_audio):
    clips = [ClipInput("s1", _clip(tmp_path / "a.mp4", 2, audio=True), "video/mp4", 2, True, transition_out="fade"),
             ClipInput("s2", _clip(tmp_path / "b.mp4", 2), "video/mp4", 2, False)]
    assembler = pick_assembler(clips)
    assert isinstance(assembler, FfmpegAssembler)
    out = assembler.assemble(clips, ["c1", "c2"], tmp_path, width=640, height=360, fps=24, with_audio=with_audio)
    assert out.mime_type == "video/mp4" and out.path.stat().st_size > 1000 and out.duration_s == 4
    assert [e["start_s_in_video"] for e in out.timeline] == [0.0, 2.0]
    probe = subprocess.run([FFMPEG, "-i", str(out.path)], capture_output=True, text=True).stderr
    assert "640x360" in probe and ("Audio:" in probe) == with_audio


def test_mock_clips_get_the_manifest(tmp_path):
    stub = tmp_path / "clip.mockvideo.json"
    stub.write_text("{}")
    clips = [ClipInput("s1", stub, MANIFEST_MIME, 5, False)]
    out = pick_assembler(clips).assemble(clips, ["c1"], tmp_path, width=640, height=360, fps=24, with_audio=False)
    assert out.mime_type == MANIFEST_MIME
