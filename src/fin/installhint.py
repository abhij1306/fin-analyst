"""The fix hint for a missing or outdated system tool, for the OS fin runs on (docs/product.md §10).

macOS installs system tools with Homebrew; Linux (Debian/Ubuntu) with apt and a pinned download.
In both, `./install.sh` installs them; macOS also names the brew command.
"""

import sys


def is_macos() -> bool:
    return sys.platform == "darwin"


def missing() -> str:
    """The fix when a tool is not installed."""
    if is_macos():
        return "run ./install.sh (installs it with `brew bundle --file=Brewfile`)"
    return "run ./install.sh (installs it with apt-get and pinned downloads)"


def reinstall(tool: str) -> str:
    """The fix when a tool does not run or its version cannot be read."""
    if is_macos():
        return f"reinstall with `brew reinstall {tool}`"
    return "run ./install.sh to install it again (remove the broken copy first)"


def upgrade(tool: str) -> str:
    """The fix when a tool is older than the minimum."""
    if is_macos():
        return f"run `brew upgrade {tool}`"
    return "run ./install.sh (installs a current version)"


def poppler_reinstall() -> str:
    if is_macos():
        return "run `brew reinstall poppler`"
    return "run `apt-get install --reinstall poppler-utils` (with sudo unless you are root)"
