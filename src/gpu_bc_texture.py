"""S3TC upload in the current ModernGL context; no decode-context readback."""
import ctypes as ct
import sys

import moderngl


class BcTextures:
    def __init__(self, ctx):
        self.ctx = ctx
        if 'GL_EXT_texture_compression_s3tc' not in ctx.extensions:
            raise RuntimeError('S3TC textures unavailable')
        if sys.platform != 'win32':
            raise RuntimeError('DXV direct upload requires Windows OpenGL')
        self.lib = ct.WinDLL('opengl32')
        self.lib.wglGetProcAddress.argtypes = [ct.c_char_p]
        self.lib.wglGetProcAddress.restype = ct.c_void_p
        def proc(name, result, *args):
            address = self.lib.wglGetProcAddress(name.encode('ascii'))
            if address in (None, 0, 1, 2, 3, ct.c_void_p(-1).value):
                address = ct.cast(getattr(self.lib, name), ct.c_void_p).value
            return ct.WINFUNCTYPE(result, *args)(address)
        ui, i, ptr = ct.c_uint, ct.c_int, ct.c_void_p
        self.bind = proc('glBindTexture', None, ui, ui)
        self.integer = proc('glGetIntegerv', None, ui, ct.POINTER(i))
        self.error = proc('glGetError', ui)
        self.image = proc('glCompressedTexImage2D', None, ui, i, ui, i, i, i, i, ptr)
        self.subimage = proc('glCompressedTexSubImage2D', None, ui, i, i, i, i, i, ui, i, ptr)
        self.program = ctx.program(vertex_shader='''#version 330
            out vec2 uv;
            void main() {
                vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
                uv=p; gl_Position=vec4(p*2.0-1.0,0,1);
            }''', fragment_shader='''#version 330
            in vec2 uv;
            out vec4 color;
            uniform sampler2D source;
            uniform vec4 rect;
            uniform int mode;
            uniform int alpha;
            uniform int flatten;
            void main() {
                vec4 c=texture(source,rect.xy+uv*rect.zw);
                if(mode==1) {
                    c=round(c*255.0)/255.0;
                    if(alpha==1) c.rgb=round(c.rgb*c.a*255.0)/255.0;
                    else c.a=1.0;
                    if(flatten==1) c.a=1.0;
                }
                color=c;
            }''')
        self.vao = ctx.vertex_array(self.program, [])
        self.slots = {}
        self.uploads = 0
        self.bytes_uploaded = 0

    def _draw(self, source, target, rect, frame, mode):
        self.ctx.disable(moderngl.BLEND)
        target.use()
        self.ctx.viewport = (0, 0, *target.size)
        self.program['source'].value = 0
        self.program['rect'].value = rect
        self.program['mode'].value = mode
        self.program['alpha'].value = int(frame.alpha)
        self.program['flatten'].value = int(frame.flatten)
        source.use(0)
        self.vao.render(vertices=3)

    def upload(self, slot, frame):
        rec = self.slots.get(slot)
        shape = (frame.source_w, frame.source_h, frame.fmt, frame.display_w,
                 frame.display_h, frame.width(), frame.height())
        if rec is not None and rec['key'] == frame.key:
            return rec['result']
        fresh = rec is None or rec['shape'] != shape
        if fresh:
            self.release_slot(slot)
            source = self.ctx.texture((frame.source_w, frame.source_h), 4)
            decoded = self.ctx.texture((frame.display_w, frame.display_h), 4)
            target = self.ctx.framebuffer([decoded])
            result = self.ctx.texture((frame.width(), frame.height()), 4) if frame.crop else decoded
            cropped = self.ctx.framebuffer([result]) if frame.crop else None
            for tex in (source, decoded, result):
                tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
                tex.repeat_x = tex.repeat_y = False
            rec = dict(shape=shape, key=None, source=source, decoded=decoded,
                       target=target, result=result, cropped=cropped)
            self.slots[slot] = rec
        payload = frame.data
        # Parent frames own bytes; child frames borrow SHM only until this upload
        # returns. Client-memory GL uploads consume the pointer before returning.
        if isinstance(payload, bytes):
            address = ct.cast(ct.c_char_p(payload), ct.c_void_p)
        else:
            address = ct.addressof((ct.c_ubyte * len(payload)).from_buffer(payload))
        previous = ct.c_int()
        self.integer(0x8069, ct.byref(previous))  # GL_TEXTURE_BINDING_2D
        try:
            self.bind(0x0DE1, rec['source'].glo)
            fmt = 0x83F0 if frame.fmt == 1 else 0x83F3
            if fresh:
                self.image(0x0DE1, 0, fmt, frame.source_w, frame.source_h, 0, len(payload), address)
            else:
                self.subimage(0x0DE1, 0, 0, 0, frame.source_w, frame.source_h, fmt, len(payload), address)
            error = self.error()
            if error:
                raise RuntimeError('BC upload GL error 0x%x' % error)
        finally:
            self.bind(0x0DE1, previous.value)
        self._draw(rec['source'], rec['target'], (0, 0, 1, 1), frame, 1)
        if frame.crop:
            x, y, w, h = frame.crop
            self._draw(rec['decoded'], rec['cropped'],
                       (x/frame.display_w, y/frame.display_h, w/frame.display_w, h/frame.display_h), frame, 0)
        rec['key'] = frame.key
        self.uploads += 1
        self.bytes_uploaded += len(payload)
        return rec['result']

    def release_slot(self, slot):
        rec = self.slots.pop(slot, None)
        if rec:
            for key in ('cropped', 'target', 'result', 'decoded', 'source'):
                obj = rec[key]
                if obj is not None and not (key == 'result' and obj is rec['decoded']):
                    obj.release()

    def close(self):
        for slot in list(self.slots):
            self.release_slot(slot)
        self.vao.release()
        self.program.release()
