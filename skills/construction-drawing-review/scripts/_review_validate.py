"""Dynamic provenance, coverage and delivery checks, independent of engineering verdicts."""
from pathlib import Path
from collections import Counter
import csv
import json
import math
import time
from _review_common import (SCHEMA_VERSION, STATUSES, ReviewError, read_json,
    write_json, load_manifest, source_map, page_map, sha256_file, fingerprint, resolve_path, utc_now, protect_output, manifest_inputs)


def validate_review(review_path, report_manifest_path=None, qa_path=None, output=None):
    started = time.perf_counter()
    review_path = Path(review_path).resolve()
    protect_output(output,[review_path,report_manifest_path,qa_path])
    review = read_json(review_path)
    errors, warnings, checks = [], [], []

    def check(code, ok, message, entity=None):
        entry = {'code': code, 'ok': bool(ok), 'message': message}
        if entity is not None: entry['entity'] = entity
        checks.append(entry)
        if not ok: errors.append(entry)
        return bool(ok)

    check('schema', review.get('schema_version') == SCHEMA_VERSION and review.get('kind') == 'review', '审核记录格式版本')
    for field in ('scope','issues','coverage','objects','inventory','evidence'):
        check('schema.'+field,isinstance(review.get(field),list),'必要列表字段存在: '+field)
    for field in ('project','source_snapshot'):
        check('schema.'+field,isinstance(review.get(field),dict),'必要对象字段存在: '+field)
    if errors:
        result={'schema_version':SCHEMA_VERSION,'kind':'validation','review_path':str(review_path),
                'data_consistent':False,'coverage_closed':False,'issues_closed':False,'visual_qa_complete':False,
                'errors':errors,'warnings':warnings,'checks':checks}
        if output:write_json(output,result)
        return result
    try:
        manifest_path = resolve_path(review['manifest_path'], review_path.parent)
        manifest = load_manifest(manifest_path)
    except (KeyError, OSError, ValueError) as exc:
        result = {'schema_version':SCHEMA_VERSION,'kind':'validation','review_path':str(review_path),
                  'data_consistent':False,'coverage_closed':False,'issues_closed':False,'visual_qa_complete':False,
                  'errors':errors + [{'code':'manifest','message':str(exc)}],'warnings':warnings,'checks':checks}
        if output: write_json(output,result)
        return result
    smap, pmap = source_map(manifest), page_map(manifest)
    protect_output(output,manifest_inputs(manifest)+[e.get('image_path') for e in review.get('evidence',[])])
    check('project', review.get('project') == manifest.get('project'), '项目身份与来源清单一致')
    for key in ('mode','scope','rules_version'):
        check('context.'+key, review.get(key) == manifest.get(key), '审核上下文与来源清单一致: '+key)
    expected_snapshot = {sid:s['sha256'] for sid,s in smap.items()}
    check('source_snapshot', review.get('source_snapshot') == expected_snapshot, '审核判断绑定本轮全部来源指纹')
    check('source_ids', len(smap) == len(manifest.get('sources',[])), '来源编号唯一')
    check('page_ids', len(pmap) == len(manifest.get('pages',[])), '来源页面无重复')
    sources_ok = True
    for sid, source in smap.items():
        for field in ('path','locked_path'):
            raw_path = source.get(field)
            if not raw_path:
                sources_ok = check('source.'+field,False,'来源路径缺失',sid) and sources_ok
                continue
            path = resolve_path(raw_path,manifest_path.parent)
            try: ok = sha256_file(path) == source.get('sha256')
            except OSError: ok = False
            sources_ok = check('source.'+field,ok,'来源文件仍与锁定指纹一致',sid) and sources_ok
        if source.get('kind') == 'pdf':
            try:
                from pypdf import PdfReader
                count = len(PdfReader(resolve_path(source['locked_path'],manifest_path.parent)).pages)
                check('source.page_count',count == source.get('page_count'),'来源PDF页数与清单一致',sid)
                listed=sorted(p.get('pdf_page') for p in manifest.get('pages',[]) if p.get('source_id')==sid and isinstance(p.get('pdf_page'),int))
                check('source.page_set',listed==list(range(1,count+1)),'清单逐页集合对应来源PDF，无缺页或额外页',sid)
            except (OSError,ValueError,TypeError) as exc:
                check('source.page_count',False,'无法读取PDF: '+str(exc),sid)

    def refs_valid(refs, entity):
        if not isinstance(refs,list):
            check('refs',False,'来源引用应为列表',entity);return
        for ref in refs:
            if not isinstance(ref,dict):
                check('ref',False,'来源引用应为对象',entity);continue
            sid=ref.get('source_id');source=smap.get(sid)
            if not check('ref.source_id',source is not None,'来源引用可定位',entity):continue
            check('ref.sha256',ref.get('source_sha256') == source.get('sha256'),'引用属于本轮来源版本',entity)
            page=ref.get('pdf_page')
            if source.get('kind') == 'pdf':
                check('ref.page',isinstance(page,int) and not isinstance(page,bool) and 1<=page<=source.get('page_count',0),'PDF引用页码有效',entity)
            else:
                check('ref.locator',page is None and bool(ref.get('locator')),'非分页资料按章节或表格定位',entity)

    entity_maps={}
    for field in ('issues','coverage','objects','evidence'):
        rows=review.get(field,[])
        if not check(field+'.list',isinstance(rows,list),field+'为记录列表'):rows=[]
        ids=[x.get('id') for x in rows if isinstance(x,dict)]
        check(field+'.ids',len(ids)==len(rows) and all(isinstance(i,str) and i.strip() for i in ids) and len(set(ids))==len(ids),'编号非空且唯一: '+field)
        entity_maps[field]={x.get('id'):x for x in rows if isinstance(x,dict)}
    imap,omap,emap=entity_maps['issues'],entity_maps['objects'],entity_maps['evidence']
    dependency_ids=set(entity_maps['issues']) | set(entity_maps['objects']) | set(entity_maps['coverage'])

    for field in ('issues','coverage','objects'):
        for row in entity_maps[field].values():
            eid=row.get('id')
            if 'depends_on' in row:
                deps=row['depends_on']
                check('dependency.references',isinstance(deps,list) and all(isinstance(d,str) and d in dependency_ids for d in deps),
                      '关联依赖使用本底稿已存在的稳定实体或问题编号',eid)
            check('status',row.get('status') in STATUSES,'保留七种技术状态',eid)
            refs_valid(row.get('source_refs',[]),eid)
            if field!='issues':
                links=row.get('issue_ids',[])
                check('issue_links',isinstance(links,list) and all(x in imap for x in links),'关联问题编号存在',eid)
            if row.get('needs_recheck'):
                warnings.append({'code':'needs_recheck','entity':eid,'message':'旧判断尚待本轮关联复核'})

    for eid,evidence in emap.items():
        comps=evidence.get('components') or [evidence]
        if not check('evidence.components',isinstance(comps,list) and bool(comps),'证据包含来源绑定',eid):continue
        if evidence.get('components'):
            check('evidence.composite_image',bool(evidence.get('image_path')) and bool(evidence.get('image_sha256')),
                  '复合证据必须提供已登记哈希的拼图，不自动补造',eid)
        for comp in comps:
            if not check('evidence.component_record',isinstance(comp,dict),'组成证据为完整来源记录',eid):continue
            refs_valid([comp],eid)
            sid=comp.get('source_id');src=smap.get(sid)
            if not src:continue
            check('evidence.provenance',comp.get('provenance_status',evidence.get('provenance_status')) == 'bound','证据来源已明确登记',eid)
            if src.get('kind')=='pdf':
                box=comp.get('crop_pt');page=pmap.get((sid,comp.get('pdf_page')))
                finite=isinstance(box,list) and len(box)==4 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in box)
                check('evidence.coordinates',finite,'证据具有明确PDF裁图坐标',eid)
                check('evidence.coordinate_system',comp.get('coordinate_system',evidence.get('coordinate_system'))=='displayed_top_left_pt','裁图使用显示后页面左上角pt坐标',eid)
                if page and finite:
                    check('evidence.bounds',0<=box[0]<box[2]<=page['width_pt']+.01 and 0<=box[1]<box[3]<=page['height_pt']+.01,'裁图范围在对应页面内',eid)
                    check('evidence.rotation',comp.get('page_rotation',evidence.get('page_rotation'))==page.get('rotation',0),'裁图旋转与源页一致',eid)
                else:
                    check('evidence.page_metadata',False,'证据对应页面元数据缺失',eid)
        if evidence.get('image_path'):
            path=resolve_path(evidence['image_path'],review_path.parent)
            try:ok=bool(evidence.get('image_sha256')) and sha256_file(path)==evidence['image_sha256']
            except OSError:ok=False
            check('evidence.image_hash',ok,'已提供的证据图片内容与登记一致',eid)

    for iid,issue in imap.items():
        if issue.get('status') in ('确认问题','疑点'):
            for field in ('title','facts','location','recommendation','closure'):
                check('issue.'+field,bool(issue.get(field)),'意见必要字段: '+field,iid)
            check('issue.sources',bool(issue.get('source_refs')),'意见有来源定位',iid)
            eids=issue.get('evidence_ids',[])
            check('issue.evidence',bool(eids) and all(e in emap for e in eids),'意见证据可定位',iid)
            def ref_key(ref):
                src=smap.get(ref.get('source_id'),{})
                return (ref.get('source_id'),ref.get('source_sha256'),ref.get('pdf_page'),ref.get('locator') if src.get('kind')!='pdf' else None)
            referenced={ref_key(r) for r in issue.get('source_refs',[])}
            for evidence_id in eids:
                if evidence_id not in emap:continue
                ev=emap[evidence_id]
                check('issue.evidence_sources',all(isinstance(r,dict) and ref_key(r) in referenced for r in (ev.get('components') or [ev])),'证据源页与本问题双方来源对应',iid)
        if issue.get('disposition')=='已关闭':
            refs=issue.get('closure_source_refs',[])
            check('issue.closure_proof',bool(refs),'已关闭意见有复核图证引用',iid)
            refs_valid(refs,iid)

    inventories=review.get('inventory',[])
    inventory_kinds=set()
    inventory_closed=True
    inventory_counts={}
    for inv in inventories:
        kind=inv.get('kind');ids=inv.get('object_ids',[]);total=inv.get('total')
        check('inventory.kind',bool(kind) and kind not in inventory_kinds,'每类清点记录唯一',str(kind))
        inventory_kinds.add(kind)
        if not check('inventory.ids',isinstance(ids,list) and len(set(ids))==len(ids),'清点物理实例不重复',str(kind)):ids=[]
        actual=[x for x,o in omap.items() if o.get('kind')==kind and o.get('selected',True)]
        check('inventory.members',set(ids)==set(actual),'独立清点清单与审核对象逐个对应',str(kind))
        check('inventory.total',total is None or (isinstance(total,int) and not isinstance(total,bool) and total>=0 and total==len(ids)),'清点总量与实例数一致；未知保留null',str(kind))
        if total is None or not inv.get('confirmed'):inventory_closed=False
        inventory_counts[kind]={'total':total,'listed':len(ids),'mapped':sum(bool(omap[i].get('mapped')) for i in ids if i in omap),'compared':sum(bool(omap[i].get('compared')) for i in ids if i in omap),'status_counts':dict(Counter(omap[i].get('status') for i in ids if i in omap))}
    for kind in {o.get('kind') for o in omap.values() if o.get('selected',True)}:
        check('inventory.present',kind in inventory_kinds,'已选对象有独立清点记录',str(kind))
        if kind not in inventory_kinds:inventory_closed=False

    objects_closed=True
    for oid,obj in omap.items():
        check('object.selection_state',(obj.get('status')!='未选择') if obj.get('selected',True) else obj.get('status')=='未选择','对象选中状态与技术状态相符',oid)
        if not obj.get('selected',True):continue
        mapped,compared=obj.get('mapped'),obj.get('compared')
        check('object.flags',isinstance(mapped,bool) and isinstance(compared,bool),'对象映射/比较标记明确',oid)
        check('object.comparison_order',not compared or mapped,'先映射再比较',oid)
        if mapped:check('object.refs',bool(obj.get('source_refs')),'映射对象有来源对应',oid)
        if compared:check('object.comparison',isinstance(obj.get('comparison'),str) and bool(obj['comparison'].strip()),'已比较对象以可读文字/算式保留比较过程，结构化读数放details',oid)
        if obj.get('status')=='已核未见异常':check('object.pass',bool(mapped and compared and obj.get('source_refs')) and not obj.get('needs_recheck'),'无异常结论有本轮完整对应',oid)
        if not (mapped and compared) or obj.get('status') in ('未完成','资料不足') or obj.get('needs_recheck'):objects_closed=False
        if obj.get('status') in ('未完成','资料不足','不适用'):check('object.reason',bool(obj.get('reason')),'对象缺口或不适用原因明确',oid)

    scope=review.get('scope',[]);covered_checks=set();coverage_closed=True
    for row in entity_maps['coverage'].values():
        eid=row['id'];selected=row.get('selected',True);status=row.get('status');total=row.get('total');checked=row.get('checked')
        check('coverage.selected',isinstance(selected,bool),'覆盖是否选中明确',eid)
        if not selected:
            check('coverage.unselected',status=='未选择','未选项不计入分母',eid)
            continue
        check('coverage.selection_state',status!='未选择','已选覆盖项不能标为未选择',eid)
        code=row.get('check_id');covered_checks.add(code)
        check('coverage.scope',code in scope,'选中覆盖项属于本次范围',eid)
        check('coverage.checked',isinstance(checked,int) and not isinstance(checked,bool) and checked>=0,'已核数为非负整数',eid)
        ok_total=total is None or (isinstance(total,int) and not isinstance(total,bool) and total>=0)
        check('coverage.total',ok_total,'总量为非负整数或未知',eid)
        if ok_total and total is not None and isinstance(checked,int):check('coverage.counts',checked<=total,'已核数不大于总量',eid)
        oids=row.get('object_ids',[])
        check('coverage.objects',isinstance(oids,list) and len(set(oids))==len(oids) and all(i in omap for i in oids),'覆盖对象引用有效',eid)
        if oids and all(i in omap for i in oids):
            selected_objects=[omap[i] for i in oids if omap[i].get('selected',True)]
            check('coverage.object_total',total is None or total==len(selected_objects),'对象覆盖总量与明细一致',eid)
            check('coverage.object_checked',checked==sum(bool(o.get('compared')) for o in selected_objects),'对象覆盖已核数与比较数一致',eid)
            if status=='已核未见异常':check('coverage.object_status',all(o.get('status')=='已核未见异常' and not o.get('needs_recheck') for o in selected_objects),'无异常汇总与对象状态一致',eid)
        if status in ('未完成','资料不足','不适用'):check('coverage.reason',bool(row.get('reason')),'覆盖缺口或不适用原因明确',eid)
        if status not in ('不适用',) and (status in ('未完成','资料不足') or total is None or checked!=total or row.get('needs_recheck')):coverage_closed=False
    if not scope or not set(scope).issubset(covered_checks):coverage_closed=False
    pending_pages=[p for p in manifest.get('pages',[]) if p.get('status')!='ready']
    if pending_pages:
        warnings.append({'code':'preparation_pending','message':'部分页面尚未准备完成','count':len(pending_pages)})
        coverage_closed=False
    if any(i.get('needs_recheck') for i in imap.values()):coverage_closed=False
    coverage_closed=coverage_closed and inventory_closed and objects_closed
    if review.get('claims_full_coverage'):
        check('claims_full_coverage',coverage_closed,'全量完成声明与真实覆盖一致')
    issues_closed=all(i.get('disposition') in ('已关闭','已撤销') and not i.get('needs_recheck') for i in imap.values())
    qa_complete=False

    if report_manifest_path:
        rp=Path(report_manifest_path).resolve();report=read_json(rp)
        protect_output(output,[a.get('path') for a in report.get('artifacts',{}).values()]+[p.get('image_path') for p in report.get('pages',[])]+[e.get('image_path') for e in report.get('evidence_index',[])])
        check('report.schema',report.get('schema_version')==SCHEMA_VERSION and report.get('kind')=='report_manifest','报告清单格式')
        check('report.review',report.get('review_sha256')==sha256_file(review_path),'报告绑定当前审核记录')
        check('report.manifest',report.get('source_manifest_sha256')==sha256_file(manifest_path),'报告绑定当前来源清单')
        artifacts=report.get('artifacts',{})
        for key in ('pdf','issues_csv','coverage_csv','objects_csv','source_manifest'):
            item=artifacts.get(key,{})
            try:ok=bool(item.get('sha256')) and sha256_file(resolve_path(item['path'],rp.parent))==item['sha256']
            except (KeyError,OSError):ok=False
            check('artifact.'+key,ok,'报告产物内容指纹一致: '+key)
        for key,field in [('issues_csv','issues'),('coverage_csv','coverage'),('objects_csv','objects')]:
            try:
                csvpath=resolve_path(artifacts[key]['path'],rp.parent)
                with csvpath.open(encoding='utf-8-sig',newline='') as stream:rows=list(csv.DictReader(stream))
                canonical=[json.loads(r.get('记录JSON') or r.get('record_json') or 'null') for r in rows]
                expected=review.get(field,[])
                check('csv.content.'+field,canonical==expected,'CSV逐行完整内容与审核记录一致: '+field)
                columns={
                    'issues':[('id','问题编号'),('status','技术状态'),('disposition','整改复核进度'),('title','问题标题'),('facts','事实'),('location','位置'),('recommendation','修改建议'),('closure','关闭条件')],
                    'coverage':[('id','记录编号'),('check_id','检查编号'),('status','技术状态'),('total','清点总量'),('checked','已核数量'),('reason','原因')],
                    'objects':[('id','对象编号'),('kind','类别'),('label','名称'),('floor','楼层'),('facade','立面'),('mapped','已映射'),('compared','已比较'),('status','技术状态'),('comparison','比较依据'),('reason','原因')]}[field]
                def csv_value(v):
                    if v is None:return '未提供'
                    if isinstance(v,(dict,list)):return json.dumps(v,ensure_ascii=False,sort_keys=True)
                    return str(v)
                visible_ok=len(rows)==len(expected) and all(all(row.get(label)==csv_value(original.get(key)) for key,label in columns) for row,original in zip(rows,expected))
                check('csv.visible.'+field,visible_ok,'CSV可见列内容与完整记录一致: '+field)
            except (KeyError,OSError,ValueError,TypeError) as exc:
                check('csv.content.'+field,False,'无法核对CSV: '+str(exc))
        try:
            from pypdf import PdfReader
            pdfpath=resolve_path(report.get('pdf_path') or artifacts['pdf']['path'],rp.parent)
            pdfhash=sha256_file(pdfpath)
            count=len(PdfReader(pdfpath).pages)
            check('report.pdf_sha256',report.get('pdf_sha256')==pdfhash,'最终PDF版本一致')
        except (KeyError,OSError,ValueError) as exc:
            count=0;pdfhash=None;check('report.pdf',False,'无法读取报告PDF: '+str(exc))
        pages=report.get('pages',[])
        evidence_index=report.get('evidence_index',[])
        report_evidence={r.get('id'):r for r in evidence_index}
        check('report.evidence_set',len(report_evidence)==len(evidence_index) and set(report_evidence)==set(emap),'报告证据清单与底稿证据逐个对应')
        immutable_evidence_fields=('source_id','source_sha256','pdf_page','drawing_no','locator','crop_pt','page_rotation','coordinate_system','components','provenance_status')
        for eid,entry in report_evidence.items():
            original=emap.get(eid,{})
            check('report.evidence_binding',all(entry.get(k)==original.get(k) for k in immutable_evidence_fields),'报告证据保留原始来源及裁图绑定',eid)
            if entry.get('image_path'):
                try:ok=sha256_file(resolve_path(entry['image_path'],rp.parent))==entry.get('image_sha256')
                except OSError:ok=False
                check('report.evidence_image',ok,'报告证据图片与输出指纹一致',eid)
        render_parameters=report.get('render_parameters',{})
        renderer_fingerprint=fingerprint(render_parameters)
        check('report.renderer_fingerprint',report.get('renderer_fingerprint')==renderer_fingerprint,'渲染参数指纹一致')
        expected_pages=list(range(1,count+1));actual_pages=[p.get('pdf_page') for p in pages]
        check('report.page_set',count>0 and report.get('page_count')==count and actual_pages==expected_pages,'渲染清单恰好对应当前PDF全部页')
        for page in pages:
            try:ok=sha256_file(resolve_path(page['image_path'],rp.parent))==page.get('image_sha256')
            except (KeyError,OSError):ok=False
            check('report.render_hash',ok,'当前渲染图片指纹一致',page.get('pdf_page'))
            payload=page.get('context_payload',{})
            check('report.page_renderer',page.get('renderer_fingerprint')==renderer_fingerprint and payload.get('renderer')==renderer_fingerprint,'逐页绑定当前渲染器及参数',page.get('pdf_page'))
            check('report.page_context',bool(payload) and fingerprint(payload)==page.get('context_sha256'),'逐页上下文哈希可独立重算',page.get('pdf_page'))
            for key in ('project','mode','scope','rules_version'):
                check('report.page_context.'+key,payload.get(key)==review.get(key),'页面上下文与当前审核一致: '+key,page.get('pdf_page'))
            check('report.page_context.source',all(expected_snapshot.get(k)==v for k,v in payload.get('source_context',{}).items()),'页面来源上下文属于本轮指纹',page.get('pdf_page'))
            number=page.get('pdf_page')
            relevant=[i for i in imap.values() if number in report.get('issue_report_pages',{}).get(i['id'],[])]
            expected_source_context=({r['source_id']:r['source_sha256'] for i in relevant for r in i.get('source_refs',[])} if relevant else expected_snapshot)
            check('report.page_context.source_set',payload.get('source_context')==expected_source_context,'页面来源依赖与所列问题一致',number)
            context_fields=('id','source_id','source_sha256','pdf_page','drawing_no','locator','crop_pt','page_rotation','coordinate_system','image_sha256','components','provenance_status')
            expected_evidence_context=[{k:report_evidence[e].get(k) for k in context_fields} for i in relevant for e in i.get('evidence_ids',[]) if e in report_evidence]
            check('report.page_context.evidence',payload.get('evidence_context')==expected_evidence_context,'页面证据上下文与当前证据一致',number)
        # Independently render the current PDF. Mere existence/hashes of old PNGs cannot certify it.
        try:
            import pypdfium2 as pdfium
            from PIL import Image
            actual_renderer=str(getattr(getattr(pdfium,'version',None),'PYPDFIUM_INFO','unknown'))
            check('report.renderer_version',render_parameters.get('renderer')=='pypdfium2' and render_parameters.get('pdfium_version')==actual_renderer,'独立核验使用同版本渲染器')
            font_path=render_parameters.get('font_path')
            check('report.font_hash',bool(font_path) and sha256_file(font_path)==render_parameters.get('font_sha256'),'报告字体指纹仍有效')
            doc=pdfium.PdfDocument(str(pdfpath))
            try:
                for entry in pages:
                    number=entry.get('pdf_page')
                    if not isinstance(number,int) or not 1<=number<=len(doc):continue
                    page=doc[number-1];bitmap=page.render(scale=render_parameters['scale'],rotation=render_parameters.get('rotation',0))
                    current=bitmap.to_pil().convert('RGB')
                    with Image.open(resolve_path(entry['image_path'],rp.parent)) as stored:
                        stored_rgb=stored.convert('RGB')
                        ok=current.size==stored_rgb.size and current.tobytes()==stored_rgb.tobytes()
                    check('report.current_pdf_pixels',ok,'页面图像确由当前PDF及当前参数渲染',number)
                    bitmap.close();page.close()
            finally:doc.close()
        except (KeyError,OSError,ValueError,TypeError,ImportError) as exc:
            check('report.independent_render',False,'无法独立核验当前PDF页面: '+str(exc))
        qa=read_json(qa_path) if qa_path else report
        check('qa.pdf_binding',qa.get('pdf_sha256')==pdfhash,'视觉核验绑定当前PDF版本')
        entries=qa.get('visual_qa',[]);qmap={e.get('pdf_page'):e for e in entries}
        check('qa.no_duplicates',len(qmap)==len(entries),'视觉核验页码无重复')
        check('qa.no_extra_pages',set(qmap).issubset(set(expected_pages)),'视觉核验未计入旧版额外页')
        verified=[]
        for page in pages:
            entry=qmap.get(page.get('pdf_page'),{})
            if entry.get('status')=='VERIFIED':
                ok=entry.get('image_sha256')==page.get('image_sha256') and entry.get('context_sha256')==page.get('context_sha256') and bool(entry.get('reviewer')) and bool(entry.get('reviewed_at'))
                check('qa.page_binding',ok,'已验页面绑定图像、上下文与核验人',page.get('pdf_page'))
                if ok:verified.append(page['pdf_page'])
        qa_complete=verified==expected_pages and bool(expected_pages) and qa.get('pdf_sha256')==pdfhash
        for iid in imap:
            if imap[iid].get('status')=='未选择':continue
            refs=report.get('issue_report_pages',{}).get(iid,[])
            check('report.issue_index',bool(refs) and all(isinstance(p,int) and 1<=p<=count for p in refs),'问题在报告中可定位',iid)

    result={'schema_version':SCHEMA_VERSION,'kind':'validation','at':utc_now(),'review_path':str(review_path),
            'review_sha256':sha256_file(review_path),'data_consistent':not errors,
            'coverage_closed':bool(coverage_closed and not errors),'issues_closed':bool(issues_closed and not errors),
            'visual_qa_complete':qa_complete,'errors':errors,'warnings':warnings,'checks':checks,
            'summary':{'issue_status_counts':dict(Counter(i.get('status') for i in imap.values())),
                       'coverage_status_counts':dict(Counter(r.get('status') for r in entity_maps['coverage'].values() if r.get('selected',True))),
                       'inventory':inventory_counts,'selected_scope':scope,'scope_with_records':sorted(str(s) for s in covered_checks)},
            'metrics':{'checked_records':len(checks),'errors':len(errors),'warnings':len(warnings),'elapsed_seconds':round(time.perf_counter()-started,6)}}
    if output:write_json(output,result)
    return result
