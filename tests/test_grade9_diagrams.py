"""Read the actual SVG geometry. No original figures, database, web access or imaging stack required."""
from __future__ import annotations

import hashlib
import importlib.util
from itertools import combinations
import json
from math import acos, degrees, hypot, sqrt
from pathlib import Path
import re
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
META = {row["line"]:row for row in json.loads((ROOT/"docs/G9_DIAGRAMS.json").read_text(encoding="utf-8"))}
ALLOWED = {
    11954: set("ABCDMNO") | {"BC=6","AD=10","?"},
    11963: set("ABCDEFOh") | {"8","14"},
    11964: set("ABCD") | {"3","4","12","?"},
    11978: set("OPXY") | {"P₁","P₂","30°"},
    11979: set("ABCDOMNx") | {"BC=2","AD=14"},
    11990: set("ABCDP") | {"4","9","6"},
}


def read(n):
    return ET.fromstring((ROOT/META[n]["file"]).read_bytes())


def center(el):
    return complex(float(el.get("cx")),float(el.get("cy")))


def pair(el):
    return tuple(complex(float(el.get("x"+k)),float(el.get("y"+k))) for k in ("1","2"))


def path(el):
    return [complex(*map(float,xy.split(","))) for xy in el.get("points").split()]


def points(svg):
    return {el.get("id")[6:]:center(el) for el in svg.findall("{*}circle")
            if el.get("id","").startswith("point-")}


def close(a,b):
    assert abs(a-b)<2e-5, (a,b)


def dot(a,b):
    return a.real*b.real+a.imag*b.imag


def cross(a,b):
    return a.real*b.imag-a.imag*b.real


def orthogonal(u,v):
    close(dot(u,v)/(abs(u)*abs(v)),0)


def on(p,a,b):
    close(cross(b-a,p-a)/abs(b-a),0)
    assert 0<dot(p-a,b-a)<abs(b-a)**2


def area(*vertices):
    return abs(sum(cross(a,b) for a,b in zip(vertices,vertices[1:]+vertices[:1])))/2


def quad(p):
    verts = [p[k] for k in "ABCD"]
    seq = verts+verts[:2]
    turns = [cross(b-a,c-b) for a,b,c in zip(seq,seq[1:],seq[2:])]
    assert all(t>0 for t in turns) or all(t<0 for t in turns)
    return verts


def test_reproducible_svg_bytes():
    spec=importlib.util.spec_from_file_location("geometry_art",ROOT/"scripts/build_grade9_diagrams.py")
    gen=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert set(ALLOWED)==set(META)
    for n,item in META.items():
        f=ROOT/item["file"]
        builder=gen.BUILDERS[f.name]
        assert builder().no==n
        assert builder().data()==f.read_bytes()
        assert hashlib.sha256(f.read_bytes()).hexdigest()==item["generated_sha256"]
        assert item["generated_sha256"]!=item["old_svg_sha256"]


def test_labels_markers_lines_and_no_answers():
    right={11954:{"COD"},11963:{"COD","CFD"},11964:{"BAD","BCD"}}
    allowed_tags={"svg","title","rect","line","text","polyline","polygon","circle"}
    for n in META:
        svg=read(n)
        assert all(el.tag.split("}")[-1] in allowed_tags for el in svg.iter())
        assert all(not key.lower().startswith("on") and "href" not in key.lower()
                   for el in svg.iter() for key in el.attrib)
        ids=[el.get("id") for el in svg.iter() if el.get("id")]
        assert len(set(ids))==len(ids)
        labels=[el.text for el in svg.findall("{*}text")]
        assert set(labels)==ALLOWED[n] and len(labels)==len(ALLOWED[n])
        assert not re.search(r"\d",svg.find("{*}title").text)
        p=points(svg)
        for k,pos in p.items():
            label=svg.find(f".//*[@id='label-{k}']")
            assert label is not None
            where=complex(float(label.get("x")),float(label.get("y")))
            assert 18<=abs(where-pos)<=42
            assert all(abs(where-pos)<abs(where-other) for name,other in p.items() if name!=k)
        for line in svg.findall("{*}line"):
            _,a,b=line.get("id").split("-")
            u,v=pair(line)
            assert abs(u-v)>10
            if a in p:
                close(u,p[a])
            if b in p:
                close(v,p[b])
        markers={el.get("id")[6:]:el for el in svg.findall("{*}polyline")
                 if el.get("id","").startswith("right-")}
        assert set(markers)==right.get(n,set())
        for (a,o,b),el in markers.items():
            u,v,w=path(el)
            on(u,p[o],p[a])
            on(w,p[o],p[b])
            orthogonal(u-p[o],w-p[o])
            close(abs(u-p[o]),abs(w-p[o]))
            close(v,u+w-p[o])


def test_11954_perpendicular_not_isosceles():
    p=points(read(11954))
    a,b,c,d=quad(p)
    m,n,o=p["M"],p["N"],p["O"]
    unit=abs(d-a)/10
    close((c-b)/(d-a),.6)
    assert abs(abs(b-a)-abs(d-c))>unit/2
    orthogonal(c-a,d-b)
    on(o,a,c)
    on(o,b,d)
    on(o,m,n)
    close(m,(a+d)/2)
    close(n,(b+c)/2)
    close(abs(n-m)/unit,8)


def test_11963_isosceles_parallel_extension():
    p=points(read(11963))
    a,b,c,d=quad(p)
    o,f,e=p["O"],p["F"],p["E"]
    unit=abs(d-a)/14
    close((c-b)/(d-a),8/14)
    close(abs(b-a),abs(d-c))
    on(o,a,c)
    on(o,b,d)
    orthogonal(c-a,d-b)
    on(d,a,e)
    on(f,a,d)
    close(e-c,d-b)
    orthogonal(c-f,d-a)
    close(abs(c-f)/unit,11)
    close(area(a,b,c,d)/unit**2,121)


def test_11964_angles_and_lengths():
    a,b,c,d=quad(points(read(11964)))
    unit=abs(c-d)/12
    close(abs(b-a)/unit,3)
    close(abs(c-b)/unit,4)
    orthogonal(b-a,d-a)
    orthogonal(b-c,d-c)
    close(abs(d-a)**2/unit**2,151)


def test_11978_reflected_path():
    svg=read(11978)
    p=points(svg)
    o,x,y,z,p1,p2=(p[k] for k in ("O","X","Y","P","P1","P2"))
    _,u=pair(svg.find(".//*[@id='segment-O-U']"))
    _,v=pair(svg.find(".//*[@id='segment-O-V']"))
    on(x,o,u)
    on(y,o,v)
    assert cross(u-o,z-o)*cross(v-o,z-o)<0
    close(degrees(acos(dot(u-o,v-o)/(abs(u-o)*abs(v-o)))),30)
    for reflection,endpoint in ((p1,u),(p2,v)):
        on((z+reflection)/2,o,endpoint)
        orthogonal(z-reflection,endpoint-o)
    on(x,p1,y)
    on(y,x,p2)
    unit=abs(z-o)/10
    assert area(x,y,z)>unit**2
    close((abs(z-x)+abs(x-y)+abs(y-z))/unit,10)
    close(abs(p2-p1)/unit,10)
    arc=path(svg.find(".//*[@id='angle-mark']"))
    on(arc[0],o,v)
    on(arc[-1],o,u)
    for pt in arc:
        close(abs(pt-o),55)


def test_11979_equal_areas():
    p=points(read(11979))
    a,b,c,d=quad(p)
    m,n,o=p["M"],p["N"],p["O"]
    close((c-b)/(d-a),2/14)
    on(b,o,a)
    on(c,o,d)
    on(m,a,b)
    on(n,c,d)
    close(((n-m)/(d-a)).imag,0)
    close(area(m,b,c,n)/area(a,m,n,d),1)
    close(14*abs(n-m)/abs(d-a),10)


def test_11990_all_four_endpoints():
    svg=read(11990)
    p=points(svg)
    circle=svg.find(".//*[@id='circumcircle']")
    o,r=center(circle),float(circle.get("r"))
    a,b,c,d,z=(p[k] for k in "ABCDP")
    for pt in (a,b,c,d):
        close(abs(pt-o),r)
    on(z,a,b)
    on(z,c,d)
    assert abs(cross(a-z,c-z))>0.5*abs(a-z)*abs(c-z)
    unit=abs(a-z)/4
    close(abs(b-z)/unit,9)
    close(abs(c-z)/unit,6)
    close(abs(c-d)/unit,12)


def padded(box,delta):
    x0,y0,x1,y1=box
    return x0-delta,y0-delta,x1+delta,y1+delta


def intersects(box,a,b):
    # Clip segment against the enlarged label box, including both stroke ends.
    x0,y0,x1,y1=box
    t0,t1=0.,1.
    for start,delta,low,high in ((a.real,b.real-a.real,x0,x1),(a.imag,b.imag-a.imag,y0,y1)):
        if abs(delta)<1e-8:
            if not low<=start<=high:
                return False
            continue
        t_low,t_high=sorted(((low-start)/delta,(high-start)/delta))
        t0,t1=max(t0,t_low),min(t1,t_high)
        if t0>t1:
            return False
    return True


def check_bounds(n,svg,boxes):
    vw,vh=map(float,svg.get("viewBox").split()[-2:])
    assert set(boxes)=={el.get("id") for el in svg.findall("{*}text")}
    for (name,box),(name2,box2) in combinations(boxes.items(),2):
        a,b,c,d=box
        e,f,g,h=box2
        assert min(c,g)+4<max(a,e) or min(d,h)+4<max(b,f), (n,name,name2,box,box2)
    for name,box in boxes.items():
        x0,y0,x1,y1=padded(box,2)
        assert 0<x0<x1<vw and 0<y0<y1<vh,(n,name,box)
        for el in svg.findall("{*}circle"):
            pt=center(el)
            r=float(el.get("r"))
            dx=max(x0-pt.real,pt.real-x1,0)
            dy=max(y0-pt.imag,pt.imag-y1,0)
            lo=hypot(dx,dy)
            hi=max(abs(complex(x,y)-pt) for x in (x0,x1) for y in (y0,y1))
            if el.get("id")=="circumcircle":
                assert lo>r+1.3 or hi<r-1.3, (n,name,lo,hi,r)
            else:
                assert lo>r,(n,name,el.get("id"))
        for el in svg.findall("{*}line")+svg.findall("{*}polyline"):
            pts=pair(el) if el.tag.endswith("}line") else path(el)
            margin=2+float(el.get("stroke-width"))/2
            for a,b in zip(pts,pts[1:]):
                assert not intersects(padded(box,margin),a,b), (n,name,el.get("id"),box,a,b)


def test_conservative_label_bounds():
    for n in META:
        svg=read(n)
        boxes={}
        for el in svg.findall("{*}text"):
            x,y=float(el.get("x")),float(el.get("y"))
            w={"AD=10":37,"BC=6":31,"AD=14":37,"BC=2":31,"10":13,"14":13,"12":13,"30°":18,"P₁":13,"P₂":13}.get(el.text,10.5)
            if len(el.text)==1 and el.text.isdigit():
                w=7
            boxes[el.get("id")]=(x-w,y-13,x+w,y+13)
        check_bounds(n,svg,boxes)
