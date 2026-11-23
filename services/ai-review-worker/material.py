"""Turn missing or unreadable material into traceable review opinions."""
from hashlib import sha256

LABELS={"architecture":"建筑图","structure":"结构图","confirmation":"施工图确认单",
        "geotechnical":"地勘报告","calculation":"计算书","other":"其他资料"}

def responsibilities(category,scope):
    if category=="architecture":
        return ["architecture"]
    if category in ("structure","geotechnical","calculation") or scope=="structure":
        return ["structure"]
    return ["architecture","structure"]


def add_gap(gaps, file, reason, scope, pages=None):
    if not str(reason).strip():
        raise ValueError("资料意见缺少具体原因")
    disciplines=responsibilities(file["category"],scope)
    item={"fileId":file["id"],"reason":str(reason).strip()[:1000],
          "discipline":"both" if len(disciplines)==2 else disciplines[0]}
    if pages is not None:
        if not pages or any(type(p) is not int or p<1 for p in pages):
            raise ValueError("不可读页码无效")
        item["pages"]=sorted(set(pages))
    previous=gaps.get(file["id"])
    if previous:
        if previous["reason"]!=item["reason"]:
            item["reason"]=(previous["reason"]+"；"+item["reason"])[:1000]
        if not previous.get("pages") or not item.get("pages"):
            item.pop("pages",None)
        else:
            item["pages"]=sorted(set(previous["pages"])|set(item["pages"]))
    gaps[file["id"]]=item


def material_issues(job,catalog):
    scope=job.get("reviewScope","full")
    required={"structure","confirmation"}
    if scope!="structure":
        required.add("architecture")
    if job.get("external"):
        required.update(["geotechnical","calculation"])
    files={f["id"]:f for f in job["files"]}
    missing=required-{f["category"] for f in files.values()}
    impacts={"architecture":"建筑图面及建结关系缺少核对依据","structure":"结构图面及建结关系缺少核对依据",
             "confirmation":"送审图与已确认设计要求的对应关系无法核对","geotechnical":"基础设计取值缺少地勘依据",
             "calculation":"结构图实配与计算结果无法核对"}
    result=[]
    for category in LABELS:
        if category in missing:
            result.append({"id":"MAT-"+category.upper(),"title":f"本轮未提供{LABELS[category]}，{impacts[category]}。",
                           "disciplines":responsibilities(category,scope),"anchors":[],"noLocation":"本轮无对应来源文件。",
                           "materialKeys":["category:"+category]})
    for gap in catalog.get("unavailable",[]):
        file=files[gap["fileId"]]
        slot=str(file.get("slot") or file["id"])
        ident="MAT-F-"+sha256(slot.encode()).hexdigest()[:16]
        if gap.get("pages"):
            pages=gap["pages"]
            position="第 "+("、".join(map(str,pages)) if len(pages)<=8 else f"{pages[0]} 至 {pages[-1]} 页范围内共 {len(pages)}")+" 页"
        else:
            position=""
        ds=["architecture","structure"] if gap["discipline"]=="both" else [gap["discipline"]]
        result.append({"id":ident,"title":f"{file['filename']}{position}：{gap['reason']}"[:500],
                       "disciplines":ds,"anchors":[],"noLocation":"该项受影响的内容无法可靠定位。",
                       "materialKeys":["file:"+file["id"]],"attachments":[{"fileId":file["id"]}]})
    return result


def combined_issues(job, reports, materials, no_sources=False):
    baseline={i["id"]:i for i in (job.get("baseline") or {}).get("issues",[])}
    by_id={i["id"]:dict(i) for i in reports}
    if len(by_id)!=len(reports):
        raise ValueError("技术意见编号重复")
    for issue in materials:
        if issue["id"] in baseline:
            issue={**issue,"verdict":"无法核实"}
        by_id[issue["id"]]=issue
    for iid,previous in baseline.items():
        if iid not in by_id and no_sources:
            by_id[iid]={"id":iid,"title":previous["title"],"verdict":"无法核实","anchors":[],
                        "disciplines":previous.get("disciplines") or responsibilities("confirmation",job.get("reviewScope")),
                        "noLocation":"本轮没有可读图纸，无法定位原意见。"}
    return list(by_id.values())
