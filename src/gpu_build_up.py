"""Per-layer Build Up pass, before compositing and screen routing."""
import moderngl
from gpu_postprocess import VERTEX

FRAGMENT = r"""
#version 330 core
uniform int mode;

uniform sampler2D src;
uniform bool bgra;
uniform float b,charge,pulse,roll,gate,phase;
in vec2 v_uv;
#define uv v_uv
out vec4 outcol;
vec2 mirror(vec2 p){return 1.-abs(mod(p+.5,2.)-1.);}
vec3 get(vec2 p){
 vec3 c=texture(src,mirror(p)).rgb;
 return bgra ? c.bgr : c;
}
vec2 rot(vec2 p,float a){
 p.x*=1.77778;
 p=mat2(cos(a),-sin(a),sin(a),cos(a))*p;
 p.x/=1.77778;return p;
}
float sat(float x){return clamp(x,0.,1.);}
// Preserve original coverage for alpha-mapped screens. Never emit RGB outside it.
vec4 outputColor(vec3 rgb){
 float alpha = texture(src,uv).a;
 return vec4(clamp(rgb,vec3(0.),vec3(alpha)),alpha);
}
void main(){
 vec2 p=uv-.5;
 float r=length(p*vec2(1.77778,1.));
 if(mode==11){
   outcol=outputColor(mix(get(p),vec3(texture(src,uv).a),charge));
   return;
 }
 if(mode==0||b<0.||b>=32.){outcol=outputColor(get(p));return;}
 float e=charge, hit=pulse, w=smoothstep(0.,2.,b);
 float drive=smoothstep(.03,.92,e);
 if(mode>1){
   float t=b/32., h=hit*w, power=e*(.72+.28*roll), energy=drive;
   vec3 a=get(p), c=a;
   float beat=.5+.5*cos(6.283185*b);
   if(mode==2){
      c=get(p/(1.+.32*power*h+.042*w*beat+.06*e))*(1.+.24*h);
   }else if(mode==3){
      float k=(.012+.027*h+.023*roll)*e;
      vec2 u=rot(p,(.045*sin(phase*15.)+.023*cos(phase*27.))*e);
      vec2 f=vec2(sin(phase*19.7),cos(phase*23.4))*k;
      c=get(u/(1.+2.*k)+f)*.8+get(u-f*.4)*.2;
   }else if(mode==4){
      c=vec3(0.);
      for(int j=0;j<32;j++){float k=float(j);c+=get(p+vec2(.5625*cos(k*2.4),sin(k*2.4))*(.04*e+.015*e*h)*sqrt(k/32.));}
      c=c/32.*(1.+.9*e*e);
   }else if(mode==5){
      float d=e*(.012+.055*h+.025*roll);
      c=vec3(get(p+vec2(d,0.)).r,get(p/(1.+.075*e)).g,get(p-vec2(d,0.)).b);
   }else if(mode==6){
      float angle=atan(p.y,p.x*1.77778),k=6.+2.*floor(roll+.15);
      float q=6.283185/k;
      float f=abs(mod(angle+phase*.18+q*.5,q)-q*.5)+phase*.14;
      vec2 u=vec2(cos(f)*.5625,sin(f))*r*(1.+.4*h);
      c=mix(a,get(u),smoothstep(.0,.64,e));
   }else if(mode==7){
      vec2 u=rot(p,(1.25*sin(phase*.46)+.4*h)*exp(-2.*r)*e*3.+.12*phase*e);
      c=get(u/(1.+.3*h*e));
   }else if(mode==8){
      vec2 grid=vec2(64.,36.)/max(.035,power*power*2.6);
      vec2 u=(floor(uv*grid)+.5)/grid-.5;
      c=get(u)*mix(1.,.68+.32*smoothstep(.0,.18,min(fract(uv*grid).x,fract(uv*grid).y)),drive);
   }else if(mode==9){
      float j=floor(uv.y*24.);
      float off=fract(sin(dot(vec2(j,floor(phase*4.)),vec2(37.27,21.1)))*1731.8)-.5;
      vec2 u=p+vec2(off*e*e*(.24+.46*h),0.);
      c=get(u);c.r=get(u+vec2(.032*e*h,0.)).r;
   }else if(mode==10){
      float k=1.+4.*smoothstep(.08,.95,e)+.45*h*e;
      c=get(p*k);
   }
   outcol=outputColor(mix(a,c,w)*mix(1.,.42+.58*gate,w));return;
 }
 float z=1.+.07*w*hit+.17*drive+.24*e*hit;
 vec2 q=rot(p,.15*e*sin(phase*.95)+.026*hit*e)/z;
 q+=vec2(sin(phase*17.),cos(phase*15.))*e*e*(.005+.014*hit);
 vec3 base=get(q);
 float split=e*e*(.014+.035*hit);
 base.r=get(q*(1.+split)).r;
 base.b=get(q*(1.-split)).b;
 vec3 trail=vec3(0.);
 float ray=drive*(.12+.26*e+.12*hit)*smoothstep(.02,.54,r);
 for(int k=0;k<16;k++)trail+=get(q*(1.-float(k)*ray/15.));
 trail/=16.;
 vec3 col=mix(base,trail,.45*drive);
 // Use the actual source highlights to generate expanding copies.
 vec3 rings=vec3(0.);
 for(int j=0;j<5;j++){
   float age=fract(phase*.35+float(j)*.2);
   float scale=exp2(age*3.65-2.42);
   vec2 s=rot(p/scale,.43*(age-.5)*sin(.74*phase));
   vec3 c=get(s);
   float window=1.-smoothstep(.34,.50,max(abs(s.x),abs(s.y)));
   float luminous=smoothstep(.42,.96,max(c.r,max(c.g,c.b)));
   float band=sin(3.14159*age)*window*luminous;
   rings+=band*c*c*(.46+age*.58);
 }
 float contrast=1.+.48*drive;
 col=pow(max(col,vec3(.0)),vec3(contrast))*(1.+.18*drive);
 col+=rings*drive*(.39+.51*roll+.31*hit);
 // Directional speed streaks grow from bright fragments at the rim.
 vec3 peak=vec3(0.);
 for(int j=0;j<16;j++){
   float f=(float(j)+.5)/16.;
   vec3 c=get(q*(1.-f*(.24+drive*.48)));
   peak=max(peak,max(c-.57,0.)*(1.-.5*f));
 }
 col+=peak*vec3(.85,1.15,1.4)*smoothstep(.12,.68,r)*e*(.95+.55*hit);
 col*=mix(1.,(.65+.30*drive+.20*hit)*(.34+.66*gate),w);
 col=mix(col,1.-exp(-1.35*col),drive*.84);
 outcol=outputColor(col);
}
"""


class BuildUpPass:
    def __init__(self, ctx):
        self.ctx = ctx
        self.program = ctx.program(vertex_shader=VERTEX, fragment_shader=FRAGMENT)
        self.vao = ctx.vertex_array(self.program, [])
        self.program["src"].value = 0
        self.params = [self.program[key] for key in
                       ("mode", "b", "charge", "pulse", "roll", "gate", "phase")]

    def draw(self, source, target, values, bgra):
        target.use()
        self.ctx.viewport = (0, 0, *target.size)
        self.ctx.disable(moderngl.BLEND)
        source.use(0)
        self.program["bgra"].value = bool(bgra)
        for uniform, value in zip(self.params, values):
            uniform.value = value
        self.vao.render(moderngl.TRIANGLE_STRIP, vertices=4)

    def close(self):
        self.vao.release()
        self.program.release()
