"""Shared source/version utilities. This module makes no engineering decisions."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import os
import tempfile
import time

SCHEMA_VERSION = '1.0'
TOOL_VERSION = '1.0.0'
STATUSES = ('已核未见异常', '确认问题', '疑点', '资料不足', '未完成', '不适用', '未选择')
MODES = ('仅错漏碰缺', '结构计算复核', '综合校审')

class ReviewError(ValueError):
    pass

def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise

def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()

def fingerprint(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()

def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def resolve_path(value, base):
    path = Path(value)
    return path.resolve() if path.is_absolute() else (Path(base) / path).resolve()

def protect_output(output, protected):
    """Never turn a result argument into an overwrite of an input/source artifact."""
    if output is None:return
    destination=Path(output).resolve()
    if destination in {Path(p).resolve() for p in protected if p}:
        raise ReviewError('输出会覆盖输入、来源或历史记录，请使用独立结果路径: '+str(destination))

def manifest_inputs(manifest):
    paths=[manifest.get('_path')]
    paths += [s.get(k) for s in manifest.get('sources',[]) for k in ('path','locked_path','text_path')]
    paths += [p.get(k) for p in manifest.get('pages',[]) for k in ('text_path','render_path')]
    return [p for p in paths if p]

def load_manifest(path):
    path = Path(path).resolve()
    manifest = read_json(path)
    if manifest.get('schema_version') != SCHEMA_VERSION or manifest.get('kind') != 'source_manifest':
        raise ReviewError('来源清单格式版本不兼容: ' + str(path))
    manifest['_path'] = str(path)
    return manifest

def source_map(manifest):
    return {s['id']: s for s in manifest.get('sources', [])}

def page_map(manifest):
    return {(p['source_id'], p['pdf_page']): p for p in manifest.get('pages', [])}

def append_metric(work_dir, stage, metrics, started):
    record = {'at': utc_now(), 'stage': stage, 'tool_version': TOOL_VERSION,
              'elapsed_seconds': round(time.perf_counter() - started, 6), **metrics}
    path = Path(work_dir) / 'metrics.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
    return record
