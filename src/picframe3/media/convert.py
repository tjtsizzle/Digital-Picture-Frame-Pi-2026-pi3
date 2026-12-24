"""Copies of video clips that a Raspberry Pi 3 can actually play.

A Pi 3 decodes H.264 up to 1080p30 in hardware and nothing else.  An iPhone
films HEVC, often in 4K, and on this board's processor such a clip arrives at a
few frames a second.  So each clip the hardware cannot take is converted once,
in the background and at the lowest priority, to 1080p30 H.264.  Until its copy
is ready the clip is shown as a still picture.

The originals are never touched.  Copies live in the cache folder, the oldest
go when they pass ``MAX_CACHE_BYTES``, and a lost copy is simply made again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

from . import video

_log = logging.getLogger(__name__)

CACHE_DIR = Path("~/.cache/picframe3/video").expanduser()
MAX_CACHE_BYTES = 4 * 1024**3
#: Never fill the card: a frame with no free space cannot even keep its index.
MIN_FREE_BYTES = 1 * 1024**3
#: Longest a single conversion may take before it is given up on.
TIMEOUT = 6 * 3600

#: The slideshow asks about one clip at a time, and one conversion at a time is
#: all a Pi 3 can afford next to a running slideshow.
_queue: queue.Queue[tuple[str, Path]] = queue.Queue()
_waiting: set[Path] = set()
_lock = threading.Lock()
_worker: threading.Thread | None = None
#: What was found out about a file, so each is only looked at once per start.
_verdicts: dict[tuple[str, int, int], bool] = {}


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _identity(path: str) -> tuple[str, int, int]:
    st = os.stat(path)
    return os.path.abspath(path), st.st_mtime_ns, st.st_size


def _copy_path(identity: tuple[str, int, int]) -> Path:
    digest = hashlib.sha1(repr(identity).encode()).hexdigest()[:24]
    return CACHE_DIR / f"{digest}.mp4"


def _rate(text: str) -> float:
    top, _, bottom = (text or "").partition("/")
    try:
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return 30.0


def inspect(path: str) -> dict | None:
    """Codec, size, frame rate and pixel format, or None if it is unreadable."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=codec_name,width,height,avg_frame_rate,pix_fmt",
             "-of", "json", path],
            capture_output=True, text=True, timeout=10)
        stream = json.loads(out.stdout)["streams"][0]
        return {
            "codec": stream.get("codec_name", ""),
            "width": int(stream.get("width", 0)),
            "height": int(stream.get("height", 0)),
            "fps": _rate(stream.get("avg_frame_rate", "")) or 30.0,
            "pix_fmt": stream.get("pix_fmt", ""),
        }
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        _log.debug("ffprobe could not read %s: %s", path, exc)
        return None


def playable_copy(path: str, *, force: bool = False) -> str | None:
    """What to hand the player for ``path``; None while a copy is being made.

    On any other board, or without ffmpeg, this is the file itself.
    """
    if not (force or video.is_videocore4()) or not ffmpeg_available():
        return path
    try:
        identity = _identity(path)
    except OSError:
        return path
    needs = _verdicts.get(identity)
    if needs is None:
        info = inspect(path)
        if info is None:
            return path                          # let the player say what is wrong
        needs = _verdicts[identity] = video.needs_conversion_on_pi3(
            info["codec"], info["width"], info["height"], info["fps"], info["pix_fmt"])
    if not needs:
        return path
    copy = _copy_path(identity)
    if copy.exists():
        os.utime(copy)                           # recently shown = kept longest
        return str(copy)
    if not copy.with_suffix(".failed").exists():
        _enqueue(path, copy)
    return None


def _enqueue(path: str, copy: Path) -> None:
    global _worker
    with _lock:
        if copy in _waiting:
            return
        _waiting.add(copy)
        _queue.put((path, copy))
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="picframe3-convert", daemon=True)
            _worker.start()


def _work() -> None:
    while True:
        path, copy = _queue.get()
        try:
            convert(path, copy)
        except Exception:
            _log.exception("converting %s failed", path)
        finally:
            with _lock:
                _waiting.discard(copy)


def _command(source: str, target: Path, encoder: list[str]) -> list[str]:
    # Fit inside 1920x1080 (or 1080x1920 for an upright clip), never enlarge,
    # and keep both sides even, which the encoder insists on.
    scale = ("scale=w='if(gte(iw,ih),min(1920,iw),min(1080,iw))'"
             ":h='if(gte(iw,ih),min(1080,ih),min(1920,ih))'"
             ":force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p")
    command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "2", "-i", source,
               "-map", "0:v:0", "-map", "0:a:0?", "-vf", scale, "-fpsmax", "30",
               *encoder, "-c:a", "aac", "-b:a", "128k", "-ac", "2",
               "-movflags", "+faststart", str(target)]
    if shutil.which("ionice"):
        command = ["ionice", "-c3", *command]
    return ["nice", "-n", "19", *command]


#: The Pi's own encoder first; the processor when that is not there or refuses.
ENCODERS = (
    ["-c:v", "h264_v4l2m2m", "-b:v", "8M"],
    ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", "2"],
)


def convert(source: str, copy: Path) -> bool:
    copy.parent.mkdir(parents=True, exist_ok=True)
    if not _make_room(copy.parent):
        _log.warning("not converting %s: less than %d MB free", source,
                     MIN_FREE_BYTES // 1024**2)
        return False
    partial = copy.with_suffix(".part.mp4")
    _log.info("converting %s for this board; it plays once that is done", source)
    error = ""
    try:
        for encoder in ENCODERS:
            try:
                result = subprocess.run(_command(source, partial, encoder),
                                        capture_output=True, text=True, timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                error = "took too long"
                break
            if result.returncode == 0 and partial.exists() and inspect(str(partial)):
                os.replace(partial, copy)
                _log.info("converted %s", source)
                return True
            error = (result.stderr.strip().splitlines() or ["unknown error"])[-1]
    finally:
        partial.unlink(missing_ok=True)
    copy.with_suffix(".failed").touch()
    _log.warning("could not convert %s: %s", source, error)
    return False


def _make_room(folder: Path) -> bool:
    copies = sorted(folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in copies)
    while copies and (total > MAX_CACHE_BYTES
                      or shutil.disk_usage(folder).free < MIN_FREE_BYTES):
        oldest = copies.pop(0)
        total -= oldest.stat().st_size
        oldest.unlink(missing_ok=True)
    return shutil.disk_usage(folder).free >= MIN_FREE_BYTES
