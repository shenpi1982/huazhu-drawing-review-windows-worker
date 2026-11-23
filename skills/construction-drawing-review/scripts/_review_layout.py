"""Canvas report layout retained from the existing drawing-review report.

Only presentation is handled here. Source binding, evidence generation, ledger
validation and professional conclusions belong to the calling workflow.
"""
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

from _review_common import ReviewError


PAGE_WIDTH, PAGE_HEIGHT = 595.276, 841.89
MARGIN = 38
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
SUMMARY_COLUMN_WIDTHS = (84, 230, CONTENT_WIDTH - 314)
LAYOUT_VERSION = 'original-canvas-v1'


def _text(value):
    if value is None:
        return '未提供'
    if isinstance(value, (dict, list)):
        import json
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _display(value):
    return _text(value).replace('\u2212', '-').replace('\u2011', '-').replace('\u2010', '-')


def _counts_text(rows):
    counts = Counter(row.get('status', '未完成') for row in rows)
    return '、'.join(str(status) + str(count) + '项' for status, count in counts.items()) or '无记录'


def _coverage_summary(review):
    """Describe the actual independent inventory, never a fixed project count."""
    objects = review.get('objects', [])
    inventory = review.get('inventory', [])
    labels = {'opening': '门窗', 'eave': '檐口', 'other': '其他对象'}
    parts = []
    for kind in dict.fromkeys([row.get('kind') for row in inventory] +
                              [row.get('kind') for row in objects]):
        rows = [row for row in objects if row.get('kind') == kind and row.get('selected') is True]
        entries = [row for row in inventory if row.get('kind') == kind]
        known = bool(entries) and all(isinstance(row.get('total'), int) and
                                     not isinstance(row.get('total'), bool) for row in entries)
        total = str(sum(row['total'] for row in entries)) if known else '待确认'
        parts.append(labels.get(kind, str(kind)) + '清点总量' + total +
            '，已映射' + str(sum(row.get('mapped') is True for row in rows)) +
            '，已比较' + str(sum(row.get('compared') is True for row in rows)) +
            '；' + _counts_text(rows))
    selected = [row for row in review.get('coverage', []) if row.get('selected') is True]
    parts.append('已选覆盖记录' + str(len(selected)) + '项：' + _counts_text(selected))
    parts.append('总量未知、资料不足及未完成状态均按底稿保留；未选择专项不计入核查分母。')
    return '。'.join(parts)


def _scope_text(review, manifest):
    labels = {'architecture': '建筑', 'structure': '结构', 'attachment': '附件'}
    parts = []
    for source in manifest.get('sources', []):
        label = labels.get(source.get('discipline'), source.get('discipline') or '资料')
        if source.get('kind') == 'pdf':
            count = source.get('page_count')
            parts.append(label + ' PDF ' + (str(count) if count is not None else '页数待确认') +
                         (' 页' if count is not None else ''))
        elif source.get('kind') == 'docx':
            parts.append(label + ' DOCX 1 份（文本定位与原生分页分别记录）')
        else:
            parts.append(label + ' ' + Path(source.get('path', '')).name)
    selected = '、'.join(review.get('scope', [])) or '以本次底稿选定范围为准'
    return '、'.join(parts) + '。按 ' + selected + ' 所列范围核对。'


def build_pdf(path, review, manifest, evidence, font, warnings, title, known_pages=None):
    """Build the original A4 report layout and return issue-to-report-page mapping.

    ``presentation`` may carry verified report prose; it cannot replace the
    canonical records, evidence or dynamic ledger statistics. ``known_pages`` is
    accepted for the existing report API; canvas knows the final page numbers
    directly and therefore needs no speculative table-of-contents pagination.
    """
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Paragraph, Table, TableStyle
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.colors import HexColor
    from reportlab.lib.utils import ImageReader
    from PIL import Image

    navy, teal = HexColor('#153047'), HexColor('#007f83')
    muted, ink, light = HexColor('#506477'), HexColor('#1e2935'), HexColor('#eef4f6')
    body = ParagraphStyle('original_body', fontName=font, fontSize=10, leading=15,
                          textColor=ink, wordWrap='CJK')
    small = ParagraphStyle('original_small', parent=body, fontSize=8, leading=11)
    heading = ParagraphStyle('original_head', parent=body, fontSize=16, leading=22,
                             textColor=navy)
    presentation = review.get('presentation') or {}
    if not isinstance(presentation, dict):
        raise ReviewError('presentation必须为对象，不能以它替代审核记录')
    project = _text(review.get('project', {}).get('name', '项目'))
    mode = _text(review.get('mode', '校审'))
    date = presentation.get('review_date') or str(manifest.get('created_at') or '')[:10]
    footer = (presentation.get('footer_text') or project + '  |  ' + mode + '校审' +
              (('  |  ' + date) if date else ''))
    output = canvas.Canvas(str(path), pagesize=(PAGE_WIDTH, PAGE_HEIGHT))
    output.setTitle(title)
    output.setAuthor('施工图校审')
    page = 0
    issue_pages = {}
    active_issue = None
    continuation = ('建筑结构施工图校审意见（续）', '')

    def paragraph(value, width=CONTENT_WIDTH, style=body):
        return Paragraph(escape(_display(value)).replace('\n', '<br/>'), style)

    def draw(p, x, y, width):
        _, height = p.wrap(width, PAGE_HEIGHT)
        p.drawOn(output, x, y - height)
        return y - height

    def start(page_title, subtitle='', key=None):
        nonlocal page
        if page:
            output.showPage()
        page += 1
        if active_issue is not None:
            issue_pages.setdefault(active_issue, []).append(page)
        output.setFillColor(navy)
        output.rect(0, PAGE_HEIGHT - 18, PAGE_WIDTH, 18, fill=1, stroke=0)
        output.setFillColor(teal)
        output.rect(MARGIN, PAGE_HEIGHT - 53, 4, 17, fill=1, stroke=0)
        top = draw(paragraph(page_title, CONTENT_WIDTH - 14, heading), MARGIN + 14,
                   PAGE_HEIGHT - 34, CONTENT_WIDTH - 14) - 12
        if subtitle:
            top = draw(paragraph(subtitle, CONTENT_WIDTH, small), MARGIN, top,
                       CONTENT_WIDTH) - 15
        output.setStrokeColor(HexColor('#c7d6de'))
        output.setLineWidth(1)
        output.line(MARGIN, 35, PAGE_WIDTH - MARGIN, 35)
        draw(paragraph(footer, CONTENT_WIDTH - 35, small), MARGIN, 26, CONTENT_WIDTH - 35)
        output.setFont(font, 8)
        output.setFillColor(muted)
        output.drawRightString(PAGE_WIDTH - MARGIN, 16, str(page))
        if key:
            output.bookmarkPage(key)
            output.addOutlineEntry(_display(page_title), key, 0, False)
        return min(PAGE_HEIGHT - 98, top)

    def next_page():
        return start(*continuation)

    def flow(value, y, x=MARGIN, width=CONTENT_WIDTH, style=body, after=0):
        """Same paragraph geometry as before, with lossless conservative overflow."""
        pending = [paragraph(value, width, style)]
        while pending:
            p = pending.pop(0)
            _, height = p.wrap(width, PAGE_HEIGHT)
            available = y - 49
            if height <= available + .01:
                y = draw(p, x, y, width)
                continue
            pieces = p.split(width, max(0, available)) if available >= style.leading else []
            if pieces:
                y = draw(pieces[0], x, y, width)
                pending = pieces[1:] + pending
            else:
                pending.insert(0, p)
            fresh = next_page()
            if not pieces and fresh <= y + .01:
                # ReportLab should split CJK/body paragraphs. Refuse rather than
                # silently truncate text if an unsupported unbreakable run remains.
                p.wrap(width, PAGE_HEIGHT)
                if not p.split(width, fresh - 49):
                    raise ReviewError('正文无法在原版式内分页，请核查超长不可分内容')
            y = fresh
        return y - after

    def section(label, value, y):
        p = paragraph(value, CONTENT_WIDTH - 61, body)
        _, height = p.wrap(CONTENT_WIDTH - 61, PAGE_HEIGHT)
        if y - min(height, body.leading) < 49:
            y = next_page()
        output.setFillColor(teal)
        output.setFont(font, 10)
        output.drawString(MARGIN, y, label)
        return flow(value, y + 3, MARGIN + 61, CONTENT_WIDTH - 61, body, after=9)

    def table(rows, y):
        converted = [[paragraph(v, width - 14, small)
                      for v, width in zip(row, SUMMARY_COLUMN_WIDTHS)] for row in rows]
        t = Table(converted, colWidths=SUMMARY_COLUMN_WIDTHS, hAlign='LEFT',
                  repeatRows=1, splitByRow=1, splitInRow=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), light),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), .4, HexColor('#c6d5df')),
            ('LEFTPADDING', (0, 0), (-1, -1), 7),
            ('RIGHTPADDING', (0, 0), (-1, -1), 7),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
        pending = [t]
        while pending:
            current = pending.pop(0)
            _, height = current.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
            if y - height >= 48:
                current.drawOn(output, MARGIN, y - height)
                y -= height + 14
                continue
            pieces = current.split(CONTENT_WIDTH, y - 48)
            if not pieces:
                fresh = next_page()
                if fresh <= y + .01 and not current.split(CONTENT_WIDTH, fresh - 48):
                    raise ReviewError('简表行无法在原版式内分页，请核查底稿文字')
                y = fresh
                pending.insert(0, current)
                continue
            first = pieces.pop(0)
            _, height = first.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
            first.drawOn(output, MARGIN, y - height)
            pending = pieces + pending
            y = next_page() if pending else y - height - 14
        return y

    sources = {source['id']: source for source in manifest.get('sources', [])}

    def location(record):
        if record.get('components'):
            return '；'.join(location(component) for component in record['components'])
        source = sources.get(record.get('source_id'), {})
        name = Path(source.get('path', record.get('source_id') or '来源未确认')).name
        if record.get('pdf_page') is not None:
            return name + ' / ' + str(record.get('drawing_no') or '图号未确认') + \
                   ' / PDF p' + str(record['pdf_page'])
        return name + ' / ' + str(record.get('locator') or '文本定位未提供')

    issues = review.get('issues', [])
    issue_order = presentation.get('issue_order')
    if issue_order is not None:
        identifiers = [issue['id'] for issue in issues]
        if (not isinstance(issue_order, list) or len(issue_order) != len(identifiers) or
                len(set(issue_order)) != len(issue_order) or set(issue_order) != set(identifiers)):
            raise ReviewError('presentation.issue_order必须完整且唯一地列出全部问题ID')
        by_issue = {issue['id']: issue for issue in issues}
        issues = [by_issue[identifier] for identifier in issue_order]
    counts = Counter(item.get('status', '未完成') for item in issues)
    summary_title = presentation.get('summary_title') or '建筑结构施工图校审意见'
    subtitle = presentation.get('subtitle') or project + ' · ' + mode + \
        ((' · 来源版本锁定于 ' + date) if date else '')
    y = start(summary_title, subtitle, 'summary')
    continuation = (str(summary_title) + '（续）', subtitle)
    if presentation.get('project_intro'):
        y = flow(presentation['project_intro'], y, after=14)
    count_summary = presentation.get('count_summary') or (
        '本次形成确认问题 ' + str(counts['确认问题']) + ' 项、疑点 ' + str(counts['疑点']) +
        ' 项；全部技术状态及未完成范围详见覆盖摘要。状态表示证据确定程度，均需设计方复核处理。')
    y = flow(count_summary, y, after=17)
    y = section('资料范围', presentation.get('scope_text') or _scope_text(review, manifest), y)
    default_boundary = ('本次按选定范围核查图面表达与建结协调。确认图面矛盾不代表认定哪一侧正确，'
                        '也不等同于规范违规、结构安全结论或整体结构重算。')
    y = section('范围边界', presentation.get('boundary_text') or default_boundary, y)
    summary = presentation.get('coverage_summary') or _coverage_summary(review)
    y = section('覆盖说明', summary, y)
    y = section('版本依据', presentation.get('version_text') or
        '只采用已保存的本项目资料，源文件保持不变。文件路径、页数及 SHA-256 见报告末页和同目录来源版本清单；'
        '原始提取、裁图坐标及复核底稿另存本地。', y)
    y = section('处理方式', presentation.get('handling_text') or
        '先统一确认问题涉及的平面、立面、剖面、门窗表及节点；疑点由设计方给出可定位的澄清图。'
        '修改后按原问题编号复审，并核查关联图纸，不能仅凭“已改”关闭。', y)

    for offset in range(0, len(issues), 9):
        continuation = ('问题简表（续）', '详页按同一问题编号定位；优先级表示处理顺序。')
        y = start('问题简表' if offset == 0 else '问题简表（续）', continuation[1],
                  'list' + str(offset))
        rows = [['编号 / 状态', '问题及位置', '处理要点']]
        for issue in issues[offset:offset + 9]:
            rows.append([issue['id'] + '\n' + _text(issue.get('status')) + '\n' +
                         str(issue.get('priority') or ''),
                         _text(issue.get('title')) + '\n' + _text(issue.get('location')),
                         _text(issue.get('recommendation'))])
        y = table(rows, y)

    by_evidence = {record['id']: record for record in evidence}
    for issue in issues:
        active_issue = issue['id']
        issue_title = issue['id'] + '  ' + _text(issue.get('title'))
        issue_location = _text(issue.get('location'))
        sub = _text(issue.get('status')) + ' | ' + str(issue.get('category') or '错漏碰缺') + \
              ' | ' + str(issue.get('priority') or '') + ' | ' + issue_location
        continuation = (issue['id'] + '  正文续页', _text(issue.get('title')) + ' | ' + issue_location)
        y = start(issue_title, sub, issue['id'])
        for key, label in [('facts', '事实依据'), ('impact', '影响'),
                           ('recommendation', '修改建议'), ('closure', '关闭条件')]:
            y = section(label, issue.get(key), y)
        evidence_ids = issue.get('evidence_ids', [])
        issue_presentation = issue.get('presentation') or {}
        display_evidence = issue_presentation.get('evidence') or []
        if (not isinstance(display_evidence, list) or
                any(not isinstance(row, dict) or row.get('id') not in evidence_ids
                    for row in display_evidence) or
                len({row['id'] for row in display_evidence}) != len(display_evidence)):
            raise ReviewError('问题presentation.evidence必须使用本问题唯一的证据ID')
        display_by_id = {row['id']: row for row in display_evidence}
        for eid in evidence_ids:
            if eid not in by_evidence:
                raise ReviewError('问题引用不存在的证据ID: ' + str(eid))
            record = by_evidence[eid]
            display = display_by_id.get(eid, {})
            caption = display.get('caption') or record.get('caption') or location(record)
            if not record.get('image_path'):
                y = flow(str(caption) + '（DOCX文本摘录，非原生分页截图）', y,
                         style=small, after=4)
                y = flow(record.get('excerpt') or record.get('locator') or '文本证据未提供',
                         y, style=small, after=12)
                continue
            try:
                with Image.open(record['image_path']) as image:
                    image.load()
                    iw, ih = image.size
                    max_height = display.get('max_height_pt', record.get('max_height_pt',
                        record.get('max_height', 210 if len(evidence_ids) == 1 else 170)))
                    if isinstance(max_height, bool) or not isinstance(max_height, (int, float)) or \
                            not 0 < max_height <= PAGE_HEIGHT - 160:
                        raise ReviewError('证据max_height必须为可容纳的正数: ' + str(eid))
                    scale = min(CONTENT_WIDTH / iw, max_height / ih)
                    dw, dh = iw * scale, ih * scale
                    cp = paragraph(caption, CONTENT_WIDTH, small)
                    _, ch = cp.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
                    need = max(dh + 38, ch + 4 + dh + 12)
                    if y - need < 50:
                        y = start(issue['id'] + '  证据续页',
                                  _text(issue.get('title')) + ' | ' + issue_location)
                        y = flow('对应意见、修改建议及关闭条件见本问题前页。',
                                 y, style=small, after=10)
                    if y - need < 49:
                        # Captions are data, too. Preserve long ones on labelled
                        # continuation pages before placing the complete image.
                        y = flow(caption, y, style=small, after=4)
                        if y - dh < 49:
                            y = start(issue['id'] + '  证据续页',
                                      _text(issue.get('title')) + ' | ' + issue_location)
                    else:
                        y = draw(cp, MARGIN, y, CONTENT_WIDTH) - 4
                    x = MARGIN + (CONTENT_WIDTH - dw) / 2
                    output.drawImage(ImageReader(image), x, y - dh, dw, dh, mask='auto')
                    output.setStrokeColor(HexColor('#d5dfe5'))
                    output.setLineWidth(1)
                    output.rect(x, y - dh, dw, dh, stroke=1, fill=0)
                    y -= dh + 12
            except (OSError, ValueError) as exc:
                raise ReviewError('证据图片无法排版: ' + str(eid) + ': ' + str(exc)) from exc
    active_issue = None

    continuation = ('覆盖与待闭合范围（续）', '')
    y = start('覆盖与待闭合范围',
        presentation.get('coverage_subtitle') or
        '检查范围状态按对象保留；“已核未见异常”仅对所列检查范围有效。', 'coverage')
    y = flow(summary, y, after=15)
    digest = presentation.get('coverage_digest')
    if digest is None:
        digest = []
        coverage = review.get('coverage', [])
        for check_id in dict.fromkeys(row.get('check_id') for row in coverage):
            rows = [row for row in coverage if row.get('check_id') == check_id]
            selected = [row for row in rows if row.get('selected') is True]
            detail = '已选' + str(len(selected)) + '项，' + _counts_text(selected)
            if len(selected) != len(rows):
                detail += '；未选择' + str(len(rows) - len(selected)) + '项'
            unresolved = [row for row in selected if row.get('status') in ('疑点', '资料不足', '未完成')]
            reasons = list(dict.fromkeys(str(row['reason']) for row in unresolved if row.get('reason')))
            if reasons:
                detail += '；待闭合：' + '；'.join(reasons)
            digest.append({'code': check_id, 'name': '', 'detail': detail})
    if not isinstance(digest, list):
        raise ReviewError('presentation.coverage_digest必须为摘要记录列表')
    for row in digest:
        if not isinstance(row, dict):
            raise ReviewError('coverage_digest每项必须含code/name/detail')
        label = str(row.get('code') or '') + ' ' + str(row.get('name') or '') + '：' + _text(row.get('detail'))
        p = paragraph(label)
        _, ph = p.wrap(CONTENT_WIDTH, PAGE_HEIGHT)
        if ph <= PAGE_HEIGHT - 153 and y - ph < 55:
            y = next_page()
        y = flow(label, y, after=14)
    y = flow('疑点、资料不足与未完成对象详见覆盖台账及逐洞口/檐口明细。未选择专项不计入核查分母。',
             y, style=small, after=10)

    continuation = ('来源与版本清单（续）', '')
    y = start('来源与版本清单', 'PDF 页码均从 1 开始；本报告不改变原图内容。', 'sources')
    for source in manifest.get('sources', []):
        y = flow(source.get('path'), y, style=small, after=4)
        page_count = source.get('page_count')
        pages = str(page_count) + ' 页' if source.get('kind') == 'pdf' and page_count is not None else \
                'DOCX：以章节/表格行定位' if source.get('kind') == 'docx' else '原生分页未确认'
        size = source.get('size')
        size_label = format(size, ',') + ' bytes' if isinstance(size, int) else '文件大小未提供'
        y = flow(pages + ' | ' + size_label, y, style=small, after=4)
        y = flow('SHA-256: ' + _text(source.get('sha256')), y, style=small, after=16)
    notes = presentation.get('source_notes') or []
    if not isinstance(notes, list):
        raise ReviewError('presentation.source_notes必须为文字列表')
    for note in notes:
        y = flow(note, y, after=14)
    y = flow(presentation.get('delivery_note') or
        '交付附表：覆盖台账、逐洞口及檐口明细、问题清单、来源版本清单和交付核验记录。'
        '截图来自锁定源文件，坐标以PDF显示后页面左上角为原点、单位pt。', y, after=14)
    # Operational warnings remain in the independent report manifest. Adding an
    # unsolicited warning appendix here would change the original report layout.
    output.save()
    return issue_pages
