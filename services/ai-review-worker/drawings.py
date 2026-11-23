"""Build the display PDF, immutable sheet manifest and printable redlines from the same reviewed regions."""
from contextlib import ExitStack
from hashlib import file_digest
import math
from pathlib import Path
import re
from xml.sax.saxutils import escape

import fitz
from callouts import Paper, extend_paper, note_font, paint_note
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, KeepTogether, Image


def sha(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build_set(job, documents, rows, output, unavailable=()):
    files = {f["id"]: f for f in job["files"]}
    excluded = {gap["fileId"]:set(gap["pages"]) if gap.get("pages") else None for gap in unavailable}
    source_pages = {fid:item.get("sourcePages",list(range(1,item["count"]+1))) for fid,item in documents.items()}
    expected = {(fid,n) for fid,numbers in source_pages.items() for n in numbers
                if fid not in excluded or (excluded[fid] is not None and n not in excluded[fid])}
    consumed, sheets = set(), []
    with ExitStack() as stack, fitz.open() as merged:
        opened = {fid: stack.enter_context(fitz.open(item["pdf"])) for fid, item in documents.items()}
        for row in rows:
            refs = row["sources"]
            if not refs or not str(row.get("title","")).strip() or row["discipline"] not in ("architecture","structure"):
                raise ValueError("目录行缺少图名、来源或专业")
            sources = []
            for ref in refs:
                fid, n = ref["fileId"], ref["page"]
                if type(n) is not int or (fid,n) not in expected or (fid,n) in consumed:
                    raise ValueError(f"目录漏配或重复引用 {fid}/{n}")
                consumed.add((fid,n))
                source = {"fileId":fid,"page":n,"sha256":files[fid]["sha256"]}
                printed = documents[fid].get("printed")
                if printed:
                    s = printed[source_pages[fid].index(n)]
                    source["layout"] = s["layout"]
                    if s.get("frame_handle"):
                        source["frame"] = str(s["frame_handle"])
                sources.append(source)
            sources.sort(key=lambda s: Path(files[s["fileId"]]["filename"]).suffix.lower() != ".dwg")
            if len(sources)>1 and ("comparison" not in row or not str(row["comparison"]).strip()):
                raise ValueError("同图号多来源需填写逐图对照结果或差异")
            primary = sources[0]
            page = source_pages[primary["fileId"]].index(primary["page"])
            merged.insert_pdf(opened[primary["fileId"]], from_page=page, to_page=page)
            sheet = {"number":row.get("number",""),"title":row["title"],"discipline":row["discipline"],"sources":sources}
            if len(refs)>1:
                sheet["difference"] = row["comparison"]
            sheets.append(sheet)
        if consumed != expected:
            raise ValueError(f"目录须覆盖每一张已送图纸，遗漏 {len(expected-consumed)} 页")
        if not sheets:
            return {"sheets":[],"sha256":"","unavailable":list(unavailable)}
        merged.set_toc([[1,(s["number"]+" "+s["title"]).strip(),n] for n,s in enumerate(sheets,1)])
        merged.save(output,garbage=3,deflate=True)
    return {"sheets":sheets,"sha256":sha(output),**({"unavailable":list(unavailable)} if unavailable else {})}


def rect_on_screen(page, bounds):
    if len(bounds)!=4 or not all(isinstance(v,(float,int)) and math.isfinite(v) and 0<=v<=1 for v in bounds):
        raise ValueError("云线归一化坐标无效")
    x,y,r,b = bounds
    if x>=r or y>=b:
        raise ValueError("云线圈选范围为空")
    return fitz.Rect(x*page.rect.width,y*page.rect.height,r*page.rect.width,b*page.rect.height)


def annotate_sheets(doc, page_notes):
    if not page_notes:
        return
    font = note_font("".join(iid+title for rows in page_notes.values() for _,iid,title in rows))
    for page_num, rows in page_notes.items():
        page = doc[page_num]
        clouds = [rect_on_screen(page, pin["bounds"]) for pin,_,_ in rows]
        layout = Paper(page, clouds)
        notes = [layout.place(c, iid, title, font, pin.get("point")) for c,(pin,iid,title) in zip(clouds,rows)]
        original_width = page.rect.width
        page = extend_paper(page, layout.extent-original_width)
        angle, screen, tr = page.rotation, page.rect, page.derotation_matrix
        page.set_rotation(0)
        try:
            if screen.width > original_width+.01:
                # The former CropBox can hide drawing objects inside a larger MediaBox.
                strip = fitz.Rect(original_width,0,screen.width,screen.height)
                page.draw_rect(strip*tr,color=None,fill=(1,1,1),overlay=True)
            page.insert_font(fontname="HuazhuReviewNote",fontbuffer=font.buffer)
            for (pin,_,_),cloud,note in zip(rows,clouds,notes):
                draw_cloud(page,cloud,tr)
                paint_note(page,note,font,tr,angle)
                view = ((cloud | note.box) + (-4,-4,4,4)) & screen
                pin["viewBounds"] = [view.x0/screen.width,view.y0/screen.height,view.x1/screen.width,view.y1/screen.height]
        finally:
            page.set_rotation(angle)


def draw_cloud(page, rect, tr):

    shape = page.new_shape()
    corners = [rect.tl,rect.tr,rect.br,rect.bl,rect.tl]
    unit = max(2.0,min(10.0,rect.width/7,rect.height/5))
    for start,end in zip(corners,corners[1:]):
        count = max(1,round(abs(end-start)/unit))
        delta = (end-start)/count
        outward = fitz.Point(delta.y,-delta.x)*0.32
        for i in range(count):
            p = start+delta*i
            shape.draw_bezier(p*tr,(p+delta/3+outward)*tr,(p+delta*2/3+outward)*tr,(p+delta)*tr)
    shape.finish(color=(0.83,0.12,0.10),width=max(.65,unit*.14),closePath=True)
    shape.commit()


def report_font():
    name = "ReviewChinese"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    for candidate in (Path("C:/Windows/Fonts/simfang.ttf"),Path("C:/Windows/Fonts/simhei.ttf")):
        if candidate.is_file():
            pdfmetrics.registerFont(TTFont(name,str(candidate)))
            return name
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def make_outputs(job, catalog, issues, folder):
    clean = folder/"drawings.pdf"
    has_sheets=bool(catalog["sheets"])
    if has_sheets and sha(clean)!=catalog["sha256"]:
        raise ValueError("看图 PDF 版本已经变化")
    file_names = {f["id"]:f["filename"] for f in job["files"]}
    sheets = catalog["sheets"]
    with fitz.open(clean if has_sheets else None) as clean_doc, fitz.open(clean if has_sheets else None) as marked:
        font = report_font()
        base = ParagraphStyle("body",fontName=font,fontSize=10.5,leading=17,wordWrap="CJK",alignment=TA_LEFT)
        head = ParagraphStyle("heading",parent=base,fontSize=17,leading=23,spaceAfter=7)
        note = ParagraphStyle("note",parent=base,fontSize=9,leading=14,textColor=colors.HexColor("#555555"))
        def para(value, style=base):
            return Paragraph(escape(str(value)),style)
        story = [para(job["projectName"]+" · 施工图校审意见书",head),
                 para(("复审" if job.get("baseline") else "首审")+"　共 "+str(len(issues))+" 条意见",note),Spacer(1,3*mm)]
        if any(i.get("materialKeys") for i in issues):
            story.extend([para("校审核对范围为本轮可读资料。资料缺项及受影响的检查项目见下列意见。",note),Spacer(1,2*mm)])
        if not issues:
            story.append(para("本轮已核范围内未见整改意见。"))
        ids = set()
        page_notes = {}
        for idx,issue in enumerate(issues):
            iid,title = issue["id"],issue["title"]
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",iid) or iid in ids or not title.strip() or len(title)>500:
                raise ValueError("意见编号重复或短意见无效")
            ids.add(iid)
            ds = set(issue["disciplines"])
            if not ds or not ds <= {"architecture","structure"}:
                raise ValueError(f"{iid} 处理专业无效")
            group = "建结共同" if len(ds)==2 else "建筑" if "architecture" in ds else "结构"
            story.append(KeepTogether([para(f"{iid}　{group}　"+issue.get("verdict",""),note),para(title)]))
            anchors = issue["anchors"]
            if not anchors and not issue.get("noLocation","").strip():
                raise ValueError(f"{iid} 须给出图面定位或写明无定位原因")
            for j,pin in enumerate(anchors):
                n = pin["page"]
                if type(n) is not int or not 1<=n<=len(sheets):
                    raise ValueError(f"{iid} 引用无效图纸页")
                page = clean_doc[n-1]
                rect = rect_on_screen(page,pin["bounds"])
                page_notes.setdefault(n-1,[]).append((pin,iid,title))
                # get_pixmap accepts displayed/cropped page coordinates, including its rotation.
                margin=max(6,min(rect.width,rect.height)*.12)
                clip=(rect+(-margin,-margin,margin,margin)) & page.rect
                zoom=min(3,1120/max(clip.width,clip.height))
                image_path=folder/f"evidence-{idx+1}-{j+1}.png"
                page.get_pixmap(matrix=fitz.Matrix(zoom,zoom),clip=clip,alpha=False).save(image_path)
                img=Image(str(image_path))
                img._restrictSize(165*mm,62*mm)
                img.hAlign="LEFT"
                label=" · ".join(filter(None,[sheets[n-1]["number"],sheets[n-1]["title"],f"图纸集第 {n} 页"]))
                story.append(KeepTogether([para(label,note),img]+([para(pin["caption"],note)] if pin.get("caption") else [])))
            if not anchors:
                story.append(para("无图面定位 · "+issue["noLocation"],note))
            for ref in issue.get("attachments",[]):
                story.append(para("依据 · "+file_names[ref["fileId"]]+(f" 第 {ref['page']} 页" if ref.get("page") else ""),note))
            story.append(Spacer(1,4*mm))
        SimpleDocTemplate(str(folder/"report.pdf"),pagesize=A4,rightMargin=18*mm,leftMargin=18*mm,
                          title=job["projectName"]+"施工图校审意见书").build(story)
        if has_sheets:
            annotate_sheets(marked, page_notes)
            marked.save(folder/"marked.pdf",garbage=3,deflate=True)
    result={"reportSha256":sha(folder/"report.pdf")}
    if has_sheets:
        result["markedSha256"]=sha(folder/"marked.pdf")
    return result
