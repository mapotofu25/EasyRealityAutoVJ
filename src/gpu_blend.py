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
