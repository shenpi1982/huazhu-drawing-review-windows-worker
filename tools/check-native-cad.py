"""Offline acceptance of the deployed Windows worker using a synthetic two-frame DWG."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

import fitz

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"services"/"ai-review-worker"))
from worker import run_job, sha

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--console",required=True,type=Path)
args=parser.parse_args()
source=root/"sample/model.dwg"
frames=json.loads((root/"sample/model-sheets.json").read_text(encoding="utf-8-sig"))
assert sha(source)==frames["source_sha256"], "合成 DWG 与两个图框版本不符"
assert any(s.get("style") for s in frames["sheets"]) and any(s.get("style","")=="" for s in frames["sheets"]), "样件图框须同时覆盖有打印样式与无打印样式"
run=Path(tempfile.mkdtemp(prefix="huazhu-cad-check-"))
print("验收目录",run,flush=True)
title="校验图号、云线与引线的打印位置。"
job={"mode":"initial","reviewScope":"structure","external":False,"projectName":"合成图框校样","files":[{"id":"sample","slot":"s1","filename":"model.dwg","category":"structure","size":source.stat().st_size,"sha256":sha(source)}]}

class OfflineStore:
    def __init__(self):
        self.actions=[]
        self.pdfs={}
    def request(self,method,params=None,path=None):
        if method=="GET" and params=={"file":"sample"}:
            return source.read_bytes()
        assert method=="PUT" and path.is_file()
        digest=sha(path)
        if params:
            assert params["drawing"]==digest
        self.pdfs[path.name]=digest
        return {"sha256":digest}
    def post(self,action,**data):
        self.actions.append(action)
        assert action in ("sheetsReady","complete")
        return {"state":"completed" if action=="complete" else "running"}

def decision(stage,folder,_guide):
    if stage=="cad-frames":
        return {"files":{"sample":frames["sheets"]}}
    if stage=="sheet-directory":
        directory=json.loads((folder/"page-inputs.json").read_text(encoding="utf8"))
        assert directory["sample"]["pages"]==2
        with fitz.open(directory["sample"]["pdf"]) as pdf:
            assert len(pdf)==2
            for n,page in enumerate(pdf,1):
                assert abs(page.rect.width*25.4/72-420)<1 and abs(page.rect.height*25.4/72-297)<1, "A3 图幅不符"
                assert "S-0"+str(n) in page.get_text(), "未印出图号"
        return {"visualChecked":True,"sheets":[{"number":"S-0"+str(n),"title":name,"discipline":"structure","sources":[{"fileId":"sample","page":n}]} for n,name in ((1,"基础平面校样"),(2,"屋面构架校样"))]}
    assert stage=="review"
    with fitz.open(folder/"drawings.pdf") as pdf:
        page=pdf[0]
        hits=page.search_for("S-01")
        assert hits, "图号 S-01 无法定位"
        hit=hits[0]
        box=(hit+(-3,-3,3,3)) & page.rect
        bounds=[box.x0/page.rect.width,box.y0/page.rect.height,box.x1/page.rect.width,box.y1/page.rect.height]
        point=[(hit.x0+hit.x1)/2/page.rect.width,(hit.y0+hit.y1)/2/page.rect.height]
    return {"coverageComplete":True,"issues":[{"id":"TEST-01","title":title,"disciplines":["structure"],"anchors":[{"page":1,"bounds":bounds,"point":point}]}]}

store=OfflineStore()
result=run_job(job,store,run,decision,str(args.console.resolve(strict=True)))
assert result=={"state":"completed"} and store.actions==["sheetsReady","complete"]
assert set(store.pdfs)=={"drawings.pdf","marked.pdf","report.pdf"}
assert sha(source)==frames["source_sha256"]
catalog=json.loads((run/"catalog.json").read_text(encoding="utf8"))
assert [s["sources"][0]["page"] for s in catalog["sheets"]]==[1,2]
final=json.loads((run/"complete.json").read_text(encoding="utf8"))
assert any(i.get("materialKeys")==["category:confirmation"] for i in final["issues"])
for name in ("marked.pdf","report.pdf"):
    with fitz.open(run/name) as pdf:
        text="".join("".join(p.get_text().split()) for p in pdf)
        assert title in text, "批注全文未读回 "+name
print("两张 A3 原页号为 1、2；可打印批注、缺项意见及意见书已从正式入口读回。")
print("可打开",run/"marked.pdf")
