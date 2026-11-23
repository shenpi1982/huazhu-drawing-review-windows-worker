"""Anonymous checks for retaining the existing report presentation."""
import copy
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _review_common import ReviewError
from _review_layout import (build_pdf, PAGE_WIDTH, PAGE_HEIGHT, MARGIN,
                            CONTENT_WIDTH, SUMMARY_COLUMN_WIDTHS)
from _review_report import _register_font
from test_report import fixture


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='review-layout-'))
        preferred = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'simhei.ttf'
        self.font, _ = _register_font(preferred if preferred.is_file() else None,
                                      ['匿名施工图覆盖来源问题事实修改关闭'], [])

    def tearDown(self):
        shutil.rmtree(self.root)

    def build(self, review, manifest, evidence=None, name='report.pdf'):
        path = self.root / name
        mapping = build_pdf(path, review, manifest, evidence or [], self.font, [], '匿名报告')
        from pypdf import PdfReader
        return path, PdfReader(path), mapping

    def test_zero_issues_keeps_original_a4_bars_margins_and_source_last(self):
        import pypdfium2 as pdfium
        _, review, manifest = fixture(self.root, issue_count=0)
        path, reader, mapping = self.build(review, manifest)
        self.assertEqual(mapping, {})
        self.assertEqual(len(reader.pages), 3)
        self.assertAlmostEqual(float(reader.pages[0].mediabox.width), PAGE_WIDTH, places=2)
        self.assertAlmostEqual(float(reader.pages[0].mediabox.height), PAGE_HEIGHT, places=2)
        self.assertEqual(MARGIN, 38)
        self.assertEqual(SUMMARY_COLUMN_WIDTHS[:2], (84, 230))
        self.assertAlmostEqual(sum(SUMMARY_COLUMN_WIDTHS), CONTENT_WIDTH)
        self.assertIn('建筑结构施工图校审意见', reader.pages[0].extract_text())
        self.assertIn('来源与版本清单', reader.pages[-1].extract_text())
        document = pdfium.PdfDocument(str(path))
        page = document[0]
        bitmap = page.render(scale=1)
        image = bitmap.to_pil().convert('RGB')
        self.assertEqual(image.getpixel((10, 10)), (21, 48, 71))
        self.assertEqual(image.getpixel((39, 44)), (0, 127, 131))
        self.assertEqual(image.getpixel((10, 30)), (255, 255, 255))
        bitmap.close()
        page.close()
        document.close()

    def test_coverage_aggregates_real_rows_without_inserting_full_ledger(self):
        _, review, manifest = fixture(self.root, issue_count=0)
        review['coverage'] = [dict(review['coverage'][0], id='COV' + str(i),
            status='已核未见异常', reason='ROW_PRIVATE_' + str(i), selected=True)
            for i in range(47)]
        _, reader, _ = self.build(review, manifest)
        text = '\n'.join(page.extract_text() for page in reader.pages)
        self.assertIn('已选覆盖记录47项', text.replace('\n', ''))
        self.assertIn('已选47项', text.replace('\n', ''))
        self.assertNotIn('ROW_PRIVATE_', text)
        self.assertEqual(len(reader.pages), 3)

    def test_long_facts_and_evidence_continue_without_losing_issue_identity(self):
        from PIL import Image
        _, review, manifest = fixture(self.root, issue_count=1)
        review['issues'][0]['facts'] = '核对尺寸与构件关系。' * 1200 + '最终事实标记ENDFACT'
        image_path = self.root / 'evidence.png'
        Image.new('RGB', (500, 400), 'white').save(image_path)
        records = []
        for i in range(7):
            records.append({'id':'E' + str(i), 'image_path':str(image_path),
                'width_px':500, 'height_px':400, 'caption':'证据标记CAP' + str(i)})
        review['issues'][0]['evidence_ids'] = [row['id'] for row in records]
        _, reader, mapping = self.build(review, manifest, records)
        self.assertGreater(len(mapping['I1']), 3)
        texts = [reader.pages[i - 1].extract_text() for i in mapping['I1']]
        combined = '\n'.join(texts)
        self.assertIn('ENDFACT', combined)
        self.assertIn('关闭条件', combined)
        for i in range(7):
            self.assertIn('CAP' + str(i), combined)
        for text in texts:
            self.assertIn('I1', text)
            self.assertIn('洞口O1', text)
        self.assertIn('证据续页', combined)

    def test_long_summary_row_splits_but_keeps_last_recommendation(self):
        _, review, manifest = fixture(self.root, issue_count=1)
        review['issues'][0]['recommendation'] = '核对相关平面、剖面和门窗表。' * 700 + '最终建议ENDREC'
        review['issues'][0]['evidence_ids'] = []
        _, reader, mapping = self.build(review, manifest)
        self.assertGreater(mapping['I1'][0], 3)
        before_details = '\n'.join(page.extract_text() for page in reader.pages[:mapping['I1'][0] - 1])
        self.assertIn('ENDREC', before_details)
        self.assertIn('问题简表（续）', before_details)

    def test_verified_presentation_order_and_per_issue_image_height(self):
        from PIL import Image
        from pypdf.generic import ContentStream
        _, review, manifest = fixture(self.root, issue_count=2)
        review['presentation'] = {'summary_title':'匿名原版标题', 'subtitle':'锁定版式副标题',
            'issue_order':['I2','I1'], 'coverage_digest':[{'code':'C05','name':'门窗',
            'detail':'经核对保留动态清点结果'}], 'source_notes':['原来源说明标记'],
            'footer_text':'匿名原页脚'}
        image_path = self.root / 'evidence.png'
        Image.new('RGB', (400, 400), 'white').save(image_path)
        record = {'id':'E1', 'image_path':str(image_path), 'width_px':400, 'height_px':400,
                  'caption':'全局证据说明', 'max_height_pt':210}
        review['issues'][0]['presentation'] = {'evidence':[{'id':'E1',
            'caption':'问题一实例说明', 'max_height_pt':90}]}
        review['issues'][1]['presentation'] = {'evidence':[{'id':'E1',
            'caption':'问题二实例说明', 'max_height_pt':120}]}
        _, reader, mapping = self.build(review, manifest, [record])
        self.assertLess(mapping['I2'][0], mapping['I1'][0])
        self.assertIn('匿名原版标题', reader.pages[0].extract_text())
        self.assertIn('原来源说明标记', reader.pages[-1].extract_text())
        for identifier, height in [('I1',90), ('I2',120)]:
            heights = []
            for number in mapping[identifier]:
                content = ContentStream(reader.pages[number - 1].get_contents(), reader)
                heights.extend(float(args[3]) for args, operator in content.operations
                               if operator == b're' and len(args) == 4)
            self.assertTrue(any(abs(h - height) < .01 for h in heights))
        broken = copy.deepcopy(review)
        broken['presentation']['issue_order'] = ['I1']
        with self.assertRaisesRegex(ReviewError, '完整'):
            self.build(broken, manifest, [record], name='invalid.pdf')


if __name__ == '__main__':
    unittest.main()
