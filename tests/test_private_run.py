import os, socket, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
import private_run as pr


def test_accepts_private_dir(tmp_path):
    os.chmod(tmp_path, 0o700)
    assert pr.runtime_dir({"XDG_RUNTIME_DIR": str(tmp_path)}) == tmp_path


@pytest.mark.parametrize("env", [{}, {"XDG_RUNTIME_DIR": ""}, {"XDG_RUNTIME_DIR": "relative/dir"},
                                 {"XDG_RUNTIME_DIR": "/nonexistent/speakup"}])
def test_refuses_missing_dir_and_never_falls_back_to_tmp(env):
    with pytest.raises(pr.NoPrivateDir):
        pr.runtime_dir(env)


def test_refuses_dir_open_to_others(tmp_path):
    os.chmod(tmp_path, 0o755)
    with pytest.raises(pr.NoPrivateDir):
        pr.runtime_dir({"XDG_RUNTIME_DIR": str(tmp_path)})


def test_refuses_symlinked_dir(tmp_path):
    real = tmp_path / "real"; real.mkdir(mode=0o700)
    link = tmp_path / "link"; link.symlink_to(real)
    with pytest.raises(pr.NoPrivateDir):
        pr.runtime_dir({"XDG_RUNTIME_DIR": str(link)})


def test_socket_must_be_a_socket(tmp_path):
    fake = tmp_path / "speakup.sock"; fake.write_text("")
    with pytest.raises(pr.NoPrivateDir):
        pr.check_socket(fake)
    real = tmp_path / "real.sock"
    s = socket.socket(socket.AF_UNIX); s.bind(str(real))
    pr.check_socket(real); s.close()


def test_state_is_0600_and_staged_under_random_names(tmp_path):
    pr.write_state(tmp_path, {"status": "speaking", "text": "secret"})
    files = list(tmp_path.iterdir())
    assert [f.name for f in files] == [pr.STATE_NAME]
    assert files[0].stat().st_mode & 0o777 == 0o600
