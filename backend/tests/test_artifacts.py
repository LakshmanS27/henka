import stat

from henka_backend.application.artifacts import atomic_write


def test_atomic_source_artifacts_are_private_and_replace_symlinks(tmp_path):
    protected = tmp_path / "unrelated.txt"
    protected.write_text("preserve me")
    directory = tmp_path / "reports"
    directory.mkdir()
    destination = directory / "report.json"
    destination.symlink_to(protected)
    atomic_write(destination, b'{"source":"private"}')
    assert protected.read_text() == "preserve me"
    assert not destination.is_symlink()
    assert destination.read_bytes() == b'{"source":"private"}'
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert list(directory.iterdir()) == [destination]
