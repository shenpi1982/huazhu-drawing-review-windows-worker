"""End-to-end artifact integrity, using anonymous reports only."""
from pathlib import Path
from copy import deepcopy
import csv
import io
import json
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from _review_common import read_json,write_json,sha256_file,fingerprint,ReviewError
from _review_report import build_report
from _review_validate import validate_review
from test_report import fixture


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='review-delivery-')
        self.root=Path(self.temp.name)
        self.path,self.review,self.manifest=fixture(self.root,issue_count=1)
        self.report_path=Path(build_report(self.path,self.root/'out')['report_manifest_path'])

    def tearDown(self):self.temp.cleanup()

    def validate(self):return validate_review(self.path,self.report_path)

    def errors(self):return {e['code'] for e in self.validate()['errors']}

    def test_honest_partial_is_data_consistent_qa_pending_and_issue_open(self):
        result=self.validate()
        self.assertTrue(result['data_consistent'],result['errors'])
        self.assertFalse(result['coverage_closed']);self.assertFalse(result['issues_closed']);self.assertFalse(result['visual_qa_complete'])

    def test_visible_csv_tamper_detected_even_with_same_json_row(self):
        report=read_json(self.report_path);path=Path(report['artifacts']['issues_csv']['path'])
        with path.open(encoding='utf-8-sig',newline='') as f:reader=csv.DictReader(f);rows=list(reader);names=reader.fieldnames
        rows[0]['技术状态']='已核未见异常'
        with path.open('w',encoding='utf-8-sig',newline='') as f:writer=csv.DictWriter(f,fieldnames=names);writer.writeheader();writer.writerows(rows)
        report['artifacts']['issues_csv']['sha256']=sha256_file(path);write_json(self.report_path,report)
        self.assertIn('csv.visible.issues',self.errors())

    def test_record_json_tamper_same_rows_detected(self):
        report=read_json(self.report_path);path=Path(report['artifacts']['objects_csv']['path'])
        with path.open(encoding='utf-8-sig',newline='') as f:reader=csv.DictReader(f);rows=list(reader);names=reader.fieldnames
        value=json.loads(rows[0]['记录JSON']);value['id']='different-object';rows[0]['记录JSON']=json.dumps(value,ensure_ascii=False)
        with path.open('w',encoding='utf-8-sig',newline='') as f:writer=csv.DictWriter(f,fieldnames=names);writer.writeheader();writer.writerows(rows)
        report['artifacts']['objects_csv']['sha256']=sha256_file(path);write_json(self.report_path,report)
        self.assertIn('csv.content.objects',self.errors())

    def test_old_png_cannot_certify_new_pdf_even_after_hash_refresh(self):
        from pypdf import PdfReader,PdfWriter
        report=read_json(self.report_path);path=Path(report['pdf_path'])
        r=PdfReader(path);w=PdfWriter();w.clone_document_from_reader(r);w.pages[0].rotate(180)
        stream=io.BytesIO();w.write(stream);path.write_bytes(stream.getvalue())
        report['pdf_sha256']=sha256_file(path);report['artifacts']['pdf']['sha256']=report['pdf_sha256'];write_json(self.report_path,report)
        self.assertIn('report.current_pdf_pixels',self.errors())

    def test_extra_stale_qa_page_rejected(self):
        report=read_json(self.report_path);report['visual_qa'].append({'pdf_page':report['page_count']+1,'status':'VERIFIED'})
        write_json(self.report_path,report)
        self.assertIn('qa.no_extra_pages',self.errors())

    def test_forged_renderer_parameters_and_payload_rejected_by_pixels(self):
        report=read_json(self.report_path);report['render_parameters']['scale']=.7
        report['renderer_fingerprint']=fingerprint(report['render_parameters'])
        for p in report['pages']:
            p['renderer_fingerprint']=report['renderer_fingerprint'];p['context_payload']['renderer']=report['renderer_fingerprint'];p['context_sha256']=fingerprint(p['context_payload'])
        write_json(self.report_path,report)
        self.assertIn('report.current_pdf_pixels',self.errors())

    def test_changed_report_evidence_page_detected(self):
        report=read_json(self.report_path);report['evidence_index'][0]['crop_pt']=[0,0,200,200];write_json(self.report_path,report)
        self.assertIn('report.evidence_binding',self.errors())

    def test_qa_must_bind_current_pdf_and_page_image(self):
        report=read_json(self.report_path)
        qa={'schema_version':'1.0','pdf_sha256':report['pdf_sha256'],'visual_qa':[]}
        for p in report['pages']:
            qa['visual_qa'].append({'pdf_page':p['pdf_page'],'image_sha256':p['image_sha256'],'context_sha256':p['context_sha256'],
                                  'status':'VERIFIED','reviewer':'anonymous-unit-fixture','reviewed_at':'2026-01-01T00:00:00Z'})
        path=self.root/'qa.json';write_json(path,qa)
        result=validate_review(self.path,self.report_path,path)
        self.assertTrue(result['visual_qa_complete'],result['errors']);self.assertTrue(result['data_consistent'],result['errors'])
        qa['pdf_sha256']='wrong';write_json(path,qa)
        result=validate_review(self.path,self.report_path,path)
        self.assertFalse(result['data_consistent']);self.assertFalse(result['visual_qa_complete'])

    def test_missing_required_schema_field_is_actionable(self):
        review=read_json(self.path);review.pop('objects');write_json(self.path,review)
        result=validate_review(self.path)
        self.assertFalse(result['data_consistent']);self.assertIn('schema.objects',{e['code'] for e in result['errors']})

    def test_composite_evidence_requires_a_bound_supplied_image(self):
        review=read_json(self.path);ev=review['evidence'][0]
        ev['components']=[deepcopy(ev)]
        ev.pop('image_path',None);ev.pop('image_sha256',None)
        write_json(self.path,review)
        result=validate_review(self.path)
        self.assertIn('evidence.composite_image',{e['code'] for e in result['errors']})

    def test_dangling_revision_dependency_is_reported(self):
        review=read_json(self.path);review['objects'][0]['depends_on']=['MISSING-ENTITY']
        write_json(self.path,review)
        result=validate_review(self.path)
        self.assertIn('dependency.references',{e['code'] for e in result['errors']})

    def test_merge_preserves_existing_layout_and_refuses_conflicting_display_data(self):
        from _review_records import merge_reviews
        review=read_json(self.path);review['presentation']={'summary_title':'原有报告标题','footer_text':'原有页脚'}
        part=self.root/'layout-part.json';write_json(part,review)
        output=self.root/'merged-layout.json'
        merge_reviews(review['manifest_path'],[part],output)
        self.assertEqual(read_json(output)['presentation'],review['presentation'])
        other=deepcopy(review);other['presentation']['summary_title']='擅改标题'
        other_path=self.root/'conflicting-layout.json';write_json(other_path,other)
        with self.assertRaisesRegex(ReviewError,'排版配置冲突'):
            merge_reviews(review['manifest_path'],[part,other_path],self.root/'bad-layout.json')

    def test_validate_output_cannot_replace_original_or_review(self):
        source=self.manifest['sources'][0]['path'];before=sha256_file(source)
        with self.assertRaises(ReviewError):validate_review(self.path,output=source)
        self.assertEqual(sha256_file(source),before)
        with self.assertRaises(ReviewError):validate_review(self.path,output=self.path)

    def test_merge_and_compare_output_cannot_replace_inputs(self):
        from _review_records import merge_reviews,compare_reviews
        before=sha256_file(self.path)
        with self.assertRaises(ReviewError):merge_reviews(self.review['manifest_path'],[self.path],self.path)
        self.assertEqual(sha256_file(self.path),before)
        with self.assertRaises(ReviewError):compare_reviews(self.path,self.review['manifest_path'],self.review['manifest_path'])

    def test_cli_validate_without_output_does_not_write_to_review_directory(self):
        import subprocess
        before={p.name:sha256_file(p) for p in self.root.iterdir() if p.is_file()}
        cli=Path(__file__).resolve().parents[1]/'review_tools.py'
        run=subprocess.run([sys.executable,'-X','utf8','-B',str(cli),'validate','--review',str(self.path)],capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertTrue(json.loads(run.stdout)['data_consistent'])
        after={p.name:sha256_file(p) for p in self.root.iterdir() if p.is_file()}
        self.assertEqual(before,after)


if __name__=='__main__':unittest.main()
