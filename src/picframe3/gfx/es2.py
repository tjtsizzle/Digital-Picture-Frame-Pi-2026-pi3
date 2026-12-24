"""Drawing on VideoCore IV: the Raspberry Pi 2, 3 and Zero 2 W.

Those boards stop at OpenGL ES 2.0.  The differences that matter here:

* shaders are GLSL ES 1.00, so the ES 3 sources are translated by
  :func:`to_es100` rather than kept twice;
* there are no sRGB textures, so the shaders decode to linear light
  themselves.  They use a gamma of 2.0 (square, then square root) instead of
  the exact sRGB curve: it costs two instructions instead of two ``pow`` calls
  per sample, a still picture comes out unchanged, and a crossfade still avoids
  the dark dip that blending the encoded values gives;
* there are no vertex array objects and no single-channel "red" textures.
"""

from __future__ import annotations

import logging
import re

from . import gl

_log = logging.getLogger(__name__)


def to_es100(source: str, *, vertex: bool) -> str:
    """Rewrite one of this package's GLSL ES 3.00 shaders as ES 1.00."""
    if "#version 300 es" not in source:
        return source
    s = source.replace("#version 300 es\n", "")
    if vertex:
        s = re.sub(r"layout\(location = \d+\)\s+in\s", "attribute ", s)
        s = re.sub(r"(?m)^out\s", "varying ", s)
    else:
        s = re.sub(r"(?m)^in\s", "varying ", s)
        s = re.sub(r"(?m)^out vec4 fragColor;\n", "", s)
        s = re.sub(r"\bfragColor\b", "gl_FragColor", s)
        s = re.sub(r"\btexture\(", "texture2D(", s)
    return "#version 100\n" + s


#: The same contract as transitions.FRAGMENT_TEMPLATE: a body supplies
#: ``pf_transition`` and samples through ``pf_from`` / ``pf_to``.
FRAGMENT_TEMPLATE = """#version 100
precision highp float;

varying vec2 v_uv;

uniform sampler2D u_from;
uniform sampler2D u_to;
uniform vec4  u_from_xform;
uniform vec4  u_to_xform;
uniform float u_progress;
uniform float u_brightness;
uniform vec4  u_background;   // already squared, like a decoded texel
uniform vec2  u_resolution;
uniform float u_time;

const float PI = 3.14159265359;

vec4 pf_sample(sampler2D tex, vec4 xform, vec2 uv) {
    vec2 c = (uv - 0.5) * xform.xy + 0.5 + xform.zw;
    vec2 covered = step(abs(xform.xy), vec2(1.0));
    vec2 s = mix(c, clamp(c, 0.0, 1.0), covered);
    vec2 d = abs(s - 0.5);
    vec3 t = texture2D(tex, s).rgb;
    return vec4(mix(t * t, u_background.rgb, step(0.5, max(d.x, d.y) - 0.00001)), 1.0);
}

vec4 pf_from(vec2 uv) { return pf_sample(u_from, u_from_xform, uv); }
vec4 pf_to(vec2 uv)   { return pf_sample(u_to,   u_to_xform,   uv); }

float pf_hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}

float pf_luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }

float pf_ease(float t) { return t * t * (3.0 - 2.0 * t); }

%%BODY%%

void main() {
    vec4 c = pf_transition(v_uv, clamp(u_progress, 0.0, 1.0));
    gl_FragColor = vec4(sqrt(clamp(c.rgb * u_brightness, 0.0, 1.0)), 1.0);
}
"""

#: One picture and no transition.  With a gamma of 2.0, dimming linear light
#: by b is the same as scaling the encoded value by sqrt(b), so the picture
#: needs no decoding at all here.
STILL_FRAG = """#version 100
precision highp float;

varying vec2 v_uv;
uniform sampler2D u_to;
uniform vec4  u_to_xform;
uniform float u_brightness;
uniform vec4  u_background;

void main() {
    vec2 c = (v_uv - 0.5) * u_to_xform.xy + 0.5 + u_to_xform.zw;
    vec2 covered = step(abs(u_to_xform.xy), vec2(1.0));
    vec2 s = mix(c, clamp(c, 0.0, 1.0), covered);
    vec2 d = abs(s - 0.5);
    vec3 t = mix(texture2D(u_to, s).rgb, sqrt(u_background.rgb),
                 step(0.5, max(d.x, d.y) - 0.00001));
    gl_FragColor = vec4(t * sqrt(u_brightness), 1.0);
}
"""

OVERLAY_FRAG = """#version 100
precision mediump float;
varying vec2 v_uv;
uniform sampler2D u_tex;
uniform float u_alpha;
uniform float u_brightness;
void main() {
    vec4 c = texture2D(u_tex, v_uv);
    gl_FragColor = vec4(c.rgb * sqrt(u_brightness), c.a * u_alpha);
}
"""

#: Transitions that get a lighter body than the original.
BODIES = {
    "blur": """
vec4 pf_transition(vec2 uv, float p) {
    // Five taps instead of nine: ten texture reads per pixel, not eighteen.
    float e = pf_ease(p);
    float r = sin(e * PI) * 0.012;
    vec4 a = vec4(0.0), b = vec4(0.0);
    for (int i = 0; i < 5; i++) {
        float ang = float(i) * (2.0 * PI / 5.0) + e * 2.0;
        vec2 o = vec2(cos(ang), sin(ang)) * r * vec2(1.0, u_resolution.x / u_resolution.y);
        a += pf_from(uv + o);
        b += pf_to(uv + o);
    }
    return mix(a, b, e) * 0.2;
}
""".strip(),
}

#: What ``transition: random`` draws from unless the owner chose a list.  The
#: expensive one, blur, can still be picked by name.
RANDOM_POOL = ("fade", "dissolve", "zoom", "push_left", "push_up",
               "wipe_left", "wipe_up", "radial")


YUV_VERT = """#version 100
attribute vec2 a_pos;
varying vec2 v_uv;
void main() {
    v_uv = vec2(a_pos.x, 1.0 - a_pos.y);      // frames arrive top row first
    gl_Position = vec4(a_pos * 2.0 - 1.0, 0.0, 1.0);
}
"""

YUV_FRAG = """#version 100
precision highp float;
varying vec2 v_uv;
uniform sampler2D u_y;
uniform sampler2D u_u;
uniform sampler2D u_v;
uniform vec2 u_used;       // part of each row that is picture, not padding
uniform vec2 u_luma;       // offset, scale
uniform vec4 u_matrix;     // r from v, g from u, g from v, b from u
void main() {
    float y = (texture2D(u_y, vec2(v_uv.x * u_used.x, v_uv.y)).r - u_luma.x) * u_luma.y;
    vec2 cuv = vec2(v_uv.x * u_used.y, v_uv.y);
    float u = texture2D(u_u, cuv).r - 0.50196;
    float v = texture2D(u_v, cuv).r - 0.50196;
    gl_FragColor = vec4(y + u_matrix.x * v,
                        y - u_matrix.y * u - u_matrix.z * v,
                        y + u_matrix.w * u, 1.0);
}
"""

#: (Kr, Kb) derived factors for full-range chroma: r/v, g/u, g/v, b/u.
_MATRIX = {True: (1.5748, 0.1873, 0.4681, 1.8556),       # BT.709
           False: (1.402, 0.3441, 0.7141, 1.772)}         # BT.601


DECOR_VERT = """#version 100
attribute vec2 a_pos;
uniform vec4 u_rect;       // x, y, width, height within the window
varying vec2 v_uv;
void main() {
    v_uv = u_rect.xy + a_pos * u_rect.zw;
    gl_Position = vec4(v_uv * 2.0 - 1.0, 0.0, 1.0);
}
"""

DECOR_FRAG = """#version 100
precision mediump float;
varying vec2 v_uv;
uniform sampler2D u_tex;
void main() { gl_FragColor = texture2D(u_tex, v_uv); }
"""


def filled_runs(image, tile: int = 48) -> list[tuple[float, float, float, float]]:
    """The parts of a mostly empty layer that hold something.

    As (x, y, width, height) fractions from the bottom left.  A garland fills a
    tenth of its window; blending the other nine tenths thirty times a second
    would cost as much as drawing the film itself.
    """
    width, height = image.size
    alpha = image.getchannel("A")
    runs = []
    for top in range(0, height, tile):
        bottom = min(height, top + tile)
        start = None
        for left in range(0, width + tile, tile):
            filled = left < width and alpha.crop(
                (left, top, min(width, left + tile), bottom)).getbbox() is not None
            if filled and start is None:
                start = left
            elif not filled and start is not None:
                end = min(left, width)
                runs.append((start / width, 1 - bottom / height,
                             (end - start) / width, (bottom - top) / height))
                start = None
    return runs


class _Plane:
    """A single-channel texture that is refilled for every frame."""

    def __init__(self) -> None:
        self.id = gl.gen(gl.glGenTextures)
        self.size = (0, 0)

    def upload(self, unit: int, data, width: int, height: int) -> None:
        gl.glActiveTexture(gl.TEXTURE0 + unit)
        gl.glBindTexture(gl.TEXTURE_2D, self.id)
        gl.glPixelStorei(gl.UNPACK_ALIGNMENT, 1)
        if (width, height) != self.size:
            gl.glTexImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, width, height, 0,
                            gl.LUMINANCE, gl.UNSIGNED_BYTE, data)
            for key, value in ((gl.TEXTURE_MIN_FILTER, gl.LINEAR),
                               (gl.TEXTURE_MAG_FILTER, gl.LINEAR),
                               (gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE),
                               (gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)):
                gl.glTexParameteri(gl.TEXTURE_2D, key, value)
            self.size = (width, height)
        else:
            gl.glTexSubImage2D(gl.TEXTURE_2D, 0, 0, 0, width, height,
                               gl.LUMINANCE, gl.UNSIGNED_BYTE, data)

    def close(self) -> None:
        gl.delete(gl.glDeleteTextures, self.id)
        self.id = 0


class YuvPainter:
    """Draws planar video frames into a slide's texture."""

    def __init__(self, bind_quad) -> None:
        from .program import Program

        self._bind_quad = bind_quad
        self._prog = Program(YUV_VERT, YUV_FRAG, "yuv")
        self._planes = [_Plane() for _ in range(3)]
        self._fbo = gl.gen(gl.glGenFramebuffers)
        self._decor_prog = None
        self._decor = None              # the image, its texture, its filled parts

    def paint_decor(self, target, window, image) -> None:
        """Border artwork over the film; straight after :meth:`paint`, whose
        framebuffer and viewport it uses."""
        from .program import Program
        from .texture import Texture

        if self._decor is None or self._decor[0] is not image:
            if self._decor is not None:
                self._decor[1].close()
            self._decor = (image, Texture.from_image(image), filled_runs(image))
        if self._decor_prog is None:
            self._decor_prog = Program(DECOR_VERT, DECOR_FRAG, "decor")
        _image, texture, runs = self._decor
        p = self._decor_prog
        p.use()
        texture.bind(0)
        p.set1i("u_tex", 0)
        gl.glEnable(gl.BLEND)
        gl.glBlendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA)
        self._bind_quad()
        for run in runs:
            p.set4f("u_rect", *run)
            gl.glDrawArrays(gl.TRIANGLE_STRIP, 0, 4)
        gl.glDisable(gl.BLEND)

    def paint(self, target, frame, window) -> bool:
        import ctypes

        # Pointers into the frame's bytes: slicing would copy every plane.
        base = ctypes.cast(ctypes.c_char_p(frame.data), ctypes.c_void_p).value
        for unit, (offset, stride, rows) in enumerate(frame.planes):
            self._planes[unit].upload(unit, ctypes.c_void_p(base + offset), stride, rows)

        gl.glBindFramebuffer(gl.FRAMEBUFFER, self._fbo)
        gl.glFramebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0,
                                  gl.TEXTURE_2D, target.id, 0)
        status = gl.glCheckFramebufferStatus(gl.FRAMEBUFFER)
        if status != gl.FRAMEBUFFER_COMPLETE:
            _log.warning("cannot draw video into its picture (%s)", hex(status))
            return False
        fx, fy, fw, fh = window
        x, w, h = (round(fx * target.width), round(fw * target.width),
                   round(fh * target.height))
        y = target.height - round(fy * target.height) - h
        gl.glViewport(x, y, w, h)
        gl.glDisable(gl.BLEND)
        p = self._prog
        p.use()
        for unit, name in enumerate(("u_y", "u_u", "u_v")):
            p.set1i(name, unit)
        p.set2f("u_used", frame.width / frame.planes[0][1],
                ((frame.width + 1) // 2) / frame.planes[1][1])
        rv, gu, gv, bu = _MATRIX[bool(frame.bt709)]
        if frame.full_range:
            p.set2f("u_luma", 0.0, 1.0)
            k = 1.0
        else:
            p.set2f("u_luma", 16.0 / 255.0, 255.0 / 219.0)
            k = 255.0 / 224.0
        p.set4f("u_matrix", rv * k, gu * k, gv * k, bu * k)
        self._bind_quad()
        gl.glDrawArrays(gl.TRIANGLE_STRIP, 0, 4)
        return True

    def close(self) -> None:
        for plane in self._planes:
            plane.close()
        gl.delete(gl.glDeleteFramebuffers, self._fbo)
        self._prog.close()
        if self._decor is not None:
            self._decor[1].close()
            self._decor = None
        if self._decor_prog is not None:
            self._decor_prog.close()
            self._decor_prog = None
