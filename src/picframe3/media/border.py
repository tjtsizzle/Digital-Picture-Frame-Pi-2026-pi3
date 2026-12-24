"""Decorated borders: artwork wrapped around each picture on its backdrop.

A style is a folder with up to three transparent PNGs, drawn for a 1080p
screen at actual size:

* ``corner.png`` -- the top left corner.  The middle of the image sits exactly
  on the corner of the picture; the other three corners are mirrored from it.
* ``edge.png`` -- a piece of the top edge, outside up.  It is repeated along
  all four sides, so its left and right ends have to match.  Its middle line
  runs along the edge of the picture.
* ``topper.png`` -- one piece for the middle of the top edge, centred on it.

Any of them may be left out.  Presets ship with the program; the owner's own
styles are folders in ``viewer.border_folder``.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageFilter

_log = logging.getLogger(__name__)

PRESETS = Path(__file__).resolve().parent.parent / "data" / "borders"
PRESET_LABELS = {"christmas": "Christmas"}
PIECES = ("corner", "edge", "topper")
#: Larger artwork than this is scaled down: the screen is 1080 pixels high.
MAX_SIDE = 1600
#: The shorter side of a picture, at 1080p, from which artwork is full size.
FULL_SIZE_FROM = 700

Box = tuple[int, int, int, int]


def _pieces_in(folder: Path) -> dict[str, Path]:
    """Piece name -> file.  Case does not matter: these come from Windows."""
    found: dict[str, Path] = {}
    try:
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() in (".png", ".webp") and path.stem.lower() in PIECES:
                found.setdefault(path.stem.lower(), path)
    except OSError:
        pass
    return found


def available(own_folder: str = "") -> dict[str, tuple[str, Path]]:
    """Style name -> (label, folder).  One's own wins over a preset's name."""
    styles: dict[str, tuple[str, Path]] = {}
    for root, own in ((PRESETS, False), (Path(own_folder).expanduser(), True)):
        if own and not own_folder:
            continue
        try:
            folders = sorted(p for p in root.iterdir() if p.is_dir())
        except OSError:
            continue
        for folder in folders:
            if not folder.name.startswith(".") and _pieces_in(folder):
                label = (f"{folder.name} (yours)" if own
                         else PRESET_LABELS.get(folder.name, folder.name))
                styles[folder.name] = (label, folder)
    return styles


def options(own_folder: str = "", current: str = "") -> list[dict[str, str]]:
    """The menu on the settings page."""
    styles = available(own_folder)
    menu = [{"name": "", "label": "None"}]
    menu += [{"name": name, "label": label} for name, (label, _) in styles.items()]
    if current and current not in styles:
        menu.append({"name": current, "label": f"{current} (not found)"})
    return menu


@dataclass
class Style:
    name: str
    pieces: dict[str, Image.Image]

    def scale_for(self, width: int, height: int, size: float, unit: float) -> float:
        """Smaller pictures get smaller decorations."""
        fit = min(width, height) / (FULL_SIZE_FROM * unit)
        return unit * size * min(1.0, max(0.5, fit))

    def outreach(self, scale: float, topper: bool) -> int:
        """How far the artwork reaches outside the picture, in pixels."""
        reach = 0.0
        for name, image in self.pieces.items():
            if name == "topper" and not topper:
                continue
            solid = image.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox()
            if solid is None:
                continue
            reach = max(reach, image.height / 2 - solid[1])
            if name == "corner":
                reach = max(reach, image.width / 2 - solid[0])
        return math.ceil(reach * scale)


_loaded: tuple[tuple, Style] | None = None
_complained: set[str] = set()


def load(name: str, own_folder: str = "") -> Style | None:
    """The artwork of a style, or None -- said once -- when there is none."""
    global _loaded
    if not name:
        return None
    entry = available(own_folder).get(name)
    files = _pieces_in(entry[1]) if entry else {}
    try:
        key = (name, *((str(p), p.stat().st_mtime_ns) for p in files.values()))
    except OSError:
        return None
    cached = _loaded
    if cached is not None and cached[0] == key:
        return cached[1]
    pieces: dict[str, Image.Image] = {}
    for piece, path in files.items():
        try:
            with Image.open(path) as image:
                if image.width * image.height > 40_000_000:
                    raise ValueError(f"{image.width}x{image.height} is too large")
                image = image.convert("RGBA")
            if max(image.size) > MAX_SIDE:
                image.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            if min(image.size) < 2:
                raise ValueError("the image is empty")
            pieces[piece] = image
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            _log.warning("border piece %s cannot be used: %s", path, exc)
    if not pieces:
        if name not in _complained:
            _complained.add(name)
            _log.warning("border style %r was not found; pictures get no decoration", name)
        return None
    _complained.discard(name)
    style = Style(name, pieces)
    _loaded = (key, style)
    return style


def _put(layer: Image.Image, piece: Image.Image, x: int, y: int) -> None:
    """alpha_composite, for pieces that may stick out on any side."""
    left, top = max(0, -x), max(0, -y)
    right = min(piece.width, layer.width - x)
    bottom = min(piece.height, layer.height - y)
    if right > left and bottom > top:
        layer.alpha_composite(piece.crop((left, top, right, bottom)), (x + left, y + top))


def _run(edge: Image.Image, length: int) -> Image.Image:
    """The edge piece repeated over ``length``, stretched to a whole number."""
    times = max(1, round(length / edge.width))
    tile = edge.resize((max(1, math.ceil(length / times)), edge.height), Image.LANCZOS)
    run = Image.new("RGBA", (length, edge.height))
    for i in range(times):
        run.paste(tile, (i * tile.width, 0))
    return run


def draw(size: tuple[int, int], boxes: list[tuple[Box, float]], style: Style,
         *, topper: bool = True, shadow: bool = True) -> Image.Image:
    """Everything around the given boxes, as one transparent layer.

    A box is the line the artwork is centred on, with the scale to draw it at.
    """
    flip_x, flip_y = Image.FLIP_LEFT_RIGHT, Image.FLIP_TOP_BOTTOM
    layer = Image.new("RGBA", size)
    for (x0, y0, x1, y1), scale in boxes:
        art = {name: image.resize((max(1, round(image.width * scale)),
                                   max(1, round(image.height * scale))), Image.LANCZOS)
               for name, image in style.pieces.items()}
        edge, corner, top = art.get("edge"), art.get("corner"), art.get("topper")
        if edge is not None:
            half = edge.height // 2
            # Without a corner piece the top and bottom run on to cover it.
            over = 0 if corner is not None else half
            across = _run(edge, x1 - x0 + 2 * over)
            down = _run(edge, y1 - y0).transpose(Image.ROTATE_90)
            _put(layer, down, x0 - half, y0)
            _put(layer, down.transpose(flip_x), x1 - half, y0)
            _put(layer, across, x0 - over, y0 - half)
            _put(layer, across.transpose(flip_y), x0 - over, y1 - half)
        if corner is not None:
            cx, cy = corner.width // 2, corner.height // 2
            right = corner.transpose(flip_x)
            _put(layer, corner, x0 - cx, y0 - cy)
            _put(layer, right, x1 - cx, y0 - cy)
            _put(layer, corner.transpose(flip_y), x0 - cx, y1 - cy)
            _put(layer, right.transpose(flip_y), x1 - cx, y1 - cy)
        if top is not None and topper:
            _put(layer, top, (x0 + x1 - top.width) // 2, y0 - top.height // 2)
    if not shadow:
        return layer
    # Blurred at a quarter of the size: a sixteenth of the work, same look.
    unit = min(size) / 1080
    small = layer.getchannel("A").resize((max(1, size[0] // 4), max(1, size[1] // 4)),
                                         Image.BILINEAR)
    soft = small.filter(ImageFilter.GaussianBlur(1.75 * unit)).resize(size, Image.BILINEAR)
    mask = Image.new("L", size)
    mask.paste(soft.point(lambda a: int(a * 0.6)), (round(4 * unit), round(7 * unit)))
    below = Image.new("RGBA", size)
    below.putalpha(mask)
    below.alpha_composite(layer)
    return below
