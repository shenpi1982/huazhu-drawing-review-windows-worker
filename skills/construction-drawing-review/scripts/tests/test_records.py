"""Anonymous behavior tests for records, provenance and revision comparisons."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _review_common import SCHEMA_VERSION, ReviewError, read_json, sha256_file, write_json
from _review_prepare import prepare
from _review_records import compare_reviews, merge_reviews
from _review_validate import validate_review


class RecordsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='review-records-test-')
        self.root = Path(self.temporary.name)
        self.counter = 0
        self.manifest_path = self.batch(['Plan', 'Section', 'Schedule', 'Beam'])
        self.manifest = read_json(self.manifest_path)

    def tearDown(self):
        self.temporary.cleanup()

    def save(self, data, name=None):
        self.counter += 1
        output = self.root / (name or ('anonymous-record-%03d.json' % self.counter))
        write_json(output, data)
        return output

    def batch(self, labels, name='old', **kwargs):
        from reportlab.pdfgen import canvas
        source_dir = self.root / ('sources-' + name)
        source_dir.mkdir()
        source = source_dir / 'architecture.pdf'
        drawing = canvas.Canvas(str(source), pagesize=(240, 320))
        for text in labels:
            drawing.drawString(20, 270, text)
            drawing.showPage()
        drawing.save()
        result = prepare(source_dir, self.root / ('batch-' + name), '匿名校审项目',
                         project_id='anonymous-project', scope=kwargs.pop('scope', ['C05']), **kwargs)
        self.assertTrue(result['complete'])
        return Path(result['manifest_path'])

    def ref(self, page=1, manifest=None):
        manifest = manifest or self.manifest
        source = manifest['sources'][0]
        p = next(row for row in manifest['pages'] if row['pdf_page'] == page)
        return {'source_id': source['id'], 'source_sha256': source['sha256'],
                'pdf_page': page, 'drawing_no': p.get('drawing_no')}

    def base(self):
        result = {field: deepcopy(self.manifest[field])
                  for field in ('project', 'mode', 'scope', 'rules_version')}
        result.update(schema_version=SCHEMA_VERSION, kind='review',
                      manifest_path=str(self.manifest_path),
                      source_snapshot={source['id']: source['sha256'] for source in self.manifest['sources']},
                      issues=[], coverage=[], objects=[], inventory=[], evidence=[], warnings=[])
        return result

    def obj(self, oid, page=1, compared=False, issue_ids=None):
        return {'id': oid, 'kind': 'opening', 'label': oid, 'floor': '匿名层',
                'facade': '匿名立面', 'selected': True, 'mapped': compared,
                'compared': compared, 'status': '已核未见异常' if compared else '未完成',
                'source_refs': [self.ref(page)], 'issue_ids': issue_ids or [],
                'comparison': '匿名资料中的尺寸已逐项比较' if compared else '',
                'reason': '' if compared else '尚未完成结构构件对应', 'details': {}}

    def partial_review(self):
        review = self.base()
        review['objects'] = [self.obj('OPEN-ONE', compared=True), self.obj('OPEN-TWO', page=2)]
        review['inventory'] = [{'kind': 'opening', 'total': 2, 'object_ids': ['OPEN-ONE', 'OPEN-TWO'], 'confirmed': True}]
        review['coverage'] = [{'id': 'COV-OPEN', 'check_id': 'C05', 'selected': True,
                               'status': '未完成', 'total': 2, 'checked': 1,
                               'object_ids': ['OPEN-ONE', 'OPEN-TWO'], 'source_refs': [self.ref()],
                               'issue_ids': [], 'reason': '另一对象尚未完成对应'}]
        return review

    def issue(self, iid, eid, page=1):
        return {'id': iid, 'title': '匿名尺寸对应疑点', 'status': '疑点', 'disposition': '待复核',
                'facts': '两个表达之间存在需要核对的尺寸差异', 'location': '匿名图纸中的匿名对象',
                'impact': '可能导致表达不一致', 'recommendation': '核对原图并统一表达',
                'closure': '补充一致的图面和核对记录', 'source_refs': [self.ref(page)],
                'evidence_ids': [eid]}

    def evidence(self, eid, page=1):
        return dict(self.ref(page), id=eid, locator=None, crop_pt=[10, 10, 180, 200],
                    coordinate_system='displayed_top_left_pt', page_rotation=0,
                    image_path=None, image_sha256=None, caption='匿名图面定位', provenance_status='bound')

    def error_codes(self, result):
        return {error['code'] for error in result['errors']}

    def number_drawings(self, path, labels):
        manifest = read_json(path)
        for page, label in zip(manifest['pages'], labels):
            page['drawing_no'] = label
        write_json(path, manifest)
        if Path(path) == self.manifest_path:
            self.manifest = manifest
        return manifest

    def test_zero_issues_honest_incomplete_is_consistent(self):
        review = self.partial_review()
        result = validate_review(self.save(review))
        self.assertTrue(result['data_consistent'], result['errors'])
        self.assertFalse(result['coverage_closed'])
        self.assertEqual(result['summary']['inventory']['opening']['total'], 2)
        self.assertEqual(result['summary']['inventory']['opening']['listed'], 2)
        self.assertEqual(result['summary']['inventory']['opening']['mapped'], 1)
        self.assertEqual(result['summary']['inventory']['opening']['compared'], 1)
        self.assertEqual(review['issues'], [])
        self.assertFalse(result['visual_qa_complete'])

    def test_explicit_calculation_scope_is_recorded_without_invented_checks(self):
        manifest_path = self.batch(['Anonymous calculation input'], name='calculation',
                                   mode='结构计算复核', scope=['structure.parameters'])
        manifest = read_json(manifest_path)
        self.assertEqual(manifest['scope'], ['structure.parameters'])
        self.assertNotIn('engine_checks', manifest)
        self.assertNotIn('coverage', manifest)
        self.assertEqual(manifest['mode'], '结构计算复核')

    def test_dynamic_inventory_deleted_object_is_detected(self):
        review = self.partial_review()
        review['objects'].pop()
        result = validate_review(self.save(review))
        self.assertFalse(result['data_consistent'])
        self.assertIn('inventory.members', self.error_codes(result))
        self.assertIn('coverage.objects', self.error_codes(result))

    def test_duplicate_object_or_inventory_instance_is_detected(self):
        for location in ('objects', 'inventory'):
            with self.subTest(location=location):
                review = self.partial_review()
                if location == 'objects':
                    review['objects'].append(deepcopy(review['objects'][0]))
                    expected = 'objects.ids'
                else:
                    review['inventory'][0]['object_ids'].append('OPEN-ONE')
                    expected = 'inventory.ids'
                result = validate_review(self.save(review))
                self.assertFalse(result['data_consistent'])
                self.assertIn(expected, self.error_codes(result))

    def test_invented_compared_count_is_detected(self):
        review = self.partial_review()
        review['coverage'][0]['checked'] = 2
        result = validate_review(self.save(review))
        self.assertFalse(result['data_consistent'])
        self.assertIn('coverage.object_checked', self.error_codes(result))

    def test_unknown_inventory_is_allowed_but_cannot_close_coverage(self):
        review = self.partial_review()
        review['inventory'][0].update(total=None, confirmed=False)
        review['coverage'][0]['total'] = None
        result = validate_review(self.save(review))
        self.assertTrue(result['data_consistent'], result['errors'])
        self.assertFalse(result['coverage_closed'])
        self.assertIsNone(result['summary']['inventory']['opening']['total'])

    def test_issue_evidence_on_a_different_unlisted_page_is_detected(self):
        review = self.partial_review()
        review['issues'] = [self.issue('ISSUE-WRONG-PAGE', 'EVIDENCE-WRONG-PAGE', page=1)]
        review['evidence'] = [self.evidence('EVIDENCE-WRONG-PAGE', page=2)]
        result = validate_review(self.save(review))
        self.assertFalse(result['data_consistent'], 'Evidence p2 is not listed in the issue p1 provenance')

    def closed_review(self):
        review = self.base()
        review['objects'] = [self.obj('OPEN-COMPLETE', compared=True)]
        review['inventory'] = [{'kind': 'opening', 'total': 1, 'object_ids': ['OPEN-COMPLETE'], 'confirmed': True}]
        review['coverage'] = [{'id': 'COV-COMPLETE', 'check_id': 'C05', 'selected': True,
                               'status': '已核未见异常', 'total': 1, 'checked': 1,
                               'object_ids': ['OPEN-COMPLETE'], 'source_refs': [self.ref()],
                               'issue_ids': [], 'reason': ''}]
        return review

    def test_selected_coverage_cannot_use_unselected_technical_status(self):
        review = self.closed_review()
        baseline = validate_review(self.save(review))
        self.assertTrue(baseline['coverage_closed'], baseline['errors'])
        review['coverage'][0]['status'] = '未选择'
        result = validate_review(self.save(review))
        self.assertFalse(result['data_consistent'], 'A selected check cannot claim the unselected state')
        self.assertFalse(result['coverage_closed'])

    def test_deleted_preparation_page_is_detected_against_real_pdf(self):
        review = self.closed_review()
        manifest = deepcopy(self.manifest)
        manifest['pages'].pop()
        write_json(self.manifest_path, manifest)
        result = validate_review(self.save(review))
        self.assertFalse(result['data_consistent'], 'Manifest page list no longer contains the real PDF page set')
        self.assertFalse(result['coverage_closed'])

    def test_current_format_stale_snapshot_or_changed_context_is_refused(self):
        for change in ('source_snapshot', 'scope', 'rules_version', 'mode'):
            with self.subTest(change=change):
                review = self.partial_review()
                if change == 'source_snapshot':
                    review[change][next(iter(review[change]))] = '0' * 64
                elif change == 'scope':
                    review[change] = ['C01']
                elif change == 'rules_version':
                    review[change] = 'other-rules'
                else:
                    review[change] = '综合校审'
                with self.assertRaises(ReviewError):
                    merge_reviews(self.manifest_path, [self.save(review)], self.root / 'not-written.json')
                self.assertFalse((self.root / 'not-written.json').exists())

    def legacy(self):
        source = self.manifest['sources'][0]
        return {'project': '匿名校审项目', 'agent': 'architecture',
                'issues': [{'local_id': 'LEGACY-ONE', 'title': '匿名旧意见', 'status': '疑点',
                            'fact': '旧底稿记录的待核尺寸', 'location': '匿名位置',
                            'suggestion': '回查并统一', 'close_condition': '提供修订证明',
                            'evidence': [{'source': source['path'], 'pdf_page': 1,
                                          'crop_pt': [10, 10, 180, 200]}]}], 'coverage': []}

    def test_legacy_requires_explicit_original_fingerprints(self):
        legacy = self.save(self.legacy())
        output = self.root / 'legacy-normalized.json'
        with self.assertRaisesRegex(ReviewError, 'legacy-source-manifest'):
            merge_reviews(self.manifest_path, [legacy], output)
        self.assertFalse(output.exists())

    def test_legacy_explicit_fingerprint_imports_stable_id_without_invented_coverage(self):
        legacy = self.save(self.legacy())
        fingerprint = self.save({'sources': [{'path': source['path'], 'sha256': source['sha256']}
                                             for source in self.manifest['sources']]})
        output = self.root / 'legacy-normalized.json'
        merge_reviews(self.manifest_path, [legacy], output, legacy_source_manifest=fingerprint)
        review = read_json(output)
        self.assertEqual([issue['id'] for issue in review['issues']], ['architecture:LEGACY-ONE'])
        self.assertEqual(review['issues'][0]['status'], '疑点')
        self.assertEqual(review['source_snapshot'], self.base()['source_snapshot'])
        self.assertEqual(review['coverage'], [])
        self.assertEqual(review['objects'], [])
        self.assertEqual(review['evidence'][0]['provenance_status'], 'bound')
        result = validate_review(output)
        self.assertTrue(result['data_consistent'], result['errors'])
        self.assertFalse(result['coverage_closed'])

    def test_legacy_wrong_fingerprint_is_rejected(self):
        legacy = self.save(self.legacy())
        fingerprint = self.save({'sources': [{'path': self.manifest['sources'][0]['path'], 'sha256': 'f' * 64}]})
        with self.assertRaisesRegex(ReviewError, '指纹不能唯一对应'):
            merge_reviews(self.manifest_path, [legacy], self.root / 'not-written.json',
                          legacy_source_manifest=fingerprint)

    def duplicate_parts(self):
        first = self.partial_review()
        first['issues'] = [self.issue('ISSUE-ONE', 'EVIDENCE-ONE')]
        first['evidence'] = [self.evidence('EVIDENCE-ONE')]
        first['objects'][0]['issue_ids'] = ['ISSUE-ONE']
        first['coverage'][0]['issue_ids'] = ['ISSUE-ONE']
        second = self.base()
        second['issues'] = [self.issue('ISSUE-TWO', 'EVIDENCE-TWO', page=2)]
        second['evidence'] = [self.evidence('EVIDENCE-TWO', page=2)]
        return [self.save(first), self.save(second)]

    def test_duplicate_candidates_preserved_until_explicit_chief_decision(self):
        parts = self.duplicate_parts()
        output = self.root / 'merged.json'
        merge_reviews(self.manifest_path, parts, output)
        review = read_json(output)
        self.assertEqual(len(review['issues']), 2)
        self.assertEqual(review['duplicate_candidates'], [['ISSUE-ONE', 'ISSUE-TWO']])
        decisions = self.save({'issue_merges': [{'approved': True, 'reason': '主审核对定位为同一问题',
                                                'keep_id': 'ISSUE-ONE', 'member_ids': ['ISSUE-TWO']}]})
        merge_reviews(self.manifest_path, parts, output, decisions_path=decisions)
        review = read_json(output)
        self.assertEqual(len(review['issues']), 1)
        self.assertEqual(review['issues'][0]['id'], 'ISSUE-ONE')
        self.assertEqual(set(review['issues'][0]['merged_ids']), {'ISSUE-ONE', 'ISSUE-TWO'})
        self.assertEqual(len(review['issues'][0]['source_refs']), 2)
        self.assertEqual(set(review['issues'][0]['evidence_ids']), {'EVIDENCE-ONE', 'EVIDENCE-TWO'})
        self.assertEqual(review['objects'][0]['issue_ids'], ['ISSUE-ONE'])
        self.assertEqual(review['duplicate_candidates'], [])
        self.assertTrue(validate_review(output)['data_consistent'])

    def test_unapproved_merge_and_unresolved_status_disagreement_are_rejected(self):
        parts = self.duplicate_parts()
        decisions = self.save({'issue_merges': [{'approved': False, 'reason': '未确认',
                                                'keep_id': 'ISSUE-ONE', 'member_ids': ['ISSUE-TWO']}]})
        with self.assertRaisesRegex(ReviewError, '明确批准'):
            merge_reviews(self.manifest_path, parts, self.root / 'no-approval.json', decisions_path=decisions)
        second = read_json(parts[1])
        second['issues'][0]['status'] = '确认问题'
        write_json(parts[1], second)
        decisions = self.save({'issue_merges': [{'approved': True, 'reason': '同一位置待定最终状态',
                                                'keep_id': 'ISSUE-ONE', 'member_ids': ['ISSUE-TWO']}]})
        with self.assertRaisesRegex(ReviewError, '明确最终状态'):
            merge_reviews(self.manifest_path, parts, self.root / 'no-status.json', decisions_path=decisions)

    def comparison_review(self):
        review = self.base()
        review['issues'] = [self.issue('ISSUE-WINDOW', 'EVIDENCE-WINDOW')]
        review['evidence'] = [self.evidence('EVIDENCE-WINDOW')]
        review['objects'] = [self.obj('OPEN-WINDOW', page=2, issue_ids=['ISSUE-WINDOW']),
                             self.obj('OPEN-UNRELATED', page=4)]
        review['inventory'] = [{'kind': 'opening', 'total': 2,
                                'object_ids': ['OPEN-WINDOW', 'OPEN-UNRELATED'], 'confirmed': True}]
        review['coverage'] = [{'id': 'COV-WINDOW', 'check_id': 'C05', 'selected': True,
                               'status': '未完成', 'total': 1, 'checked': 0,
                               'object_ids': ['OPEN-WINDOW'], 'source_refs': [self.ref(page=3)],
                               'issue_ids': [], 'reason': '待关联复核'}]
        return review

    def test_inserted_directory_uses_unique_renders_and_retains_old_identity(self):
        old_review = self.comparison_review()
        old_path = self.save(old_review)
        old_hash = sha256_file(old_path)
        new_path = self.batch(['Directory', 'Plan', 'Section', 'Schedule', 'Beam'], name='inserted')
        result = compare_reviews(old_path, new_path, self.root / 'comparison.json')
        self.assertEqual(len(result['page_mappings']), 4)
        self.assertEqual([(page['old_pdf_page'], page['new_pdf_page'])
                          for page in result['page_mappings']], [(1, 2), (2, 3), (3, 4), (4, 5)])
        self.assertTrue(all(page['content_unchanged'] for page in result['page_mappings']))
        self.assertTrue(all(page['method'] == 'unique_same_render' for page in result['page_mappings']))
        self.assertEqual(len(result['unmapped_new_pages']), 1)
        self.assertEqual(result['recheck_queue'], [])
        self.assertEqual({o['old_id'] for o in result['pending_object_mappings']},
                         {'OPEN-WINDOW', 'OPEN-UNRELATED'})
        self.assertTrue(all(o['new_id'] is None and o['status']=='待确认'
                            for o in result['pending_object_mappings']))
        self.assertEqual(result['old_review_path'], str(old_path.resolve()))
        self.assertEqual(result['old_review_sha256'], old_hash)
        self.assertEqual(sha256_file(old_path), old_hash)
        self.assertEqual(read_json(old_path)['issues'][0]['id'], 'ISSUE-WINDOW')
        self.assertEqual(read_json(old_path)['issues'][0]['disposition'], '待复核')
        self.assertNotIn('issues_closed', result)

    def test_confirmed_drawing_numbers_find_changed_page_and_propagate_dependencies(self):
        numbers = ['A-01', 'A-02', 'A-03', 'A-04']
        self.number_drawings(self.manifest_path, numbers)
        old_path = self.save(self.comparison_review())
        new_path = self.batch(['Plan changed window height', 'Section', 'Schedule', 'Beam'], name='changed')
        self.number_drawings(new_path, numbers)
        result = compare_reviews(old_path, new_path, self.root / 'comparison.json')
        first = result['page_mappings'][0]
        self.assertEqual(first['method'], 'confirmed_drawing_no')
        self.assertFalse(first['content_unchanged'])
        self.assertEqual(result['metrics']['changed_or_unmapped_old_pages'], 1)
        queue = {(row['entity_kind'], row['id']) for row in result['recheck_queue']}
        self.assertEqual(queue, {('issues', 'ISSUE-WINDOW'), ('objects', 'OPEN-WINDOW'), ('coverage', 'COV-WINDOW')})
        self.assertTrue(all(row['needs_recheck'] and row['disposition'] == '待复核' for row in result['recheck_queue']))
        self.assertEqual(read_json(old_path)['issues'][0]['status'], '疑点')

    def test_context_change_requires_all_entities_to_be_rechecked(self):
        old_path = self.save(self.comparison_review())
        for name, options in [('scope', {'scope': ['C05', 'C07']}),
                              ('rules', {'rules_version': 'next-anonymous-rules'}),
                              ('mode', {'mode': '综合校审'})]:
            with self.subTest(context=name):
                new_path = self.batch(['Plan', 'Section', 'Schedule', 'Beam'], name=name, **options)
                result = compare_reviews(old_path, new_path, self.root / ('compare-' + name + '.json'))
                self.assertTrue(result['context_changed'])
                self.assertEqual(len(result['recheck_queue']), 4)
                self.assertTrue(all('审核范围或规则变化' in row['reasons'] for row in result['recheck_queue']))

    def test_ambiguous_identical_pages_wait_for_explicit_mapping(self):
        # Produce two visually identical source pages without confirmed drawing numbers.
        self.manifest_path = self.batch(['Identical', 'Identical'], name='ambiguous-old')
        self.manifest = read_json(self.manifest_path)
        old_review = self.base()
        old_review['issues'] = [self.issue('ISSUE-SAME', 'EVIDENCE-SAME')]
        old_review['evidence'] = [self.evidence('EVIDENCE-SAME')]
        old_path = self.save(old_review)
        new_path = self.batch(['Identical', 'Identical'], name='ambiguous-new')
        result = compare_reviews(old_path, new_path, self.root / 'ambiguous.json')
        self.assertEqual(result['page_mappings'], [])
        self.assertEqual(len(result['unmapped_old_pages']), 2)
        self.assertEqual(result['recheck_queue'][0]['id'], 'ISSUE-SAME')
        new_manifest = read_json(new_path)
        old_sid, new_sid = self.manifest['sources'][0]['id'], new_manifest['sources'][0]['id']
        explicit = self.save({'page_mappings': [
            {'old_source_id': old_sid, 'old_pdf_page': number, 'new_source_id': new_sid,
             'new_pdf_page': number, 'confirmed': True, 'reason': '主审逐图确认对应'}
            for number in (1, 2)]})
        mapped = compare_reviews(old_path, new_path, self.root / 'mapped.json', mapping_path=explicit)
        self.assertEqual(len(mapped['page_mappings']), 2)
        self.assertEqual(mapped['unmapped_old_pages'], [])
        self.assertTrue(all(row['method'] == 'confirmed_mapping' for row in mapped['page_mappings']))
        self.assertEqual(read_json(old_path)['issues'][0]['disposition'], '待复核')

    def test_mapping_requires_approval_and_cannot_map_two_old_pages_to_one(self):
        old_path = self.save(self.comparison_review())
        new_path = self.batch(['Plan', 'Section', 'Schedule', 'Beam'], name='mapped')
        sid = self.manifest['sources'][0]['id']
        for malformed in ([{'old_source_id': sid, 'old_pdf_page': 1, 'new_source_id': sid,
                            'new_pdf_page': 1, 'confirmed': False, 'reason': '未确认'}],
                          [{'old_source_id': sid, 'old_pdf_page': number, 'new_source_id': sid,
                            'new_pdf_page': 1, 'confirmed': True, 'reason': '匿名测试'} for number in (1, 2)]):
            with self.subTest(mapping=malformed):
                mapping = self.save({'page_mappings': malformed})
                with self.assertRaises(ReviewError):
                    compare_reviews(old_path, new_path, self.root / 'bad-map.json', mapping_path=mapping)


if __name__ == '__main__':
    unittest.main()
