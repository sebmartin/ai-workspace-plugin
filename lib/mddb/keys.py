"""Keys, and the paths they stand for.

A key is `<workspace>/<path inside it>`, with `/` between the parts. It never
reaches outside its workspace, except through one of the folders named in
`links`, which may be symlinks to somewhere else.
"""

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from mddb.interface import Code, Refused

_WINDOWS = os.name == "nt"


class Workspaces:
    """The workspaces keys can name.

    `links` are names of folders at the top of a workspace that keys may follow
    out of it.
    """

    def __init__(self, workspaces: Mapping[str, Path], links: Iterable[str] = ()):
        self._workspaces = dict(workspaces)
        self._links = frozenset(links)

    def normalise(self, key: str) -> str:
        """The one spelling of a key. The file system is not consulted."""
        parts = [part for part in key.split("/") if part not in ("", ".")]
        if not parts or parts[0] not in self._workspaces:
            raise Refused(Code.OUTSIDE, key)
        for part in parts:
            if part == ".." or "\0" in part:
                raise Refused(Code.OUTSIDE, key)
            # On Windows, a backslash separates folders and a colon names a drive
            # or a stream. Windows also drops a trailing dot or space, so the name
            # would lead to a different file.
            if _WINDOWS and ("\\" in part or ":" in part or part.endswith((".", " "))):
                raise Refused(Code.OUTSIDE, key)
        return "/".join(parts)

    def path(self, key: str) -> Path:
        """The real path of a key, whether or not anything is there."""
        name, *parts = self.normalise(key).split("/")
        root = self._workspaces[name]
        real = Path(os.path.realpath(root.joinpath(*parts)))
        # At a symlink loop, Python 3.12 stops resolving and returns a path that
        # can still contain a link. Resolving such a path again gives a different
        # result, so comparing the two detects it.
        resolved = Path(os.path.realpath(real)) == real
        if resolved and any(real.is_relative_to(base) for base in self._bases(root)):
            return real
        raise Refused(Code.OUTSIDE, key)

    def entry(self, key: str) -> Path:
        """The path a key names. If that is a symlink, the path of the link itself.

        The folders above it are resolved and must be inside the workspace. A
        workspace folder or one of its `links` folders is always followed.
        """
        parts = self.normalise(key).split("/")
        if len(parts) == 1 or self.is_link("/".join(parts)):
            return self.path(key)
        return self.path("/".join(parts[:-1])) / parts[-1]

    def is_link(self, key: str) -> bool:
        """Whether a normalised key names one of the `links` folders."""
        parts = key.split("/")
        return len(parts) == 2 and parts[1] in self._links

    def link_targets(self) -> set[Path]:
        """The targets of the workspace and `links` folders that are symlinks."""
        return {
            Path(os.path.realpath(folder))
            for root in self._workspaces.values()
            for folder in self._folders(root)
            if os.path.islink(folder) or os.path.isjunction(folder)
        }

    def is_base(self, path: Path) -> bool:
        """Whether a path is a workspace folder or one of its `links` folders."""
        real = Path(os.path.realpath(path))
        return any(real in self._bases(root) for root in self._workspaces.values())

    def _bases(self, root: Path) -> list[Path]:
        """The real paths that a workspace's keys may resolve into."""
        return [Path(os.path.realpath(folder)) for folder in self._folders(root)]

    def _folders(self, root: Path) -> list[Path]:
        """A workspace folder and its `links` folders, as they are named."""
        return [root, *(root / link for link in self._links)]
