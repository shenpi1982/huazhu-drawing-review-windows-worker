"""Anonymous, temporary fixtures for source-lock and preparation invariants."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _review_common import ReviewError, read_json, sha256_file
import _review_prepare as preparation


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='review-prepare-test-')
        self.root = Path(self.temporary.name)
        self.inputs = self.root / 'inputs'
        self.inputs.mkdir()
        self.work = self.root / 'batch-one'

    def tearDown(self):
        self.temporary.cleanup()

    def pdf(self, name='architecture.pdf', count=3, rotated=False, text='Anonymous drawing'):
        from reportlab.pdfgen import canvas
        from pypdf import PdfReader, PdfWriter
        output = self.inputs / name
        temporary = self.root / 'temporary.pdf'
        drawing = canvas.Canvas(str(temporary), pagesize=(200, 300))
        for number in range(count):
            drawing.drawString(20, 250, '%s %s' % (text, number + 1))
            drawing.showPage()
        drawing.save()
        writer = PdfWriter()
        for number, page in enumerate(PdfReader(temporary).pages):
            if rotated and number == 0:
                page.rotate(90)
            writer.add_page(page)
        with output.open('wb') as stream:
            writer.write(stream)
        return output

    def docx(self):
        from docx import Document
        output = self.inputs / 'notes.docx'
        document = Document()
        document.add_paragraph('Anonymous saved-text note')
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = 'Label'
        table.cell(0, 1).text = 'Value'
        document.add_page_break()
        document.add_paragraph('A page break is not verified native pagination.')
        document.save(output)
        return output

    def run_prepare(self, **kwargs):
        return preparation.prepare(self.inputs, self.work, '匿名项目', **kwargs)

    def manifest(self, result):
        return read_json(result['manifest_path'])

    def test_repeat_does_no_extraction_or_rendering(self):
        self.pdf()
        self.docx()
        first = self.run_prepare()
        self.assertTrue(first['complete'])
        self.assertEqual(first['metrics']['pages_rendered'], 3)
        snapshot = self.manifest(first)
        second = self.run_prepare()
        self.assertTrue(second['complete'])
        self.assertEqual(second['metrics']['pages_rendered'], 0)
        self.assertEqual(second['metrics']['pdf_text_extracted'], 0)
        self.assertEqual(second['metrics']['docx_text_extracted'], 0)
        self.assertEqual(second['metrics']['local_page_hits'], 3)
        self.assertEqual(second['metrics']['docx_cache_hits'], 1)
        self.assertEqual(snapshot['batch_id'], self.manifest(second)['batch_id'])
        self.assertEqual(snapshot['sources'][0]['sha256'], sha256_file(snapshot['sources'][0]['locked_path']))

    def test_checkpoint_and_resume_not_sampling(self):
        self.pdf(count=4)
        self.docx()
        first = self.run_prepare(max_pages=1)
        manifest = self.manifest(first)
        self.assertFalse(first['complete'])
        self.assertTrue(first['metrics']['interrupted'])
        self.assertEqual(len(manifest['pages']), 4)
        self.assertEqual([page['status'] for page in manifest['pages']], ['ready', 'pending', 'pending', 'pending'])
        docx = next(source for source in manifest['sources'] if source['kind'] == 'docx')
        self.assertEqual(docx['pagination'], 'not_native_paginated')
        self.assertIsNone(docx['page_count'])
        self.assertIn('Anonymous saved-text', Path(docx['text_path']).read_text(encoding='utf-8'))
        resumed = self.run_prepare(max_pages=1)
        self.assertEqual(resumed['metrics']['pages_rendered'], 1)
        self.assertEqual(resumed['metrics']['local_page_hits'], 1)
        self.assertEqual(resumed['metrics']['pages_ready'], 2)
        last = self.run_prepare()
        self.assertTrue(last['complete'])
        self.assertEqual(last['metrics']['pages_rendered'], 2)

    def test_new_batch_reuses_verified_shared_cache(self):
        self.pdf(count=2)
        self.docx()
        first = self.run_prepare()
        second = preparation.prepare(self.inputs, self.root / 'batch-two', '匿名项目')
        self.assertTrue(second['complete'])
        self.assertEqual(second['metrics']['shared_cache_hits'], 2)
        self.assertEqual(second['metrics']['pages_rendered'], 0)
        self.assertEqual(second['metrics']['pdf_text_extracted'], 0)
        self.assertEqual(second['metrics']['docx_text_extracted'], 0)
        self.assertNotEqual(self.manifest(first)['batch_id'], self.manifest(second)['batch_id'])
        self.assertNotEqual(self.manifest(first)['pages'][0]['render_path'], self.manifest(second)['pages'][0]['render_path'])

    def test_scale_and_tool_version_invalidate_all_pages_atomically(self):
        self.pdf(count=2)
        first = self.run_prepare()
        old = self.manifest(first)
        second = self.run_prepare(scale=2, max_pages=0)
        new = self.manifest(second)
        self.assertFalse(second['complete'])
        self.assertEqual(second['metrics']['pages_rendered'], 0)
        self.assertTrue(all(page['status'] == 'pending' for page in new['pages']))
        self.assertTrue(all(page['render_sha256'] is None for page in new['pages']))
        self.assertNotEqual(old['pages'][0]['cache_key'], new['pages'][0]['cache_key'])
        third = self.run_prepare(scale=2)
        self.assertEqual(third['metrics']['pages_rendered'], 2)
        with mock.patch.object(preparation, 'TOOL_VERSION', 'test-next-tool-version'):
            fourth = self.run_prepare(scale=2)
        self.assertEqual(fourth['metrics']['pages_rendered'], 2)

    def test_replaced_or_added_source_refuses_same_batch_without_manifest_mutation(self):
        self.pdf(count=1)
        first = self.run_prepare()
        manifest_bytes = Path(first['manifest_path']).read_bytes()
        self.pdf(count=2)
        with self.assertRaisesRegex(ReviewError, '新批次'):
            self.run_prepare()
        self.assertEqual(manifest_bytes, Path(first['manifest_path']).read_bytes())
        new = preparation.prepare(self.inputs, self.root / 'changed-batch', '匿名项目')
        self.assertTrue(new['complete'])
        self.assertEqual(new['metrics']['pages_rendered'], 2)
        (self.inputs / 'extra.txt').write_text('Anonymous attachment', encoding='utf-8')
        with self.assertRaisesRegex(ReviewError, '新批次'):
            preparation.prepare(self.inputs, self.root / 'changed-batch', '匿名项目')

    def test_bad_local_outputs_repaired_from_shared_cache(self):
        self.pdf(count=1)
        first = self.run_prepare()
        page = self.manifest(first)['pages'][0]
        Path(page['render_path']).write_bytes(b'corrupt local png')
        Path(page['text_path']).write_text('corrupt local text', encoding='utf-8')
        repaired = self.run_prepare()
        self.assertTrue(repaired['complete'])
        self.assertEqual(repaired['metrics']['shared_cache_hits'], 1)
        self.assertEqual(repaired['metrics']['pages_rendered'], 0)
        self.assertEqual(sha256_file(page['render_path']), page['render_sha256'])

    def test_corrupt_cache_regenerated_in_new_batch(self):
        self.pdf(count=2)
        first = self.run_prepare()
        page = self.manifest(first)['pages'][0]
        cache = self.root / '.review-cache' / 'pdf' / page['cache_key'] / 'render.png'
        cache.write_bytes(b'corrupt shared cache')
        second = preparation.prepare(self.inputs, self.root / 'batch-two', '匿名项目')
        self.assertTrue(second['complete'])
        self.assertEqual(second['metrics']['shared_cache_hits'], 1)
        self.assertEqual(second['metrics']['pages_rendered'], 1)
        self.assertEqual(second['metrics']['pdf_text_extracted'], 1)

    def test_rotated_dimensions_and_render(self):
        from PIL import Image
        self.pdf(count=1, rotated=True)
        first = self.run_prepare()
        page = self.manifest(first)['pages'][0]
        self.assertEqual(page['rotation'], 90)
        self.assertEqual((page['width_pt'], page['height_pt']), (300, 200))
        with Image.open(page['render_path']) as image:
            self.assertEqual(image.size, (450, 300))
        self.assertIn('Anonymous drawing', Path(page['text_path']).read_text(encoding='utf-8'))

    def test_output_inside_input_and_scope_changes_refused(self):
        self.pdf(count=1)
        with self.assertRaisesRegex(ReviewError, '输入资料目录'):
            preparation.prepare(self.inputs, self.inputs / 'output', '匿名项目')
        with self.assertRaisesRegex(ReviewError, '输入资料目录'):
            self.run_prepare(cache_dir=self.inputs / 'cache')
        first = self.run_prepare()
        with self.assertRaisesRegex(ReviewError, '新批次'):
            self.run_prepare(scope=['C01'])
        with self.assertRaisesRegex(ReviewError, '新批次'):
            self.run_prepare(rules_version='new-rules')
        self.assertTrue(self.manifest(first)['preparation_complete'])

    def test_original_modified_during_processing_detected(self):
        original = self.pdf(count=1)
        native = preparation._save_png

        def change_original(image, path):
            native(image, path)
            with original.open('ab') as stream:
                stream.write(b'\nchanged during extraction\n')

        with mock.patch.object(preparation, '_save_png', side_effect=change_original):
            with self.assertRaisesRegex(ReviewError, '原件在准备期间发生变化'):
                self.run_prepare()
        manifest = read_json(self.work / 'source_manifest.json')
        self.assertFalse(manifest['preparation_complete'])
        self.assertEqual(manifest['original_integrity'], 'failed_source_changed')

    def test_failed_page_checkpoint_recovers_and_keeps_other_pages(self):
        self.pdf(count=3)
        native = preparation._save_png
        counter = [0]

        def fail_second(image, path):
            counter[0] += 1
            if counter[0] == 2:
                raise OSError('anonymous simulated PNG error')
            native(image, path)

        with mock.patch.object(preparation, '_save_png', side_effect=fail_second):
            first = self.run_prepare()
        self.assertFalse(first['complete'])
        self.assertEqual(first['metrics']['pages_failed'], 1)
        self.assertEqual(first['metrics']['pages_ready'], 2)
        second = self.run_prepare()
        self.assertTrue(second['complete'])
        self.assertEqual(second['metrics']['pages_rendered'], 1)
        self.assertEqual(second['metrics']['local_page_hits'], 2)

    def test_calc_mode_does_not_invent_scope_and_attachment_has_no_pages(self):
        self.pdf(count=1)
        attachment = self.inputs / 'native.dwg'
        attachment.write_bytes(b'ANONYMOUS-NATIVE-ATTACHMENT')
        result = self.run_prepare(mode='结构计算复核')
        manifest = self.manifest(result)
        self.assertEqual(manifest['scope'], [])
        self.assertTrue(any('尚未声明' in warning['message'] for warning in manifest['warnings']))
        native = next(source for source in manifest['sources'] if source['kind'] == 'attachment')
        self.assertIsNone(native['page_count'])
        self.assertEqual(native['preparation_status'], 'locked_attachment')
        self.assertEqual(result['metrics']['attachments'], 1)

    def test_single_explicit_file_allows_sibling_output_without_ingestion(self):
        source = self.pdf(count=1)
        work = self.inputs / 'single-file-output'
        first = preparation.prepare(source, work, '匿名项目')
        self.assertTrue(first['complete'])
        self.assertEqual(first['metrics']['sources'], 1)
        self.assertEqual(first['metrics']['pages_total'], 1)

    def test_real_interruption_leaves_first_page_checkpoint(self):
        self.pdf(count=3)
        native = preparation._save_png
        counter = [0]

        def interrupt_second(image, path):
            counter[0] += 1
            if counter[0] == 2:
                raise KeyboardInterrupt('anonymous controlled interruption')
            native(image, path)

        with mock.patch.object(preparation, '_save_png', side_effect=interrupt_second):
            with self.assertRaises(KeyboardInterrupt):
                self.run_prepare()
        manifest = read_json(self.work / 'source_manifest.json')
        self.assertFalse(manifest['preparation_complete'])
        self.assertEqual([page['status'] for page in manifest['pages']], ['ready', 'pending', 'pending'])
        result = self.run_prepare()
        self.assertTrue(result['complete'])
        self.assertEqual(result['metrics']['local_page_hits'], 1)
        self.assertEqual(result['metrics']['pages_rendered'], 2)

    def test_malformed_source_preserves_honest_incomplete_manifest(self):
        (self.inputs / 'bad.pdf').write_bytes(b'NOT A PDF')
        self.docx()
        result = self.run_prepare()
        manifest = self.manifest(result)
        self.assertFalse(result['complete'])
        self.assertTrue(any('资料准备未完成' in item['message'] for item in result['warnings']))
        pdf = next(source for source in manifest['sources'] if source['kind'] == 'pdf')
        docx = next(source for source in manifest['sources'] if source['kind'] == 'docx')
        self.assertEqual(pdf['preparation_status'], 'failed')
        self.assertIsNone(pdf['page_count'])
        self.assertEqual(docx['preparation_status'], 'text_saved_only')
        self.assertEqual(manifest['pages'], [])


if __name__ == '__main__':
    unittest.main()
