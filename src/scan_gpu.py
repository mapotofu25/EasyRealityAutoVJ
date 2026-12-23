"""Per-worker OpenGL 4.3 video metrics. No GUI context or display surfaces."""
import time
import os
import threading
from contextlib import ExitStack

import numpy as np

_retry_after = 0.0
_create_lock = threading.Lock()

# One invocation per pixel. Reduce within workgroups to keep counters in
# range even at 8K. Preserve the previous native and motion samples separately.
_KERNEL = """
#version 430
layout(local_size_x=16,local_size_y=16) in;
layout(std430,binding=0) readonly buffer Src { uint src[]; };
layout(std430,binding=1) readonly buffer UV { uint uv[]; };
layout(std430,binding=2) buffer Out { uint sums[]; };
layout(r8ui,binding=0) writeonly uniform uimage2D cur;
layout(r8ui,binding=1) readonly uniform uimage2D last;
layout(r8ui,binding=2) readonly uniform uimage2D refgray;
uniform int mode, pitch, pitchUV;
shared uint acc[6];
uint octet(uint x,int i){return (x >> uint(8*(i&3)))&255u;}
uvec3 rgb565(uint x){
    uvec3 a=uvec3((x>>11)&31u,(x>>5)&63u,x&31u);
    uvec3 v=a*255u+uvec3(16,32,16);
    return (v+(v>>uvec3(5,6,5)))>>uvec3(5,6,5);
}
uvec3 color(ivec2 p,int w){
    int i=p.y*w+p.x;
    if(mode==1 || mode==5){
        int b=((p.y>>2)*(w>>2)+(p.x>>2))*(mode==1?2:4)+(mode==1?0:2);
        uint pair=src[b], lo=pair&65535u, hi=pair>>16;
        uvec3 a=rgb565(lo), d=rgb565(hi);
        uint k=(src[b+1]>>uint(2*((p.y&3)*4+(p.x&3))))&3u;
        if(k==0u)return a;
        if(k==1u)return d;
        if(mode==1 && lo<=hi)return k==2u?(a+d)/2u:uvec3(0);
        return k==2u?(2u*a+d)/3u:(a+2u*d)/3u;
    }
    if(mode==2){
        int y=p.y*pitch+p.x, j=(p.y/2)*pitchUV+(p.x&~1);
        int l=int(octet(src[y/4],y))-16;
        int u=int(octet(uv[j/4],j))-128, v=int(octet(uv[j/4],j+1))-128;
        // Match separate high-word multiplies in the limited-range 601 CPU conversion.
        ivec3 c=ivec3((13075*v)>>13,((-3209*u)>>13)+((-6660*v)>>13),(16525*u)>>13);
        return uvec3(clamp(((9539*l)>>13)+c,ivec3(0),ivec3(255)));
    }
    int j=i*3;
    return uvec3(octet(src[(j+2)/4],j+2),octet(src[(j+1)/4],j+1),octet(src[j/4],j));
}
void main(){
    uint id=gl_LocalInvocationIndex;
    if(id<6u)acc[id]=0u;
    barrier();
    ivec2 p=ivec2(gl_GlobalInvocationID.xy), sz=imageSize(cur);
    if(all(lessThan(p,sz))){
        uvec3 c=color(p,sz.x);
        uint g=(9798u*c.r+19235u*c.g+3735u*c.b+16384u)>>15;
        imageStore(cur,p,uvec4(g));
        uint d=uint(abs(int(g)-int(imageLoad(refgray,p).r)));
        atomicAdd(acc[0],g);
        atomicAdd(acc[1],uint(abs(int(g)-int(imageLoad(last,p).r))));
        atomicAdd(acc[2],d);
        if(((p.x|p.y)&3)==0){
            if(g>200u)atomicAdd(acc[3],1u);
            if(d>30u)atomicAdd(acc[4],1u);
            if(d>45u)atomicAdd(acc[5],1u);
        }
    }
    barrier();
    // Stripe counters across 256 bins. At 8192x8192 the maximum
    // per bin is 1024 groups * 256 pixels * 255, safely below 2^32.
    uint bin=(gl_WorkGroupID.y*gl_NumWorkGroups.x+gl_WorkGroupID.x)&255u;
    if(id<6u)atomicAdd(sums[bin*6u+id],acc[id]);
}
"""
_SMALL = """
#version 430
layout(local_size_x=8,local_size_y=5) in;
layout(r8ui,binding=0) readonly uniform uimage2D cur;
layout(std430,binding=3) writeonly buffer Small { uint values[]; };
void main(){
    ivec2 p=ivec2(gl_GlobalInvocationID.xy);
    ivec2 s=imageSize(cur)/ivec2(160,90);
    uint total=0u;
    for(int y=0;y<s.y;y++)for(int x=0;x<s.x;x++)
        total+=imageLoad(cur,p*s+ivec2(x,y)).r;
    values[p.y*160+p.x]=total;
}
"""


class PixelStats:
    def __init__(self, stack, w, h):
        import moderngl
        with _create_lock:
            ctx = moderngl.create_standalone_context(require=430)
        stack.callback(ctx.release)
        if any(x in ctx.info['GL_RENDERER'].lower() for x in ('llvmpipe', 'swiftshader', 'software')):
            raise RuntimeError('software GL renderer')
        self.ctx = ctx
        self.shader = ctx.compute_shader(_KERNEL)
        self.reduce = ctx.compute_shader(_SMALL)
        self.w, self.h = w, h
        self.groups = ((w+15)//16, (h+15)//16)
        self.count = w*h
        # Only use the integer box reducer for known OpenCV area kernels.
        # Irregular dimensions and special paths (notably 2x2) use cv2 below.
        self.box = (w, h) in {(1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)}
        self.reference = None
        self.sample_count = ((w+3)//4)*((h+3)//4)
        self.maps = [ctx.texture((w, h), 1, dtype='u1') for _ in range(3)]
        self.last, self.ref = 0, 0
        # Two submissions in flight: independent upload and result storage.
        # Only the most recent submission and motion reference are needed
        # while submitting the next frame. The consumer drains before reuse.
        self.slots = [(ctx.buffer(reserve=24*256),
                       ctx.buffer(reserve=160*90*4),
                       [ctx.buffer(reserve=4) for _ in range(2)]) for _ in range(2)]
        self.output = self.last

    def dispatch(self, data, mode, motion, chroma=None, pitch=0, pitch_uv=0):
        return self.collect(self.submit(0, motion, (data, mode, chroma, pitch, pitch_uv)))

    def submit(self, slot, motion, frame):
        data, mode, chroma, pitch, pitch_uv = frame
        stats, small, inputs = self.slots[slot]
        stats.clear()
        for binding, buf in enumerate((*inputs, stats, small)):
            buf.bind_to_storage_buffer(binding)
        for idx, plane in enumerate((data, chroma)):
            if plane is None:
                continue
            buf = inputs[idx]
            n = memoryview(plane).nbytes
            if buf.size < n:
                buf.orphan((n+3)//4*4)
                buf.bind_to_storage_buffer(idx)
            buf.write(plane)
        sh = self.shader
        sh['mode'].value = mode
        sh['pitch'].value = pitch
        sh['pitchUV'].value = pitch_uv
        idx = next(i for i in range(3) if i not in (self.last, self.ref))
        for unit, texture in enumerate((idx, self.last, self.ref)):
            self.maps[texture].bind_to_image(unit, read=True, write=True)
        sh.run(*self.groups)
        self.ctx.memory_barrier()
        self.last = idx
        if motion:
            self.ref = idx
            if self.box:
                self.reduce.run(20, 18)
                self.ctx.memory_barrier()
        return idx, stats, small

    def collect(self, pending):
        self.output, stats, self.small = pending
        if self.reference is not None:
            if not np.array_equal(self.reference, self.gray()):
                raise ValueError("accelerated decoder differs from OpenCV")
            self.reference = None
        vals = np.frombuffer(stats.read(), np.uint32).reshape(-1, 6).sum(axis=0)
        return tuple(float(x)/self.count for x in vals[:3]) + tuple(
            float(x)/self.sample_count for x in vals[3:])

    def gray(self):
        return np.frombuffer(self.maps[self.output].read(alignment=1), np.uint8).reshape(self.h, self.w)

    def flow_image(self):
        if self.box:
            # Keep all shader math integral. Match the host INTER_AREA scale
            # and nearest-even conversion, including exact half values.
            sums = np.frombuffer(self.small.read(), np.uint32).reshape(90, 160)
            result = sums.astype(np.float32)
            result *= np.float32(1.0 / ((self.w // 160) * (self.h // 90)))
            return np.rint(result, out=result)
        import cv2
        g = self.gray()
        source = g if self.h % 90 == self.w % 160 == 0 else g.astype(np.float32)
        return cv2.resize(source, (160, 90), interpolation=cv2.INTER_AREA).astype(
            np.float32, copy=False)


def scan(path, threads, cancelled, analyze, available):
    """Bound GPU resources across concurrent scans. Restart on CPU on any failure."""
    global _retry_after
    if time.monotonic() < _retry_after:
        raise RuntimeError("GL temporarily unavailable")
    import av
    import cv2
    from tagger import _open_analysis_capture, _read_fps, motion_stride
    with ExitStack() as stack:
        from scan_scheduler import try_gpu, release_gpu
        if not try_gpu():
            raise RuntimeError("GPU scan capacity reached")
        stack.callback(release_gpu)
        if not available() or time.monotonic() < _retry_after:
            raise RuntimeError("scan GPU unavailable")
        container = stack.enter_context(av.open(path, metadata_errors="replace"))
        v = container.streams.video[0]
        w, h = v.width, v.height
        if not (0 < w <= 8192 and 0 < h <= 8192 and w*h <= 4096*4096):
            raise ValueError('unsupported scan size')
        codec = v.codec_context.name
        if w*h < 1280*720:
            raise ValueError('small frame')
        if not v.frames or not v.average_rate:
            raise ValueError('need reliable duration')
        # Use the same stream clock and length as the CPU scanner. Container
        # average_rate can differ from OpenCV's time base on VFR clips.
        cap = _open_analysis_capture(path, threads)
        stack.callback(cap.release)
        if not cap.isOpened():
            raise ValueError("reference decoder unavailable")
        fps = _read_fps(cap)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if count != v.frames:
            raise ValueError("inconsistent video length")
        try:
            gpu = PixelStats(stack, w, h)
        except Exception:
            _retry_after = time.monotonic() + 60
            raise
        direct_dxv = codec == 'dxv' and not (w % 4 or h % 4)
        hardware = (os.name == 'nt' and codec in ('h264', 'hevc', 'av1', 'vp9')
                    and not (w % 32 or h % 2) and v.codec_context.pix_fmt == 'yuv420p')
        if direct_dxv or hardware:
            ok, first = cap.read()
            cap.release()
            if not ok or first.shape != (h, w, 3):
                raise ValueError("reference frame unavailable")
            gpu.reference = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
            del first
        if direct_dxv:
            import dxvnative
            backend = 'dxv-gl'

            def frames():
                for packet in container.demux(v):
                    if packet.is_corrupt:
                        raise ValueError('damaged DXV packet')
                    if not packet.size:
                        continue
                    blocks = dxvnative.frame_blocks(bytes(packet), w, h)
                    if not blocks:
                        raise ValueError('unsupported DXV block format')
                    fmt, data = blocks
                    yield data, fmt, None, 0, 0
        elif hardware:
            from av.codec.hwaccel import HWAccel
            hw = HWAccel('d3d11va', allow_software_fallback=False)
            movie = stack.enter_context(av.open(path, hwaccel=hw, metadata_errors="replace"))
            stream = movie.streams.video[0]
            stream.thread_count = threads
            backend = 'd3d11va-gl'

            def frames():
                for f in movie.decode(stream):
                    if (f.is_corrupt or not stream.codec_context.is_hwaccel or f.format.name != 'nv12'
                            or f.color_range == 2 or f.colorspace not in (1, 2, 5, 6) or (f.width, f.height) != (w, h)
                            or f.rotation or f.interlaced_frame):
                        raise ValueError('unsupported hardware output')
                    y, uv = f.planes
                    yield y, 2, uv, y.line_size, uv.line_size
        else:
            backend = 'cpu-gl'

            def frames():
                checked = False
                while True:
                    ok, f = cap.read()
                    if not ok:
                        return
                    if f.shape != (h, w, 3):
                        raise ValueError('video dimensions changed')
                    if not checked:
                        gpu.reference = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
                        checked = True
                    yield np.ascontiguousarray(f), 0, None, 0, 0

        iterator = frames()
        stack.callback(iterator.close)

        stride = motion_stride(fps)

        class Capture:
            def get(self, key):
                return fps if key == cv2.CAP_PROP_FPS else count

            pending = None
            submitted = 0
            eof = False

            def read(self):
                # One pending frame survives each call. Gray/flow reads in
                # Tagger always refer to the frame just returned, not the newest.
                while not self.eof:
                    if not available():
                        raise RuntimeError("show started")
                    frame = next(iterator, None)
                    if frame is None:
                        self.eof = True
                        break
                    i = self.submitted
                    ticket = gpu.submit(i % 2, i % stride == 0, frame)
                    self.submitted += 1
                    ready, self.pending = self.pending, ticket
                    if ready is not None:
                        return True, gpu.collect(ready)
                if self.pending is not None:
                    ready, self.pending = self.pending, None
                    return True, gpu.collect(ready)
                return False, None

            def release(self):
                iterator.close()

        result = analyze(Capture(), gpu)
        metrics = result[-1]
        if cancelled and cancelled():
            return "", False, -1.0, None, {}
        if gpu.ctx.error != 'GL_NO_ERROR':
            raise RuntimeError('scan GL error')
        if metrics.get('frames') != count:
            raise ValueError('incomplete accelerated decode')
        metrics['backend'] = backend
        return result
