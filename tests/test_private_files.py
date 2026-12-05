"""The owner-only check used by the credential-file tests catches a shared file on this platform."""

import os
import subprocess

import pytest

from tests._private_files import assert_owner_only


def _share_with_everyone(path):
    if os.name == "nt":   # grant Everyone (S-1-1-0) read access
        subprocess.run(["icacls", str(path), "/grant", "*S-1-1-0:R"], check=True, capture_output=True)
    else:
        os.chmod(path, 0o644)


@pytest.mark.unit
def test_a_private_file_passes_and_a_shared_one_fails(tmp_path):
    private = tmp_path / "private.json"
    private.write_text("{}")
    os.chmod(private, 0o600)
    assert_owner_only(private)

    shared = tmp_path / "shared.json"
    shared.write_text("{}")
    os.chmod(shared, 0o600)
    _share_with_everyone(shared)
    with pytest.raises(AssertionError):
        assert_owner_only(shared)
