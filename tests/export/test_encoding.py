import pytest

from bti.engine import scene
from bti.export import plan, render, settings


@pytest.mark.parametrize(("quality", "encoder", "expected"), [
    ("final", "amf", ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "14",
                      "-qp_p", "16", "-pix_fmt", "yuv420p", "-g", "60"]),
    ("final", "x264", ["-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p",
                       "-g", "60", "-threads", "4"]),
    ("preview", "amf", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p",
                        "-g", "60", "-threads", "4"]),
])
def test_encoder_command_line(quality, encoder, expected, tmp_path):
    out = tmp_path / "out.mp4"
    cmd = scene.encode_command("custom-ffmpeg", 1920, 1080, 30, out, quality, None, encoder)
    assert cmd[0] == "custom-ffmpeg"
    assert cmd[cmd.index("-c:v"):cmd.index("-movflags")] == expected
    assert cmd[-1] == str(out)


def test_export_passes_resolved_encoder_and_ffmpeg_to_engine(tmp_path):
    cfg = settings.Settings(encoder="amf", ffmpeg="custom-ffmpeg")
    cmd = render.engine_command(tmp_path, plan.PartSpec(0, 0, 60, 30), tmp_path / "out.mp4", cfg)
    assert cmd[cmd.index("--encoder") + 1] == "amf"
    assert cmd[cmd.index("--ffmpeg") + 1] == "custom-ffmpeg"
