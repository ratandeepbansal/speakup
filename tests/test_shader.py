"""The orb's fluid ships as a compiled shader. It must be the one its source builds."""
import shutil
import subprocess
from pathlib import Path

import pytest

SHADERS = Path(__file__).resolve().parent.parent / "shaders"
QSB = shutil.which("qsb") or shutil.which("qsb", path="/usr/lib/qt6/bin")


def test_the_compiled_shader_is_shipped_and_used():
    assert (SHADERS / "fluid.frag").is_file() and (SHADERS / "fluid.frag.qsb").is_file()
    qml = (SHADERS.parent / "Reader.qml").read_text()
    assert 'Qt.resolvedUrl("shaders/fluid.frag.qsb")' in qml
    assert "fluid.status === ShaderEffect.Error" in qml     # the plain disc stands in if it fails


@pytest.mark.skipif(QSB is None, reason="Qt's shader compiler (qsb) is not installed")
def test_the_compiled_shader_matches_its_source(tmp_path):
    out = tmp_path / "fluid.frag.qsb"
    subprocess.run([QSB, "--glsl", "100 es,120,150", "-o", str(out), str(SHADERS / "fluid.frag")],
                   check=True, capture_output=True, timeout=60)
    assert out.read_bytes() == (SHADERS / "fluid.frag.qsb").read_bytes()
