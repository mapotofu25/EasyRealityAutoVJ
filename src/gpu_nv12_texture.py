"""NV12 & DXV3 YCoCg (YCG6/YG10) video pictures to premultiplied RGBA textures on GPU."""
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
            uniform sampler2D alpha_tex;
            uniform vec4 rect;
            uniform float shift;
            uniform bool full_range;
            uniform int u_ycocg;
            uniform int u_has_alpha;
            void main() {
                vec2 p=rect.xy+uv*rect.zw;
                float y=texture(luma,p).r;
                vec2 c=texture(chroma,p+vec2(shift,0)).rg-128.0/255.0;
                if(u_ycocg!=0) {
                    // FFmpeg AVCOL_SPC_YCGCO (DXV3 YCG6/YG10): plane1=Cg (c.x), plane2=Co (c.y).
                    float Cg=c.x;
                    float Co=c.y;
                    float t=y-Cg;
                    vec3 rgb=clamp(vec3(t+Co, y+Cg, t-Co), 0.0, 1.0);
                    float a=(u_has_alpha!=0) ? texture(alpha_tex,p).r : 1.0;
                    // Premultiplied RGBA matching gpu_stage_mgl._upload (bgra=0, premul=0).
                    color=vec4(rgb*a, a);
                } else {
                    // BT.601 for every NV12 clip, like the CPU players. Chroma is left-sited.
                    if(!full_range) { y=(y-16.0/255.0)*255.0/219.0; c*=255.0/224.0; }
                    color=vec4(y+1.402*c.y, y-0.344136*c.x-0.714136*c.y, y+1.772*c.x, 1);
                }
            }''')
        self.vao = ctx.vertex_array(self.program, [])
        self.slots = {}
        self.uploads = 0

    def upload(self, slot, frame):
        rec = self.slots.get(slot)
        if rec is not None and rec['key'] == frame.key:
            return rec['result']
        has_alpha_plane = frame.alpha is not None
        shape = (frame.w, frame.h, frame.width(), frame.height(), has_alpha_plane)
        if rec is None or rec['shape'] != shape:
            self.release_slot(slot)
            luma = self.ctx.texture((frame.w, frame.h), 1, alignment=1)
            chroma = self.ctx.texture((frame.w // 2, frame.h // 2), 2, alignment=1)
            alpha_tex = self.ctx.texture((frame.w, frame.h), 1, alignment=1) if has_alpha_plane else None
            result = self.ctx.texture((frame.width(), frame.height()), 4)
            for tex in (luma, chroma, result, alpha_tex):
                if tex is not None:
                    tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
                    tex.repeat_x = tex.repeat_y = False
            rec = self.slots[slot] = dict(shape=shape, luma=luma, chroma=chroma,
                                          alpha_tex=alpha_tex, result=result,
                                          target=self.ctx.framebuffer([result]))
        rec['key'] = None
        size = frame.w * frame.h
        data = memoryview(frame.data)
        rec['luma'].write(data[:size], alignment=1)
        rec['chroma'].write(data[size:], alignment=1)
        if has_alpha_plane and rec['alpha_tex'] is not None:
            rec['alpha_tex'].write(memoryview(frame.alpha), alignment=1)
        x, y, w, h = frame.crop or (0, 0, frame.w, frame.h)
        self.ctx.disable(moderngl.BLEND)
        rec['target'].use()
        self.ctx.viewport = (0, 0, w, h)
        rec['luma'].use(0)
        rec['chroma'].use(1)
        (rec['alpha_tex'] if rec['alpha_tex'] is not None else rec['luma']).use(2)
        self.program['luma'].value = 0
        self.program['chroma'].value = 1
        self.program['alpha_tex'].value = 2
        self.program['rect'].value = (x / frame.w, y / frame.h, w / frame.w, h / frame.h)
        self.program['shift'].value = 0.5 / frame.w
        self.program['full_range'].value = frame.full_range
        self.program['u_ycocg'].value = 1 if frame.ycocg else 0
        self.program['u_has_alpha'].value = 1 if (has_alpha_plane and not frame.flatten) else 0
        self.vao.render(vertices=3)
        rec['key'] = frame.key
        self.uploads += 1
        return rec['result']

    def release_slot(self, slot):
        rec = self.slots.pop(slot, None)
        if rec:
            for name in ('target', 'result', 'alpha_tex', 'chroma', 'luma'):
                obj = rec.get(name)
                if obj is not None:
                    obj.release()

    def close(self):
        for slot in list(self.slots):
            self.release_slot(slot)
        self.vao.release()
        self.program.release()
