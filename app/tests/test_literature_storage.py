import hashlib
import os
import stat
import tempfile
import unittest
from unittest import mock
import subprocess
import ctypes
from pathlib import Path
from plantms_agent.application.literature_storage_service import LiteratureStorageService
from plantms_agent.application.windows_storage import allocated,compress_verified,locked_file
from plantms_agent.review_row_source import ReviewRowFile,preview_rows
from plantms_agent.fulltext_repository import LocalFulltextRepository


@unittest.skipUnless(os.name == 'nt','Windows storage behavior')
class LiteratureStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.kb = self.root/'kb'
        self.download = self.kb/'berry_test/itemwise_extraction/cloud_attachments'
        self.download.mkdir(parents=True)
        self.service = LiteratureStorageService(self.kb)

    def test_native_compression_preserves_content_and_saves_storage(self):
        path = self.kb/'large.html'
        path.write_bytes(b'<table>explicit precursor and fragment evidence</table>\n'*40000)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        value = path.stat()
        result = compress_verified(path,(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns))
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)
        self.assertGreater(result['saved_bytes'],1000000,result)
        self.assertEqual(path.stat().st_mtime_ns,value.st_mtime_ns)
        again = compress_verified(path,(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns))
        self.assertTrue(again['already_compressed'])
        self.assertEqual(again['saved_bytes'],0)
        self.assertTrue(path.stat().st_file_attributes & 0x800)

    def test_duplicate_documents_keep_names_hashes_and_become_read_only(self):
        data = b'%PDF-immutable source '+b'12345678'*20000
        paths = [self.download/name for name in ('a.pdf','b.pdf','c.pdf')]
        for path in paths: path.write_bytes(data)
        plan = self.service.preview()
        self.assertEqual(len(plan['duplicate_groups']),1,plan)
        result = self.service.apply(plan)
        self.assertEqual(result['errors'],[],result)
        self.assertEqual(result['merged_files'],2,result)
        self.assertTrue(all(path.read_bytes()==data for path in paths))
        self.assertTrue(os.path.samefile(paths[0],paths[1]))
        self.assertTrue(all(not path.stat().st_mode & stat.S_IWRITE for path in paths))
        self.assertGreater(result['saved_bytes'],200000)
        self.assertEqual(self.service.preview()['duplicate_groups'],[])

    def test_no_original_sample_or_mutable_table_dedup_or_database_changes(self):
        sample = self.kb/'sample.wiff'
        database = self.kb/'plantms_evidence.sqlite'
        sample.write_bytes(b'wiff'*50000)
        database.write_bytes(b'sqlite'*40000)
        for name in ('a.csv','b.csv'):
            (self.download/name).write_bytes(b'compound,precursor,ms2\n'*8000)
        before = sample.read_bytes(),database.read_bytes()
        result = self.service.apply(self.service.preview())
        self.assertEqual(result['merged_files'],0,result)
        self.assertEqual((sample.read_bytes(),database.read_bytes()),before)
        self.assertFalse(os.path.samefile(self.download/'a.csv',self.download/'b.csv'))

    def test_changed_and_tampered_plan_cannot_replace_document(self):
        first,second = self.download/'a.pdf',self.download/'b.pdf'
        for path in (first,second): path.write_bytes(b'x'*100000)
        plan = self.service.preview()
        second.write_bytes(b'y'*100000)
        result = self.service.apply(plan)
        self.assertEqual(result['merged_files'],0)
        self.assertEqual(second.read_bytes(),b'y'*100000)
        plan['text_files'].append({'path':str(self.root/'outside.html')})
        with self.assertRaises(ValueError): self.service.apply(plan)

    def test_same_size_different_documents_never_merged(self):
        (self.download/'a.pdf').write_bytes(b'x'*100000)
        (self.download/'b.pdf').write_bytes(b'y'*100000)
        self.assertEqual(self.service.preview()['duplicate_groups'],[])

    def test_user_documents_outside_owned_download_profiles_not_shared(self):
        for name in ('user-a.pdf','user-b.pdf'): (self.kb/name).write_bytes(b'x'*100000)
        self.assertEqual(self.service.preview()['duplicate_groups'],[])

    def test_duplicate_replace_failure_keeps_both_independent_originals(self):
        for name in ('a.pdf','b.pdf'): (self.download/name).write_bytes(b'x'*100000)
        plan = self.service.preview()
        with mock.patch('plantms_agent.application.literature_storage_service.replace_document_alias',side_effect=PermissionError('occupied')):
            result = self.service.apply(plan)
        self.assertEqual(result['merged_files'],0)
        self.assertFalse(os.path.samefile(self.download/'a.pdf',self.download/'b.pdf'))
        self.assertTrue(all(path.stat().st_mode & stat.S_IWRITE for path in self.download.iterdir()))
        self.assertEqual(len(list(self.download.iterdir())),2)

    def test_active_writer_prevents_native_compression(self):
        path = self.kb/'active.html'
        path.write_bytes(b'data'*50000)
        value = path.stat()
        with path.open('ab'):
            with self.assertRaises(OSError):
                compress_verified(path,(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns))

    def test_root_junction_retarget_is_blocked_and_child_junction_not_followed(self):
        outside = self.root/'outside'
        outside.mkdir()
        (outside/'keep.html').write_bytes(b'source'*20000)
        link = self.kb/'child'
        result = subprocess.run(['cmd','/c','mklink','/J',str(link),str(outside)],capture_output=True)
        self.assertEqual(result.returncode,0)
        self.addCleanup(lambda: link.rmdir() if link.exists() else None)
        plan = self.service.preview()
        self.assertEqual(plan['skipped_links'],1)
        self.assertEqual(plan['text_files'],[])

    def test_external_hardlinked_original_is_never_shared_again(self):
        original = self.root/'original.pdf'
        original.write_bytes(b'original'*20000)
        os.link(original,self.download/'imported.pdf')
        (self.download/'independent.pdf').write_bytes(original.read_bytes())
        self.assertEqual(self.service.preview()['duplicate_groups'],[])

    def test_new_import_compresses_owned_html_but_not_selected_user_original(self):
        original = self.root/'user-paper.html'
        original.write_bytes(b'<h1>Methods</h1><h1>Results</h1><p>LC-MS/MS precursor ion and product ion evidence</p>'*20000)
        before = original.read_bytes(),original.stat().st_file_attributes
        result = LocalFulltextRepository(self.kb/'fulltext_repository').ingest(original,doi='10.0000/storage-fixture')
        owned = result.package_dir/'article.html'
        self.assertEqual(owned.read_bytes(),before[0])
        self.assertTrue(owned.stat().st_file_attributes & 0x800)
        self.assertEqual((original.read_bytes(),original.stat().st_file_attributes),before)

    def test_unicode_document_renames_preserve_exact_names_repeatedly(self):
        expected = set()
        noise = [ctypes.create_string_buffer(b'X'*1024) for _ in range(30)]
        for index in range(8):
            for suffix in ('原文','副本'):
                path = self.download/f'文献_{index}_{suffix}.pdf'
                path.write_bytes(bytes([65+index])*100000)
                expected.add(path.name)
        result = self.service.apply(self.service.preview())
        self.assertEqual(result['errors'],[],result)
        self.assertEqual(result['merged_files'],8)
        self.assertEqual({path.name for path in self.download.iterdir()},expected)
        for index in range(8):
            self.assertTrue(os.path.samefile(self.download/f'文献_{index}_原文.pdf',self.download/f'文献_{index}_副本.pdf'))

    def test_external_link_added_after_preview_blocks_document_mutation(self):
        for name in ('a.pdf','b.pdf'): (self.download/name).write_bytes(b'x'*100000)
        plan = self.service.preview()
        keeper = Path(plan['duplicate_groups'][0]['files'][0]['path'])
        outside = self.root/'user-copy.pdf'
        os.link(keeper,outside)
        result = self.service.apply(plan)
        self.assertEqual(result['merged_files'],0)
        self.assertTrue(outside.stat().st_mode & stat.S_IWRITE)


class ReviewStreamingTests(unittest.TestCase):
    def test_streaming_preview_keeps_limit_but_counts_and_searches_entire_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'rows.csv'
            path.write_text('feature_id,name\n'+''.join(f'F{i},compound-{i}\n' for i in range(50000)),encoding='utf-8')
            source = ReviewRowFile(path)
            rows,count = preview_rows(source,lambda row: True,'',('name',))
            self.assertEqual((len(rows),count),(200,50000))
            rows,count = preview_rows(source,lambda row: True,'compound-49999',('name',))
            self.assertEqual(count,1)
            self.assertEqual(rows[0]['feature_id'],'F49999')
