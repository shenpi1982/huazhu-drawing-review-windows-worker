"""Source-bound report generation. Layout checks never assert engineering acceptance."""
from pathlib import Path
from collections import Counter
import csv
import json
import math
import os
import time

from _review_common import (SCHEMA_VERSION, TOOL_VERSION, ReviewError, read_json,
    write_json, sha256_file, fingerprint, utc_now, resolve_path, load_manifest,
    source_map, page_map)

TEMPLATE_VERSION = 'original-layout-v1'
MIN_IMAGE_PIXELS = 300
CSV_RECORD_COLUMN = '记录JSON'


def _plain(value):
    if value is None:
        return '未提供'
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _display(value):
    # The source JSON/CSV remains exact. The PDF uses a legible ASCII minus.
    return _plain(value).replace('\u2212', '-').replace('\u2011', '-').replace('\u2010', '-')


def _pdfium_version(pdfium):
    return str(getattr(getattr(pdfium, 'version', None), 'PYPDFIUM_INFO', 'unknown'))


def _valid_page(number, count):
    return isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= count


def _assert_file(path, expected, label):
    if not expected or not Path(path).is_file() or sha256_file(path) != expected:
        raise ReviewError(label + '指纹不匹配或文件缺失: ' + str(path))


def _bind_sources(review, manifest):
    sources = source_map(manifest)
    snapshot = review.get('source_snapshot', {})
    if set(snapshot) != set(sources):
        raise ReviewError('审核来源快照与当前来源清单不一致；请显式映射原批次，不能重新认证旧证据')
    for sid, source in sources.items():
        if snapshot[sid] != source.get('sha256'):
            raise ReviewError('旧审核/旧证据的来源指纹已过期: ' + sid)
        for key in ('path', 'locked_path'):
            if not source.get(key):
                raise ReviewError('来源缺少 ' + key + ': ' + sid)
            _assert_file(source[key], snapshot[sid], sid + ' ' + key)
    for entity in review.get('issues', []) + review.get('objects', []) + review.get('coverage', []):
        for ref in entity.get('source_refs', []):
            _check_ref(ref, sources, snapshot, '来源引用')
    return sources


def _check_ref(ref, sources, snapshot, label):
    sid = ref.get('source_id')
    if sid not in sources or ref.get('source_sha256') != snapshot[sid]:
        raise ReviewError(label + '来源指纹缺失或已过期: ' + str(sid))
    source = sources[sid]
    if source.get('kind') == 'pdf':
        if not _valid_page(ref.get('pdf_page'), source.get('page_count') or 0):
            raise ReviewError(label + 'PDF源页无效: ' + str(ref.get('pdf_page')))
    elif source.get('kind') == 'docx' and (ref.get('pdf_page') is not None or not ref.get('locator')):
        raise ReviewError(label + 'DOCX必须使用文本定位，不得伪造原生页码')
    return source


def _crop_bounds(crop, width, height):
    if crop is None:
        return [0.0, 0.0, float(width), float(height)]
    if (not isinstance(crop, list) or len(crop) != 4 or
            any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in crop)):
        raise ReviewError('证据裁图坐标必须为4个有限数字，单位pt，显示后页面左上为原点')
    x0, y0, x1, y1 = crop
    if not (0 <= x0 < x1 <= width + .01 and 0 <= y0 < y1 <= height + .01):
        raise ReviewError('证据裁图超出显示后源页范围: ' + str(crop))
    return list(map(float, crop))


def _evidence_index(review, manifest, output_dir, warnings):
    import pypdfium2 as pdfium
    from PIL import Image
    sources = source_map(manifest)
    pages = page_map(manifest)
    snapshot = review['source_snapshot']
    evidence_dir = output_dir / 'evidence'
    evidence_dir.mkdir(parents=True, exist_ok=True)
    result = []
    used_ids = set()
    for record in review.get('evidence', []):
        eid = record.get('id')
        if not eid or eid in used_ids:
            raise ReviewError('证据ID缺失或重复: ' + str(eid))
        used_ids.add(eid)
        components = record.get('components', [])
        if not isinstance(components, list):
            raise ReviewError('复合证据components必须为列表: ' + eid)
        # A composite image has several explicit source bindings. Do not invent
        # a primary source or regenerate a supplied montage from one component.
        source = (_check_ref(record, sources, snapshot, '证据 ' + eid)
                  if record.get('source_id') is not None or not components else None)
        if source is not None and record.get('coordinate_system') != 'displayed_top_left_pt':
            raise ReviewError('证据坐标系必须明确为displayed_top_left_pt: ' + eid)
        for component in components:
            if not isinstance(component, dict):
                raise ReviewError('复合证据组件必须为来源记录: ' + eid)
            component_source = _check_ref(component, sources, snapshot, '复合证据 ' + eid)
            if component_source.get('kind') == 'pdf':
                if component.get('coordinate_system') != 'displayed_top_left_pt':
                    raise ReviewError('复合证据组件坐标系必须明确为displayed_top_left_pt: ' + eid)
                component_page = pages.get((component['source_id'], component['pdf_page']))
                if not component_page or component_page.get('status') != 'ready':
                    raise ReviewError('复合证据源页未准备: ' + eid)
                if component.get('crop_pt') is None:
                    raise ReviewError('复合证据组件缺少裁图坐标: ' + eid)
                _crop_bounds(component['crop_pt'], component_page['width_pt'], component_page['height_pt'])
                if component.get('page_rotation') != component_page.get('rotation'):
                    raise ReviewError('复合证据旋转值不符: ' + eid)
                if component_page.get('drawing_no') and component.get('drawing_no') != component_page['drawing_no']:
                    raise ReviewError('复合证据图号与确认源页不符: ' + eid)
            else:
                if component.get('pdf_page') is not None or not component.get('locator'):
                    raise ReviewError('非分页复合证据组件必须使用真实locator，不得编造页码: ' + eid)
                warnings.append('复合证据 ' + eid + ' 包含非分页资料摘录，不能作为原生分页截图')
            component_path = component.get('component_image_path')
            component_hash = component.get('component_image_sha256')
            if component_path or component_hash:
                if not component_path or not component_hash:
                    raise ReviewError('复合证据组件图片路径和指纹必须成对登记: ' + eid)
                _assert_file(resolve_path(component_path, Path(review['_path']).parent),
                             component_hash, '复合证据组件图片 ' + eid)
        entry = dict(record)
        if record.get('provenance_status') != 'bound':
            warnings.append('证据 ' + eid + ' 的绑定状态未经确认；报告保留该状态，不授予工程结论')
        path_value = record.get('image_path')
        if components and (not path_value or not record.get('image_sha256')):
            raise ReviewError('复合证据必须提供已有image_path及image_sha256，不得自动拼图或补造: ' + eid)
        if path_value:
            image_path = resolve_path(path_value, Path(review['_path']).parent)
            _assert_file(image_path, record.get('image_sha256'), '证据图片 ' + eid)
            # Hash proves which image was supplied; it does not prove its engineering interpretation.
            if source is not None and source.get('kind') == 'pdf':
                pg = pages.get((source['id'], record.get('pdf_page')))
                if not pg or record.get('page_rotation') != pg.get('rotation'):
                    raise ReviewError('证据源页/旋转绑定不符: ' + eid)
                if pg.get('drawing_no') and record.get('drawing_no') != pg['drawing_no']:
                    raise ReviewError('证据图号与确认源页不符: ' + eid)
                _crop_bounds(record.get('crop_pt'), pg['width_pt'], pg['height_pt'])
            with Image.open(image_path) as im:
                image = im.convert('RGB')
                image.load()
            entry['generation'] = {'method': 'supplied_composite' if components else 'supplied_image',
                                   'input_image_sha256': record['image_sha256']}
            if components:
                entry['generation']['component_count'] = len(components)
                entry['generation']['native_pagination'] = all(
                    sources[component['source_id']].get('kind') == 'pdf' for component in components)
        elif source is not None and source.get('kind') == 'pdf':
            pg = pages.get((source['id'], record.get('pdf_page')))
            if not pg or pg.get('status') != 'ready':
                raise ReviewError('证据源页尚未完成准备: ' + eid)
            if pg.get('drawing_no') and record.get('drawing_no') != pg['drawing_no']:
                raise ReviewError('证据图号与确认源页不符: ' + eid)
            document = pdfium.PdfDocument(source['locked_path'])
            page = document[record['pdf_page'] - 1]
            try:
                width, height = page.get_size()
                rotation = page.get_rotation()
                if record.get('page_rotation') != rotation or pg.get('rotation') != rotation:
                    raise ReviewError('证据旋转值与PDF原件不符: ' + eid)
                if abs(pg['width_pt'] - width) > .1 or abs(pg['height_pt'] - height) > .1:
                    raise ReviewError('源页显示尺寸与来源清单不符: ' + eid)
                crop = _crop_bounds(record.get('crop_pt'), width, height)
                scale = 2.0
                bitmap = page.render(scale=scale, rotation=0)
                full_image = bitmap.to_pil().convert('RGB')
                pixel_crop = (math.floor(crop[0] * scale), math.floor(crop[1] * scale),
                              math.ceil(crop[2] * scale), math.ceil(crop[3] * scale))
                image = full_image.crop(pixel_crop)
                bitmap.close()
                entry['generation'] = {'method': 'pdfium_crop', 'scale': scale,
                    'pdfium_version': _pdfium_version(pdfium), 'crop_pt': crop,
                    'coordinate_system': 'displayed_top_left_pt', 'page_rotation': rotation}
            finally:
                page.close()
                document.close()
        elif source is not None and source.get('kind') == 'docx':
            # Text excerpts are explicitly not native page screenshots.
            entry['image_path'] = None
            entry['image_sha256'] = None
            entry['generation'] = {'method': 'docx_text_excerpt', 'native_pagination': False}
            result.append(entry)
            warnings.append('证据 ' + eid + ' 为DOCX文本摘录，非原生分页截图')
            continue
        else:
            raise ReviewError('附件证据必须提供已登记指纹的图片: ' + eid)
        if min(image.size) < MIN_IMAGE_PIXELS:
            warnings.append('证据 ' + eid + ' 图片过小 (' + str(image.size[0]) + 'x' + str(image.size[1]) + 'px)，应回源确认文字清晰度')
        image_path = evidence_dir / (fingerprint(eid)[:20] + '.png')
        image.save(image_path, format='PNG')
        entry.update(image_path=str(image_path), image_sha256=sha256_file(image_path),
                     width_px=image.width, height_px=image.height)
        result.append(entry)
    return result


def _register_font(font_path, strings, warnings):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    candidates = [Path(font_path)] if font_path else [
        Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'simhei.ttf',
        Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'simsun.ttc',
        Path('/usr/share/fonts/truetype/arphic/uming.ttc')]
    selected = next((p for p in candidates if p.is_file()), None)
    if not selected:
        raise ReviewError('缺少可验证字形的中文字体，请通过--font指定TTF或TTC字体')
    name = 'ReviewFont_' + sha256_file(selected)[:12]
    if name not in pdfmetrics.getRegisteredFontNames():
        try:
            pdfmetrics.registerFont(TTFont(name, str(selected), subfontIndex=0))
        except Exception as exc:
            raise ReviewError('中文字体注册失败: ' + str(exc)) from exc
    face = pdfmetrics.getFont(name).face
    chars = set(''.join(_display(v) for v in strings))
    missing = sorted(c for c in chars if not c.isspace() and ord(c) not in face.charToGlyph)
    if missing:
        raise ReviewError('字体缺字，停止生成以防黑方块: ' + ''.join(missing[:40]) + '；请指定覆盖该字形的字体')
    for value in strings:
        if '\ufffd' in str(value):
            warnings.append('存在Unicode替换字符，可能为上游文字提取乱码，应回看源页')
        if '\u2212' in str(value):
            warnings.append('PDF中U+2212减号已替换为ASCII -；原始底稿与CSV保持不变')
    return name, selected


def _write_csv(path, records, columns):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=[label for _, label in columns] + [CSV_RECORD_COLUMN])
        writer.writeheader()
        for record in records:
            row = {label: _plain(record.get(key)) for key, label in columns}
            row[CSV_RECORD_COLUMN] = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            writer.writerow(row)


def _coverage_stats(review):
    objects = [r for r in review.get('objects', []) if r.get('selected', True)]
    selected = [r for r in review.get('coverage', []) if r.get('selected', True)]
    return {'issues_by_status': dict(Counter(r.get('status', '未完成') for r in review.get('issues', []))),
            'objects': {'total': len(objects), 'mapped': sum(r.get('mapped') is True for r in objects),
                'compared': sum(r.get('compared') is True for r in objects),
                'by_status': dict(Counter(r.get('status', '未完成') for r in objects))},
            'coverage_by_status': dict(Counter(r.get('status', '未完成') for r in selected)),
            'inventory': review.get('inventory', [])}


def _build_pdf(path, review, manifest, evidence, font, warnings, title, known_pages=None):
    # The existing client-facing layout is retained; only the data pipeline changes.
    from _review_layout import build_pdf
    return build_pdf(path, review, manifest, evidence, font, warnings, title, known_pages)


def build_report(review_path, output_dir, font_path=None, previous_qa=None, title=None):
    """Create a review PDF/ledgers and a hash-bound, initially pending visual-QA manifest."""
    import pypdfium2 as pdfium
    started = time.perf_counter()
    review_path = Path(review_path).resolve()
    review = read_json(review_path)
    if review.get('schema_version') != SCHEMA_VERSION or review.get('kind') != 'review':
        raise ReviewError('审核底稿格式版本不兼容')
    review['_path'] = str(review_path)
    review_sha = sha256_file(review_path)
    manifest_path = resolve_path(review['manifest_path'], review_path.parent)
    manifest = load_manifest(manifest_path)
    manifest_sha = sha256_file(manifest_path)
    if (review.get('project') != manifest.get('project') or review.get('mode') != manifest.get('mode') or
            review.get('scope') != manifest.get('scope') or review.get('rules_version') != manifest.get('rules_version')):
        raise ReviewError('审核范围/项目/规则与来源清单上下文不一致')
    _bind_sources(review, manifest)
    output_dir = Path(output_dir).resolve()
    protected = {review_path, manifest_path}
    protected.update(Path(source[key]).resolve() for source in manifest.get('sources', []) for key in ('path','locked_path'))
    protected.update(resolve_path(row['image_path'],review_path.parent) for row in review.get('evidence',[]) if row.get('image_path'))
    output_names = ('review.pdf','issues.csv','coverage.csv','objects.csv','source_manifest.json','report_manifest.json')
    if any((output_dir/name).resolve() in protected for name in output_names):
        raise ReviewError('输出路径会覆盖审核底稿/来源原件/锁定清单，请使用独立报告目录')
    for item in protected:
        if item.parent in (output_dir/'evidence', output_dir/'rendered'):
            raise ReviewError('输出证据/渲染目录包含受保护输入，请使用独立报告目录')
    output_dir.mkdir(parents=True, exist_ok=True)
    warnings = [_plain(item) for item in review.get('warnings', [])]
    evidence = _evidence_index(review, manifest, output_dir, warnings)
    title = title or review.get('presentation',{}).get('summary_title') or '建筑结构施工图校审意见'
    font, font_file = _register_font(font_path,
        [json.dumps({k:v for k,v in review.items() if not k.startswith('_')}, ensure_ascii=False),
         json.dumps({k:v for k,v in manifest.items() if not k.startswith('_')},ensure_ascii=False), title,
         '项目审核模式选定范围规则版本说明本报告保留底稿中的技术状态软件处理覆盖统计图像检查与问题整改分别记录均不自动构成专业工程验收来源版本清单文件原生页数未绑定分页问题目录待编排无记录不代表工程验收完成位置事实证据影响修改建议关闭条件源图定位未提供截图资料提示逐对象明细检查原因关联对象映射比较状态正文报告页名称立面楼层继续统计由显式清点生成总量未知未映射比较和完成项均保留附件指纹不匹配缺失PDFSHA256DOCXID',
         *warnings], warnings)
    pdf_path = output_dir / 'review.pdf'
    mapping = _build_pdf(pdf_path, review, manifest, evidence, font, warnings, title)
    artifact_paths = {'pdf': pdf_path,
        'issues_csv': output_dir / 'issues.csv', 'coverage_csv': output_dir / 'coverage.csv',
        'objects_csv': output_dir / 'objects.csv', 'source_manifest': output_dir / 'source_manifest.json'}
    _write_csv(artifact_paths['issues_csv'], review.get('issues', []),
               [('id','问题编号'),('status','技术状态'),('disposition','整改复核进度'),('title','问题标题'),('facts','事实'),('location','位置'),('recommendation','修改建议'),('closure','关闭条件')])
    _write_csv(artifact_paths['coverage_csv'], review.get('coverage', []),
               [('id','记录编号'),('check_id','检查编号'),('status','技术状态'),('total','清点总量'),('checked','已核数量'),('reason','原因')])
    _write_csv(artifact_paths['objects_csv'], review.get('objects', []),
               [('id','对象编号'),('kind','类别'),('label','名称'),('floor','楼层'),('facade','立面'),('mapped','已映射'),('compared','已比较'),('status','技术状态'),('comparison','比较依据'),('reason','原因')])
    write_json(artifact_paths['source_manifest'], {k:v for k,v in manifest.items() if k != '_path'})
    render_parameters = {'renderer':'pypdfium2', 'pdfium_version': _pdfium_version(pdfium),
        'scale': 1.4, 'rotation': 0, 'format':'PNG', 'font_path':str(font_file),
        'font_sha256': sha256_file(font_file), 'template_version':TEMPLATE_VERSION}
    renderer_fingerprint = fingerprint(render_parameters)
    render_dir = output_dir / 'rendered'
    render_dir.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(pdf_path))
    pages = []
    evidence_by_id = {item['id']:item for item in evidence}
    try:
        for index in range(len(document)):
            page = document[index]
            bitmap = page.render(scale=render_parameters['scale'], rotation=0)
            path = render_dir / ('page-%04d.png' % (index + 1))
            bitmap.to_pil().save(path, format='PNG')
            bitmap.close()
            page.close()
            page_issue_ids = [identifier for identifier,numbers in mapping.items() if index + 1 in numbers]
            relevant_issues = [item for item in review.get('issues',[]) if item['id'] in page_issue_ids]
            refs = [ref for item in relevant_issues for ref in item.get('source_refs',[])]
            local_evidence = [evidence_by_id[eid] for item in relevant_issues for eid in item.get('evidence_ids',[])]
            evidence_context = [{key:item.get(key) for key in ('id','source_id','source_sha256','pdf_page','locator',
                'drawing_no','crop_pt','page_rotation','coordinate_system','image_sha256','components','provenance_status')}
                for item in local_evidence]
            source_context = ({ref['source_id']:ref['source_sha256'] for ref in refs}
                              if page_issue_ids else review['source_snapshot'])
            context_payload = {'pdf_page':index + 1, 'renderer':renderer_fingerprint,
                'source_context': source_context, 'evidence_context':evidence_context,
                'project':review.get('project'),
                'scope':review.get('scope'), 'mode':review.get('mode'), 'rules_version':review.get('rules_version')}
            context_sha = fingerprint(context_payload)
            pages.append({'pdf_page':index + 1, 'image_path':str(path),
                'image_sha256':sha256_file(path), 'context_sha256':context_sha,
                'renderer_fingerprint':renderer_fingerprint, 'context_payload':context_payload})
    finally:
        document.close()
    # Only owned, numbered render files are removable; the manifest's current set is authoritative.
    current_names = {Path(row['image_path']).name for row in pages}
    for stale in render_dir.glob('page-*.png'):
        if stale.stem[5:].isdigit() and stale.name not in current_names and stale.parent.resolve() == render_dir:
            stale.unlink()
    previous = read_json(previous_qa) if previous_qa else {}
    previous_by_page = {item.get('pdf_page'):item for item in previous.get('visual_qa', [])}
    visual_qa = []
    reused = 0
    for page in pages:
        old = previous_by_page.get(page['pdf_page'], {})
        qa = {'pdf_page':page['pdf_page'], 'image_sha256':page['image_sha256'],
            'context_sha256':page['context_sha256'], 'status':'PENDING',
            'reviewer':None, 'reviewed_at':None}
        if (old.get('status') == 'VERIFIED' and previous.get('pdf_sha256') and
                old.get('image_sha256') == page['image_sha256'] and
                old.get('context_sha256') == page['context_sha256'] and
                old.get('reviewer') and old.get('reviewed_at')):
            qa.update(status='VERIFIED', reviewer=old['reviewer'], reviewed_at=old['reviewed_at'],
                reused_from_pdf_sha256=previous['pdf_sha256'])
            reused += 1
        visual_qa.append(qa)
    # Recheck all source files and inputs after rendering to detect mid-run replacement.
    _bind_sources(review, manifest)
    _assert_file(review_path, review_sha, '审核底稿')
    _assert_file(manifest_path, manifest_sha, '来源清单')
    report_manifest = {'schema_version':SCHEMA_VERSION, 'kind':'report_manifest',
        'tool_version':TOOL_VERSION, 'generated_at':utc_now(), 'review_path':str(review_path),
        'review_sha256':review_sha, 'manifest_path':str(manifest_path),
        'source_manifest_sha256':manifest_sha, 'project':review.get('project'),
        'pdf_path':str(pdf_path), 'pdf_sha256':sha256_file(pdf_path), 'page_count':len(pages),
        'render_parameters':render_parameters, 'renderer_fingerprint':renderer_fingerprint,
        'artifacts':{key:{'path':str(value),'sha256':sha256_file(value)} for key,value in artifact_paths.items()},
        'pages':pages, 'issue_report_pages':mapping, 'evidence_index':evidence,
        'statistics':_coverage_stats(review), 'warnings':list(dict.fromkeys(warnings)),
        'visual_qa':visual_qa,
        'acceptance':{'data_consistent':'NOT_EVALUATED', 'coverage_closed':'NOT_EVALUATED',
                      'issues_closed':'NOT_EVALUATED', 'visual_qa_complete':reused == len(pages)}}
    output_manifest = output_dir / 'report_manifest.json'
    write_json(output_manifest, report_manifest)
    return {'report_manifest_path':str(output_manifest), 'pdf_path':str(pdf_path),
        'warnings':report_manifest['warnings'], 'metrics':{'issue_count':len(review.get('issues', [])),
            'object_count':len(review.get('objects', [])), 'evidence_count':len(evidence),
            'report_page_count':len(pages), 'qa_reused_pages':reused,
            'qa_pending_pages':len(pages) - reused, 'elapsed_seconds':round(time.perf_counter()-started, 6)}}
