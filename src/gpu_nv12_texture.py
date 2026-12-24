"""NV12 video pictures to RGBA textures: the YUV conversion runs in a shader."""
import moderngl


class Nv12Textures:
    def __init__(self, ctx):
        self.ctx = ctx
        self.program = ctx.program(vertex_shader='''#version 330
            out vec2 uv;
            void main() {
                vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
                uv=p; gl_Position=vec4(p*2.0-1.0,0,1);
            }''', fragment_shader='''#version 330
            in vec2 uv;
            out vec4 color;
            uniform sampler2D luma;
            uniform sampler2D chroma;
            uniform vec4 rect;
            uniform float shift;
            uniform bool full_range;
            void main() {
                // BT.601 for every clip, like the CPU players. Chroma is left-sited.
                vec2 p=rect.xy+uv*rect.zw;
                float y=texture(luma,p).r;
                vec2 c=texture(chroma,p+vec2(shift,0)).rg-128.0/255.0;
                if(!full_range) { y=(y-16.0/255.0)*255.0/219.0; c*=255.0/224.0; }
                color=vec4(y+1.402*c.y, y-0.344136*c.x-0.714136*c.y, y+1.772*c.x, 1);
            }''')
        self.vao = ctx.vertex_array(self.program, [])
        self.slots = {}
        self.uploads = 0

    def upload(self, slot, frame):
        rec = self.slots.get(slot)
        if rec is not None and rec['key'] == frame.key:
            return rec['result']
        shape = (frame.w, frame.h, frame.width(), frame.height())
        if rec is None or rec['shape'] != shape:
            self.release_slot(slot)
            luma = self.ctx.texture((frame.w, frame.h), 1, alignment=1)
            chroma = self.ctx.texture((frame.w // 2, frame.h // 2), 2, alignment=1)
            result = self.ctx.texture((frame.width(), frame.height()), 4)
            for tex in (luma, chroma, result):
                tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
                tex.repeat_x = tex.repeat_y = False
            rec = self.slots[slot] = dict(shape=shape, luma=luma, chroma=chroma, result=result,
                                          target=self.ctx.framebuffer([result]))
        rec['key'] = None
        size = frame.w * frame.h
        data = memoryview(frame.data)
        rec['luma'].write(data[:size], alignment=1)
        rec['chroma'].write(data[size:], alignment=1)
        x, y, w, h = frame.crop or (0, 0, frame.w, frame.h)
        self.ctx.disable(moderngl.BLEND)
        rec['target'].use()
        self.ctx.viewport = (0, 0, w, h)
        rec['luma'].use(0)
        rec['chroma'].use(1)
        self.program['luma'].value = 0
        self.program['chroma'].value = 1
        self.program['rect'].value = (x / frame.w, y / frame.h, w / frame.w, h / frame.h)
        self.program['shift'].value = 0.5 / frame.w
        self.program['full_range'].value = frame.full_range
        self.vao.render(vertices=3)
        rec['key'] = frame.key
        self.uploads += 1
        return rec['result']

    def release_slot(self, slot):
        rec = self.slots.pop(slot, None)
        if rec:
            for name in ('target', 'result', 'chroma', 'luma'):
                rec[name].release()

    def close(self):
        for slot in list(self.slots):
            self.release_slot(slot)
        self.vao.release()
        self.program.release()
