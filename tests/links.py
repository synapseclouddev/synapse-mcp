import sys
from pathlib import Path

import pytest


def link(path: Path, target: Path) -> None:
    """A symbolic link. Windows without that right gets a junction to a folder, and skips a link to a file."""
    try:
        path.symlink_to(target)

    except OSError:
        if sys.platform != "win32" or not target.is_dir():
            pytest.skip("this machine cannot create symbolic links")

        import _winapi

        _winapi.CreateJunction(str(target), str(path))
