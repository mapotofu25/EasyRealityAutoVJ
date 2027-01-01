# -*- coding: utf-8 -*-
"""完整 GPU 场景合成（moderngl 独立 GL 上下文）。

为什么不用 PySide6 的 QOpenGLContext：
  · 旧 `gpu_stage.py` 用 PySide6 QOffscreenSurface/QOpenGLFramebufferObject，
    在引擎线程调用时会长时间持 GIL（真机主线程停顿 700ms+、输出 11~20 帧）。
  · moderngl/glcontext 是独立 C 扩展，创建 standalone context 不依赖 Qt，
    纹理上传/FBO/回读都在 GL 层完成；实测 1080p 7 层约 11ms（RTX 3070 Ti）。

接口与旧 `gpu_stage.SceneStage` 保持一致，便于 `engine._gpu_compose_tick`
直接替换：
    stage = SceneStage(log=...)
    stage.ensure(w, h)
    img = stage.compose({"w":1920,"h":1080,"alpha":False,
                         "layers":[descriptor,...], "lut":QImage|None,
                         "blackout":False})
    stage.stats() / stage.close()
"""
from __future__ import annotations

import struct
import threading
import time

import numpy as np
import moderngl
try:
    import glfw
except Exception:                                          # noqa: BLE001
    glfw = None

from PySide6.QtGui import QImage
from gpu_frames import BcFrame, Nv12Frame

_LAYER_VERT = """
#version 330 core
in vec2 in_pos;
in vec2 in_uv;
out vec2 v_uv;
void main() {
    v_uv = in_uv;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

_LAYER_FRAG = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_tex;
uniform float u_opacity;
uniform int u_bgra;
uniform int u_premul;
out vec4 o_color;
void main() {
    vec4 c = texture(u_tex, v_uv);
    if (u_bgra == 1) c = c.bgra;
    if (u_premul == 1) c.rgb *= c.a;   // 直通 alpha → 预乘
    o_color = c * u_opacity;            // 预乘 alpha：四通道同乘
}
"""

_FINAL_VERT = _LAYER_VERT

_FINAL_FRAG = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_tex;
uniform sampler2D u_lut;
uniform float u_use_lut;
uniform bool u_lut_gray;
uniform bool u_mapping_alpha;
out vec4 o_color;
void main() {
    vec4 c = texture(u_tex, v_uv);
    if (u_use_lut > 0.5) {
        // Match ColorRenderer.apply_bgra_inplace: LUT the stored channels,
        // preserve alpha, and address integer LUT entries without interpolation.
        ivec3 index = ivec3(round(clamp(c.rgb,0.0,1.0)*255.0));
        // Duotone maps the luminance; the coefficients are cv2.COLOR_BGR2GRAY's.
        if (u_lut_gray) index = ivec3(round(dot(vec3(index),vec3(0.299,0.587,0.114))));
        c.r = texelFetch(u_lut,ivec2(index.r,0),0).r;
        c.g = texelFetch(u_lut,ivec2(index.g,0),0).g;
        c.b = texelFetch(u_lut,ivec2(index.b,0),0).b;
        // Lifted blacks must not add light outside the source's alpha coverage.
        if (u_mapping_alpha) c.rgb = min(c.rgb, vec3(c.a));
    }
    // FBO/readback 是 RGBA；QImage 的 RGB32/ARGB32 在内存里是 BGRA。
    o_color = vec4(c.b, c.g, c.r, c.a);
}
"""

_PRESENT_FRAG = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_tex;
uniform int u_swap;
out vec4 o_color;
void main() {
    vec4 c = texture(u_tex, v_uv);
    if (u_swap == 1) c = c.bgra;   // FBO 里是 BGRA（给 QImage），屏幕要 RGBA
    o_color = c;
}
"""

_SPOUT_VERT = """
#version 330 core
out vec2 v_uv;
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    v_uv = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

_SPOUT_FRAG = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_tex;
out vec4 o_color;
void main() {
    // out_fbo stores top-down BGRA for QImage readback; swap R/B to RGBA
    // while preserving top-down orientation for Spout sendFbo(..., False).
    o_color = texture(u_tex, v_uv).bgra;
}
"""

_SPOUT_SLOW_MS = 80.0
_SPOUT_SLOW_LIMIT = 3
_SPOUT_FAIL_LIMIT = 3

_BLEND_NORMAL = 0
_BLEND_ADD = 1
_BLEND_SCREEN = 2
_BLEND_MULTIPLY = 3
_BLEND_LIGHTEN = 4
_BLEND_DARKEN = 5
_BLEND_SUBTRACT = 6


def _quad_ndc(W, H, x, y, w, h, rot_deg=0.0):
    """画布像素坐标 → NDC 四角（TL, TR, BL, BR），UV 同序 0/1。"""
    cx = float(x) + float(w) * 0.5
    cy = float(y) + float(h) * 0.5
    hw = float(w) * 0.5
    hh = float(h) * 0.5
    rad = float(rot_deg or 0.0) * 3.141592653589793 / 180.0
    ca, sa = (1.0, 0.0) if abs(rad) < 1e-9 else (
        float(np.cos(rad)), float(np.sin(rad)))
    out = []
    for dx, dy, u, v in ((-hw, -hh, 0.0, 0.0), (hw, -hh, 1.0, 0.0),
                         (-hw, hh, 0.0, 1.0), (hw, hh, 1.0, 1.0)):
        px = cx + dx * ca - dy * sa
        py = cy + dx * sa + dy * ca
        nx = px / float(W) * 2.0 - 1.0
        ny = 1.0 - py / float(H) * 2.0
        out.extend((nx, ny, u, v))
    return out


def _windows_pack_reader(ctx):
    """Read a named PBO without holding the GIL during the driver's wait."""
    import os
    if os.name != "nt" or (ctx.version_code < 450 and
                           "GL_ARB_direct_state_access" not in ctx.extensions):
        return None
    import ctypes as ct
    gl = ct.WinDLL("opengl32")
    gl.wglGetCurrentContext.restype = ct.c_void_p
    if not gl.wglGetCurrentContext():
        return None
    get = gl.wglGetProcAddress
    get.argtypes = (ct.c_char_p,)
    get.restype = ct.c_void_p
    address = get(b"glGetNamedBufferSubData")
    if address in (None, 1, 2, 3, ct.c_void_p(-1).value):
        return None
    read = ct.WINFUNCTYPE(None, ct.c_uint, ct.c_ssize_t, ct.c_ssize_t,
                          ct.c_void_p)(address)

    def copy(buffer, target):
        # from_buffer pins a writable contiguous region for the full call.
        region = (ct.c_ubyte * buffer.size).from_buffer(target)
        read(buffer.glo, 0, buffer.size, region)
        return gl.glGetError() == 0
    return copy


def _glitch_rows(height, seed):
    """Keep the original fractional spacing for show layers."""
    rng = np.random.default_rng(seed & 0x7FFFFFFF)
    step = max(8.0, height / 24.0)
    y = 0.0
    while y < height:
        off = float(rng.integers(-40, 41)) if rng.random() < 0.35 else 0.0
        yield y, min(step, height - y), off
        y += step


class SceneStage:
    """moderngl 离屏合成器；一个实例只在一个线程里用（引擎渲染线程）。"""

    def __init__(self, log=None):
        self._log = log or (lambda _m: None)
        self._ctx = None
        self._prog = None
        self._final = None
        self._vbo = None
        self._vao = None
        self._vao_final = None
        self._vbo_final = None
        self._dummy = None
        self._window = None
        self._native = False
        self._monitor = 0
        self._always_top = False
        self._title = "Easy Reality Output"
        self._present = None
        self._present_vao = None
        self._spout_targets = {}
        self._spout_senders = {}
        self._spout_err = ""
        self._spout_fbo = None
        self._spout_fbo_key = None
        self._spout_fbos = {}
        self._spout_prog = None
        self._spout_vao = None
        self._spout_failed = set()
        self._spout_slow_streak = {}
        self._spout_fail_streak = {}
        self._spout_sent = {}
        self._fbo_a = None
        self._fbo_b = None
        self._fbo_key = None
        self._work_fbos = {}
        self._fbo_out = None
        self._fbo_out_key = None
        self._out_fbos = {}
        self._tex_slots = {}
        self._bc_textures = None
        self._nv12_textures = None
        self._subtract = None
        self._lut_tex = None
        self._lut_key = None
        self._tid = None
        self._ok = False
        self._failed = False
        self._last_error = ""
        self._frames = 0
        self._last_ms = 0.0
        self._readback_ms = 0.0
        self._uploads = 0
        self._parts = {}
        self._up_ms = 0.0
        self._up_bytes = 0
        self._max_tex = (0, 0)
        self._last_img = None
        self._pack_buffers = []
        self._pack_key = None
        self._pack_time = 0.0
        self._pack_states = {}
        self._pack_disabled = False
        self._destination_blend = None
        self._postprocess = None
        self._postprocesses = {}
        self._readback_pools = {}
        self._build_pass = None
        self._preview_fbos = {}
        self._total_ms = 0.0
        self._readback_bytes = 0
        self._w = 1920
        self._h = 1080

    @property
    def available(self):
        return bool(self._ok and not self._failed)

    @property
    def last_error(self):
        return self._last_error

    @property
    def last_ms(self):
        return self._last_ms

    def _fail(self, msg):
        self._failed = True
        self._ok = False
        self._last_error = str(msg)[:300]
        try:
            self._log("GPU 场景合成不可用：%s" % self._last_error)
        except Exception:                                     # noqa: BLE001
            pass

    def ensure(self, w=1920, h=1080, native=False, monitor=0,
               always_top=False, title="Easy Reality Output"):
        if self._failed:
            return False
        if self._ok:
            return True
        try:
            t0 = time.perf_counter()
            self._monitor = max(0, int(monitor or 0))
            self._always_top = bool(always_top)
            self._title = str(title or "Easy Reality Output")
            if native:
                if glfw is None:
                    self._fail("glfw 不可用，无法创建原生输出窗")
                    return False
                if not glfw.init():
                    self._fail("glfw.init() 失败")
                    return False
                glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
                glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
                glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
                glfw.window_hint(glfw.DECORATED, glfw.FALSE)
                glfw.window_hint(glfw.RESIZABLE, glfw.FALSE)
                glfw.window_hint(glfw.VISIBLE, glfw.TRUE)
                if self._always_top:
                    glfw.window_hint(glfw.FLOATING, glfw.TRUE)
                _mw, _mh = int(w), int(h)
                _mon = None
                try:
                    _ms = glfw.get_monitors()
                    if _ms:
                        _mon = _ms[min(self._monitor, len(_ms) - 1)]
                        _vm = glfw.get_video_mode(_mon)
                        _mw, _mh = int(_vm.size.width), int(_vm.size.height)
                except Exception:                          # noqa: BLE001
                    _mon = None
                self._window = glfw.create_window(_mw, _mh, self._title,
                                                  None, None)
                if not self._window:
                    self._fail("glfw.create_window() 失败")
                    return False
                try:
                    if _mon is not None:
                        _px, _py = glfw.get_monitor_pos(_mon)
                        glfw.set_window_pos(self._window, int(_px), int(_py))
                        # Keep a borderless window at the monitor's pixel size.
                        # Exclusive fullscreen auto-iconifies on operator focus
                        # changes and interrupts scanout with display mode switches.
                        glfw.set_window_size(self._window, _mw, _mh)
                except Exception:                          # noqa: BLE001
                    pass
                glfw.make_context_current(self._window)
                try:
                    glfw.swap_interval(0)
                except Exception:                          # noqa: BLE001
                    pass
                self._native = True
                self._ctx = moderngl.create_context()
            else:
                self._ctx = moderngl.create_standalone_context()
            try:
                self._pack_reader = _windows_pack_reader(self._ctx)
            except (OSError, AttributeError):
                # Optional WGL path, e.g. context provided by another backend.
                self._pack_reader = None
            self._prog = self._ctx.program(
                vertex_shader=_LAYER_VERT, fragment_shader=_LAYER_FRAG)
            self._final = self._ctx.program(
                vertex_shader=_FINAL_VERT, fragment_shader=_FINAL_FRAG)
            self._present = self._ctx.program(
                vertex_shader=_FINAL_VERT, fragment_shader=_PRESENT_FRAG)
            self._vbo = self._ctx.buffer(reserve=1048576)
            self._vao = self._ctx.vertex_array(
                self._prog, [(self._vbo, '2f 2f', 'in_pos', 'in_uv')])
            self._vbo_final = self._ctx.buffer(
                struct.pack('<16f', -1, 1, 0, 0, 1, 1, 1, 0,
                            -1, -1, 0, 1, 1, -1, 1, 1))
            self._vao_final = self._ctx.vertex_array(
                self._final, [(self._vbo_final, '2f 2f', 'in_pos', 'in_uv')])
            self._present_vao = self._ctx.vertex_array(
                self._present, [(self._vbo_final, '2f 2f', 'in_pos', 'in_uv')])
            # 解绑采样器用：不能用 tex.release()（moderngl 里是销毁对象，
            # 会把缓存纹理 / FBO 附件打成 InvalidObject）。
            self._dummy = self._ctx.texture((1, 1), 4)
            self._dummy.write(b'\x00\x00\x00\x00')
            self._tid = threading.get_ident()
            self._ok = True
            # Compile optional shader variants before a live scene change can
            # hit them mid-song (first-use driver compile otherwise stalls a frame).
            try:
                self._pixel_passes()
                from gpu_build_up import BuildUpPass
                self._build_pass = BuildUpPass(self._ctx)
            except Exception as exc:
                self._log("Build Up shader unavailable: %s" % exc)
            try:
                from gpu_blend import DestinationBlend
                self._destination_blend = DestinationBlend(
                    self._ctx, _LAYER_VERT, self._vbo)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                from gpu_bc_texture import BcTextures
                self._bc_textures = BcTextures(self._ctx)
            except Exception:                                  # noqa: BLE001
                pass
            from gpu_blend import SubtractBlend
            from gpu_nv12_texture import Nv12Textures
            self._nv12_textures = Nv12Textures(self._ctx)
            self._subtract = SubtractBlend(self._ctx)
            try:
                info = self._ctx.info
                self._log("GPU 场景合成已启用（moderngl）：%s %s，初始化 %.0fms"
                          % (info.get('GL_RENDERER'), info.get('GL_VERSION'),
                             (time.perf_counter() - t0) * 1000.0))
            except Exception:                                  # noqa: BLE001
                pass
            return True
        except Exception as e:                                 # noqa: BLE001
            self._fail("初始化异常：%s" % e)
            return False

    def _targets(self, w, h):
        key = (int(w), int(h))
        if self._fbo_key == key and self._fbo_a is not None:
            return self._fbo_a, self._fbo_b
        cached = self._work_fbos.get(key)
        if cached is not None:
            self._fbo_a, self._fbo_b = cached
            self._fbo_key = key
            return self._fbo_a, self._fbo_b
        try:
            if len(self._work_fbos) >= 4:
                old_key = next(iter(self._work_fbos))
                old_a, old_b = self._work_fbos.pop(old_key)
                for fb in (old_a, old_b):
                    try:
                        fb.color_attachments[0].release()
                        fb.release()
                    except Exception:                          # noqa: BLE001
                        pass
            ta = self._ctx.texture((w, h), 4)
            tb = self._ctx.texture((w, h), 4)
            for t in (ta, tb):
                t.filter = (moderngl.LINEAR, moderngl.LINEAR)
                t.repeat_x = False
                t.repeat_y = False
            fa = self._ctx.framebuffer(color_attachments=[ta])
            fb = self._ctx.framebuffer(color_attachments=[tb])
            self._work_fbos[key] = (fa, fb)
            self._fbo_a, self._fbo_b = fa, fb
            self._fbo_key = key
            return self._fbo_a, self._fbo_b
        except Exception as e:                                 # noqa: BLE001
            self._fail("FBO 创建失败 %dx%d：%s" % (w, h, e))
            return None, None

    def _out_targets(self, w, h, sid=""):
        sid = str(sid or "")
        key = (int(w), int(h))
        rec = self._out_fbos.get(sid)
        if rec is not None and rec[0] == key and rec[1] is not None:
            self._fbo_out = rec[1]
            self._fbo_out_key = key
            return rec[1]
        try:
            if rec is not None and rec[1] is not None:
                try:
                    rec[1].color_attachments[0].release()
                    rec[1].release()
                except Exception:                              # noqa: BLE001
                    pass
            t = self._ctx.texture((w, h), 4)
            t.filter = (moderngl.LINEAR, moderngl.LINEAR)
            t.repeat_x = False
            t.repeat_y = False
            fbo = self._ctx.framebuffer(color_attachments=[t])
            self._out_fbos[sid] = (key, fbo)
            self._fbo_out = fbo
            self._fbo_out_key = key
            return fbo
        except Exception as e:                                 # noqa: BLE001
            self._fail("输出 FBO 创建失败 %dx%d：%s" % (w, h, e))
            return None

    def get_output_fbo(self, sid):
        rec = self._out_fbos.get(str(sid or ""))
        return rec[1] if rec is not None else None

    def retain_texture_slots(self, bc_slots=None, nv12_slots=None):
        """Release BC/NV12 slots not used by any screen in a multi-screen job."""
        for textures, active in ((self._bc_textures, bc_slots),
                                 (self._nv12_textures, nv12_slots)):
            if textures is None or active is None:
                continue
            for slot in list(textures.slots):
                if slot not in active:
                    textures.release_slot(slot)

    def _upload(self, slot, img, version=None, *, mapping_alpha=False):
        """QImage → GPU 纹理；同 slot 同 version/cacheKey 直接复用。"""
        if isinstance(img, BcFrame):
            if self._bc_textures is None:
                from gpu_bc_texture import BcTextures
                self._bc_textures = BcTextures(self._ctx)
            # A normalization pass preserves the legacy decoder resize and
            # 8-bit premultiplication before any layer transform/filtering.
            tex = self._bc_textures.upload(slot, img)
            return tex, 0, 0
        if isinstance(img, Nv12Frame):
            return self._nv12_textures.upload(slot, img), 0, 0
        try:
            ck = int(version) if version is not None else int(img.cacheKey())
        except Exception:                                      # noqa: BLE001
            ck = id(img)
        fmt = img.format()
        # Multiplying after LINEAR filtering lets RGB stored under alpha=0
        # tint adjacent pixels. Cache the converted texture, not a new QImage per draw.
        premultiply = mapping_alpha and fmt in (QImage.Format_ARGB32, QImage.Format_RGBA8888)
        if premultiply:
            ck = (ck, "premultiplied")
        rec = self._tex_slots.get(slot)
        if (rec is not None and rec.get("key") == ck
                and rec.get("w") == img.width() and rec.get("h") == img.height()
                and rec.get("tex") is not None):
            return rec["tex"], rec.get("bgra", 0), rec.get("premul", 0)
        if premultiply:
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            fmt = img.format()
        bgra = 0
        premul = 0
        if fmt in (QImage.Format_ARGB32_Premultiplied, QImage.Format_RGB32):
            bgra = 1
        elif fmt == QImage.Format_ARGB32:
            bgra = 1
            premul = 1
        elif fmt == QImage.Format_RGBA8888_Premultiplied:
            bgra = 0
        elif fmt == QImage.Format_RGBA8888:
            bgra = 0
            premul = 1
        else:
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            bgra = 1
        if int(img.bytesPerLine()) != int(img.width()) * 4:
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            bgra = 1
            premul = 0
        w, h = int(img.width()), int(img.height())
        tex = rec.get("tex") if rec is not None else None
        if tex is None or rec.get("w") != w or rec.get("h") != h:
            try:
                if tex is not None:
                    tex.release()
            except Exception:                                  # noqa: BLE001
                pass
            tex = self._ctx.texture((w, h), 4)
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = False
            tex.repeat_y = False
        tb = time.perf_counter()
        try:
            tex.write(img.constBits())
        except Exception:
            tex.write(bytes(img.constBits()))
        self._up_ms += (time.perf_counter() - tb) * 1000.0
        self._up_bytes += int(w) * int(h) * 4
        if int(w) * int(h) > int(self._max_tex[0]) * int(self._max_tex[1]):
            self._max_tex = (int(w), int(h))
        self._tex_slots[slot] = {"tex": tex, "key": ck, "w": w, "h": h,
                                 "bgra": bgra, "premul": premul}
        self._uploads += 1
        # 静态图/缓存上限：视频帧对象不断换，超过 64 个槽位就回收最老的非当前
        if len(self._tex_slots) > 64:
            for k in list(self._tex_slots.keys())[:24]:
                if k == slot:
                    continue
                old = self._tex_slots.pop(k, None)
                try:
                    if old and old.get("tex") is not None:
                        old["tex"].release()
                except Exception:                              # noqa: BLE001
                    pass
        return tex, bgra, premul

    def _lut_texture(self, img):
        if img is None or img.isNull():
            return None
        ck = int(img.cacheKey())
        if ck == self._lut_key and self._lut_tex is not None:
            return self._lut_tex
        try:
            if (self._lut_tex is None
                    or self._lut_tex.width != img.width()
                    or self._lut_tex.height != img.height()):
                if self._lut_tex is not None:
                    self._lut_tex.release()
                self._lut_tex = self._ctx.texture(
                    (img.width(), img.height()), 4)
                self._lut_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
                self._lut_tex.repeat_x = False
                self._lut_tex.repeat_y = False
            src = img
            if (src.format() not in (QImage.Format_RGBA8888,
                                     QImage.Format_RGBA8888_Premultiplied)
                    or int(src.bytesPerLine()) != int(src.width()) * 4):
                src = src.convertToFormat(QImage.Format_RGBA8888)
            try:
                self._lut_tex.write(src.constBits())
            except Exception:
                self._lut_tex.write(bytes(src.constBits()))
            self._lut_key = ck
            return self._lut_tex
        except Exception as e:                                 # noqa: BLE001
            self._log("LUT 纹理上传失败：%s" % e)
            return None

    def _set_blend(self, blend):
        ctx = self._ctx
        b = str(blend or "normal")
        ctx.blend_equation = moderngl.FUNC_ADD
        if b in ("add", "plus"):
            ctx.blend_func = (moderngl.ONE, moderngl.ONE)
        elif b == "screen":
            ctx.blend_func = (moderngl.ONE, moderngl.ONE_MINUS_SRC_COLOR)
        elif b == "multiply":
            ctx.blend_func = (moderngl.DST_COLOR,
                              moderngl.ONE_MINUS_SRC_ALPHA)
        elif b in ("lighten", "darken"):
            ctx.blend_equation = (moderngl.MAX if b == "lighten"
                                  else moderngl.MIN)
            ctx.blend_func = (moderngl.ONE, moderngl.ONE)
        elif b in ("subtract", "difference"):
            ctx.blend_equation = moderngl.FUNC_REVERSE_SUBTRACT
            ctx.blend_func = (moderngl.ONE, moderngl.ONE)
        else:
            ctx.blend_func = (moderngl.ONE, moderngl.ONE_MINUS_SRC_ALPHA)

    def _layer_quads(self, lay, *, mapping_alpha=False):
        """把一层展开成若干四边形（普通 1 个；glitch 切片 N 个）。

        返回 [(tex, bgra, opacity, blend, 16-float-bytes), ...]。
        VBO 在 compose 里**一次性写入**，避免每层 glBufferSubData 等待
        上一层的 draw 完成（真机 7 层会因此从 5ms 掉到 50ms）。
        """
        img = lay.get("img")
        if img is None or img.isNull():
            return []
        slot = str(lay.get("slot") or ("L:%d" % id(img)))
        effect = lay.get("build_up")
        version = lay.get("version")
        if effect and self._build_pass is None:
            if isinstance(img, QImage):
                from cpu_build_up import filtered
                img = filtered(img, effect)
                version = None  # re-upload animated pixels even for a still image
            effect = None
        tex, bgra, premul = self._upload(slot, img, version,
                                         mapping_alpha=mapping_alpha or bool(effect))
        if tex is None:
            return []
        if effect:
            # All quads are queued before the first draw. Each live source needs
            # a separate texture, reused by ordinal rather than by media ID.
            key = ("build_up", self._build_index)
            self._build_index += 1
            try:
                target = self._pixel_passes().target(key, (self._w, self._h))
                self._build_pass.draw(tex, target, effect, bgra)
                tex, bgra, premul = target.color_attachments[0], 0, 0
            except Exception as exc:
                self._log("Build Up GPU fallback: %s" % exc)
                self._build_pass.close()
                self._build_pass = None
        W = float(self._w)
        H = float(self._h)
        x0 = float(lay.get("x") or 0.0)
        y0 = float(lay.get("y") or 0.0)
        tw = max(1.0, float(lay.get("w") or W))
        th = max(1.0, float(lay.get("h") or H))
        rot = float(lay.get("rot") or 0.0)
        op = max(0.0, min(1.0, float(lay.get("opacity", 1.0) or 0.0)))
        blend = lay.get("blend")
        out = []
        kv_seed = lay.get("kv_glitch_seed")
        if kv_seed is not None or (lay.get("glitch") and abs(rot) < 1e-3):
            if kv_seed is not None:
                from layer_policy import glitch_rows
                th = max(1, round(th))
                rows = glitch_rows(th, kv_seed)
            else:
                seed = int(lay.get("glitch_seed") or int(time.time() * 1000))
                rows = _glitch_rows(th, seed)
            for yy, sh, off in rows:
                data = []
                for dx, dy, u, v in (
                        (x0 + off, y0 + yy, 0.0, yy / th),
                        (x0 + off + tw, y0 + yy, 1.0, yy / th),
                        (x0 + off, y0 + yy + sh, 0.0, (yy + sh) / th),
                        (x0 + off + tw, y0 + yy + sh, 1.0,
                         (yy + sh) / th)):
                    nx = dx / W * 2.0 - 1.0
                    ny = 1.0 - dy / H * 2.0
                    data.extend((nx, ny, u, v))
                out.append((tex, bgra, premul, op, blend,
                            struct.pack("<16f", *data)))
        else:
            out.append((tex, bgra, premul, op, blend,
                        struct.pack("<16f", *_quad_ndc(
                            W, H, x0, y0, tw, th, rot))))
        return out

    def _draw_layer(self, lay):
        img = lay.get("img")
        if img is None or img.isNull():
            return
        slot = str(lay.get("slot") or ("L:%d" % id(img)))
        tex, bgra, premul = self._upload(slot, img, lay.get("version"))
        if tex is None:
            return
        W = float(self._w)
        H = float(self._h)
        x = float(lay.get("x") or 0.0)
        y = float(lay.get("y") or 0.0)
        w = max(1.0, float(lay.get("w") or W))
        h = max(1.0, float(lay.get("h") or H))
        rot = float(lay.get("rot") or 0.0)
        data = struct.pack("<16f", *_quad_ndc(W, H, x, y, w, h, rot))
        self._vbo.write(data)
        self._prog['u_tex'].value = 0
        self._prog['u_opacity'].value = max(
            0.0, min(1.0, float(lay.get("opacity", 1.0) or 0.0)))
        self._prog['u_bgra'].value = int(bgra)
        tex.use(0)
        self._set_blend(lay.get("blend"))
        # The shared VBO also contains other layers; only this quad is valid here.
        self._vao.render(moderngl.TRIANGLE_STRIP, vertices=4)
        self._ctx.blend_equation = moderngl.FUNC_ADD

    def _draw_glitch(self, lay):
        """故障转场：横向切片错位；不支持旋转（collector 已保证）。"""
        img = lay.get("img")
        if img is None or img.isNull():
            return
        slot = str(lay.get("slot") or ("L:%d" % id(img)))
        tex, bgra, premul = self._upload(slot, img, lay.get("version"))
        if tex is None:
            return
        W = float(self._w)
        H = float(self._h)
        x0 = float(lay.get("x") or 0.0)
        y0 = float(lay.get("y") or 0.0)
        tw = max(1.0, float(lay.get("w") or W))
        th = max(1.0, float(lay.get("h") or H))
        seed = int(lay.get("glitch_seed") or int(time.time() * 1000))
        rng = np.random.default_rng(seed & 0x7FFFFFFF)
        step = max(8.0, th / 24.0)
        self._prog['u_tex'].value = 0
        self._prog['u_opacity'].value = max(
            0.0, min(1.0, float(lay.get("opacity", 1.0) or 0.0)))
        self._prog['u_bgra'].value = int(bgra)
        tex.use(0)
        self._set_blend(lay.get("blend"))
        yy = 0.0
        while yy < th:
            sh = min(step, th - yy)
            off = float(rng.integers(-40, 41)) if rng.random() < 0.35 else 0.0
            # 只画这一条：顶点位置用子矩形，UV 保持基图比例
            data = []
            for dx, dy, u, v in ((x0 + off, y0 + yy, 0.0, yy / th),
                                 (x0 + off + tw, y0 + yy, 1.0, yy / th),
                                 (x0 + off, y0 + yy + sh, 0.0,
                                  (yy + sh) / th),
                                 (x0 + off + tw, y0 + yy + sh, 1.0,
                                  (yy + sh) / th)):
                nx = dx / W * 2.0 - 1.0
                ny = 1.0 - dy / H * 2.0
                data.extend((nx, ny, u, v))
            self._vbo.write(struct.pack("<16f", *data))
            self._vao.render(moderngl.TRIANGLE_STRIP, vertices=4)
            yy += step
        self._ctx.blend_equation = moderngl.FUNC_ADD

    def set_spout_targets(self, mapping):
        """sid -> Spout 名字。发送端在合成线程/同一 GL 上下文里创建。"""
        try:
            want = {str(k): str(v) for k, v in (mapping or {}).items()
                    if k and v}
        except Exception:                                      # noqa: BLE001
            want = {}
        prev = getattr(self, "_spout_targets", {}) or {}
        for sid in list(self._spout_senders.keys()):
            if sid not in want or prev.get(sid) != want.get(sid):
                self._release_spout_sender(sid)
        for sid in list(self._spout_failed):
            if sid not in want or prev.get(sid) != want.get(sid):
                self._spout_failed.discard(sid)
                self._spout_slow_streak.pop(sid, None)
                self._spout_fail_streak.pop(sid, None)
                self._spout_sent.pop(sid, None)
        self._spout_targets = want

    def spout_handles(self, sid):
        sid = str(sid)
        return sid in self._spout_targets and sid not in self._spout_failed

    def spout_direct_failed(self, sid):
        return str(sid) in self._spout_failed

    def spout_sent_count(self, sid):
        return int(self._spout_sent.get(str(sid), 0))

    def _release_spout_sender(self, sid):
        s = self._spout_senders.pop(str(sid), None)
        if s is not None:
            try:
                s.releaseSender()
            except Exception:                                  # noqa: BLE001
                pass
            if self._window is not None and glfw is not None:
                try:
                    glfw.make_context_current(self._window)
                except Exception:                              # noqa: BLE001
                    pass

    def _trip_spout_direct(self, sid, reason):
        sid = str(sid)
        self._spout_err = str(reason)
        self._spout_failed.add(sid)
        self._spout_slow_streak.pop(sid, None)
        self._spout_fail_streak.pop(sid, None)
        self._release_spout_sender(sid)
        self._log("Spout FBO 直出已降级 sid=%s：%s" % (sid, reason))

    def _spout_target(self, w, h):
        key = (int(w), int(h))
        if self._spout_prog is None:
            self._spout_prog = self._ctx.program(
                vertex_shader=_SPOUT_VERT, fragment_shader=_SPOUT_FRAG)
            self._spout_vao = self._ctx.vertex_array(self._spout_prog, [])
        cached = self._spout_fbos.get(key)
        if cached is not None:
            self._spout_fbo = cached
            self._spout_fbo_key = key
            return cached
        if len(self._spout_fbos) >= 4:
            old_key = next(iter(self._spout_fbos))
            old_fb = self._spout_fbos.pop(old_key)
            try:
                old_fb.color_attachments[0].release()
                old_fb.release()
            except Exception:                                  # noqa: BLE001
                pass
        tex = self._ctx.texture(key, 4)
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        tex.repeat_x = False
        tex.repeat_y = False
        fb = self._ctx.framebuffer(color_attachments=[tex])
        self._spout_fbos[key] = fb
        self._spout_fbo = fb
        self._spout_fbo_key = key
        return fb

    def _ensure_spout(self):
        if not self._spout_targets:
            return
        try:
            from SpoutGL import SpoutSender
        except Exception as e:                                 # noqa: BLE001
            for sid in list(self._spout_targets):
                if sid not in self._spout_failed:
                    self._trip_spout_direct(sid, "SpoutGL 不可导入：%s" % e)
            return
        for sid, name in list(self._spout_targets.items()):
            if sid in self._spout_senders or sid in self._spout_failed:
                continue
            try:
                # 严禁在此调用 s.createOpenGL()：当前线程已绑定 GLFW/ModernGL 活跃上下文，
                # createOpenGL() 会新建隐藏窗口并 wglMakeCurrent 劫持上下文导致黑屏/崩溃。
                s = SpoutSender()
                s.setSenderName(str(name))
                self._spout_senders[sid] = s
            except Exception as e:                             # noqa: BLE001
                self._trip_spout_direct(sid, "%s: %s" % (name, e))

    def _present_frame(self, fbo, w, h, swap):
        if not self._native or self._window is None or self._present is None:
            return
        try:
            fw, fh = glfw.get_framebuffer_size(self._window)
            if not bool(getattr(self, "_present_logged", False)):
                self._present_logged = True
                self._log("present 窗口 fb=%sx%s fbo=%sx%s"
                          % (fw, fh, fbo.width, fbo.height))
            self._ctx.screen.use()
            self._ctx.viewport = (0, 0, max(1, int(fw)), max(1, int(fh)))
            self._ctx.disable(moderngl.BLEND)
            self._ctx.clear(0.0, 0.0, 0.0, 1.0)
            fbo.color_attachments[0].use(0)
            self._present['u_tex'].value = 0
            self._present['u_swap'].value = 1 if swap else 0
            self._present_vao.render(moderngl.TRIANGLE_STRIP)
            if self._dummy is not None:
                self._dummy.use(0)
            glfw.swap_buffers(self._window)
            glfw.poll_events()
        except Exception as e:                                 # noqa: BLE001
            self._spout_err = "present: %s" % e

    def _send_spout(self, sid, fbo, w, h):
        sid = str(sid)
        if not self._spout_targets or sid in self._spout_failed:
            return False
        self._ensure_spout()
        s = self._spout_senders.get(sid)
        if s is None:
            return False
        try:
            ow, oh = int(w), int(h)
            target = self._spout_target(ow, oh)
            target.use()
            self._ctx.viewport = (0, 0, ow, oh)
            self._ctx.disable(moderngl.BLEND)
            fbo.color_attachments[0].use(0)
            self._spout_prog["u_tex"].value = 0
            self._spout_vao.render(vertices=3)
            if self._dummy is not None:
                self._dummy.use(0)
            self._ctx.enable(moderngl.BLEND)
            t0 = time.perf_counter()
            ok = s.sendFbo(int(target.glo), ow, oh, False)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if ok is False:
                fails = self._spout_fail_streak.get(sid, 0) + 1
                self._spout_fail_streak[sid] = fails
                if fails >= _SPOUT_FAIL_LIMIT:
                    self._trip_spout_direct(
                        sid, "sendFbo 连续失败 %d 次" % fails)
                    return False
                return True
            self._spout_fail_streak[sid] = 0
            if elapsed_ms > _SPOUT_SLOW_MS:
                slow = self._spout_slow_streak.get(sid, 0) + 1
                self._spout_slow_streak[sid] = slow
                if slow >= _SPOUT_SLOW_LIMIT:
                    self._trip_spout_direct(
                        sid, "sendFbo 连续 %d 帧超时（%.1fms > %.0fms）"
                        % (slow, elapsed_ms, _SPOUT_SLOW_MS))
                    return False
            else:
                self._spout_slow_streak[sid] = 0
            self._spout_sent[sid] = self._spout_sent.get(sid, 0) + 1
            return True
        except Exception as e:                                 # noqa: BLE001
            self._trip_spout_direct(sid, "sendFbo: %s" % e)
            return False

    def _release_pack_buffers(self, sid=None):
        states = getattr(self, "_pack_states", None)
        if sid is None:
            self._pack_key = None
            for buf in list(getattr(self, "_pack_buffers", None) or ()):
                try:
                    buf.release()
                except Exception:
                    pass
            if getattr(self, "_pack_buffers", None) is not None:
                self._pack_buffers.clear()
            if states is not None:
                for st in list(states.values()):
                    for buf in st.get("buffers") or ():
                        try:
                            buf.release()
                        except Exception:
                            pass
                states.clear()
            return
        sid = str(sid)
        if states is not None and sid in states:
            st = states[sid]
            st["key"] = None
            for buf in st.get("buffers") or ():
                try:
                    buf.release()
                except Exception:
                    pass
            st["buffers"] = []
        if not sid and getattr(self, "_pack_buffers", None) is not None:
            self._pack_key = None
            self._pack_buffers.clear()

    def _readback_image(self, width, height, fmt, pipeline, *,
                        max_bytes=8 * 1024 * 1024, allow_sync=False):
        """Rotate writable readback QImages to avoid per-frame multi-MB allocations.

        The sender keeps at most two queued images and one being uploaded.
        Return a separate QImage handle *after* filling, so bits() detaches
        on reuse if a slower consumer still owns a snapshot.
        """
        key = (width, height, fmt)
        pools = getattr(self, "_readback_pools", None)
        if pools is None:
            pools = self._readback_pools = {}
        if (not pipeline and not allow_sync) or width * height * 4 > max_bytes:
            self._readback_pool = []
            pools.pop(key, None)
            return QImage(width, height, fmt)
        pool = pools.get(key)
        if pool is None:
            if len(pools) >= 4:
                pools.pop(next(iter(pools)), None)
            pool = pools[key] = []
        self._readback_shape = key
        self._readback_pool = pool
        if len(pool) == 4:
            pool.append(pool.pop(0))
        else:
            pool.append(QImage(width, height, fmt))
        return pool[-1]

    def _read_pixels(self, fbo, target, pipeline_key, sid=""):
        """Overlap one GL read with composition. Never publish the priming slot."""
        now = time.perf_counter()
        sid = str(sid or "")
        states = getattr(self, "_pack_states", None)
        if states is None:
            states = self._pack_states = {}
        st = states.get(sid)
        if st is None:
            if not sid:
                st = states[sid] = {
                    "buffers": getattr(self, "_pack_buffers", []),
                    "key": getattr(self, "_pack_key", None),
                    "time": float(getattr(self, "_pack_time", 0.0) or 0.0),
                }
            else:
                st = states[sid] = {"buffers": [], "key": None, "time": 0.0}
        if (pipeline_key is None or getattr(self, "_pack_disabled", False)
                or len(target) > 36 * 1024 * 1024):
            st["key"] = None
            if not sid:
                self._pack_key = None
            fbo.read_into(target, components=4, alignment=1)
            return True
        try:
            bufs = st["buffers"]
            if not bufs or bufs[0].size != len(target):
                if sid:
                    self._release_pack_buffers(sid)
                else:
                    self._release_pack_buffers()
                bufs = st["buffers"]
                for _ in range(2):
                    bufs.append(self._ctx.buffer(reserve=len(target), dynamic=True))
            write, previous = bufs
            ready = st["key"] == pipeline_key and now - st["time"] < .25
            # Map the completed slot before enqueuing this frame's transfer.
            # Otherwise a blocking buffer read can also wait for the newer DMA.
            if ready:
                reader = getattr(self, "_pack_reader", None)
                if reader is None or not reader(previous, target):
                    # Keep ModernGL as fallback if DSA was rejected.
                    self._pack_reader = None
                    previous.read_into(target)
            fbo.read_into(write, components=4, alignment=1)
            bufs.reverse()
            st["key"] = pipeline_key
            st["time"] = now
            if not sid:
                self._pack_buffers = bufs
                self._pack_key = pipeline_key
                self._pack_time = now
            return ready
        except Exception:
            # A driver may not support pixel pack buffers. Keep the existing
            # synchronous path available for the rest of this GL context.
            self._release_pack_buffers()
            self._pack_disabled = True
            fbo.read_into(target, components=4, alignment=1)
            return True

    def compose(self, scene, readback=True, raw=False, read_target=None,
                prune_textures=True):
        if self._failed:
            return None
        try:
            if not self.ensure():
                return None
            if self._tid is not None and self._tid != threading.get_ident():
                self._fail("GL 上下文跨线程使用")
                return None
            if self._ctx is None:
                return None
            w = max(16, int(scene.get("w") or 1920))
            h = max(16, int(scene.get("h") or 1080))
            self._w, self._h = w, h
            fbo_a, fbo_b = self._targets(w, h)
            if fbo_a is None:
                return None
            t0 = time.perf_counter()
            self._up_ms = 0.0
            self._readback_ms = 0.0
            mapping_alpha = bool(scene.get("mapping_alpha"))
            alpha = mapping_alpha or bool(scene.get("alpha"))
            fbo_a.use()
            self._ctx.viewport = (0, 0, w, h)
            self._ctx.disable(moderngl.DEPTH_TEST)
            self._ctx.scissor = None
            self._ctx.enable(moderngl.BLEND)
            self._ctx.clear(0.0, 0.0, 0.0, 0.0 if alpha else 1.0)
            self._ctx.blend_equation = moderngl.FUNC_ADD
            layers = scene.get("layers") or []
            # 与 CPU 一致：描述列表从上到下，绘制从下往上。
            # 先把所有四边形一次性写进 VBO，再逐层绑定纹理 draw —— 避免
            # 每层 glBufferSubData 等待上一层 draw 完成（真机 50ms 的根因）。
            self._build_index = 0
            draws = []
            # 「减少」按 CPU 的规则最后算：先画完所有普通图层，再逐个图层相减。
            subtract = {}
            for lay in reversed(layers):
                quads = self._layer_quads(lay, mapping_alpha=mapping_alpha)
                if "subtract" in lay:
                    subtract.setdefault(lay["subtract_group"], (lay["subtract"], []))[1].extend(quads)
                else:
                    draws.extend(quads)
            normal = len(draws)
            for _op, quads in subtract.values():
                draws.extend(quads)
            if prune_textures:
                for textures, kind in ((self._bc_textures, BcFrame), (self._nv12_textures, Nv12Frame)):
                    if textures is None:
                        continue
                    active_slots = {str(lay.get('slot') or ('L:%d' % id(lay.get('img')))) for lay in layers
                                    if isinstance(lay.get('img'), kind)}
                    for slot in list(textures.slots):
                        if slot not in active_slots:
                            textures.release_slot(slot)
            # BC/NV12 normalization uses its own FBO/viewport and disables blending.
            fbo_a.use()
            self._ctx.viewport = (0, 0, w, h)
            self._ctx.enable(moderngl.BLEND)
            if draws:
                blobs = [d[5] for d in draws]
                try:
                    self._vbo.write(b''.join(blobs))
                except Exception:
                    # 超过预留大小（极端多子层）：分块上传，仍只写几次；
                    # 每块必须写到自己的偏移，否则后一块会覆盖前一块。
                    for i in range(0, len(blobs), 128):
                        chunk = b''.join(blobs[i:i + 128])
                        self._vbo.write(chunk, offset=i * 64)
                for i, (tex, bgra, premul, op, blend, _blob) in enumerate(draws[:normal]):
                    if blend in ("lighten", "darken", "multiply"):
                        if self._destination_blend is None:
                            from gpu_blend import DestinationBlend
                            self._destination_blend = DestinationBlend(
                                self._ctx, _LAYER_VERT, self._vbo)
                        self._destination_blend.draw(
                            fbo_a, fbo_b, tex, bgra, premul, op, blend, i * 4)
                        fbo_a, fbo_b = fbo_b, fbo_a
                        continue
                    self._prog['u_tex'].value = 0
                    self._prog['u_opacity'].value = op
                    self._prog['u_bgra'].value = int(bgra)
                    self._prog['u_premul'].value = int(premul)
                    tex.use(0)
                    self._set_blend(blend)
                    self._vao.render(moderngl.TRIANGLE_STRIP, 4, i * 4)
                self._ctx.blend_equation = moderngl.FUNC_ADD
            first = normal
            for strength, quads in subtract.values():
                self._subtract.begin((w, h))
                self._set_blend("normal")
                for tex, bgra, premul, op, _blend, _blob in quads:
                    self._prog['u_tex'].value = 0
                    self._prog['u_opacity'].value = op
                    self._prog['u_bgra'].value = int(bgra)
                    self._prog['u_premul'].value = int(premul)
                    tex.use(0)
                    self._vao.render(moderngl.TRIANGLE_STRIP, 4, first * 4)
                    first += 1
                self._subtract.apply(fbo_a, fbo_b, strength)
                fbo_a, fbo_b = fbo_b, fbo_a
            if bool(scene.get("blackout")):
                self._ctx.clear(0.0, 0.0, 0.0, 1.0)
            lut_img = scene.get("lut")
            lut_tex = self._lut_texture(lut_img) if lut_img is not None else None
            sid = str(scene.get("sid") or "")
            # 最终 pass：场景（默认 720p）→ 输出 FBO（1080p）+ LUT + BGRA。
            ow = max(16, int(scene.get("out_w") or w))
            oh = max(16, int(scene.get("out_h") or h))
            out_fbo = self._out_targets(ow, oh, sid=sid)
            if out_fbo is None:
                return None
            fx_plan = scene.get("postfx")
            has_effects = bool(fx_plan and fx_plan.get("effects"))
            _pp = self._postprocesses.get(sid)
            if fx_plan and fx_plan.get("reset_trails") and _pp is not None:
                _pp.trail_valid = False
            intermediate = has_effects or lut_tex is not None
            if intermediate:
                # CPU effects operate at the internal canvas resolution, after
                # LUT and before output scaling. Keep displacement sizes identical.
                final_target = fbo_b
                final_size = (w, h)
            else:
                final_target = out_fbo
                final_size = (ow, oh)
            final_target.use()
            self._ctx.viewport = (0, 0, *final_size)
            self._ctx.disable(moderngl.BLEND)
            self._ctx.clear(0.0, 0.0, 0.0, 0.0)
            fbo_a.color_attachments[0].use(0)
            self._final['u_tex'].value = 0
            self._final['u_lut'].value = 1
            self._final['u_mapping_alpha'].value = mapping_alpha
            if lut_tex is not None:
                lut_tex.use(1)
                self._final['u_use_lut'].value = 1.0
                self._final['u_lut_gray'].value = bool(scene.get("lut_gray"))
            else:
                self._final['u_use_lut'].value = 0.0
            self._vao_final.render(moderngl.TRIANGLE_STRIP)
            if intermediate:
                passes = self._pixel_passes(sid)
                processed = (passes.apply(final_target, fx_plan, mapping_alpha=mapping_alpha)
                             if has_effects else final_target)
                passes.draw(processed, out_fbo)
            # ★ 2026-11-26：Build Up 闪白在**最终输出 FBO**上叠（LUT 之后），
            #   主屏和独立屏都通过这里出图；不再依赖各屏的 layers 列表。
            _fa = int(scene.get("flash") or 0)
            if _fa > 0 and not bool(scene.get("blackout")):
                try:
                    _wi = getattr(self, "_flash_white_img", None)
                    if _wi is None or _wi.isNull():
                        _wi = QImage(2, 2, QImage.Format_ARGB32_Premultiplied)
                        _wi.fill(0xFFFFFFFF)
                        self._flash_white_img = _wi
                    self._ctx.enable(moderngl.BLEND)
                    self._ctx.blend_equation = moderngl.FUNC_ADD
                    self._draw_layer({
                        "img": _wi, "x": 0.0, "y": 0.0,
                        "w": float(w), "h": float(h), "rot": 0.0,
                        "opacity": max(0.0, min(1.0, _fa / 255.0)),
                        "blend": "normal", "slot": "__bu_flash_white"})
                except Exception:                              # noqa: BLE001
                    pass
            # 只解绑，不销毁（release 会销毁纹理）。留下 FBO 附件绑定会在
            # 下一帧 tex.write 时触发驱动同步，造成 80~100ms 慢帧。
            if self._dummy is not None:
                self._dummy.use(0)
                self._dummy.use(1)
            self._ctx.enable(moderngl.BLEND)
            sid = str(scene.get("sid") or "")
            # 原生显示 / Spout 都在**同一个 GL 上下文**里完成：没有第二个
            # Qt GL 上下文，也没有 Spout 线程的另一次 1080p 纹理上传。
            _tp = time.perf_counter()
            if bool(scene.get("display")):
                self._present_frame(out_fbo, ow, oh, True)
            _t_present = (time.perf_counter() - _tp) * 1000.0
            _ts = time.perf_counter()
            if bool(scene.get("spout")):
                self._send_spout(sid, out_fbo, ow, oh)
            _t_spout = (time.perf_counter() - _ts) * 1000.0
            if not readback:
                self._pack_key = None
                self._frames += 1
                self._last_ms = (time.perf_counter() - t0) * 1000.0
                self._total_ms += self._last_ms
                self._parts = {"make": 0.0, "draw": 0.0,
                               "upload": self._up_ms, "final": 0.0,
                               "read": 0.0, "present": _t_present,
                               "spout": _t_spout,
                               "total": (time.perf_counter() - t0) * 1000.0}
                return None
            tr = time.perf_counter()
            # Read into the final owner. Never expose an image backed by a
            # rotating sink to the asynchronous Spout or GUI queues.
            fmt = QImage.Format_ARGB32_Premultiplied if alpha else QImage.Format_RGB32
            img = None if raw else self._readback_image(
                ow, oh, fmt, scene.get("pipeline"),
                max_bytes=36 * 1024 * 1024, allow_sync=True)
            target = read_target if raw else img.bits()
            if target is not None and len(target) == ow * oh * 4 and hasattr(out_fbo, "read_into"):
                key = None
                if scene.get("pipeline") and not scene.get("blackout") and not scene.get("display"):
                    key = (sid, ow, oh, alpha, scene["pipeline"])
                if not self._read_pixels(out_fbo, target, key, sid=sid):
                    self._last_img = None
                    return None
                data = target
            else:
                self._pack_key = None
                data = out_fbo.read(components=4, alignment=1)
                if not raw:
                    img = QImage(data, ow, oh, ow * 4, fmt).copy()
            self._readback_bytes += ow * oh * 4
            self._readback_ms = (time.perf_counter() - tr) * 1000.0
            self._parts = {"make": 0.0, "draw": 0.0, "upload": self._up_ms,
                           "final": 0.0, "read": self._readback_ms,
                           "present": _t_present, "spout": _t_spout,
                           "total": (time.perf_counter() - t0) * 1000.0}
            self._frames += 1
            self._last_ms = (time.perf_counter() - t0) * 1000.0
            self._total_ms += self._last_ms
            if raw:
                self._last_img = None
                return data, ow, oh
            self._last_img = QImage(img)
            return self._last_img
        except Exception as e:                                 # noqa: BLE001
            self._fail("%s: %s" % (type(e).__name__, e))
            return None

    def compose_mapping(self, mapping, readback=True, raw=False, read_target=None):
        """在 GPU 渲染子进程内直接把已合成的各源屏输出 FBO 纹理按 Mapping 布局拼成整幅画布。

        像素级对齐 mapping_render.draw()：支持 crop(%)、rotate(deg)、flip_x/flip_y、
        opacity(%)、split UV 子区域与预乘 SourceOver 混合，零源屏 CPU 回读。
        """
        if self._failed:
            return None
        try:
            if not self.ensure() or self._ctx is None:
                return None
            cw = max(16, int(mapping.get("w") or 1920))
            ch = max(16, int(mapping.get("h") or 1080))
            alpha = bool(mapping.get("alpha"))
            sid = str(mapping.get("sid") or "__combined__")
            out_fbo = self._out_targets(cw, ch, sid=sid)
            if out_fbo is None:
                return None
            t0 = time.perf_counter()
            out_fbo.use()
            self._ctx.viewport = (0, 0, cw, ch)
            self._ctx.disable(moderngl.DEPTH_TEST)
            self._ctx.scissor = None
            self._ctx.enable(moderngl.BLEND)
            self._ctx.blend_equation = moderngl.FUNC_ADD
            self._ctx.clear(0.0, 0.0, 0.0, 0.0 if alpha else 1.0)
            self._set_blend("normal")

            draws = []
            for item in (mapping.get("items") or ()):
                src_sid = str(item.get("source") or "")
                src_fbo = self.get_output_fbo(src_sid)
                if src_fbo is None or not src_fbo.color_attachments:
                    continue
                op = max(0.0, min(1.0, float(item.get("opacity", 100)) / 100.0))
                if op <= 0.0:
                    continue
                x, y, w, h = item.get("rect") or (0, 0, cw, ch)
                x, y, w, h = float(x), float(y), float(w), float(h)
                if w <= 0.0 or h <= 0.0:
                    continue
                left, top, right, bottom = item.get("crop") or (0, 0, 0, 0)
                u0 = float(left) / 100.0
                u1 = (100.0 - float(right)) / 100.0
                v0 = float(top) / 100.0
                v1 = (100.0 - float(bottom)) / 100.0
                suv = item.get("split_uv")
                if suv is not None and len(suv) == 4:
                    su0, sv0, su1, sv1 = (float(suv[0]), float(suv[1]),
                                          float(suv[2]), float(suv[3]))
                    du, dv = su1 - su0, sv1 - sv0
                    u0, u1 = su0 + u0 * du, su0 + u1 * du
                    v0, v1 = sv0 + v0 * dv, sv0 + v1 * dv
                rot = int(item.get("rotate") or 0)
                flip_x = bool(item.get("flip_x"))
                flip_y = bool(item.get("flip_y"))
                cx = x + w * 0.5
                cy = y + h * 0.5
                lw, lh = (h, w) if (rot % 180) else (w, h)
                hw, hh = lw * 0.5, lh * 0.5
                rad = float(rot) * 3.141592653589793 / 180.0
                ca, sa = (1.0, 0.0) if abs(rad) < 1e-9 else (
                    float(np.cos(rad)), float(np.sin(rad)))
                verts = []
                for lx, ly, u, v in ((-hw, -hh, u0, v0), (hw, -hh, u1, v0),
                                     (-hw, hh, u0, v1), (hw, hh, u1, v1)):
                    if flip_x:
                        lx = -lx
                    if flip_y:
                        ly = -ly
                    px = cx + lx * ca - ly * sa
                    py = cy + lx * sa + ly * ca
                    # out_fbo 与 src_fbo 均为 top-down（GL row 0 = 图像顶部）
                    nx = px / float(cw) * 2.0 - 1.0
                    ny = py / float(ch) * 2.0 - 1.0
                    verts.extend((nx, ny, u, v))
                draws.append((src_fbo.color_attachments[0], op, struct.pack("<16f", *verts)))

            if draws:
                blob = b"".join(d[2] for d in draws)
                self._vbo.write(blob)
                for i, (tex, op, _b) in enumerate(draws):
                    self._prog["u_tex"].value = 0
                    self._prog["u_opacity"].value = op
                    self._prog["u_bgra"].value = 0
                    self._prog["u_premul"].value = 0
                    tex.use(0)
                    self._vao.render(moderngl.TRIANGLE_STRIP, 4, i * 4)
            if self._dummy is not None:
                self._dummy.use(0)

            if bool(mapping.get("display")):
                self._present_frame(out_fbo, cw, ch, True)
            if bool(mapping.get("spout")):
                self._send_spout(sid, out_fbo, cw, ch)
            if not readback:
                self._last_ms = (time.perf_counter() - t0) * 1000.0
                return None
            fmt = QImage.Format_ARGB32_Premultiplied if alpha else QImage.Format_RGB32
            img = None if raw else self._readback_image(
                cw, ch, fmt, mapping.get("pipeline"),
                max_bytes=36 * 1024 * 1024, allow_sync=True)
            target = read_target if raw else img.bits()
            if target is not None and len(target) == cw * ch * 4 and hasattr(out_fbo, "read_into"):
                key = None
                if mapping.get("pipeline") and not mapping.get("display"):
                    key = (sid, cw, ch, alpha, mapping["pipeline"])
                if not self._read_pixels(out_fbo, target, key, sid=sid):
                    return None
                data = target
            else:
                data = out_fbo.read(components=4, alignment=1)
                if not raw:
                    img = QImage(data, cw, ch, cw * 4, fmt).copy()
            self._readback_bytes += cw * ch * 4
            if raw:
                return data, cw, ch
            return QImage(img)
        except Exception as e:                                 # noqa: BLE001
            self._log("GPU Mapping 合成异常：%s" % e)
            return None

    def _pixel_passes(self, sid=""):
        sid = str(sid or "")
        pp = self._postprocesses.get(sid)
        if pp is None:
            from gpu_postprocess import GpuPostprocess
            pp = GpuPostprocess(self._ctx)
            self._postprocesses[sid] = pp
        self._postprocess = pp
        return pp

    def read_image(self, width, height):
        """Read only a GPU-scaled preview; the full output FBO stays intact."""
        if not self.available or self._fbo_out is None:
            return None
        width, height = max(1, int(width)), max(1, int(height))
        key = (width, height)
        target = self._preview_fbos.get(key)
        if target is None:
            # The two normal preview sizes coexist; arbitrary requests stay bounded.
            if len(self._preview_fbos) >= 2:
                old = self._preview_fbos.pop(next(iter(self._preview_fbos)))
                old.color_attachments[0].release()
                old.release()
            texture = self._ctx.texture((width, height), 4)
            target = self._ctx.framebuffer(color_attachments=[texture])
            self._preview_fbos[key] = target
        self._pixel_passes().draw(self._fbo_out, target)
        started = time.perf_counter()
        data = target.read(components=4, alignment=1)
        self._readback_ms = (time.perf_counter() - started) * 1000.0
        self._readback_bytes += width * height * 4
        return QImage(data, width, height, width * 4,
                      QImage.Format_ARGB32_Premultiplied).copy()

    def stats(self):
        return {"frames": self._frames, "last_ms": self._last_ms,
                "avg_ms": self._total_ms / max(1, self._frames), "readback_ms": self._readback_ms,
                "uploads": self._uploads,
                "up_bytes": self._up_bytes,
                "readback_bytes": self._readback_bytes,
                "bc_uploads": self._bc_textures.uploads if self._bc_textures else 0,
                "bc_bytes": self._bc_textures.bytes_uploaded if self._bc_textures else 0,
                "nv12_uploads": self._nv12_textures.uploads if self._nv12_textures else 0,
                "max_tex": self._max_tex,
                "parts": dict(getattr(self, "_parts", {}) or {})}

    def close(self):
        self._readback_pool = []
        self._readback_pools.clear()
        self._last_img = None
        try:
            if self._window is not None:
                glfw.make_context_current(self._window)
            if self._bc_textures is not None:
                self._bc_textures.close()
                self._bc_textures = None
            if self._nv12_textures is not None:
                self._nv12_textures.close()
                self._nv12_textures = None
            if self._subtract is not None:
                self._subtract.close()
                self._subtract = None
            if self._destination_blend is not None:
                self._destination_blend.close()
                self._destination_blend = None
            if self._build_pass is not None:
                self._build_pass.close()
                self._build_pass = None
            for pp in list(self._postprocesses.values()):
                try:
                    pp.close()
                except Exception:                              # noqa: BLE001
                    pass
            self._postprocesses.clear()
            self._postprocess = None
            self._release_pack_buffers()
            for target in self._preview_fbos.values():
                target.color_attachments[0].release()
                target.release()
            self._preview_fbos.clear()
            for s in list(self._spout_senders.values()):
                try:
                    s.releaseSender()
                except Exception:                              # noqa: BLE001
                    pass
            self._spout_senders.clear()
            for obj in (self._spout_vao, self._spout_prog):
                if obj is not None:
                    try:
                        obj.release()
                    except Exception:                          # noqa: BLE001
                        pass
            self._spout_vao = self._spout_prog = None
            for fb in list(self._spout_fbos.values()):
                try:
                    fb.color_attachments[0].release()
                    fb.release()
                except Exception:                              # noqa: BLE001
                    pass
            self._spout_fbos.clear()
            self._spout_fbo = None
            self._spout_fbo_key = None
            for rec in list(self._tex_slots.values()):
                try:
                    rec["tex"].release()
                except Exception:                              # noqa: BLE001
                    pass
            self._tex_slots.clear()
            for fa, fb in list(self._work_fbos.values()):
                for fbo in (fa, fb):
                    try:
                        fbo.color_attachments[0].release()
                        fbo.release()
                    except Exception:                          # noqa: BLE001
                        pass
            self._work_fbos.clear()
            for _k, fbo in list(self._out_fbos.values()):
                try:
                    if fbo is not None:
                        fbo.color_attachments[0].release()
                        fbo.release()
                except Exception:                              # noqa: BLE001
                    pass
            self._out_fbos.clear()
            self._fbo_a = self._fbo_b = self._fbo_out = None
            if self._lut_tex is not None:
                try:
                    self._lut_tex.release()
                except Exception:                              # noqa: BLE001
                    pass
            if self._ctx is not None:
                self._ctx.release()
                self._ctx = None
        except Exception as exc:                               # noqa: BLE001
            self._log("GPU resources close failed: %s" % exc)
        finally:
            # GL objects need their live context until all releases finish.
            if self._window is not None:
                try:
                    glfw.destroy_window(self._window)
                    glfw.terminate()
                except Exception as exc:                       # noqa: BLE001
                    self._log("GPU output window close failed: %s" % exc)
                self._window = None
            self._ok = False


__all__ = ["SceneStage"]
