"""Anonymous report integration checks; no client data or desired historical counts."""
import csv
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _review_common import write_json, read_json, sha256_file, fingerprint, ReviewError
from _review_report import build_report, _crop_bounds


def fixture(root, issue_count=2, rotation=0):
    from reportlab.pdfgen import canvas
    from pypdf import PdfReader, PdfWriter
    import pypdfium2 as pdfium
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    source = root / 'anonymous.pdf'
    raw = root / 'raw.pdf'
    c = canvas.Canvas(str(raw), pagesize=(300, 400))
    c.setFillColorRGB(1, 0, 0)
    c.rect(0, 0, 150, 200, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 1)
    c.rect(150, 200, 150, 200, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    c.drawString(30, 300, 'ANONYMOUS SOURCE / opening height -0.050')
    c.showPage()
    c.save()
    reader = PdfReader(str(raw))
    writer = PdfWriter()
    writer.add_page(reader.pages[0])
    if rotation:
        writer.pages[0].rotate(rotation)
    with source.open('wb') as stream:
        writer.write(stream)
    locked = root / 'locked.pdf'
    shutil.copyfile(source, locked)
    digest = sha256_file(source)
    document = pdfium.PdfDocument(str(source))
    page = document[0]
    width, height = page.get_size()
    page.close()
    document.close()
    context = {'schema_version':'1.0', 'project':{'id':'anonymous','name':'匿名校审样例'},
        'mode':'仅错漏碰缺', 'scope':['C01','C05'], 'rules_version':'anonymous-v1'}
    manifest = dict(context, kind='source_manifest', batch_id='test-v1', parameters={},
        sources=[{'id':'S1','path':str(source),'locked_path':str(locked),'sha256':digest,
            'size':source.stat().st_size,'kind':'pdf','discipline':'architecture','page_count':1}],
        pages=[{'source_id':'S1','pdf_page':1,'width_pt':width,'height_pt':height,'rotation':rotation,
            'drawing_no':'A01','status':'ready','text_path':None,'render_path':None,'render_sha256':None}])
    manifest_path = root / 'manifest.json'
    write_json(manifest_path, manifest)
    ref = {'source_id':'S1','source_sha256':digest,'pdf_page':1,'drawing_no':'A01'}
    evidence = dict(ref, id='E1', locator=None, crop_pt=[0,0,100,100],
        coordinate_system='displayed_top_left_pt', page_rotation=rotation,
        image_path=None, image_sha256=None, caption='源图显示后左上角，−0.050m', provenance_status='bound')
    issues = []
    for index in range(issue_count):
        issues.append({'id':'I'+str(index+1),'title':'匿名洞口尺寸核对'+str(index+1),
            'status':'确认问题' if index%2 == 0 else '疑点','disposition':'待修改',
            'facts':'平面与立面标注存在差异。\n底稿减号原文：−0.050m。',
            'location':'A01，一层，洞口O1','impact':'需设计人员核实尺寸',
            'recommendation':'统一尺寸并核对相邻构件','closure':'提供修改图及对照证据',
            'source_refs':[ref],'evidence_ids':['E1']})
    objects = [{'id':'O1','kind':'opening','label':'洞口甲','floor':'一层','facade':'南',
        'selected':True,'mapped':True,'compared':False,'status':'未完成','source_refs':[ref],
        'issue_ids':['I1'] if issues else [],'comparison':None,'reason':'缺门窗表','details':{}}]
    review = dict(context, kind='review', manifest_path=str(manifest_path), source_snapshot={'S1':digest},
        issues=issues, evidence=[evidence] if issues else [], objects=objects,
        inventory=[{'kind':'opening','total':1,'object_ids':['O1'],'confirmed':True}],
        coverage=[{'id':'COV1','check_id':'C05','selected':True,'status':'未完成','total':1,'checked':0,
            'object_ids':['O1'],'source_refs':[ref],'issue_ids':[],'reason':'门窗表缺失'}], warnings=[])
    review_path = root / 'review.json'
    write_json(review_path, review)
    return review_path, review, manifest


class ReportTests(unittest.TestCase):
    def setUp(self):
        base = os.getenv('REVIEW_TEST_ROOT')
        if base:
            Path(base).mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix='report-', dir=base))

    def tearDown(self):
        if os.getenv('REVIEW_KEEP_TEST_OUTPUT') != '1':
            shutil.rmtree(self.root)

    def test_dynamic_counts_exact_csv_and_pending_qa(self):
        path, review, _ = fixture(self.root, issue_count=3)
        result = build_report(path, self.root/'out')
        report = read_json(result['report_manifest_path'])
        self.assertEqual(report['statistics']['issues_by_status'], {'确认问题':2,'疑点':1})
        self.assertEqual(report['statistics']['objects']['compared'], 0)
        self.assertTrue(all(p['status']=='PENDING' for p in report['visual_qa']))
        self.assertEqual(report['page_count'], len(report['pages']))
        with (self.root/'out'/'issues.csv').open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([json.loads(row['记录JSON']) for row in rows], review['issues'])
        self.assertIn('−0.050', rows[0]['事实'])
        self.assertEqual(set(report['issue_report_pages']), {'I1','I2','I3'})
        self.assertTrue(any('减号' in text for text in report['warnings']))
        self.assertTrue(any('图片过小' in text for text in report['warnings']))
        self.assertEqual(report['renderer_fingerprint'], fingerprint(report['render_parameters']))
        for page in report['pages']:
            self.assertEqual(page['renderer_fingerprint'],report['renderer_fingerprint'])
            self.assertEqual(page['context_payload']['renderer'],report['renderer_fingerprint'])
            self.assertEqual(page['context_sha256'],fingerprint(page['context_payload']))

    def test_structured_warnings_are_readable_and_deduplicated(self):
        path, review, _ = fixture(self.root,issue_count=1)
        review['warnings']=[{'code':'source_text','message':'文字提取需复核'},
            {'code':'source_text','message':'文字提取需复核'},'普通提示']
        write_json(path,review)
        report=read_json(build_report(path,self.root/'out')['report_manifest_path'])
        self.assertTrue(all(isinstance(value,str) for value in report['warnings']))
        self.assertEqual(sum('文字提取需复核' in value for value in report['warnings']),1)
        self.assertIn('普通提示',report['warnings'])

    def test_zero_issues_retains_unfinished_coverage(self):
        path, _, _ = fixture(self.root, issue_count=0)
        result = build_report(path, self.root/'out')
        report = read_json(result['report_manifest_path'])
        self.assertEqual(report['statistics']['issues_by_status'], {})
        self.assertEqual(report['statistics']['coverage_by_status'], {'未完成':1})
        self.assertEqual(report['acceptance']['coverage_closed'], 'NOT_EVALUATED')

    def test_rotation_crop_matches_displayed_top_left(self):
        from PIL import Image
        path, _, _ = fixture(self.root, issue_count=1, rotation=90)
        report = read_json(build_report(path,self.root/'out')['report_manifest_path'])
        entry = report['evidence_index'][0]
        with Image.open(entry['image_path']) as image:
            self.assertEqual(image.size, (200,200))
            red, green, blue = image.getpixel((80,80))[:3]
        self.assertGreater(red, 240)
        self.assertLess(green, 10)
        self.assertLess(blue, 10)

    def _composite_fixture(self):
        from PIL import Image
        path, review, manifest = fixture(self.root, issue_count=1)
        _, _, second_manifest = fixture(self.root/'second', issue_count=0, rotation=90)
        second_source = dict(second_manifest['sources'][0], id='S2')
        second_page = dict(second_manifest['pages'][0], source_id='S2', drawing_no='A02')
        manifest['sources'].append(second_source)
        manifest['pages'].append(second_page)
        review['source_snapshot']['S2'] = second_source['sha256']
        first_component = {key:value for key,value in review['evidence'][0].items()
            if key in ('source_id','source_sha256','pdf_page','drawing_no','crop_pt',
                       'coordinate_system','page_rotation')}
        second_component = dict(first_component, source_id='S2',
            source_sha256=second_source['sha256'], drawing_no='A02', page_rotation=90)
        image_path = self.root/'composite.png'
        Image.new('RGB',(400,300),'white').save(image_path)
        review['evidence'] = [{'id':'E1','components':[first_component, second_component],
            'image_path':str(image_path),'image_sha256':sha256_file(image_path),
            'caption':'两个源页的已登记复合证据','provenance_status':'bound'}]
        write_json(review['manifest_path'],manifest)
        write_json(path,review)
        return path,review

    def test_composite_supplied_image_keeps_all_components_without_primary_source(self):
        path, review = self._composite_fixture()
        report = read_json(build_report(path,self.root/'out')['report_manifest_path'])
        entry = report['evidence_index'][0]
        self.assertNotIn('source_id',entry)
        self.assertEqual(entry['components'],review['evidence'][0]['components'])
        self.assertEqual(entry['generation']['method'],'supplied_composite')
        self.assertTrue(entry['generation']['native_pagination'])
        self.assertEqual(entry['generation']['input_image_sha256'],review['evidence'][0]['image_sha256'])
        contexts = [item for page in report['pages']
            for item in page['context_payload']['evidence_context'] if item['id']=='E1']
        self.assertTrue(contexts)
        self.assertTrue(all(item['components']==entry['components'] for item in contexts))

    def test_composite_requires_hashed_image_and_complete_component_bindings(self):
        path, original = self._composite_fixture()
        mutations = [
            ('指纹',lambda evidence: evidence.update(image_sha256='0'*64)),
            ('提供',lambda evidence: evidence.update(image_path=None)),
            ('过期',lambda evidence: evidence['components'][1].update(source_sha256='0'*64)),
            ('PDF源页',lambda evidence: evidence['components'][1].update(pdf_page=2)),
            ('坐标系',lambda evidence: evidence['components'][1].pop('coordinate_system')),
            ('裁图坐标',lambda evidence: evidence['components'][1].pop('crop_pt')),
            ('超出',lambda evidence: evidence['components'][1].update(crop_pt=[0,0,9999,10])),
            ('旋转',lambda evidence: evidence['components'][1].update(page_rotation=0)),
            ('图号',lambda evidence: evidence['components'][1].update(drawing_no='A99')),
            ('成对',lambda evidence: evidence['components'][1].update(component_image_path=evidence['image_path'])),
            ('成对',lambda evidence: evidence['components'][1].update(component_image_sha256=evidence['image_sha256'])),
            ('指纹',lambda evidence: evidence['components'][1].update(
                component_image_path=evidence['image_path'],component_image_sha256='0'*64)),
        ]
        for expected, mutate in mutations:
            with self.subTest(error=expected):
                review = copy.deepcopy(original)
                mutate(review['evidence'][0])
                write_json(path,review)
                with self.assertRaisesRegex(ReviewError,expected):
                    build_report(path,self.root/'out')

    def test_composite_nonpdf_locator_is_excerpt_and_not_native_pagination(self):
        path, review = self._composite_fixture()
        manifest = read_json(review['manifest_path'])
        excerpt = self.root/'note.docx'
        from docx import Document
        document = Document()
        document.add_paragraph('匿名资料摘录，不使用原生页码。')
        document.save(excerpt)
        source = {'id':'D1','path':str(excerpt),'locked_path':str(excerpt),
            'sha256':sha256_file(excerpt),'kind':'docx','page_count':None}
        manifest['sources'].append(source)
        review['source_snapshot']['D1'] = source['sha256']
        record = review['evidence'][0]
        record['components'].append({'source_id':'D1','source_sha256':source['sha256'],
            'pdf_page':None,'locator':'段落1','provenance_status':'bound',
            'component_image_path':record['image_path'],
            'component_image_sha256':record['image_sha256']})
        write_json(review['manifest_path'],manifest)
        write_json(path,review)
        report = read_json(build_report(path,self.root/'out')['report_manifest_path'])
        entry = report['evidence_index'][0]
        self.assertEqual(entry['components'],record['components'])
        self.assertFalse(entry['generation']['native_pagination'])
        self.assertTrue(any('非分页资料摘录' in warning for warning in report['warnings']))
        record['components'][-1]['pdf_page'] = 1
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'不得伪造原生页码'):
            build_report(path,self.root/'out')

    def test_stale_source_original_locked_or_snapshot_rejected(self):
        path, review, manifest = fixture(self.root)
        locked = Path(manifest['sources'][0]['locked_path'])
        locked.write_bytes(locked.read_bytes()+b' changed')
        with self.assertRaisesRegex(ReviewError, '指纹'):
            build_report(path,self.root/'out')
        shutil.copyfile(manifest['sources'][0]['path'], locked)
        review['source_snapshot']['S1']='0'*64
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError, '过期'):
            build_report(path,self.root/'out')

    def test_changed_crop_rotation_and_supplied_image_hash_rejected(self):
        from PIL import Image
        path, review, _ = fixture(self.root)
        evidence = review['evidence'][0]
        evidence['crop_pt']=[0,0,10000,10]
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'超出'):
            build_report(path,self.root/'out')
        evidence['crop_pt']=[0,0,100,100]
        evidence['page_rotation']=90
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'旋转'):
            build_report(path,self.root/'out')
        evidence['page_rotation']=0
        image_path = self.root/'image.png'
        Image.new('RGB',(200,200),'white').save(image_path)
        evidence.update(image_path=str(image_path), image_sha256='0'*64)
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'指纹'):
            build_report(path,self.root/'out')

    def test_only_exact_verified_qa_reused(self):
        path, _, _ = fixture(self.root,issue_count=1)
        first = read_json(build_report(path,self.root/'out')['report_manifest_path'])
        qa = dict(first)
        for row in qa['visual_qa']:
            row.update(status='VERIFIED', reviewer='anonymous-test-reviewer', reviewed_at='2026-01-01T00:00:00Z')
        qa_path = self.root/'qa.json'
        write_json(qa_path,qa)
        second = read_json(build_report(path,self.root/'out',previous_qa=qa_path)['report_manifest_path'])
        self.assertTrue(all(row['status']=='VERIFIED' for row in second['visual_qa']))
        self.assertTrue(all(row['reused_from_pdf_sha256']==first['pdf_sha256'] for row in second['visual_qa']))
        qa['visual_qa'][0]['image_sha256']='0'*64
        qa['visual_qa'][1]['context_sha256']='0'*64
        write_json(qa_path,qa)
        third = read_json(build_report(path,self.root/'out',previous_qa=qa_path)['report_manifest_path'])
        self.assertEqual(third['visual_qa'][0]['status'],'PENDING')
        self.assertEqual(third['visual_qa'][1]['status'],'PENDING')

    def test_missing_glyph_is_preflight_error(self):
        path, review, _ = fixture(self.root)
        review['issues'][0]['facts']='unsupported emoji \U0001f680'
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'缺字'):
            build_report(path,self.root/'out')

    def test_edit_one_issue_reuses_other_unchanged_pages(self):
        path, review, _ = fixture(self.root,issue_count=2)
        report = read_json(build_report(path,self.root/'out')['report_manifest_path'])
        for row in report['visual_qa']:
            row.update(status='VERIFIED', reviewer='anonymous-test-reviewer', reviewed_at='2026-01-01T00:00:00Z')
        qa_path=self.root/'qa.json'
        write_json(qa_path,report)
        review['issues'][0]['recommendation']='核对洞口尺寸并补充定位'
        write_json(path,review)
        updated=read_json(build_report(path,self.root/'out',previous_qa=qa_path)['report_manifest_path'])
        by_page={row['pdf_page']:row for row in updated['visual_qa']}
        self.assertEqual(by_page[updated['issue_report_pages']['I1'][0]]['status'],'PENDING')
        self.assertEqual(by_page[updated['issue_report_pages']['I2'][0]]['status'],'VERIFIED')
        self.assertEqual(by_page[1]['status'],'VERIFIED')

    def test_replacement_same_filename_cannot_bless_old_evidence(self):
        path, review, manifest = fixture(self.root)
        source=Path(manifest['sources'][0]['path'])
        source.write_bytes(source.read_bytes()+b' replaced source')
        new_sha=sha256_file(source)
        shutil.copyfile(source,manifest['sources'][0]['locked_path'])
        manifest['sources'][0]['sha256']=new_sha
        write_json(review['manifest_path'],manifest)
        # Even updating the review snapshot must not silently update old evidence refs.
        review['source_snapshot']['S1']=new_sha
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'过期'):
            build_report(path,self.root/'out')

    def test_long_issue_continues_and_obsolete_render_pages_removed(self):
        from pypdf import PdfReader
        path, review, _ = fixture(self.root,issue_count=1)
        review['issues'][0]['title'] = '长标题需要在页眉限制长度，正文仍完整保留。' * 12
        review['issues'][0]['facts']='\n'.join('逐项核对事实第'+str(i)+'项，保留原始定位及待确认事项。' for i in range(100))
        write_json(path,review)
        report=read_json(build_report(path,self.root/'out')['report_manifest_path'])
        self.assertGreater(len(report['issue_report_pages']['I1']),1)
        pdf = PdfReader(report['pdf_path'])
        for number in report['issue_report_pages']['I1']:
            with self.subTest(report_page=number):
                text = pdf.pages[number-1].extract_text()
                self.assertIn('I1',text)
                self.assertIn('A01，一层，洞口O1',''.join(text.split()))
                self.assertIn('长标题需要在页眉限制长度',text)
        old_count=report['page_count']
        review['issues']=[]
        review['evidence']=[]
        write_json(path,review)
        short=read_json(build_report(path,self.root/'out')['report_manifest_path'])
        self.assertLess(short['page_count'],old_count)
        self.assertEqual(len(list((self.root/'out'/'rendered').glob('page-*.png'))),short['page_count'])

    def test_unknown_coverage_counts_are_readable_without_none(self):
        from pypdf import PdfReader
        path, review, _ = fixture(self.root,issue_count=0)
        review['coverage'][0].update(total=None, checked=0)
        missing = dict(review['coverage'][0],id='COV2')
        missing.pop('checked')
        review['coverage'].append(missing)
        review['inventory'][0].update(total=None,confirmed=False)
        write_json(path,review)
        report = read_json(build_report(path,self.root/'out')['report_manifest_path'])
        text = '\n'.join(page.extract_text() for page in PdfReader(report['pdf_path']).pages)
        self.assertIn('清点总量待确认',text)
        self.assertIn('未完成2项',text)
        self.assertNotIn('None',text)
        with (self.root/'out'/'coverage.csv').open(encoding='utf-8-sig',newline='') as stream:
            rows=list(csv.DictReader(stream))
        self.assertEqual(rows[0]['清点总量'],'未提供')
        self.assertEqual(rows[1]['已核数量'],'未提供')

    def test_output_cannot_overwrite_source_or_manifest(self):
        path, review, manifest = fixture(self.root)
        # A locked filename matching the report filename must remain intact.
        source=Path(manifest['sources'][0]['path'])
        target=self.root/'review.pdf'
        shutil.copyfile(source,target)
        manifest['sources'][0]['path']=str(target)
        manifest_path=Path(review['manifest_path'])
        write_json(manifest_path,manifest)
        before=sha256_file(target)
        with self.assertRaisesRegex(ReviewError,'覆盖'):
            build_report(path,self.root)
        self.assertEqual(sha256_file(target),before)

    def test_registered_composite_has_no_fabricated_single_source(self):
        from PIL import Image
        path, review, _ = fixture(self.root,issue_count=1)
        original=review['evidence'][0]
        image_path=self.root/'registered-composite.png'
        Image.new('RGB',(600,300),'white').save(image_path)
        components=[]
        for crop in ([0,0,100,100],[100,100,200,200]):
            components.append({key:original[key] for key in ('source_id','source_sha256',
                'pdf_page','drawing_no','page_rotation','coordinate_system','provenance_status')})
            components[-1]['crop_pt']=crop
        composite={'id':'E1','source_id':None,'source_sha256':None,'pdf_page':None,
            'coordinate_system':'displayed_top_left_pt','provenance_status':'bound',
            'components':components,'image_path':str(image_path),'image_sha256':sha256_file(image_path),
            'caption':'已登记并列局部图，不声明为单页截图'}
        review['evidence']=[composite]
        write_json(path,review)
        report=read_json(build_report(path,self.root/'out')['report_manifest_path'])
        entry=report['evidence_index'][0]
        self.assertIsNone(entry['source_id'])
        self.assertIsNone(entry['pdf_page'])
        self.assertEqual(entry['components'],components)
        self.assertEqual(entry['generation']['method'],'supplied_composite')
        issue_page=next(row for row in report['pages'] if row['pdf_page'] in report['issue_report_pages']['I1'])
        self.assertEqual(issue_page['context_payload']['evidence_context'][0]['components'],components)
        composite['image_path']=None
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'不得自动拼图'):
            build_report(path,self.root/'out')
        composite['image_path']=str(image_path)
        composite['image_sha256']=None
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'不得自动拼图'):
            build_report(path,self.root/'out')
        composite['image_sha256']=sha256_file(image_path)
        components[0]['source_sha256']='0'*64
        write_json(path,review)
        with self.assertRaisesRegex(ReviewError,'过期'):
            build_report(path,self.root/'out')


if __name__ == '__main__':
    unittest.main()
