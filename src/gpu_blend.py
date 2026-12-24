"""Destination-aware premultiplied blends for the scene renderer."""
import moderngl


FRAGMENT = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_tex;
uniform sampler2D u_dst;
uniform float u_opacity;
uniform int u_bgra;
uniform int u_premul;
uniform int u_mode;
out vec4 o_color;
void main() {
    vec4 s = texture(u_tex, v_uv);
    if (u_bgra == 1) s = s.bgra;
    if (u_premul == 1) s.rgb *= s.a;
    s *= u_opacity;
    vec4 d = texelFetch(u_dst, ivec2(gl_FragCoord.xy), 0);
    // Qt's separable blend equation, expressed without division by alpha.
    vec3 cross_s = s.rgb * d.a;
    vec3 cross_d = d.rgb * s.a;
    vec3 mixed = u_mode == 0 ? s.rgb*d.rgb :
                 (u_mode == 1 ? max(cross_s, cross_d) : min(cross_s, cross_d));
    o_color = vec4((1.0-s.a)*d.rgb + (1.0-d.a)*s.rgb + mixed,
                   s.a + d.a - s.a*d.a);
}
"""


SUBTRACT = """
#version 330 core
uniform sampler2D u_tex;
uniform sampler2D u_dst;
uniform float u_strength;
out vec4 o_color;
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy);
    vec4 s = texelFetch(u_tex, at, 0);
    vec4 d = texelFetch(u_dst, at, 0);
    // engine._apply_subtract: straight colour * strength rounded up, destination alpha kept.
    vec3 c = s.a > 0.0 ? round(clamp(s.rgb / s.a, 0.0, 1.0) * 255.0) : vec3(0.0);
    if (u_strength < 0.999) c = ceil(c * u_strength - 1e-4);
    o_color = vec4(max(d.rgb - c / 255.0, 0.0), d.a);
}
"""


class SubtractBlend:
    """Paint one layer on its own (begin), then take it away from the scene (apply)."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.program = ctx.program(vertex_shader='''
            #version 330 core
            void main() {
                gl_Position = vec4((gl_VertexID << 1 & 2) * 2.0 - 1.0, (gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0);
            }''', fragment_shader=SUBTRACT)
        self.vao = ctx.vertex_array(self.program, [])
        self.target = None

    def begin(self, size):
        if self.target is None or self.target.size != size:
            self._release_target()
            # Half floats: a faded layer must still yield its full colour after / alpha.
            self.target = self.ctx.framebuffer([self.ctx.texture(size, 4, dtype="f2")])
        self.target.use()
        self.ctx.clear(0.0, 0.0, 0.0, 0.0)

    def apply(self, source, target, strength):
        self.ctx.disable(moderngl.BLEND)
        target.use()
        self.target.color_attachments[0].use(0)
        source.color_attachments[0].use(1)
        self.program["u_tex"].value = 0
        self.program["u_dst"].value = 1
        self.program["u_strength"].value = strength
        self.vao.render(vertices=3)
        self.ctx.enable(moderngl.BLEND)

    def _release_target(self):
        if self.target is not None:
            self.target.color_attachments[0].release()
            self.target.release()
            self.target = None

    def close(self):
        self._release_target()
        self.vao.release()
        self.program.release()


class DestinationBlend:
    def __init__(self, ctx, vertex_shader, vbo):
        self.ctx = ctx
        self.program = ctx.program(vertex_shader=vertex_shader, fragment_shader=FRAGMENT)
        self.vao = ctx.vertex_array(self.program, [(vbo, '2f 2f', 'in_pos', 'in_uv')])

    def draw(self, source, target, tex, bgra, premul, opacity, blend, first):
        # Never sample an attachment of the active draw framebuffer.
        self.ctx.copy_framebuffer(target, source)
        target.use()
        self.ctx.disable(moderngl.BLEND)
        source.color_attachments[0].use(1)
        tex.use(0)
        p = self.program
        for name, value in (("u_tex", 0), ("u_dst", 1), ("u_bgra", int(bgra)),
                            ("u_premul", int(premul)), ("u_opacity", opacity),
                            ("u_mode", {"multiply": 0, "lighten": 1, "darken": 2}[blend])):
            p[name].value = value
        self.vao.render(moderngl.TRIANGLE_STRIP, 4, first)
        self.ctx.enable(moderngl.BLEND)

    def close(self):
        self.vao.release()
        self.program.release()
