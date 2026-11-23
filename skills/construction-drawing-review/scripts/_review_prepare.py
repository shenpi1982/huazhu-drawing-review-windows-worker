"""Version-locked preparation, resumable extraction and verified page caches.

This module prepares evidence inputs only. Text extraction and rendered pages
are not an engineering review or confirmation of PDF text correctness.
"""
from pathlib import Path
import hashlib
import importlib.metadata
import math
import os
import shutil
import tempfile
import time
import uuid
import re

from _review_common import (
    MODES, SCHEMA_VERSION, TOOL_VERSION, ReviewError, fingerprint, read_json,
    sha256_file, utc_now, write_json,
)


_CHECKS = tuple('C%02d' % number for number in range(1, 10))
_CACHE_FORMAT = 1


def _within(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def _atomic_copy(source, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + destination.name + '.',
                                     suffix='.tmp', dir=destination.parent)
    os.close(fd)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.',
                                     suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _save_png(image, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.',
                                     suffix='.tmp', dir=path.parent)
    os.close(fd)
    try:
        image.save(temporary, format='PNG')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _parameters(scale):
    versions = {}
    for name in ('pypdf', 'pypdfium2', 'Pillow', 'python-docx'):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = 'not-installed'
    return {'scale': scale, 'tool_version': TOOL_VERSION, 'libraries': versions,
            'pdf_text_engine': 'pypdf-with-pdfium-fallback',
            'pdf_renderer': 'pypdfium2', 'docx_text_engine': 'python-docx',
            'cache_format_version': _CACHE_FORMAT}


def _discover(input_path):
    if not input_path.exists():
        raise ReviewError('输入资料不存在: ' + str(input_path))
    if input_path.is_file():
        candidates = [input_path]
        base = input_path.parent
    elif input_path.is_dir():
        base = input_path
        candidates = sorted(input_path.rglob('*'), key=lambda item: str(item).casefold())
    else:
        raise ReviewError('输入必须是文件或资料目录')
    found = []
    for item in candidates:
        # Do not follow links/junctions out of the explicitly selected source tree.
        if item.is_symlink() or (hasattr(item, 'is_junction') and item.is_junction()):
            raise ReviewError('输入含链接或目录联接，请提供明确原件路径: ' + str(item))
        if not item.is_file():
            continue
        relative = item.relative_to(base).as_posix()
        source_id = 'SRC-' + hashlib.sha256(relative.casefold().encode('utf-8')).hexdigest()[:16]
        suffix = item.suffix.lower()
        kind = 'pdf' if suffix == '.pdf' else 'docx' if suffix == '.docx' else 'attachment'
        name = item.stem.casefold()
        architecture = any(token in name for token in ('建筑', '建施', 'architecture'))
        structure = any(token in name for token in ('结构', '结施', 'structure'))
        discipline = ('architecture' if architecture and not structure else
                      'structure' if structure and not architecture else 'attachment')
        found.append({'id': source_id, 'path': str(item.resolve()),
                      'relative_path': relative, 'sha256': sha256_file(item),
                      'size': item.stat().st_size, 'kind': kind,
                      'discipline': discipline, 'page_count': None})
    if not found:
        raise ReviewError('输入资料目录没有文件')
    if len({source['id'] for source in found}) != len(found):
        raise ReviewError('输入文件路径存在大小写或编号冲突')
    return found


def _verified_original(source):
    original = Path(source['path'])
    if (not original.is_file() or original.stat().st_size != source['size'] or
            sha256_file(original) != source['sha256']):
        raise ReviewError('原件在准备期间发生变化，请建立新批次: ' + str(original))


def _valid_files(record, text_path, image_path=None):
    try:
        if not record.get('text_sha256') or sha256_file(text_path) != record['text_sha256']:
            return False
        # Decoding failures invalidate a cached text file even if its metadata was changed.
        Path(text_path).read_text(encoding='utf-8')
        if image_path is not None:
            if not record.get('render_sha256') or sha256_file(image_path) != record['render_sha256']:
                return False
            from PIL import Image
            with Image.open(image_path) as image:
                if image.format != 'PNG':
                    return False
                if record.get('render_size_px') != list(image.size):
                    return False
                image.verify()
        return True
    except (OSError, ValueError, UnicodeError):
        return False


def _quality(text):
    bad = text.count('\ufffd') + text.count('\x00')
    controls = sum(1 for char in text if ord(char) < 32 and char not in '\n\r\t\f')
    assessment = ('empty' if not text.strip() else 'suspect' if bad or controls else
                  'searchable_unverified')
    return {'characters': len(text), 'replacement_or_null_characters': bad,
            'suspicious_controls': controls, 'assessment': assessment,
            'note': '仅提取质量提示；可搜索文字仍需与图面核对，不自动OCR或推断技术结论。'}


def _page_key(source, parameters, page):
    return fingerprint({'source_sha256': source['sha256'], 'parameters': parameters,
                        'pdf_page': page})


def _page_cache(cache_dir, key, expected):
    directory = cache_dir / 'pdf' / key
    try:
        record = read_json(directory / 'entry.json')
        if any(record.get(field) != value for field, value in expected.items()):
            return None
        if _valid_files(record, directory / 'text.txt', directory / 'render.png'):
            return record, directory
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _docx_text(path):
    from docx import Document
    from docx.text.paragraph import Paragraph
    lines = []
    for block in Document(path).iter_inner_content():
        if isinstance(block, Paragraph):
            lines.append(block.text)
        else:
            for row in block.rows:
                lines.append('\t'.join(cell.text for cell in row.cells))
    return '\n'.join(lines) + '\n'


def _prepare_docx(source, work_dir, cache_dir, parameters, metrics):
    key = fingerprint({'source_sha256': source['sha256'], 'parameters': parameters,
                       'kind': 'docx-text-not-pagination'})
    output = work_dir / 'text' / source['id'] / 'document-text.txt'
    directory = cache_dir / 'docx' / key
    existing = source.get('text_record', {})
    if existing.get('cache_key') == key and _valid_files(existing, output):
        metrics['docx_cache_hits'] += 1
    else:
        cached = None
        try:
            candidate = read_json(directory / 'entry.json')
            if (candidate.get('cache_key') == key and
                    candidate.get('source_sha256') == source['sha256'] and
                    candidate.get('parameters') == parameters and
                    _valid_files(candidate, directory / 'text.txt')):
                cached = candidate
        except (OSError, ValueError, TypeError):
            pass
        if cached is not None:
            _atomic_copy(directory / 'text.txt', output)
            existing = cached
            metrics['docx_cache_hits'] += 1
        else:
            text = _docx_text(source['locked_path'])
            _atomic_text(output, text)
            existing = {'cache_key': key, 'source_sha256': source['sha256'],
                        'parameters': parameters, 'text_sha256': sha256_file(output),
                        'text_quality': _quality(text)}
            _atomic_copy(output, directory / 'text.txt')
            write_json(directory / 'entry.json', existing)
            metrics['docx_text_extracted'] += 1
    source.update(text_path=str(output), text_record=existing,
                  text_sha256=existing['text_sha256'], page_count=None,
                  text_quality=existing.get('text_quality'),
                  pagination='not_native_paginated', preparation_status='text_saved_only')
    source.pop('error', None)


def _prepare_pdf(source, manifest, work_dir, cache_dir, parameters, metrics,
                 manifest_path, max_pages):
    import pypdfium2 as pdfium
    from pypdf import PdfReader

    document = pdfium.PdfDocument(source['locked_path'])
    try:
        page_count = len(document)
        if page_count < 1:
            raise ReviewError('PDF未包含可处理页面')
        source['page_count'] = page_count
        current = {(page['source_id'], page['pdf_page']): page for page in manifest['pages']}
        pages = []
        for index in range(page_count):
            native = document[index]
            try:
                width, height = native.get_size()
                rotation = native.get_rotation()
            finally:
                native.close()
            number = index + 1
            key = _page_key(source, parameters, number)
            output = work_dir / 'pages' / source['id']
            page = current.get((source['id'], number), {})
            if page.get('cache_key') != key:
                # A parameter/version change invalidates the derived page outputs.
                page = {'drawing_no': page.get('drawing_no')}
            page.update(source_id=source['id'], pdf_page=number,
                        width_pt=width, height_pt=height, rotation=rotation,
                        drawing_no=page.get('drawing_no'),
                        text_path=str(output / ('page-%04d.txt' % number)),
                        render_path=str(output / ('page-%04d.png' % number)),
                        cache_key=key)
            page.setdefault('render_sha256', None)
            page.setdefault('status', 'pending')
            pages.append(page)
        manifest['pages'] = [page for page in manifest['pages']
                             if page['source_id'] != source['id']] + pages
        write_json(manifest_path, manifest)
        reader = None
        reader_error = None
        for page in pages:
            if (page.get('status') == 'ready' and
                    _valid_files(page, page['text_path'], page['render_path'])):
                metrics['cache_hits'] += 1
                metrics['local_page_hits'] += 1
                continue
            page.update(status='pending')
            page.pop('error', None)
            if max_pages is not None and metrics['pages_processed'] >= max_pages:
                metrics['interrupted'] = True
                continue
            number = page['pdf_page']
            expected = {'source_sha256': source['sha256'], 'cache_key': page['cache_key'],
                        'parameters': parameters, 'pdf_page': number,
                        'width_pt': page['width_pt'], 'height_pt': page['height_pt'],
                        'rotation': page['rotation']}
            cached = _page_cache(cache_dir, page['cache_key'], expected)
            try:
                if cached is not None:
                    record, directory = cached
                    _atomic_copy(directory / 'text.txt', page['text_path'])
                    _atomic_copy(directory / 'render.png', page['render_path'])
                    metrics['cache_hits'] += 1
                    metrics['shared_cache_hits'] += 1
                else:
                    native = document[number - 1]
                    try:
                        extractor = 'pypdf'
                        text_error = None
                        try:
                            if reader is None and reader_error is None:
                                try:
                                    reader = PdfReader(source['locked_path'])
                                except Exception as error:
                                    reader_error = error
                            if reader_error is not None:
                                raise reader_error
                            text = reader.pages[number - 1].extract_text() or ''
                        except Exception as error:
                            extractor = 'pdfium_fallback'
                            text_error = type(error).__name__ + ': ' + str(error)
                            textpage = native.get_textpage()
                            try:
                                text = textpage.get_text_range() or ''
                            finally:
                                textpage.close()
                        _atomic_text(page['text_path'], text)
                        metrics['pdf_text_extracted'] += 1
                        bitmap = native.render(scale=parameters['scale'])
                        try:
                            image = bitmap.to_pil()
                            try:
                                _save_png(image, page['render_path'])
                                image_size = list(image.size)
                            finally:
                                image.close()
                        finally:
                            bitmap.close()
                        metrics['pages_rendered'] += 1
                    finally:
                        native.close()
                    record = dict(expected, text_sha256=sha256_file(page['text_path']),
                                  render_sha256=sha256_file(page['render_path']),
                                  render_size_px=image_size, text_quality=_quality(text),
                                  text_extractor=extractor)
                    if text_error:
                        record['text_extraction_warning'] = text_error
                    directory = cache_dir / 'pdf' / page['cache_key']
                    _atomic_copy(page['text_path'], directory / 'text.txt')
                    _atomic_copy(page['render_path'], directory / 'render.png')
                    write_json(directory / 'entry.json', record)
                page.update({key: value for key, value in record.items()
                             if key in ('text_sha256', 'render_sha256', 'render_size_px',
                                        'text_quality', 'text_extractor', 'text_extraction_warning')})
                page['status'] = 'ready'
                page.pop('error', None)
            except Exception as error:
                page['status'] = 'failed'
                page['error'] = type(error).__name__ + ': ' + str(error)
            metrics['pages_processed'] += 1
            # A page is durable before the next page begins. Interrupted runs resume here.
            manifest['updated_at'] = utc_now()
            write_json(manifest_path, manifest)
        source['preparation_status'] = ('ready' if all(page['status'] == 'ready' for page in pages)
                                        else 'failed' if any(page['status'] == 'failed' for page in pages)
                                        else 'pending')
        source.pop('error', None)
    finally:
        document.close()


def prepare(input_dir, work_dir, project, mode='仅错漏碰缺', scope=None,
            rules_version='coordination-v1', scale=1.5, cache_dir=None,
            max_pages=None, project_id=None):
    """Prepare a locked batch; repeated calls resume without repeating valid work.

    ``max_pages`` limits newly processed PDF pages in this invocation. Existing
    verified pages do not consume that limit. It is an explicit checkpoint stop,
    never a sampling/review-completeness claim. DOCX text is saved before PDF work.
    """
    started = time.perf_counter()
    try:
        scale = float(scale)
    except (TypeError, ValueError) as error:
        raise ReviewError('scale必须是有限正数') from error
    if not math.isfinite(scale) or scale <= 0:
        raise ReviewError('scale必须是有限正数')
    if max_pages is not None and (isinstance(max_pages, bool) or
                                   not isinstance(max_pages, int) or max_pages < 0):
        raise ReviewError('max_pages必须是非负整数；它仅用于受控中断')
    if mode not in MODES:
        raise ReviewError('未知审核模式: ' + str(mode))
    selected = ([] if mode == '结构计算复核' else list(_CHECKS)) if scope is None else list(scope)
    if any(not isinstance(check, str) or not check.strip() or (re.fullmatch(r'C[0-9]+',check) and check not in _CHECKS) for check in selected):
        raise ReviewError('scope应为明确的检查编号；协调项使用C01—C09，计算专项编号由主审显式声明')
    selected = list(dict.fromkeys(selected))
    if isinstance(project, dict):
        name = str(project.get('name', '')).strip()
        project_id = project_id or project.get('id')
    else:
        name = str(project).strip() if project is not None else ''
    if not name or not str(rules_version).strip():
        raise ReviewError('项目名称和规则版本不能为空')
    project_record = {'id': str(project_id or ('PROJECT-' + fingerprint(name)[:16])), 'name': name}
    input_path = Path(input_dir).resolve()
    work_dir = Path(work_dir).resolve()
    cache_dir = (Path(cache_dir).resolve() if cache_dir is not None else
                 work_dir.parent / '.review-cache')
    # The output/cache must never become part of a recursive source discovery.
    if ((input_path.is_dir() and (_within(work_dir, input_path) or _within(cache_dir, input_path))) or
            work_dir == input_path or cache_dir == input_path):
        raise ReviewError('工作目录和缓存目录不能位于输入资料目录或其子目录中')
    discovered = _discover(input_path)
    parameters = _parameters(scale)
    manifest_path = work_dir / 'source_manifest.json'
    if manifest_path.exists():
        manifest = read_json(manifest_path)
        if manifest.get('kind') != 'source_manifest' or manifest.get('schema_version') != SCHEMA_VERSION:
            raise ReviewError('现有来源清单格式不兼容，请建立新批次')
        same_context = (manifest.get('project') == project_record and
                        manifest.get('mode') == mode and manifest.get('scope') == selected and
                        manifest.get('rules_version') == rules_version and
                        manifest.get('input_path') == str(input_path))
        if not same_context:
            raise ReviewError('同一批次的项目、范围、规则或输入路径改变，请建立新批次；可复用提取缓存')
        locked = {source['id']: source for source in manifest['sources']}
        current = {source['id']: source for source in discovered}
        if (locked.keys() != current.keys() or
                any(any(locked[key].get(field) != current[key].get(field)
                        for field in ('path', 'relative_path', 'sha256', 'size', 'kind'))
                    for key in current)):
            raise ReviewError('同批原件新增、删除或内容变化，请建立新批次；禁止覆盖旧来源锁定')
        for source in manifest['sources']:
            _verified_original(source)
            if (not Path(source['locked_path']).is_file() or
                    sha256_file(source['locked_path']) != source['sha256']):
                raise ReviewError('批次锁定副本损坏，请保留现批次并建立新批次: ' + source['id'])
        if manifest.get('parameters') != parameters:
            manifest.setdefault('parameter_changes', []).append(
                {'at': utc_now(), 'previous': manifest.get('parameters'), 'current': parameters})
            for page in manifest['pages']:
                page.update(cache_key=_page_key(locked[page['source_id']], parameters, page['pdf_page']),
                            status='pending', render_sha256=None)
                for field in ('text_sha256', 'text_quality', 'text_extractor',
                              'text_extraction_warning', 'render_size_px', 'error'):
                    page.pop(field, None)
            for source in manifest['sources']:
                if source['kind'] != 'attachment':
                    source['preparation_status'] = 'pending'
                if source['kind'] == 'docx':
                    for field in ('text_record', 'text_path', 'text_sha256', 'text_quality'):
                        source.pop(field, None)
        manifest['parameters'] = parameters
    else:
        work_dir.mkdir(parents=True, exist_ok=True)
        for source in discovered:
            locked_path = work_dir / 'locked_sources' / source['id'] / Path(source['path']).name
            _verified_original(source)
            _atomic_copy(source['path'], locked_path)
            _verified_original(source)
            if sha256_file(locked_path) != source['sha256']:
                raise ReviewError('锁定副本与原件哈希不符: ' + source['id'])
            source['locked_path'] = str(locked_path)
            source['preparation_status'] = 'pending' if source['kind'] != 'attachment' else 'locked_attachment'
        manifest = {'schema_version': SCHEMA_VERSION, 'kind': 'source_manifest',
                    'project': project_record, 'batch_id': 'BATCH-' + uuid.uuid4().hex,
                    'mode': mode, 'scope': selected, 'rules_version': rules_version,
                    'parameters': parameters, 'input_path': str(input_path),
                    'sources': discovered, 'pages': [], 'created_at': utc_now(),
                    'warnings': []}
    manifest['updated_at'] = utc_now()
    manifest['preparation_complete'] = False
    manifest['original_integrity'] = 'verified_before_processing'
    write_json(manifest_path, manifest)
    cache_dir.mkdir(parents=True, exist_ok=True)
    metrics = {'sources': len(manifest['sources']), 'pdf_sources': 0, 'docx_sources': 0,
               'attachments': 0, 'pages_processed': 0, 'pages_rendered': 0,
               'pdf_text_extracted': 0, 'cache_hits': 0, 'local_page_hits': 0,
               'shared_cache_hits': 0, 'docx_text_extracted': 0, 'docx_cache_hits': 0,
               'interrupted': False}
    # Saved DOCX text is independent of native pagination and precedes any PDF rendering.
    ordered = sorted(manifest['sources'], key=lambda source: source['kind'] != 'docx')
    for source in ordered:
        metrics[source['kind'] + '_sources' if source['kind'] != 'attachment' else 'attachments'] += 1
        try:
            _verified_original(source)
            if source['kind'] == 'docx':
                _prepare_docx(source, work_dir, cache_dir, parameters, metrics)
            elif source['kind'] == 'pdf':
                _prepare_pdf(source, manifest, work_dir, cache_dir, parameters, metrics,
                             manifest_path, max_pages)
        except Exception as error:
            source['preparation_status'] = 'failed'
            source['error'] = type(error).__name__ + ': ' + str(error)
        try:
            _verified_original(source)
        except ReviewError:
            manifest['original_integrity'] = 'failed_source_changed'
            manifest['updated_at'] = utc_now()
            write_json(manifest_path, manifest)
            raise
        write_json(manifest_path, manifest)
    # Final cross-source verification detects changes to an earlier source during later work.
    try:
        for source in manifest['sources']:
            _verified_original(source)
    except ReviewError:
        manifest['original_integrity'] = 'failed_source_changed'
        write_json(manifest_path, manifest)
        raise
    manifest['pages'].sort(key=lambda page: (page['source_id'], page['pdf_page']))
    metrics['pages_total'] = len(manifest['pages'])
    metrics['pages_ready'] = sum(page['status'] == 'ready' for page in manifest['pages'])
    metrics['pages_failed'] = sum(page['status'] == 'failed' for page in manifest['pages'])
    metrics['pages_pending'] = sum(page['status'] == 'pending' for page in manifest['pages'])
    complete = all(source.get('preparation_status') in ('ready', 'text_saved_only', 'locked_attachment')
                   for source in manifest['sources'])
    manifest['original_integrity'] = 'verified_after_processing'
    manifest['originals_verified_at'] = utc_now()
    manifest['preparation_complete'] = complete
    manifest['updated_at'] = utc_now()
    manifest['warnings'] = ([{'message': '结构计算复核尚未声明计算检查项；准备工具不生成或完成计算检查。'}]
                            if mode == '结构计算复核' and not selected else []) + [
        {'source_id': source['id'], 'message': 'DOCX仅保存文本；未提供原生分页或页面截图。'}
        for source in manifest['sources'] if source['kind'] == 'docx'
    ] + [
        {'source_id': page['source_id'], 'pdf_page': page['pdf_page'],
         'message': '页面文字为空或含异常字符，须查看图面；没有自动推断文字或技术结论。'}
        for page in manifest['pages']
        if page.get('text_quality', {}).get('assessment') in ('empty', 'suspect')
    ] + [
        {'source_id': source['id'],
         'message': '资料准备未完成: ' + source.get('error', '存在失败页，详见pages中的error。')}
        for source in manifest['sources'] if source.get('preparation_status') == 'failed'
    ]
    write_json(manifest_path, manifest)
    metrics['elapsed_seconds'] = round(time.perf_counter() - started, 6)
    return {'manifest_path': str(manifest_path), 'metrics': metrics,
            'complete': complete, 'warnings': manifest['warnings']}
