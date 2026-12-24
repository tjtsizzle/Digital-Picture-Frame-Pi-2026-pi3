"""The owner's own background pictures: the ``.background`` folder.

It sits inside the first picture folder, so it is reached over the same file
share, and starts with a dot, so the slideshow leaves it alone.
"""

from __future__ import annotations

import contextlib
import os

from . import metadata

FOLDER = ".background"


def folder(picture_folders) -> str:
    """Where the backgrounds are, or "" without a picture folder."""
    if not picture_folders:
        return ""
    return os.path.join(os.path.expanduser(str(picture_folders[0])), FOLDER)


def resolve(value: str, picture_folders) -> str:
    """The file a ``viewer.blur_image`` setting means.

    A bare name is a file in the folder, which keeps working when the user
    name or the picture folder changes.  Anything with a slash is a path.
    """
    value = (value or "").strip()
    if not value or "/" in value or not picture_folders:
        return value
    return os.path.join(folder(picture_folders), value)


def listing(picture_folders) -> list[dict]:
    """Every usable picture in the folder, by name.

    Makes the folder if it is not there yet, so there is somewhere to drop the
    first picture -- but never the picture folder itself, which may be a share
    that is not mounted.
    """
    where = folder(picture_folders)
    if not where:
        return []
    if not os.path.isdir(where) and os.path.isdir(os.path.dirname(where)):
        with contextlib.suppress(OSError):
            os.mkdir(where)
    found = []
    try:
        with os.scandir(where) as entries:
            for entry in entries:
                if (entry.name.startswith(".") or not entry.is_file()
                        or not metadata.is_supported(entry.name)
                        or metadata.is_video(entry.name)):
                    continue
                try:
                    entry.name.encode("utf-8")
                    found.append({"name": entry.name,
                                  "label": os.path.splitext(entry.name)[0],
                                  "version": entry.stat().st_mtime_ns // 1_000_000})
                except (OSError, UnicodeEncodeError):
                    continue
    except OSError:
        return []
    return sorted(found, key=lambda item: item["name"].lower())
