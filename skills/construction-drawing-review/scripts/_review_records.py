"""Merge scoped reviewer records and conservatively locate revision impacts."""
from pathlib import Path
from collections import defaultdict
from copy import deepcopy
import time
from _review_common import (SCHEMA_VERSION,STATUSES,ReviewError,read_json,write_json,
    load_manifest,source_map,page_map,sha256_file,fingerprint,resolve_path,utc_now,protect_output,manifest_inputs)


def _uniq(values):
    seen=set();out=[]
    for value in values:
        key=fingerprint(value)
        if key not in seen:seen.add(key);out.append(value)
    return out


class LegacyAdapter:
    """Import three saved review shapes only against their explicit original fingerprints."""
    def __init__(self,manifest,legacy_manifest):
        if not legacy_manifest:
            raise ReviewError('旧格式底稿必须显式提供 --legacy-source-manifest，不能用当前清单认证旧判断。')
        raw=read_json(legacy_manifest)
        old_sources=raw if isinstance(raw,list) else raw.get('sources',[])
        self.manifest=manifest;self.sources=source_map(manifest);self.by_name={};self.by_hash={}
        for old in old_sources:
            digest=old.get('sha256');matches=[s for s in self.sources.values() if s.get('sha256')==digest]
            if len(matches)!=1:
                raise ReviewError('旧来源与本轮指纹不能唯一对应，须新批复审: '+str(old.get('path',old.get('name',digest))))
            src=matches[0];self.by_hash[digest]=src
            for field in ('path','locked_copy','locked_path','name','filename'):
                if old.get(field):self.by_name.setdefault(Path(old[field]).name,[]).append(src)
        self.by_name={k:{s['id']:s for s in v} for k,v in self.by_name.items()}
        self.warnings=[]

    def source(self,ref):
        explicit=ref.get('source_id')
        if explicit:
            src=self.sources.get(explicit)
            if src and src['sha256'] in self.by_hash:return src
        for key in ('source','file','filename'):
            val=ref.get(key)
            if val and Path(str(val)).suffix.lower() in ('.pdf','.docx','.dwg'):
                matches=list(self.by_name.get(Path(val).name,{}).values())
                if len(matches)==1:return matches[0]
        label=str(ref.get('page_label',''));drawing=str(ref.get('drawing',''))
        discipline='architecture' if label.startswith('A') or '建施' in drawing else ('structure' if label.startswith('S') or '结施' in drawing else None)
        matches=[s for s in self.sources.values() if s.get('discipline')==discipline and s['sha256'] in self.by_hash] if discipline else []
        if len(matches)==1:return matches[0]
        raise ReviewError('旧引用无法唯一定位来源；请补充原始文件身份: '+str(ref))

    def refs(self,refs):
        out=[]
        for ref in refs:
            if not isinstance(ref,dict):
                self.warnings.append({'code':'legacy_reference','message':'旧文字引用需主审补齐结构化页码','raw':ref});continue
            src=self.source(ref)
            pages=ref.get('pdf_page')
            pages=pages if isinstance(pages,list) else [pages]
            for page in pages:
                out.append({'source_id':src['id'],'source_sha256':src['sha256'],'pdf_page':page,
                            'drawing_no':ref.get('drawing') or ref.get('drawing_no'),
                            **({'locator':ref.get('locator','')} if src.get('kind')!='pdf' else {})})
        return _uniq(out)

    def part(self,raw,path):
        name=raw.get('project')
        if isinstance(name,dict):name=name.get('name')
        if name and name!=self.manifest['project']['name']:
            raise ReviewError('旧底稿项目名与本轮不一致，须先由主审核定别名: '+str(name))
        prefix=raw.get('agent') or Path(path).stem
        aliases={};issues=[];evidence=[];coverage=[];objects=[];inventory=[]
        def lid(old):return prefix+':'+str(old)
        for idx,item in enumerate(raw.get('issues',[]),1):
            local=item.get('id') or item.get('local_id')
            if not local:raise ReviewError('旧意见缺稳定编号，不按顺序伪造问题身份: '+str(path))
            iid=lid(local);aliases[local]=iid;eids=[];derived=[]
            for n,ev in enumerate(item.get('evidence',[]),1):
                src=self.source(ev);page=ev.get('pdf_page');eid=iid+':e'+str(n)
                box=ev.get('box_pt_top_left') or ev.get('bbox_pt_topleft') or ev.get('crop_pt')
                img=ev.get('image') or ev.get('path') or ev.get('file')
                if img and Path(str(img)).suffix.lower() not in ('.png','.jpg','.jpeg','.webp','.tif','.tiff'):img=None
                img=str(resolve_path(img,Path(path).parent)) if img else None
                p=page_map(self.manifest).get((src['id'],page))
                entry={'id':eid,'source_id':src['id'],'source_sha256':src['sha256'],'pdf_page':page,
                       'locator':ev.get('locator'),'crop_pt':box,'coordinate_system':'displayed_top_left_pt',
                       'page_rotation':p.get('rotation',0) if p else ev.get('page_rotation'),
                       'image_path':img,'image_sha256':sha256_file(img) if img and Path(img).is_file() else None,
                       'caption':ev.get('caption') or (str(ev.get('drawing') or ev.get('page_label') or '')+' PDF p'+str(page)),
                       'provenance_status':'bound' if (src.get('kind')=='pdf' and box and p) or (src.get('kind')!='pdf' and ev.get('locator')) else 'unverified',
                       'legacy_binding':{'manifest_path':str(Path(path).resolve()),'source_manifest_required':True}}
                evidence.append(entry);eids.append(eid)
                derived.append({'source_id':src['id'],'source_sha256':src['sha256'],'pdf_page':page,'drawing_no':ev.get('drawing')})
            refs=self.refs(item.get('sources',[])) if item.get('sources') else _uniq(derived)
            facts=item.get('facts',item.get('fact',''))
            if isinstance(facts,list):facts='\n'.join(str(v) for v in facts)
            if item.get('comparison'):facts+='\n'+item['comparison']
            status=item.get('status')
            if status not in STATUSES:raise ReviewError('旧意见状态无法安全转换: '+str(status))
            issues.append({'id':iid,'title':item.get('title',''),'status':status,'disposition':item.get('disposition','待复核'),
                           'facts':facts,'location':item.get('location',''),'impact':item.get('impact',''),
                           'recommendation':item.get('recommendation',item.get('suggestion','')),
                           'closure':item.get('closure',item.get('close_condition','')),'source_refs':refs,'evidence_ids':eids,
                           'legacy_id':local,'origin':prefix})
        old_coverage=raw.get('coverage',[])
        if isinstance(old_coverage,list):
            for idx,row in enumerate(old_coverage,1):
                codes=row.get('check_id') or row.get('check') or row.get('检查项编号')
                if not codes:raise ReviewError('旧覆盖记录缺检查编号')
                codes=codes if isinstance(codes,list) else str(codes).split('/')
                status=row.get('status',row.get('状态'))
                if status=='已核未见额外异常':status='已核未见异常'
                if status not in STATUSES:
                    status='未完成';self.warnings.append({'code':'legacy_coverage_status','message':'旧覆盖状态保留待主审核对','raw':row})
                refs=self.refs(row.get('source_refs',row.get('sources',[])))
                for code in codes:
                    if code not in self.manifest.get('scope',[]):continue
                    coverage.append({'id':prefix+':coverage:'+str(idx)+':'+code,'check_id':code,'selected':True,'status':status,
                                     'total':None,'checked':0,'object_ids':[],'source_refs':refs,'issue_ids':[],
                                     'reason':row.get('result') or row.get('reason') or row.get('scope') or row.get('unit') or '旧记录数量尚未结构化核定',
                                     'legacy_record':row})
        old_counts=raw.get('coverage',{}) if isinstance(raw.get('coverage'),dict) else {}
        for field,kind,code in [('openings','opening','C05'),('eaves','eave','C07')]:
            items=raw.get(field,[])
            if not items:continue
            ids=[]
            for obj in items:
                local=obj.get('instance_id') or obj.get('id')
                if not local:raise ReviewError('旧物理对象缺实例编号')
                oid=lid(local);ids.append(oid)
                refs=self.refs(obj.get('architecture_sources',[])+obj.get('structure_sources',[]))
                status=obj.get('status')
                if status not in STATUSES:raise ReviewError('旧对象状态无法安全转换: '+str(status))
                objects.append({'id':oid,'kind':kind,'label':obj.get('model') or obj.get('segment') or local,
                                'floor':obj.get('floor',''),'facade':obj.get('facade',''),'selected':True,
                                'mapped':bool(refs and obj.get('structural_member')),'compared':bool(obj.get('calculation')),
                                'status':status,'source_refs':refs,'issue_ids':obj.get('issue_ids',[]),
                                'comparison':obj.get('calculation',''),'reason':obj.get('notes',''),'details':obj,'legacy_id':local})
            count=old_counts.get('opening_total' if kind=='opening' else 'eave_total')
            inventory.append({'kind':kind,'total':count,'object_ids':ids,'confirmed':count is not None})
            for obj in objects:
                if obj['kind']!=kind:continue
                coverage.append({'id':obj['id']+':coverage','check_id':code,'selected':code in self.manifest.get('scope',[]),
                                 'status':obj['status'] if code in self.manifest.get('scope',[]) else '未选择',
                                 'total':1,'checked':int(obj['compared']),'object_ids':[obj['id']],'source_refs':obj['source_refs'],
                                 'issue_ids':obj['issue_ids'],'reason':obj['reason']})
        return {'issues':issues,'coverage':coverage,'objects':objects,'inventory':inventory,'evidence':evidence,'aliases':aliases,
                'warnings':[{'code':'legacy_import','message':'旧底稿已按显式来源清单导入；缺坐标、数量和范围仍须主审补核','path':str(path)}]}


def merge_reviews(manifest_path,part_paths,output,legacy_source_manifest=None,decisions_path=None):
    started=time.perf_counter();manifest=load_manifest(manifest_path);smap=source_map(manifest)
    protected=manifest_inputs(manifest)+list(part_paths)+[legacy_source_manifest,decisions_path]
    protect_output(output,protected)
    snapshot={sid:s['sha256'] for sid,s in smap.items()}
    result={k:deepcopy(manifest.get(k)) for k in ('project','mode','scope','rules_version')}
    result.update({'schema_version':SCHEMA_VERSION,'kind':'review','manifest_path':str(Path(manifest_path).resolve()),
                   'source_snapshot':snapshot,'issues':[],'coverage':[],'objects':[],'inventory':[],'evidence':[],
                   'warnings':[],'merged_at':utc_now(),'part_sources':[]})
    alias_candidates=defaultdict(set);adapter=None;maps={k:{} for k in ('issues','coverage','objects','evidence')}
    for name in part_paths:
        path=Path(name).resolve();part=read_json(path)
        if part.get('schema_version')==SCHEMA_VERSION and part.get('kind')=='review':
            for key in ('project','mode','scope','rules_version'):
                if part.get(key)!=result.get(key):raise ReviewError('分工记录上下文不一致: '+key+' / '+str(path))
            if part.get('source_snapshot')!=snapshot:raise ReviewError('分工记录来源指纹过期，必须复核: '+str(path))
            normalized=part
        else:
            if adapter is None:adapter=LegacyAdapter(manifest,legacy_source_manifest)
            normalized=adapter.part(part,path)
        if 'presentation' in normalized:
            if not isinstance(normalized['presentation'],dict):raise ReviewError('presentation必须为既有排版显示记录对象')
            if 'presentation' in result and fingerprint(result['presentation'])!=fingerprint(normalized['presentation']):
                raise ReviewError('分工记录既有排版配置冲突，须由主审处理')
            result['presentation']=deepcopy(normalized['presentation'])
        for local,stable in normalized.get('aliases',{}).items():alias_candidates[local].add(stable)
        for key in maps:
            for row in normalized.get(key,[]):
                rid=row.get('id')
                if not rid:raise ReviewError('记录缺稳定编号: '+key)
                if rid in maps[key] and fingerprint(maps[key][rid])!=fingerprint(row):raise ReviewError('同编号记录冲突，须主审明确处理: '+rid)
                maps[key][rid]=deepcopy(row)
        result['inventory'].extend(deepcopy(normalized.get('inventory',[])))
        result['warnings'].extend(deepcopy(normalized.get('warnings',[])))
        result['part_sources'].append({'path':str(path),'sha256':sha256_file(path)})
    if adapter:result['warnings'].extend(adapter.warnings)
    for key in maps:result[key]=list(maps[key].values())
    for key in ('coverage','objects'):
        for row in result[key]:
            row['issue_ids']=[next(iter(alias_candidates[x])) if x not in maps['issues'] and len(alias_candidates.get(x,()))==1 else x for x in row.get('issue_ids',[])]
    if decisions_path:
        decisions=read_json(decisions_path)
        for action in decisions.get('issue_merges',[]):
            if action.get('approved') is not True or not action.get('reason'):raise ReviewError('问题合并需要主审明确批准和原因')
            keep=action.get('keep_id');members=action.get('member_ids',[])
            if not isinstance(members,list) or len(set(members))!=len(members):raise ReviewError('合并成员编号重复或格式无效')
            members=[keep]+[i for i in members if i!=keep]
            if not all(i in maps['issues'] for i in members):raise ReviewError('合并编号无效或已被合并')
            rows=[maps['issues'][i] for i in members];updates=action.get('result',{})
            if len({r.get('status') for r in rows})>1 and 'status' not in updates:raise ReviewError('不同状态的问题合并须明确最终状态')
            combined=deepcopy(maps['issues'][keep]);combined.update(updates)
            combined['id']=keep;combined['source_refs']=_uniq([ref for r in rows for ref in r.get('source_refs',[])])
            combined['evidence_ids']=list(dict.fromkeys(e for r in rows for e in r.get('evidence_ids',[])))
            combined['merged_ids']=members;combined['merge_reason']=action['reason']
            for iid in members:maps['issues'].pop(iid)
            maps['issues'][keep]=combined
            for key in ('coverage','objects'):
                for row in result[key]:row['issue_ids']=list(dict.fromkeys(keep if i in members else i for i in row.get('issue_ids',[])))
        result['issues']=list(maps['issues'].values())
        result['decisions_source']={'path':str(Path(decisions_path).resolve()),'sha256':sha256_file(decisions_path)}
    # Identical titles/locations are candidates, never automatically merged verdicts.
    groups=defaultdict(list)
    for row in result['issues']:groups[(row.get('title','').strip(),row.get('location','').strip())].append(row['id'])
    result['duplicate_candidates']=[v for v in groups.values() if len(v)>1]
    protect_output(output,protected+[e.get('image_path') for e in result['evidence']])
    write_json(output,result)
    return {'review_path':str(Path(output).resolve()),'warnings':result['warnings'],
            'metrics':{'parts':len(part_paths),'issues':len(result['issues']),'objects':len(result['objects']),
                       'duplicate_candidates':len(result['duplicate_candidates']),'elapsed_seconds':round(time.perf_counter()-started,6)}}


def compare_reviews(old_review_path,new_manifest_path,output,mapping_path=None):
    started=time.perf_counter();oldpath=Path(old_review_path).resolve();old=read_json(oldpath)
    if old.get('kind')!='review' or old.get('schema_version')!=SCHEMA_VERSION:raise ReviewError('compare需要统一格式的旧审核记录')
    om=load_manifest(resolve_path(old['manifest_path'],oldpath.parent));nm=load_manifest(new_manifest_path)
    protect_output(output,[old_review_path,mapping_path]+manifest_inputs(om)+manifest_inputs(nm))
    if old.get('project',{}).get('id')!=nm.get('project',{}).get('id'):raise ReviewError('新旧批次项目身份不同')
    if old.get('source_snapshot')!={s['id']:s['sha256'] for s in om['sources']}:raise ReviewError('旧审核判断与其来源清单不一致')
    oldpages=page_map(om);newpages=page_map(nm);oldsrc=source_map(om);newsrc=source_map(nm)
    mapping=read_json(mapping_path) if mapping_path else {};matches={};used=set();pending=[]
    def verified_render(page):
        try:return page.get('status')=='ready' and sha256_file(page['render_path'])==page.get('render_sha256')
        except (KeyError,OSError):return False
    for p in mapping.get('page_mappings',[]):
        if p.get('confirmed') is not True or not p.get('reason'):raise ReviewError('人工页面映射须明确确认及原因')
        a=(p.get('old_source_id'),p.get('old_pdf_page'));b=(p.get('new_source_id'),p.get('new_pdf_page'))
        if a not in oldpages or b not in newpages or a in matches or b in used:raise ReviewError('人工页面映射不存在、重复或多对一')
        matches[a]=(b,'confirmed_mapping');used.add(b)
    for a,op in oldpages.items():
        if a in matches:continue
        os=oldsrc[a[0]];candidates=[]
        if op.get('drawing_no'):
            candidates=[b for b,np in newpages.items() if b not in used and np.get('drawing_no')==op['drawing_no'] and newsrc[b[0]].get('discipline')==os.get('discipline')]
            old_same=[x for x in oldpages.values() if x.get('drawing_no')==op['drawing_no'] and oldsrc[x['source_id']].get('discipline')==os.get('discipline')]
            if len(candidates)==1 and len(old_same)==1:
                b=candidates[0];matches[a]=(b,'confirmed_drawing_no');used.add(b);continue
        if verified_render(op):
            candidates=[b for b,np in newpages.items() if b not in used and verified_render(np) and np.get('render_sha256')==op.get('render_sha256') and np.get('width_pt')==op.get('width_pt') and np.get('height_pt')==op.get('height_pt') and np.get('rotation')==op.get('rotation') and nm.get('parameters')==om.get('parameters')]
            old_same=[x for x in oldpages.values() if x.get('render_sha256')==op.get('render_sha256')]
            if len(candidates)==1 and len(old_same)==1:
                b=candidates[0];matches[a]=(b,'unique_same_render');used.add(b);continue
        pending.append({'old_source_id':a[0],'old_pdf_page':a[1],'drawing_no':op.get('drawing_no'),'status':'待人工映射'})
    context_changed=any(old.get(k)!=nm.get(k) for k in ('mode','scope','rules_version'))
    page_results=[];affected=set()
    for a,op in oldpages.items():
        if a not in matches:affected.add(a);continue
        b,method=matches[a];np=newpages[b]
        unchanged=verified_render(op) and verified_render(np) and op.get('render_sha256')==np.get('render_sha256') and om.get('parameters')==nm.get('parameters') and op.get('width_pt')==np.get('width_pt') and op.get('height_pt')==np.get('height_pt') and op.get('rotation')==np.get('rotation')
        if not unchanged:affected.add(a)
        page_results.append({'old_source_id':a[0],'old_pdf_page':a[1],'new_source_id':b[0],'new_pdf_page':b[1],
                             'method':method,'content_unchanged':unchanged,'page_number_changed':a[1]!=b[1],
                             'old_source_sha256':oldsrc[a[0]]['sha256'],'new_source_sha256':newsrc[b[0]]['sha256']})
    nonpdf_changed=set()
    for sid,s in oldsrc.items():
        if s.get('kind')!='pdf' and (sid not in newsrc or newsrc[sid]['sha256']!=s['sha256']):nonpdf_changed.add(sid)
    object_mappings=[];seen_old=set();seen_new=set()
    valid_object_ids={o['id'] for o in old.get('objects',[])}
    for record in mapping.get('object_mappings',[]):
        if record.get('confirmed') is not True or not record.get('reason') or record.get('old_id') not in valid_object_ids or not record.get('new_id'):raise ReviewError('对象映射需有效旧对象、目标编号和人工确认原因')
        if record['old_id'] in seen_old or record['new_id'] in seen_new:raise ReviewError('对象拆并不可自动按一对一映射，须分别核定')
        seen_old.add(record['old_id']);seen_new.add(record['new_id']);object_mappings.append(deepcopy(record))
    entity_rows=[(kind,row) for kind in ('issues','objects','coverage') for row in old.get(kind,[])]
    rechecks={};changed_ids=set()
    for kind,row in entity_rows:
        reasons=[]
        if context_changed:reasons.append('审核范围或规则变化')
        for ref in row.get('source_refs',[]):
            key=(ref.get('source_id'),ref.get('pdf_page'))
            if key in affected:reasons.append('引用图页变化或映射未确认')
            if ref.get('source_id') in nonpdf_changed:reasons.append('引用非分页资料变化或移除')
        if not row.get('source_refs'):reasons.append('缺少来源依赖，不能证明不受影响')
        if reasons:
            rechecks[(kind,row['id'])]={'entity_kind':kind,'id':row['id'],'previous_status':row.get('status'),'disposition':'待复核','needs_recheck':True,'reasons':list(dict.fromkeys(reasons))}
            changed_ids.add(row['id'])
    # Propagate explicit entity references and issue/object relationships to a fixed point.
    progress=True
    while progress:
        progress=False
        for kind,row in entity_rows:
            key=(kind,row['id'])
            if key in rechecks:continue
            deps=set(row.get('depends_on',[])+row.get('issue_ids',[])+row.get('object_ids',[]))
            if deps & changed_ids:
                rechecks[key]={'entity_kind':kind,'id':row['id'],'previous_status':row.get('status'),'disposition':'待复核','needs_recheck':True,'reasons':['关联对象或问题受影响']};changed_ids.add(row['id']);progress=True
    result={'schema_version':SCHEMA_VERSION,'kind':'comparison','project':nm['project'],'at':utc_now(),
            'old_review_path':str(oldpath),'old_review_sha256':sha256_file(oldpath),'new_manifest_path':str(Path(new_manifest_path).resolve()),
            'new_manifest_sha256':sha256_file(new_manifest_path),'context_changed':context_changed,'page_mappings':page_results,
            'unmapped_old_pages':pending,'unmapped_new_pages':[{'source_id':k[0],'pdf_page':k[1]} for k in newpages if k not in used],
            'object_mappings':object_mappings,
            'pending_object_mappings':[{'old_id':o['id'],'new_id':None,'status':'待确认',
                                        'reason':'保留旧实体编号；新批次物理对象对应尚未经人工确认'}
                                       for o in old.get('objects',[]) if o['id'] not in seen_old],
            'recheck_queue':list(rechecks.values()),
            'identity_note':'旧问题及物理对象编号保留；图页映射不是实体已复核。源哈希更新后的证据仍需重绑并核验，不自动生成通过结论或关闭问题。',
            'metrics':{'mapped_pages':len(matches),'changed_or_unmapped_old_pages':len(affected),'recheck_entities':len(rechecks),'elapsed_seconds':round(time.perf_counter()-started,6)}}
    write_json(output,result)
    return result
