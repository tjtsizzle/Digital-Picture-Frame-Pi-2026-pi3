"""``picframe3 bench``: how smoothly does this board draw?

Runs every transition between two screen-sized pictures on the real display and
prints the frame rate of each, plus how long it takes to hand the GPU a new
picture -- the one moment at which a slideshow can hitch.  Stop the frame
first: only one program can own the screen.
"""

from __future__ import annotations

import time

from .config import Config
from .demo import _synthetic
from .gfx import Renderer, Slide, Texture, create_backend, gl, transitions


def run(config_path: str | None, *, seconds: float = 3.0, headless: bool = False) -> int:
    from PIL import ImageOps

    config = Config.load(config_path)
    if headless:
        backend = create_backend("headless", width=1920, height=1080)
    else:
        try:
            backend = create_backend("kms", connector=config.display.connector or None,
                                     mode=config.display.mode)
        except Exception as exc:
            print(f"cannot take over the screen: {exc}")
            print("Is the frame running? Stop it with:  sudo systemctl stop picframe3@$USER")
            return 1
    backend.make_current()
    renderer = Renderer(backend)
    size = renderer.size
    print(f"{gl.get_string(gl.VERSION)} on {gl.get_string(gl.RENDERER)}")
    print(f"{size[0]}x{size[1]}, {'ES 2 (Pi 3) path' if gl.is_es2() else 'ES 3 path'}\n")

    textures = []
    upload = []
    for index in range(2):
        image = ImageOps.fit(_synthetic(index, (960, 540)), size).convert("RGBA")
        started = time.perf_counter()
        textures.append(Texture.from_image(image))
        gl.glFinish()
        upload.append((time.perf_counter() - started) * 1000)
    print(f"{'new picture':<14}{max(upload):6.0f} ms")

    slow = []
    try:
        for name in transitions.names():
            if name == "none":
                continue
            renderer.previous = Slide(textures[0], owns_texture=False)
            renderer.current = Slide(textures[1], owns_texture=False)
            renderer._active_transition = name
            renderer._t_dur = seconds
            renderer._t0 = time.monotonic()
            renderer.draw()                       # compiles the shader; not timed
            frames, worst = 0, 0.0
            started = last = time.perf_counter()
            renderer._t0 = time.monotonic()
            while renderer.previous is not None:
                renderer.draw()
                if headless:
                    gl.glFinish()
                now = time.perf_counter()
                frames, worst, last = frames + 1, max(worst, now - last), now
            fps = frames / (last - started)
            note = ""
            if name in renderer._failed_programs:
                note = "  did not compile, shown as fade"
            elif fps < 24:
                note = "  choppy"
                slow.append(name)
            print(f"{name:<14}{fps:6.1f} fps   worst frame {worst * 1000:4.0f} ms{note}")
    finally:
        renderer.previous = renderer.current = None
        renderer.close()
        for texture in textures:
            texture.close()
        backend.close()
    if slow and not headless:
        print(f"\nBest left out on this board: {', '.join(slow)}")
    return 0
