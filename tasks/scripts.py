# pylint: disable=C0301, E0401
"""
Deploy custom scripts and create system-wide symbolic links using pyinfra.

This module synchronizes scripts from the local files/scripts/ directory to the user's home directory and creates symbolic links in /usr/local/bin/ so the scripts can be executed from anywhere.

Configuration: homedir (str): User's home directory, used as the destination for deployed scripts.

username (str): Owner of deployed scripts.
    Retrieved from `host.data.username`. Defaults to "root".

usergroup (str): Group ownership of deployed scripts.
    Retrieved from `host.data.usergroup`. Defaults to "root".

Operations:

1. Synchronize scripts from `files/scripts/` to `~/scripts/`.
2. Preserve existing destination files that are not present in
   the source directory by disabling deletion.
3. Recursively discover all files in the local scripts directory.
4. Create symbolic links in `/usr/local/bin/` pointing to their
   corresponding deployed files.

File permissions:

- Deployed scripts: 0750.
- Symbolic links retain the permissions of their target files.

Notes:

- Script deployment runs without sudo.
- System-wide symbolic links are created with sudo.
- Symlink names use the original filename.
- Existing destination files are preserved except verified obsolete sync utilities.

"""

import shlex
from pathlib import Path

from pyinfra import host, logger
from pyinfra.operations import files, server

from common import command_output, initialize

if not hasattr(__import__('builtins'), 'homedir'):
    initialize(host)

src = Path("files/scripts/")

files.sync(
    name="Install scripts",
    src="files/scripts/",
    dest=f"{homedir}/scripts/", # pylint: disable=undefined-variable
    delete=False,
    user=host.data.get("username", "root"),
    group=host.data.get("usergroup", "root"),
    mode="750",
    _sudo=False,
)

for file in src.rglob("*"):
    if file.is_file():
        files.link(
            name=f"Symlink {file.name}",
            path=f"/usr/local/bin/{file.name}",
            target=f"{homedir}/scripts/{file.relative_to(src)}", # pylint: disable=undefined-variable
            _sudo=True,
        )


# Retire only exact previously shipped files with the matching managed symlink.
# Older or locally modified versions are deliberately left for manual review.
_LEGACY_SYNC = {'export_cosmic_config.py':'592a1450d15beefdf4b425241c19e21650df3dc5','sync-mullvad-browser.py':'379322fe59ebd2926d2026fe1a9ef14ca2f690ee','sync-usbguard.py':'e3569153d638223e4907aa5d0e4215e5f8d764e3','sync-vscodium.py':'bb648cfa4149a6fba7e474b258376767012fd5d9'}
_CLEANUP_SYNC = r'''
import hashlib
import os
import sys
from pathlib import Path

path, link, expected, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
if not link.is_symlink() or os.readlink(link) != str(path):
    print("unchanged")
elif path.is_symlink() or not path.is_file():
    print("preserve")
else:
    data = path.read_bytes()
    digest = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    if digest != expected:
        print("preserve")
    elif mode == "check":
        print("drift")
    else:
        link.unlink()
        path.unlink()
        print("removed")
'''
for name, digest in _LEGACY_SYNC.items():
    args = ["python3", "-c", _CLEANUP_SYNC,
            f"{homedir}/scripts/{name}", f"/usr/local/bin/{name}", digest]  # pylint: disable=undefined-variable
    status = command_output(host, shlex.join([*args, "check"]), _sudo=True).strip()
    if status == "drift":
        server.shell(name=f"Remove obsolete deployed sync utility {name}",
                     commands=[shlex.join([*args, "apply"])], _sudo=True)
    elif status == "preserve":
        logger.warning("Preserving obsolete sync utility %s: ownership or content differs", name)
