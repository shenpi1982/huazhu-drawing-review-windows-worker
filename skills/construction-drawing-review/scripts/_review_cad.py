"""Native DWG snapshot and per-sheet Core Console PDF publishing."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from _review_common import ReviewError

def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def save(path, value):
    tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    tmp.replace(path)

def executable(explicit):
    leads=[explicit,os.environ.get("ACCORECONSOLE"),shutil.which("accoreconsole.exe")]
    if os.name=="nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\acad.exe") as key:
                exe=Path(winreg.QueryValue(key,None).strip('"'))
                leads.append(exe.with_name("accoreconsole.exe"))
        except OSError:
            pass
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"SOFTWARE\Autodesk\AutoCAD") as base:
                versions=[winreg.EnumKey(base,i) for i in range(winreg.QueryInfoKey(base)[0])]
                for version in sorted(versions,reverse=True):
                    with winreg.OpenKey(base,version) as branch:
                        for i in range(winreg.QueryInfoKey(branch)[0]):
                            try:
                                with winreg.OpenKey(branch,winreg.EnumKey(branch,i)) as product:
                                    folder=winreg.QueryValueEx(product,"AcadLocation")[0]
                                    leads.append(Path(folder)/"accoreconsole.exe")
                            except OSError:
                                continue
        except OSError:
            pass
    if explicit:
        leads=[explicit]
    for lead in leads:
        if lead and Path(lead).is_file() and Path(lead).name.lower()=="accoreconsole.exe":
            return str(Path(lead).resolve())
    raise ReviewError("未找到 accoreconsole.exe，请用 --console 指定。")

def output_dir(path):
    folder=Path(path).resolve()
    # Existing evidence is immutable. A new/empty directory is required.
    folder.mkdir(parents=True,exist_ok=True)
    if any(folder.iterdir()):
        raise ReviewError("输出目录已有内容，改用新的批次目录。")
    return folder

def mirrored(root, source):
    source=Path(source).resolve()
    anchor=source.anchor.rstrip("\\/").replace(":","").replace("\\","_") or "root"
    return root/anchor/Path(*source.parts[1:])

def lisp_string(value):
    return json.dumps(str(value).replace("\\","/"),ensure_ascii=False)

def run_native(exe, original, root, logdir, commands, dependencies=(), fonts=()):
    logdir.mkdir(parents=True,exist_ok=True)
    # Keep the relative directory topology used by the drawing's external references.
    work=mirrored(root,original)
    work.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(original,work)
    for dep in dependencies:
        if dep.get("resolved"):
            source=Path(dep["resolved"])
            if sha(source)!=dep["sha256"]:
                raise ReviewError("参照自读取后已变化："+str(source))
            local=mirrored(root,source)
            local.parent.mkdir(parents=True,exist_ok=True)
            if local!=work and not local.exists():shutil.copyfile(source,local)
    for font in fonts:
        local=work.parent/Path(font["path"]).name
        if not local.exists():shutil.copyfile(font["path"],local)
    script=logdir/"run.scr"
    script.write_text("\n".join(['(setvar "FILEDIA" 0)','(setvar "CMDDIA" 0)',
                                  '(setvar "BACKGROUNDPLOT" 0)',*commands,"_.QUIT","_Yes",""]),encoding="utf-8-sig")
    with (logdir/"native.log").open("wb") as log:
        try:
            p=subprocess.run([exe,"/i",str(work),"/s",str(script),"/l","en-US"],cwd=work.parent,
                             stdout=log,stderr=subprocess.STDOUT,timeout=300,
                             creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except subprocess.TimeoutExpired as exc:
            raise ReviewError("Core Console 超时，见 "+str(logdir/"native.log")) from exc
    if p.returncode:
        raise ReviewError(f"Core Console 返回 {p.returncode}，见 {logdir/'native.log'}")

def refs_command(target):
    return ('(progn (setq rvfile (open '+lisp_string(target)+' "w") rvb (tblnext "BLOCK" T)) '
            '(while rvb (if (/= 0 (logand 12 (cdr (assoc 70 rvb)))) '
            '(write-line (strcat (cdr (assoc 2 rvb)) (chr 9) (if (assoc 1 rvb) (cdr (assoc 1 rvb)) "")) rvfile)) '
            '(setq rvb (tblnext "BLOCK"))) (close rvfile) (princ))')

def read_refs(path,owner,standalone=False):
    if not path.is_file():raise ReviewError("Core Console 未写出原生外参表："+str(path))
    raw=path.read_bytes()
    try: data=raw.decode("utf-8-sig")
    except UnicodeDecodeError:data=raw.decode("mbcs")
    result=[]
    for line in data.splitlines():
        name,sep,ref=line.partition("\t")
        if not sep:raise ReviewError("原生外参记录不完整："+line)
        dep={"type":"xref","owner":str(owner),"name":name,"path":ref}
        if standalone:
            raise ReviewError(f"{owner.name} 包含未绑定外参 {name} ({ref})，关联内容无法核对")
        if ref:
            path=(owner.parent/ref).resolve()
            if path.is_file():dep.update(resolved=str(path),sha256=sha(path))
        result.append(dep)
    return result

def font_files(fonts,exe,support_dirs):
    exe_dir=Path(exe).parent
    dirs=[Path(p) for p in support_dirs]+[exe_dir/"Fonts"]
    if os.environ.get("ProgramFiles"):
        dirs.append(Path(os.environ["ProgramFiles"])/"Autodesk"/exe_dir.name/"Fonts")
    names={Path(value).name for style in fonts for value in (style["font"],style["bigfont"])
           if value.lower().endswith(".shx")}
    found=[]
    for name in sorted(names):
        for folder in dirs:
            path=folder/name
            if path.is_file():
                found.append({"path":str(path),"sha256":sha(path)});break
    return found

def index_dwg(dwg, work_dir, version_id=None, console=None, support_dirs=(), standalone=False):
    from _review_cad_index import extract
    source=Path(dwg).resolve(strict=True)
    if source.suffix.lower()!=".dwg":raise ReviewError("cad-index 需要 DWG")
    exe=executable(console)
    out=output_dir(work_dir)
    initial=sha(source)
    snap=out/"native.dxf"
    with tempfile.TemporaryDirectory(prefix="review-cad-") as tmp:
        root=Path(tmp)
        native_refs=out/"xref.tsv"
        run_native(exe,source,root,out,[refs_command(native_refs),"_.DXFOUT",lisp_string(snap),"16"])
        dependencies=read_refs(native_refs,source,standalone)
        checked={source}
        for dep in dependencies:
            if not dep.get("resolved"):continue
            owner=Path(dep["resolved"])
            if owner in checked:continue
            checked.add(owner)
            sub=out/("xref-"+str(len(checked)))
            run_native(exe,owner,root,sub,[refs_command(sub/"xref.tsv")])
            dependencies.extend(read_refs(sub/"xref.tsv",owner))
        if not snap.is_file():raise ReviewError("原生 DXFOUT 未完成，见 native.log")
        index,entities=extract(snap)
        if standalone and index["custom_or_proxy"]:
            raise ReviewError(f"{source.name} 存在未解析的专业对象 {index['custom_or_proxy']}，代理图形显示不完整")
        if standalone and index["dependencies"]:
            raise ReviewError(f"{source.name} 包含依赖外部文件的底图，请绑定后重送或提交同版 PDF")
        fonts=font_files(index["fonts"],exe,support_dirs)
        if dependencies or fonts:
            final=out/"resolved"
            final.mkdir()
            final_snap=final/"native.dxf"
            run_native(exe,source,root,final,["_.DXFOUT",lisp_string(final_snap),"16"],dependencies,fonts)
            if not final_snap.is_file():raise ReviewError("恢复参照/字体后 DXFOUT 未完成")
            final_snap.replace(snap)
            index,entities=extract(snap)
    if sha(source)!=initial or not snap.is_file():raise ReviewError("源文件版本变化或原生 DXFOUT 未完成，见 native.log")
    index["dependencies"]=dependencies+[d for d in index["dependencies"] if d["type"]!="xref"]
    index["font_files"]=fonts
    for dep in index["dependencies"]:
        if dep["type"]=="xref":continue
        if not dep["path"]:continue
        loc=(source.parent/dep["path"]).resolve()
        if loc.is_file():
            dep.update(resolved=str(loc),sha256=sha(loc))
    idx=out/"index.json"
    save(out/"entities.json",entities)
    index.update(schema=1,source=str(source),source_sha256=initial,version_id=version_id,
                 native_dxf_sha256=sha(snap),entities="entities.json",console=exe)
    save(idx,index)
    return {"index":str(idx),"source_sha256":initial,"layouts":len(index["layouts"]),
            "custom_or_proxy":index["custom_or_proxy"],"dependencies":len(index["dependencies"])}

def prompt(value):
    value=str(value)
    if not value.strip() or value.lstrip().startswith("(") or any(ord(c)<32 for c in value) or '"' in value:
        raise ReviewError("非法的 CAD 提示参数："+repr(value))
    return value

def build_plot(sheet,layouts,dest):
    name=sheet["layout"]
    if name not in layouts:raise ReviewError("布局不存在："+name)
    model=name.casefold()=="model"
    paper=str(sheet["paper"])
    if any(ord(c)<32 for c in paper) or '"' in paper or paper.lstrip().startswith("("):
        raise ReviewError("非法纸型")
    orient=sheet["orientation"]
    if orient not in ("Portrait","Landscape"):raise ReviewError("orientation 取 Portrait 或 Landscape")
    scale=str(sheet["scale"])
    if not re.fullmatch(r"\d+(?:\.\d+)?=\d+(?:\.\d+)?",scale) or min(float(s) for s in scale.split("="))<=0:
        raise ReviewError("使用核实过的纸面=图形比例")
    dims=sheet["paper_mm"]
    if len(dims)!=2 or not all(math.isfinite(float(v)) and float(v)>0 for v in dims):
        raise ReviewError("paper_mm 需指定实际横纵图幅")
    style=sheet.get("style","")
    lines=["_.-PLOT","_Yes",prompt(name),"DWG To PDF.pc3",paper,"_Millimeters","_"+orient,"_No"]
    if model:
        box=sheet["window"]
        if len(box)!=4 or not all(math.isfinite(float(v)) for v in box) or box[2]<=box[0] or box[3]<=box[1]:
            raise ReviewError("模型空间需要已核实的 WCS 图框窗口")
        lines=['(setvar "CTAB" "Model")','_.UCS','_World','_.PLAN','_World',*lines]
        lines.extend(["_Window",f"{box[0]},{box[1]}",f"{box[2]},{box[3]}",scale,"_Center"])
    else:
        lines.extend(["_Layout",scale,"0,0"])
    if style:
        # May contain parentheses in a real style filename; quoted paths are not executable prompts.
        if not str(style).lower().endswith((".ctb",".stb")):raise ReviewError("无效打印样式")
        lines.extend(["_Yes",prompt(style)])
    else:
        lines.extend(["_No","."])
    lines.extend(["_Yes","_As"] if model else ["_Yes","_No","_No","_No"])
    lines.extend([lisp_string(dest),"_No","_Yes"])
    return lines

def plot_dwg(index_path,sheets_path,work_dir,console=None):
    import fitz
    idx=read(index_path)
    manifest=read(sheets_path)
    source=Path(idx["source"])
    expected=idx["source_sha256"]
    if manifest.get("source_sha256")!=expected or sha(source)!=expected:
        raise ReviewError("DWG 与图框清单版本不一致")
    missing=[d for d in idx["dependencies"] if not d.get("resolved")]
    if missing:raise ReviewError("缺少外参或底图，补齐后重新 cad-index："+str([d["path"] for d in missing][:12]))
    exe=executable(console or idx["console"])
    sheets=manifest["sheets"]
    if not sheets:raise ReviewError("图框清单为空")
    ids=[str(s["sheet_id"]).strip() for s in sheets]
    if len(set(ids))!=len(ids) or not all(ids):raise ReviewError("图号缺失或重复")
    layouts={s["name"]:s for s in idx["layouts"]}
    out=output_dir(work_dir)
    results=[]
    with tempfile.TemporaryDirectory(prefix="review-plot-") as tmp, fitz.open() as merged:
        for num,sheet in enumerate(sheets,1):
            sub=out/f"{num:03}"
            sub.mkdir()
            pdf=sub/"sheet.pdf"
            commands=build_plot(sheet,layouts,pdf)
            run_native(exe,source,Path(tmp),sub,commands,idx["dependencies"],idx.get("font_files",[]))
            if not pdf.is_file():raise ReviewError("未生成原生 PDF，见 "+str(sub/"native.log"))
            with fitz.open(pdf) as doc:
                if len(doc)!=1:raise ReviewError("预期单页："+str(pdf))
                page=doc[0]
                got=[n*25.4/72 for n in (page.rect.width,page.rect.height)]
                if any(abs(float(a)-b)>1.2 for a,b in zip(sheet["paper_mm"],got)):
                    raise ReviewError(f"{ids[num-1]} 图幅不符：{got}")
                pix=page.get_pixmap(matrix=fitz.Matrix(.75,.75),colorspace=fitz.csGRAY)
                if min(pix.samples)>248:raise ReviewError(f"{ids[num-1]} 打印为空白")
                pix.save(sub/"preview.png")
                merged.insert_pdf(doc)
            results.append({**sheet,"pdf_page":num,"pdf":str(pdf),"pdf_sha256":sha(pdf),"actual_mm":got})
        if sha(source)!=expected:raise ReviewError("打印期间源 DWG 发生变化")
        merged.save(out/"图纸.pdf")
    receipt={"source":str(source),"source_sha256":expected,"version_id":idx.get("version_id"),
             "index":str(Path(index_path).resolve()),"sheets":results,"pdf_sha256":sha(out/"图纸.pdf"),
             "dependencies":idx["dependencies"],"custom_or_proxy":idx["custom_or_proxy"],"visual_review":"pending"}
    save(out/"receipt.json",receipt)
    return {"receipt":str(out/"receipt.json"),"pdf":str(out/"图纸.pdf"),"pages":len(results)}
