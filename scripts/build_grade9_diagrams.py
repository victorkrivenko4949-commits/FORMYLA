"""Construct six daily geometry diagrams from Euclidean data. No input SVG, app or database."""
from __future__ import annotations

from cmath import rect
from math import degrees, radians, sqrt
from pathlib import Path
from xml.etree import ElementTree as ET


HERE = Path(__file__).resolve().parents[1]
TARGET = HERE / "static" / "daily_figures"
BG, INK, SOFT, AMBER, MINT = "#0f1b30", "#eef5ff", "#93c5fd", "#ffd07a", "#61e1c0"
BLUE_FILL, GREEN_FILL = "#162e50", "#133b40"


def fmt(v):
    return f"{v:.6f}".rstrip("0").rstrip(".") or "0"


def xy(z):
    return f"{fmt(z.real)},{fmt(z.imag)}"


def cross(a,b):
    return (a.conjugate()*b).imag


def meet(a,b,c,d):
    return a+(b-a)*cross(c-a,d-c)/cross(b-a,d-c)


def unit(z):
    return z/abs(z)


def foot(a,b,p):
    return a + (b-a)*((p-a)/(b-a)).real


class Scene:
    """All construction points use mathematical x,y (positive y points up)."""
    def __init__(self, no, title, zero, scale, points, width=520):
        self.no=no
        self.scale=scale
        self.p={k:zero+scale*z.conjugate() for k,z in points.items()}
        self.svg=ET.Element("svg", {
            "xmlns":"http://www.w3.org/2000/svg", "viewBox":f"0 0 {width} 360",
            "width":str(width), "height":"360", "role":"img", "aria-labelledby":"diagram-title"
        })
        self.add("title",id="diagram-title").text=title
        self.add("rect",width=width,height=360,fill=BG)

    def add(self,tag,**attrs):
        return ET.SubElement(self.svg,tag,{k.replace("_","-"):str(v) for k,v in attrs.items()})

    def fill(self,names,color=BLUE_FILL):
        self.add("polygon",points=" ".join(xy(self.p[k]) for k in names),fill=color)

    def line(self,a,b,color=INK,width=2.6,dash=False):
        attrs={"stroke_dasharray":"7 6"} if dash else {}
        p,q=self.p[a],self.p[b]
        self.add("line",id=f"segment-{a}-{b}",x1=fmt(p.real),y1=fmt(p.imag),x2=fmt(q.real),
                 y2=fmt(q.imag),stroke=color,stroke_width=width,stroke_linecap="round",**attrs)

    def stroke(self,pairs,color=INK,width=2.6,dash=False):
        for a,b in pairs.split():
            self.line(a,b,color,width,dash)

    def angle(self,v,a,b):
        p=self.p[v]
        u=unit(self.p[a]-p)*15
        w=unit(self.p[b]-p)*15
        assert abs((u.conjugate()*w).real)<1e-8
        self.add("polyline",id=f"right-{a}{v}{b}",points=" ".join(map(xy,(p+u,p+u+w,p+w))),
                 stroke=AMBER,stroke_width="2.25",stroke_linejoin="round",fill="none")

    def ticks(self,a,b,double=False):
        p,q=self.p[a],self.p[b]
        u=unit(q-p)
        for t in ((-3,3) if double else (0,)):
            c=(p+q)/2+t*u
            self.add("polyline",points=xy(c-6j*u)+" "+xy(c+6j*u),fill="none",
                     stroke=INK,stroke_width="2.2",stroke_linecap="round")

    def text(self,name,z,color=INK):
        chars={"P1":"P₁","P2":"P₂"}.get(name,name)
        key="unknown" if chars=="?" else name.replace("°","deg").replace("=","-")
        self.add("text",id="label-"+key,x=fmt(z.real),y=fmt(z.imag),fill=color,
                 font_family="Arial, Helvetica, sans-serif",font_size="21",
                 font_weight="600",text_anchor="middle",dominant_baseline="central").text=chars

    def value(self,s,a,b,delta,color=SOFT):
        self.text(s,(self.p[a]+self.p[b])/2+delta,color)

    def nodes(self,offsets,accents=()):
        for name,delta in offsets.items():
            color=AMBER if name in accents else INK
            p=self.p[name]
            self.add("circle",id="point-"+name,cx=fmt(p.real),cy=fmt(p.imag),r="3.9",fill=color)
            self.text(name,p+delta,color)

    def data(self):
        ET.indent(self.svg,space="  ")
        return ET.tostring(self.svg,encoding="utf-8")+b"\n"


def perpendicular_bases():
    # 11954. Choose a non-isosceles example, so the requested segment is not the height.
    a,d=0j,10+0j
    t=-1
    b=complex(t,sqrt((t+6)*(10-t)))
    c=b+6
    m,n=(a+d)/2,(b+c)/2
    o=meet(a,c,b,d)
    g=Scene(11954,"Трапеция с перпендикулярными диагоналями и серединами оснований",
            119+301j,31.5,dict(A=a,B=b,C=c,D=d,M=m,N=n,O=o))
    g.fill("ABCD")
    g.stroke("AB BC CD DA")
    g.stroke("AC BD",SOFT,2.1)
    g.stroke("MN",MINT,3.2)
    g.angle("O","C","D")
    for x,y in ("AM","MD","BN","NC"):
        g.ticks(x,y,x+y in ("BN","NC"))
    g.nodes(dict(A=-22+15j,B=-20-15j,C=19-16j,D=21+15j,M=26j,N=-26j,O=-40+6j),("O",))
    g.value("AD=10","A","D",-82+27j)
    g.value("BC=6","B","C",-48-27j)
    g.text("?",.74*g.p["M"]+.26*g.p["N"]+30,MINT)
    return g


def isosceles():
    # 11963. The diagonal directions are (11,11) and (11,-11).
    a,d=0j,14+0j
    b=complex((14-8)/2,(14+8)/2)
    c=b+8
    e=meet(a,d,c,c+d-b)
    o,f=meet(a,c,b,d),foot(a,d,c)
    g=Scene(11963,"Равнобедренная трапеция, высота и параллель через вершину C",
            34.5+289j,20.5,dict(A=a,B=b,C=c,D=d,E=e,F=f,O=o))
    g.fill("ABCD")
    g.stroke("AB BC CD DA")
    g.stroke("DE CE",AMBER,2.35,True)
    g.stroke("BD AC",SOFT,2.2)
    g.stroke("CF",MINT,2.35,True)
    g.angle("O","C","D")
    g.angle("F","C","D")
    g.ticks("A","B")
    g.ticks("C","D")
    g.nodes(dict(A=-4+27j,B=-11-25j,C=4-25j,D=27j,E=4+27j,F=27j,O=-39j),("E","O"))
    g.value("14","A","D",27j)
    g.value("8","B","C",-26j)
    g.value("h","C","F",-27-28j,MINT)
    return g


def convex():
    # 11964. Place A and C on opposite sides of the diameter BD.
    b,d=0j,complex(sqrt(4**2+12**2))
    def vertex(length,sign):
        x=length**2/abs(d)
        return complex(x,sign*sqrt(length**2-x*x))
    a,c=vertex(3,-1),vertex(4,1)
    # Rotate the mathematical frame to keep the longest diagonal on a gentle slope.
    rotation=unit(404+76j)
    g=Scene(11964,"Выпуклый четырёхугольник с прямыми углами A и C",
            58+201j,abs(404+76j)/abs(d),dict(A=a*rotation,B=b,C=c*rotation,D=d*rotation))
    g.fill("ABCD")
    g.stroke("AB BC CD")
    g.stroke("AD",MINT,3.1)
    g.stroke("BD",SOFT,2.15,True)
    g.angle("A","B","D")
    g.angle("C","B","D")
    g.nodes(dict(A=-3+26j,B=-26,C=-1-26j,D=25))
    g.value("3","A","B",-24+9j)
    g.value("4","B","C",-24-4j)
    g.value("12","C","D",4-25j)
    g.value("?","A","D",12+26j,MINT)
    return g


def reflections():
    # 11978. The point is deliberately off the bisector. Intersect the actual reflected chord.
    o=0j
    u,v=rect(1,radians(-15)),rect(1,radians(15))
    p=rect(10,radians(2))
    p1,p2=(2*foot(o,u,p)-p),(2*foot(o,v,p)-p)
    x,y=meet(o,u,p1,p2),meet(o,v,p1,p2)
    g=Scene(11978,"Построение кратчайшего пути с помощью двух отражений",
            68+173j,28.2,dict(O=o,P=p,P1=p1,P2=p2,X=x,Y=y,U=14*u,V=14*v))
    g.fill("PXY",GREEN_FILL)
    g.stroke("OU OV",INK,2.5)
    arc=[g.p["O"]+rect(55,radians(n)) for n in range(-15,16)]
    g.add("polyline",id="angle-mark",points=" ".join(map(xy,arc)),fill="none",
          stroke=SOFT,stroke_width="2.3")
    g.line("P1","X",AMBER,2.6,True)
    g.line("Y","P2",AMBER,2.6,True)
    g.stroke("PX XY YP",MINT,3.05)
    g.nodes(dict(O=-26,P=26,X=-27+21j,Y=-27-22j,P1=-30+2j,P2=-30-2j),("P1","P2"))
    g.text("30°",g.p["O"]+113,SOFT)
    return g


def halves():
    # 11979. Upper and lower regions have equal area by homothety about O.
    o=0j
    a,d=-5-8j,9-8j
    k=2/14
    b,c=k*a,k*d
    t=sqrt((1+k*k)/2)
    m,n=t*a,t*d
    g=Scene(11979,"Параллельное сечение трапеции на две равные по площади части",
            201.5+54j,29.5,dict(A=a,B=b,C=c,D=d,O=o,M=m,N=n))
    g.fill("MBCN")
    g.fill("AMND",GREEN_FILL)
    g.stroke("AB BC CD DA")
    g.stroke("OB OC",AMBER,2.3,True)
    g.stroke("MN",MINT,3.15)
    g.nodes(dict(A=-13+24j,B=-28-1j,C=27-5j,D=13+24j,O=-26j,M=-30-8j,N=32-11j),("O",))
    g.value("AD=14","A","D",27j)
    g.value("BC=2","B","C",4+33j)
    g.value("x","M","N",-26j,MINT)
    return g


def chords():
    # 11990. Obtain the center from perpendicular bisectors of AB and AC.
    p=0j
    a,b=-4+0j,9+0j
    u=unit(-3+4j)
    c=6*u
    k,l=(a+b)/2,(a+c)/2
    o=meet(k,k+1j*(a-b),l,l+1j*(a-c))
    d=2*foot(c,p,o)-c
    factor=142/abs(o-a)
    g=Scene(11990,"Две пересекающиеся хорды и подобные треугольники",
            210+177j-factor*o.conjugate(),factor,dict(A=a,B=b,C=c,D=d,P=p),420)
    g.add("circle",id="circumcircle",cx="210",cy="177",r="142",fill="none",
          stroke=INK,stroke_width="2.6")
    g.fill("APC")
    g.fill("DPB",GREEN_FILL)
    g.stroke("AC DB",AMBER,2.2,True)
    g.stroke("AB",SOFT,2.8)
    g.stroke("CD",MINT,3.05)
    g.nodes(dict(A=-27+5j,B=27+4j,C=-25-15j,D=29+18j,P=16-26j),("P",))
    g.value("4","A","P",26j)
    g.value("9","P","B",-26j)
    g.value("6","C","P",23-15j,MINT)
    return g


BUILDERS = {
    "f2_12491_9.svg":perpendicular_bases,
    "f2_12500_9.svg":isosceles,
    "f2_12501_9.svg":convex,
    "f2_12515_9.svg":reflections,
    "f2_12516_9.svg":halves,
    "f2_12527_9.svg":chords,
}


def write():
    TARGET.mkdir(parents=True,exist_ok=True)
    for filename,builder in BUILDERS.items():
        scene=builder()
        (TARGET/filename).write_bytes(scene.data())
        print(scene.no,filename)


if __name__=="__main__":
    write()
