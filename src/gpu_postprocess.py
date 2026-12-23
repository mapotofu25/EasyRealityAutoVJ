"""GPU pixel passes for postprocess.py, retaining its ordering and alpha rules.

Only small control data (strip offsets, noise and the OpenCV AA spectrum overlay)
is prepared on the CPU. Scene pixels and trail history stay in this GL context.
"""
import math

import moderngl
import numpy as np


VERTEX = """
#version 330 core
out vec2 v_uv;
void main() {
    vec2 p = vec2((gl_VertexID & 1), (gl_VertexID >> 1));
    v_uv = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

FRAGMENT = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_tex;
uniform sampler2D u_aux;
uniform int u_mode;
uniform bool u_mapping_alpha;
uniform float u_strength;
uniform int u_shift;
uniform vec2 u_axis;
uniform int u_radius;
uniform float u_weights[33];
out vec4 o_color;
int reflect101(int p, int n) {
    if (n <= 1) return 0;
    int period = 2*n-2;
    p = int(mod(float(p),float(period)));
    return p < n ? p : period-p;
}
void main() {
    ivec2 size = textureSize(u_tex, 0);
    ivec2 p = min(ivec2(v_uv * vec2(size)), size-1);
    vec4 c = texelFetch(u_tex, p, 0);
    vec3 rgb = c.rgb;
    if (u_mode == 0) { o_color = texture(u_tex, v_uv); return; }
    if (u_mode == 1) { // BGRA: red moves right, blue moves left; edge pixels stay.
        if (p.x >= u_shift) rgb.b = texelFetch(u_tex, p-ivec2(u_shift,0),0).b;
        if (p.x < size.x-u_shift) rgb.r = texelFetch(u_tex,p+ivec2(u_shift,0),0).r;
    } else if (u_mode == 2) {
        ivec3 index = ivec3(round(rgb*255.0));
        rgb = vec3(texelFetch(u_aux,ivec2(index.r,0),0).r,
                   texelFetch(u_aux,ivec2(index.g,0),0).r,
                   texelFetch(u_aux,ivec2(index.b,0),0).r);
    } else if (u_mode == 3) {
        float gray = dot(rgb, vec3(0.114,0.587,0.299));
        rgb = (1.0+u_strength*1.2)*rgb-u_strength*1.2*gray;
    } else if (u_mode == 4) { // CPU-generated, deterministic horizontal offsets.
        int dx = int(texelFetch(u_aux,ivec2(0,p.y),0).r);
        int x = int(mod(float(p.x-dx),float(size.x)));
        rgb = texelFetch(u_tex,ivec2(x,p.y),0).rgb;
    } else if (u_mode == 5) {
        rgb += texture(u_aux, v_uv).rgb*u_strength;
    } else if (u_mode == 6) {
        float decay = 1.0-clamp(u_strength*0.75,0.05,0.9);
        rgb = max(rgb, floor(texture(u_aux,v_uv).rgb*255.0*decay+0.00001)/255.0);
    } else if (u_mode == 7) {
        ivec2 ns = textureSize(u_aux,0);
        float noise = texelFetch(u_aux,ivec2(vec2(p)*vec2(ns)/vec2(size)),0).r*255.0;
        rgb += (noise-128.0)*u_strength*0.9/255.0;
    } else if (u_mode == 8) { // Small image sampled using OpenCV nearest convention.
        ivec2 ns = textureSize(u_aux,0);
        rgb = texelFetch(u_aux,ivec2(vec2(p)*vec2(ns)/vec2(size)),0).rgb;
    } else if (u_mode == 9) { // Separable Gaussian, BORDER_REFLECT_101.
        rgb = vec3(0.0);
        for (int i=-16; i<=16; ++i) {
            if (abs(i)>u_radius) continue;
            ivec2 q = p+ivec2(u_axis)*i;
            q = ivec2(reflect101(q.x,size.x),reflect101(q.y,size.y));
            rgb += texelFetch(u_tex,q,0).rgb*u_weights[i+16];
        }
    } else if (u_mode == 10) { // Exact area footprint for softfocus downsampling.
        vec2 lo = floor(gl_FragCoord.xy)*u_axis;
        vec2 hi = lo+u_axis;
        rgb = vec3(0.0);
        for (int y=0; y<9; ++y) for (int x=0; x<9; ++x) {
            ivec2 q = ivec2(lo)+ivec2(x,y);
            vec2 overlap = max(vec2(0.0), min(hi,vec2(q+1))-max(lo,vec2(q)));
            rgb += texelFetch(u_tex,min(q,size-1),0).rgb*overlap.x*overlap.y;
        }
        rgb /= u_axis.x*u_axis.y;
    } else if (u_mode == 11) {
        vec2 dims = vec2(size);
        for (int i = 1; i <= 4; ++i) {
            vec2 crop = floor(dims*u_strength*float(i)/40.0+0.5);
            vec2 uv = clamp(crop+v_uv*(dims-2.0*crop), crop+0.5, dims-crop-0.5)/dims;
            rgb += texture(u_tex, uv).rgb;
        }
        rgb *= 0.2;
    } else if (u_mode == 12) {
        vec2 d = v_uv*2.0-1.0;
        vec2 uv = 0.5 + (v_uv-0.5)*(1.0-0.15*u_strength*dot(d,d));
        // cv2.remap bilinear weights are quantized to 1/32 pixel.
        vec2 scale = vec2(size)*32.0;
        rgb = texture(u_tex, roundEven(uv*scale)/scale).rgb;
    } else if (u_mode == 13) {
        rgb = mix(rgb, vec3(dot(rgb, vec3(0.114,0.587,0.299))), u_strength);
    } else if (u_mode == 14 && p.x >= (size.x+1)/2) {
        rgb = mix(rgb, texelFetch(u_tex, ivec2(size.x-1-p.x,p.y), 0).rgb, u_strength);
    }
    // Mapping samples this as a premultiplied texture. Spatial effects must
    // not leave RGB in uncovered pixels before scaling or preview readback.
    if (u_mapping_alpha) rgb = min(rgb, vec3(c.a));
    o_color = vec4(rgb,c.a); // CPU reference transforms BGR only, even for offsets.
}
"""


class GpuPostprocess:
    def __init__(self, ctx):
        self.ctx = ctx
        self.program = ctx.program(vertex_shader=VERTEX, fragment_shader=FRAGMENT)
        self.vao = ctx.vertex_array(self.program, [])
        self.targets = {}
        self.textures = {}
        self.trail_valid = False

    def target(self, key, size, dtype='f1'):
        old = self.targets.get(key)
        if old is not None and (old.size != size or old.color_attachments[0].dtype != dtype):
            old.color_attachments[0].release()
            old.release()
            old = None
            if key == 'trail':
                self.trail_valid = False
        if old is None:
            tex = self.ctx.texture(size, 4, dtype=dtype)
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = tex.repeat_y = False
            old = self.ctx.framebuffer(color_attachments=[tex])
            self.targets[key] = old
        return old

    def upload(self, key, array):
        if array.ndim == 2:
            array = array[:, :, None]
        h, w, components = array.shape
        dtype = 'f4' if array.dtype == np.float32 else 'f1'
        old = self.textures.get(key)
        if old is not None and (old.size != (w, h) or old.dtype != dtype
                                or old.components != components):
            old.release()
            old = None
        if old is None:
            old = self.ctx.texture((w, h), components, dtype=dtype)
            old.repeat_x = old.repeat_y = False
            old.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self.textures[key] = old
        old.write(np.ascontiguousarray(array).tobytes(), alignment=1)
        return old

    def draw(self, source, target, mode=0, strength=0.0, aux=None, mapping_alpha=False, **uniforms):
        target.use()
        self.ctx.viewport = (0, 0, *target.size)
        self.ctx.disable(moderngl.BLEND)
        source.color_attachments[0].use(0)
        (aux or source.color_attachments[0]).use(1)
        p = self.program
        p['u_tex'].value = 0
        p['u_aux'].value = 1
        p['u_mode'].value = mode
        p['u_mapping_alpha'].value = mapping_alpha
        p['u_strength'].value = strength
        for name, value in uniforms.items():
            p[name].value = value
        self.vao.render(moderngl.TRIANGLE_STRIP, vertices=4)
        return target

    def blur(self, source, small_size, sigma, area):
        import cv2
        small = self.target('small', small_size)
        ratio = tuple(a/b for a, b in zip(source.size, small_size))
        self.draw(source, small, 10 if area else 0, u_axis=ratio)
        # OpenCV's uint8 auto-kernel spans +/-3 sigma. Its fixed-point kernel
        # and GL float arithmetic may differ by one quantization level.
        radius = int(round(sigma*6+1)) | 1
        radius //= 2
        weights = cv2.getGaussianKernel(radius*2+1, sigma).reshape(-1)
        packed = [0.0]*33
        packed[16-radius:17+radius] = weights.tolist()
        horizontal = self.target('horizontal', small_size, 'f4')
        vertical = self.target('vertical', small_size)
        self.draw(small, horizontal, 9, u_axis=(1.0, 0.0),
                  u_radius=radius, u_weights=tuple(packed))
        self.draw(horizontal, vertical, 9, u_axis=(0.0, 1.0),
                  u_radius=radius, u_weights=tuple(packed))
        return vertical.color_attachments[0]

    def apply(self, source, plan, *, mapping_alpha=False, final_alpha_only=False):
        size = w, h = source.size
        if plan.get('reset_trails'):
            self.trail_valid = False
        for index, (name, strength) in enumerate(plan.get('effects') or []):
            target = self.target('ping' if source is not self.targets.get('ping') else 'pong', size)
            seed = int(plan.get('seed') or 0)
            spectrum = plan.get('spectrum') or []
            kw = {}
            aux = None
            mode = {'chromatic': 1, 'exposure': 2, 'saturation': 3,
                    'glitch': 4, 'deform': 4, 'bloom': 5, 'softfocus': 5,
                    'trails': 6, 'grain': 7, 'pixelate': 8, 'spectrum': 5,
                    'zoom_blur': 11, 'lens_distortion': 12, 'monochrome': 13, 'mirror': 14}[name]
            if name == 'chromatic':
                kw['u_shift'] = min(w-1, max(1, round(strength*14)))
            elif name == 'exposure':
                gain = np.clip(np.arange(256,dtype=np.float32)*(1+strength*1.5),0,255).astype(np.uint8)
                aux = self.upload('gain', gain.reshape(1,256))
            elif name in ('glitch', 'deform'):
                offsets = np.zeros((h, 1), dtype=np.float32)
                if name == 'glitch':
                    rng = np.random.default_rng(seed & 0x7fffffff)
                    shift = max(1, int(strength*w*0.1))
                    for _ in range(max(1, int(strength*7))):
                        y0 = int(rng.integers(0, max(1, h-2)))
                        y1 = min(h, y0+int(rng.integers(4, max(5, h//8))))
                        offsets[y0:y1] += int(rng.integers(-shift, shift+1))
                elif spectrum and max(spectrum) > 0.001:
                    band = max(2, h//len(spectrum))
                    for i, value in enumerate(spectrum):
                        offsets[i*band:min(h, (i+1)*band)] = int(
                            min(1.0, float(value))*strength*w*0.09*math.sin(seed*0.11+i*0.9))
                aux = self.upload('offsets', offsets)
            elif name in ('bloom', 'softfocus'):
                sigma = 4.0 if name == 'bloom' else 1+strength*7
                factor = 4 if name == 'bloom' else (2 if sigma <= 3 else 4)
                aux = self.blur(source, (max(1,w//factor), max(1,h//factor)),
                                sigma if name == 'bloom' else sigma/factor,
                                area=name == 'softfocus')
                strength *= 1.4 if name == 'bloom' else 0.7
            elif name == 'trails':
                trail = self.target('trail', size)
                if not self.trail_valid:
                    self.ctx.copy_framebuffer(trail, source)
                    self.trail_valid = True
                    continue
                aux = trail.color_attachments[0]
            elif name == 'grain':
                rng = np.random.default_rng(seed & 0x7fffffff)
                aux = self.upload('noise', rng.integers(
                    0, 256, (max(2,h//2), max(2,w//2)), dtype=np.uint8))
            elif name == 'pixelate':
                block = max(2, int(2+strength*44))
                small = self.target('small', (max(1,w//block), max(1,h//block)))
                self.draw(source, small)
                aux = small.color_attachments[0]
            elif name == 'spectrum':
                if not spectrum or max(spectrum) <= 0.001:
                    continue
                from postprocess import fx_spectrum
                # Preserve OpenCV's antialiased line rasterization exactly.
                overlay = fx_spectrum(np.zeros((h,w,3), np.uint8), strength, spectrum)
                aux = self.upload('spectrum', overlay)
                strength = 1.0
            clamp = mapping_alpha and (not final_alpha_only or index + 1 == len(plan["effects"]))
            source = self.draw(source, target, mode, strength, aux, mapping_alpha=clamp, **kw)
            if name == 'trails':
                self.ctx.copy_framebuffer(self.targets['trail'], source)
        return source

    def close(self):
        for fbo in self.targets.values():
            fbo.color_attachments[0].release()
            fbo.release()
        for tex in self.textures.values():
            tex.release()
        self.targets.clear()
        self.textures.clear()
        self.vao.release()
        self.program.release()
