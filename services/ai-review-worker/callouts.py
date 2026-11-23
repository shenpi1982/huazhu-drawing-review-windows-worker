"""Place printable review notes in the nearest usable white space of a drawing."""
from dataclasses import dataclass
from io import BytesIO
import math
import re

import fitz
import numpy as np
from fontTools import subset
from fontTools.ttLib import TTFont

RED = (.83, .12, .10)
MIN_SIZE = 6.0
PADDING = 3.0


def note_font(text):
    # Embed just the used glyphs. The same font supplies the exact layout metrics.
    face = TTFont(BytesIO(fitz.Font("cjk").buffer))
    selection = subset.Subsetter()
    selection.populate(text=text)
    selection.subset(face)
    data = BytesIO()
    face.save(data)
    return fitz.Font(fontbuffer=data.getvalue())


def wrap_note(identifier, sentence, font, columns):
    lines = []
    for paragraph in (identifier, sentence):
        line = ""
        for token in re.findall(r"[A-Za-z0-9_.-]+|.", paragraph):
            if line and font.text_length(line + token, fontsize=1) > columns:
                lines.append(line.rstrip())
                line = ""
            for ch in token:
                if line and font.text_length(line + ch, fontsize=1) > columns:
                    lines.append(line.rstrip())
                    line = ""
                if line or ch != " ":
                    line += ch
        if line:
            lines.append(line.rstrip())
    return lines


@dataclass
class Note:
    box: fitz.Rect
    size: float
    lines: list
    start: fitz.Point
    tip: fitz.Point


class Paper:
    def __init__(self, page, clouds):
        self.page = page
        self.rect = page.rect
        ratio = min(1.6, 2500 / max(self.rect.width, self.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(ratio, ratio), colorspace=fitz.csGRAY, alpha=False)
        pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        # Minimum pooling keeps fine dimension lines and scanned text visible to the layout.
        block = 3
        pixels = np.pad(pixels, ((0, -pix.height % block), (0, -pix.width % block)), constant_values=255)
        self.ink = pixels.reshape(pixels.shape[0]//block,block,pixels.shape[1]//block,block).min(axis=(1,3)) < 247
        self.cell = block / ratio
        self.occupied = self.ink.copy()
        self.annotations = np.zeros_like(self.occupied)
        self.notes = []
        self.extent = self.rect.width
        for cloud in clouds:
            self.reserve(cloud + (-3,-3,3,3))

    def reserve(self, rect):
        x,y,r,b = rect
        self.occupied[max(0,math.floor(y/self.cell)):math.ceil(b/self.cell),
                      max(0,math.floor(x/self.cell)):math.ceil(r/self.cell)] = True

    def clearance(self, width, height, cloud, summed):
        cell = self.cell
        w,h = math.ceil(width/cell),math.ceil(height/cell)
        if w+4 >= summed.shape[1] or h+4 >= summed.shape[0]:
            return []
        collisions = summed[h:,w:] - summed[h:,:-w] - summed[:-h,w:] + summed[:-h,:-w]
        ys,xs = np.nonzero(collisions[2:-2:2,2:-2:2]==0)
        if not len(xs):
            return []
        xs,ys = (2+xs*2)*cell, (2+ys*2)*cell
        cx,cy = (cloud.x0+cloud.x1)/2,(cloud.y0+cloud.y1)/2
        dx = np.maximum(0,np.maximum(cloud.x0-(xs+width),xs-cloud.x1))
        dy = np.maximum(0,np.maximum(cloud.y0-(ys+height),ys-cloud.y1))
        scores = np.hypot(dx,dy) + .06*np.hypot(xs+width/2-cx,ys+height/2-cy)
        # Include the best cell on each side, even when one side contains a much larger white patch.
        selections = []
        for mask in (xs+width<=cloud.x0,xs>=cloud.x1,ys+height<=cloud.y0,ys>=cloud.y1):
            ids = np.flatnonzero(mask)
            if len(ids):
                top = ids[np.argmin(scores[ids])]
                selections.append(fitz.Rect(xs[top],ys[top],xs[top]+width,ys[top]+height))
        return selections

    def target(self, cloud, point):
        if point is not None:
            if len(point)!=2 or not all(math.isfinite(v) for v in point):
                raise ValueError("引线落点无效")
            tip=fitz.Point(point[0]*self.rect.width,point[1]*self.rect.height)
            if not cloud.contains(tip):
                raise ValueError("引线落点须在本条云线内")
            return tip
        # Old findings contain only a cloud. Choose source ink near its centre,
        # well inside the cloud, instead of pointing to an empty corner.
        cx,cy=(cloud.x0+cloud.x1)/2,(cloud.y0+cloud.y1)/2
        for inset in (.15, .02):
            x0=max(0, math.ceil((cloud.x0+inset*cloud.width)/self.cell))
            y0=max(0, math.ceil((cloud.y0+inset*cloud.height)/self.cell))
            x1=math.floor((cloud.x1-inset*cloud.width)/self.cell)
            y1=math.floor((cloud.y1-inset*cloud.height)/self.cell)
            ys,xs=np.nonzero(self.ink[y0:y1,x0:x1])
            if len(xs):
                xs,ys=(xs+x0+.5)*self.cell,(ys+y0+.5)*self.cell
                best=np.argmin(np.hypot(xs-cx,ys-cy))
                centre=fitz.Point(xs[best],ys[best])
                radius=self.cell
                clip=fitz.Rect(centre.x-radius,centre.y-radius,centre.x+radius,centre.y+radius) & cloud
                # Refine only the chosen tile. Thin CAD lines often occupy just an edge of it.
                scale=6
                pix=self.page.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=clip,colorspace=fitz.csGRAY,alpha=False)
                if pix.width and pix.height:
                    raster=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width)
                    ry,rx=np.nonzero(raster<=min(235,int(raster.min())+12))
                    if len(rx):
                        px,py=(rx+pix.x+.5)/scale,(ry+pix.y+.5)/scale
                        j=np.argmin(np.hypot(px-centre.x,py-centre.y))
                        tip=fitz.Point(px[j],py[j])
                        if cloud.contains(tip):
                            return tip
                return centre
        return fitz.Point(cx,cy)

    def leader(self, box, tip):
        cx,cy = tip
        x = max(box.x0,min(cx,box.x1))
        y = max(box.y0,min(cy,box.y1))
        start = fitz.Point(x,y)
        length = abs(tip-start)
        samples = max(2,math.ceil(length/self.cell))
        xs = (np.linspace(x,tip.x,samples)/self.cell).astype(int)
        ys = (np.linspace(y,tip.y,samples)/self.cell).astype(int)
        inside = (xs>=0)&(xs<self.ink.shape[1])&(ys>=0)&(ys<self.ink.shape[0])
        xx,yy = xs[inside],ys[inside]
        penalty = self.cell*(self.ink[yy,xx].sum()*4+self.annotations[yy,xx].sum()*45)
        return start,tip,length+penalty

    def place(self, cloud, identifier, sentence, font, point=None):
        target = self.target(cloud,point)
        summed = np.pad(self.occupied.cumsum(0,dtype=np.int32).cumsum(1,dtype=np.int32),((1,0),(1,0)))
        formats = [wrap_note(identifier,sentence,font,n) for n in (16,24,10,36,7,18,20,13,30)]
        em_height = font.ascender-font.descender
        default = max(9,min(14,round(min(self.rect.width,self.rect.height)*.014)))
        best_score,best = math.inf,None
        for size in range(default,int(MIN_SIZE)-1,-1):
            for lines in formats:
                width = max(font.text_length(s,fontsize=size) for s in lines)+2*PADDING
                height = (em_height+(len(lines)-1)*1.35)*size+2*PADDING
                for box in self.clearance(width,height,cloud,summed):
                    start,tip,cost = self.leader(box,target)
                    score = cost + (default-size)*14 + max(0,len(lines)-4)*2
                    if score < best_score:
                        best_score,best = score,Note(box,size,lines,start,tip)
            if best_score < (default-size+1)*14:
                break
        if best is None:
            # A solid or entirely occupied sheet has no printable white pocket.
            # Add only white paper beyond the existing right edge at the original plot scale.
            size = MIN_SIZE
            columns = max(18,math.ceil(len(sentence)*size*1.6/max(12,self.rect.height-14)))
            while True:
                lines = wrap_note(identifier,sentence,font,columns)
                height = (em_height+(len(lines)-1)*1.35)*size+2*PADDING
                if height <= self.rect.height-8 or columns>=max(80,len(sentence)+len(identifier)):
                    break
                columns *= 2
            width = max(font.text_length(s,fontsize=size) for s in lines)+2*PADDING
            x = self.rect.width+5
            target_y = max(4,min((cloud.y0+cloud.y1-height)/2,self.rect.height-height-4))
            while True:
                adjacent = [n.box for n in self.notes if n.box.x1+4>x and n.box.x0-4<x+width]
                y_values = {target_y, 4, *(b.y1+5 for b in adjacent), *(b.y0-height-5 for b in adjacent)}
                for y in sorted(y_values,key=lambda value:abs(value-target_y)):
                    box = fitz.Rect(x,y,x+width,y+height)
                    if y>=4 and box.y1<=self.rect.height-4 and not any(box.intersects(b+(-4,-4,4,4)) for b in adjacent):
                        break
                else:
                    if adjacent:
                        x = max(b.x1 for b in adjacent)+5
                        continue
                    box = fitz.Rect(x,4,x+width,4+height)
                break
            start,tip,_ = self.leader(box,target)
            best = Note(box,size,lines,start,tip)
            self.extent = max(self.extent,box.x1+5)
        self.reserve(best.box)
        self.notes.append(best)
        b = best.box
        self.annotations[max(0,math.floor(b.y0/self.cell)):math.ceil(b.y1/self.cell),
                         max(0,math.floor(b.x0/self.cell)):math.ceil(b.x1/self.cell)] = True
        # Subsequent labels must clear this leader as well as this note.
        count = max(2,math.ceil(abs(best.tip-best.start)/self.cell))
        for t in np.linspace(0,1,count):
            pt=best.start+(best.tip-best.start)*float(t)
            self.reserve(fitz.Rect(pt.x-1,pt.y-1,pt.x+1,pt.y+1))
        return best


def extend_paper(page, extra):
    """Grow the displayed right edge without changing scale or any original page coordinates."""
    if extra <= .01:
        return page
    media = list(page.mediabox)
    c = page.cropbox
    crop = [c.x0, media[3]-c.y1, c.x1, media[3]-c.y0]
    index = {0:2,90:3,180:0,270:1}[page.rotation]
    doc = page.parent
    unit_type,unit_value = doc.xref_get_key(page.xref,"UserUnit")
    unit = float(unit_value) if unit_type in ("int","real") else 1
    crop[index] += (extra if index>=2 else -extra) / unit
    media[index] = (max if index>=2 else min)(media[index],crop[index])
    for key,values in (("MediaBox",media),("CropBox",crop)):
        doc.xref_set_key(page.xref,key,"["+" ".join(format(v,".8f") for v in values)+"]")
    return doc[page.number]


def paint_note(page, note, font, tr, angle):
    shape = page.new_shape()
    shape.draw_line(note.start*tr,note.tip*tr)
    shape.finish(color=RED,width=.75,closePath=False)
    direction = note.tip-note.start
    unit = direction / max(.001,abs(direction))
    back = note.tip-unit*3.8
    side = fitz.Point(-unit.y,unit.x)*1.5
    shape.draw_polyline([note.tip*tr,(back+side)*tr,(back-side)*tr,note.tip*tr])
    shape.finish(fill=RED,color=RED,width=.3)
    shape.commit()
    y = note.box.y0+PADDING+font.ascender*note.size
    for line in note.lines:
        page.insert_text(fitz.Point(note.box.x0+PADDING,y)*tr,line,fontname="HuazhuReviewNote",
                         fontsize=note.size,rotate=angle,color=RED)
        y += 1.35*note.size
