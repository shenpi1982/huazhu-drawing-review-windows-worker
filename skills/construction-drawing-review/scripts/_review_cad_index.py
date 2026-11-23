"""Index an unmodified native DXFOUT snapshot, preserving source handles and spaces."""
from collections import Counter
import ezdxf
from ezdxf.math import Vec3

def vector(value):
    if value is None:
        return None
    return list(value)[:3]

def record(entity):
    kind = entity.dxftype()
    data = entity.dxf
    row = {"handle": data.get("handle"), "type": kind, "layer": data.get("layer", "0")}
    if kind in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF"):
        row.update(text=entity.plain_text(), point=vector(data.insert), style=data.get("style", "Standard"))
    elif kind == "DIMENSION":
        cached=data.get("actual_measurement")
        try:
            measured=entity.get_measurement()
            if isinstance(measured,Vec3):measured=list(measured)
        except (ValueError,TypeError,NotImplementedError,ZeroDivisionError):
            measured=None
        row.update(text=data.get("text", ""), defpoint=vector(data.defpoint),
                   measurement=measured, cached_measurement=cached if cached!=-1 else None,
                   dimtype=entity.dimtype, raw_dimtype=data.dimtype, dimstyle=data.dimstyle)
        for name in ("defpoint2", "defpoint3", "defpoint4", "text_midpoint"):
            if data.hasattr(name):
                row[name] = vector(data.get(name))
    elif kind == "INSERT":
        row.update(block=data.name, point=vector(data.insert), rotation=data.get("rotation", 0),
                   scale=[data.get(k, 1) for k in ("xscale", "yscale", "zscale")],
                   attributes=[record(v) for v in entity.attribs])
    elif kind == "LINE":
        row.update(start=vector(data.start), end=vector(data.end))
    elif kind in ("CIRCLE", "ARC"):
        row.update(center=vector(data.center), radius=data.radius)
    return row

def rectangle(entity):
    kind = entity.dxftype()
    if kind == "LWPOLYLINE":
        if entity.has_arc: return None
        pts = list(entity.vertices_in_wcs())
    elif kind == "POLYLINE" and entity.is_2d_polyline:
        if any(v.dxf.get("bulge", 0) for v in entity.vertices): return None
        pts = list(entity.points_in_wcs())
    else:
        return None
    if len(pts) == 5 and pts[0].isclose(pts[-1]):
        pts.pop()
    elif not entity.is_closed:
        return None
    return pts if len(pts) == 4 else None

def find_frames(space, blocks):
    frames = []
    def visit(container, matrices=(), handles=(), parents=()):
        for ent in container:
            if ent.dxftype() == "INSERT":
                name = ent.dxf.name
                block = blocks.get(name)
                if block is not None and not block.block.dxf.flags & 12 and name not in parents and len(parents)<24:
                    visit(block,(ent.matrix44(), *matrices), (*handles, ent.dxf.handle), (*parents,name))
                continue
            pts = rectangle(ent)
            if pts is None: continue
            for m in matrices:
                pts = list(m.transform_vertices(pts))
            xs,ys = zip(*[(p.x,p.y) for p in pts])
            a,b,c,d = min(xs),min(ys),max(xs),max(ys)
            tol=max(c-a,d-b)*1e-7
            if min(c-a,d-b)<=tol:continue
            corners={(abs(x-c)<tol,abs(y-d)<tol) for x,y in zip(xs,ys)
                     if min(abs(x-a),abs(x-c))<tol and min(abs(y-b),abs(y-d))<tol}
            if len(corners)==4:
                frames.append({"handle":handles[0] if handles else ent.dxf.handle,
                               "handle_path":[*handles,ent.dxf.handle],"layer":ent.dxf.layer,
                               "window":[a,b,c,d]})
    visit(space)
    return sorted(frames,key=lambda f:-(f["window"][2]-f["window"][0])*(f["window"][3]-f["window"][1]))

def extract(snapshot):
    doc = ezdxf.readfile(snapshot)
    layouts = []
    entities = {}
    proxy = Counter()
    for space in doc.layouts:
        name=space.name
        data=space.dxf_layout.dxf
        rows=[record(e) for e in space]
        entities[name]=rows
        settings={}
        for key in ("paper_size","paper_width","paper_height","plot_rotation","plot_type",
                    "scale_numerator","scale_denominator","plot_paper_units","plot_layout_flags",
                    "plot_configuration_file","current_style_sheet","std_scale_type","std_scale_factor"):
            if data.is_supported(key):settings[key]=data.get(key)
        layouts.append({"name":name,"entity_count":len(rows),"settings":settings,
                        "rectangle_candidates":find_frames(space,doc.blocks)})
    definitions={}
    for block in doc.blocks:
        if not block.is_any_layout:
            definitions[block.name]={"origin":vector(block.block.dxf.base_point),
                                     "entities":[record(e) for e in block]}
    dependencies=[]
    for block in doc.blocks:
        if block.block.dxf.flags & 12:
            dependencies.append({"type":"xref","name":block.name,"path":block.block.dxf.get("xref_path","")})
    for e in doc.entitydb.values():
        if not e.is_alive:continue
        typ=e.dxftype()
        if typ=="ACAD_PROXY_ENTITY" or typ.startswith(("TCH_","T20_","TSD_")):
            proxy[typ]+=1
        if typ in ("IMAGEDEF","PDFDEFINITION","DWFDEFINITION","DGNDEFINITION"):
            dependencies.append({"type":typ,"path":e.dxf.get("filename","")})
    fonts=[{"style":s.dxf.name,"font":s.dxf.get("font",""),"bigfont":s.dxf.get("bigfont","")} for s in doc.styles]
    return {"layouts":layouts,"dependencies":dependencies,"custom_or_proxy":dict(proxy),"fonts":fonts}, {"layouts":entities,"blocks":definitions}
