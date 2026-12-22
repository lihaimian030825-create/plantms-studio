from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plantms_agent.application.storage_inventory_service import StorageInventoryService, StorageRoot, public_storage_report
from plantms_agent.application.windows_storage import allocated, allocation_snapshot_reader
from plantms_agent.release_manifest import audit_release_layout, build_release_manifest


class StorageInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="plantms-storage-inventory-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self,path: str,content=b"x"*5000):
        value = self.root/path
        value.parent.mkdir(parents=True,exist_ok=True)
        value.write_bytes(content)
        return value

    def test_native_metadata_allocation_matches_locked_reader(self):
        path = self.write("file.txt",b"x"*12345)
        self.assertEqual(allocation_snapshot_reader()(path),allocated(path))

    def test_results_and_cache_are_inventory_not_cleanup_authorization(self):
        paths = [self.write(name) for name in ("runs/one/analysis/conversion/data.mzML",
            "runs/one/analysis/checkpoints/state.bin","runs/one/analysis/conversion/audit.json",
            "runs/one/analysis/final_outputs/final.csv","runs/one/manual_identity_decisions.json",
            "runs/one/conversion/not-analysis.txt")]
        result = StorageInventoryService([StorageRoot("results",self.root/"runs")]).scan()
        rows = {row["key"]:row for row in result["rows"]}
        self.assertEqual(result["status"],"complete")
        self.assertEqual(rows["cache"]["files"],3)
        self.assertEqual(rows["results"]["files"],3)
        self.assertEqual(result["allocated_bytes"],sum(allocated(path) for path in paths))
        self.assertFalse(result["cleanup_authorized"])
        self.assertEqual([path.read_bytes() for path in paths],[b"x"*5000]*6)

    def test_hardlinks_and_alias_roots_not_double_counted(self):
        source = self.write("kb/source.xml")
        os.link(source,self.root/"kb/duplicate.xml")
        result = StorageInventoryService([StorageRoot("knowledge",self.root/"kb"),
            StorageRoot("knowledge",self.root/"kb")]).scan()
        self.assertEqual(result["files"],1)
        self.assertEqual(result["allocated_bytes"],allocated(source))
        self.assertEqual(result["duplicate_files"],1)

    def test_overlapping_roots_not_double_counted(self):
        first = self.write("data/knowledge/one.xml")
        second = self.write("data/config.json")
        result = StorageInventoryService([StorageRoot("knowledge",self.root/"data/knowledge"),
            StorageRoot("settings",self.root/"data")]).scan()
        self.assertEqual(result["files"],2)
        self.assertEqual(result["allocated_bytes"],allocated(first)+allocated(second))

    def test_child_link_does_not_include_external_source(self):
        self.write("kb/one.xml")
        self.write("outside/user.wiff")
        link = self.root/"kb/link"
        try:
            link.symlink_to(self.root/"outside",target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("symlink unavailable")
            import subprocess
            result = subprocess.run(["cmd","/c","mklink","/J",str(link),str(self.root/"outside")],capture_output=True)
            if result.returncode:
                self.skipTest("junction unavailable")
        try:
            result = StorageInventoryService([StorageRoot("knowledge",self.root/"kb")]).scan()
            self.assertEqual(result["files"],1)
            self.assertEqual(result["skipped_links"],1)
            self.assertEqual(result["status"],"partial")
        finally:
            if link.is_symlink():
                link.unlink()
            else:
                link.rmdir()

    def test_missing_and_unreadable_files_are_partial(self):
        self.write("kb/one.xml")
        with mock.patch("plantms_agent.application.storage_inventory_service.allocation_snapshot_reader",
                        return_value=mock.Mock(side_effect=PermissionError("no data access"))):
            result = StorageInventoryService([StorageRoot("knowledge",self.root/"kb"),
                StorageRoot("tools",self.root/"missing")]).scan()
        self.assertEqual(result["status"],"partial")
        self.assertEqual(result["files"],0)
        self.assertTrue(result["errors"])
        self.assertEqual(result["missing_roots"],["tools"])

    def test_cancel_does_not_authorize_cleanup_or_scan(self):
        service = StorageInventoryService([StorageRoot("knowledge",self.root)])
        service.cancel()
        result = service.scan()
        self.assertEqual(result["status"],"cancelled")
        self.assertFalse(result["cleanup_authorized"])
        self.assertEqual(result["files"],0)

    def test_inventory_never_opens_file_payloads(self):
        self.write("kb/config.json",b'{"api_key":"never-read-me"}')
        with mock.patch.object(Path,"open",side_effect=AssertionError("must be metadata only")):
            result = StorageInventoryService([StorageRoot("knowledge",self.root/"kb")]).scan()
        self.assertEqual(result["status"],"complete")
        self.assertEqual(result["files"],1)

    def test_export_uses_allowlist_without_paths_config_or_filenames(self):
        self.write("private-user-name/sample-12345.wiff")
        result = StorageInventoryService([StorageRoot("knowledge",self.root/"private-user-name")]).scan()
        result.update(secret="sk-never-export",config={"api_key":"sk-never-export"})
        result["errors"] = [{"path":str(self.root),"message":"sk-never-export"}]
        text = json.dumps(public_storage_report(result),ensure_ascii=False)
        for value in (str(self.root),"private-user-name","sample-12345","sk-never-export","api_key"):
            self.assertNotIn(value,text)
        self.assertFalse(public_storage_report(result)["cleanup_authorized"])

    def test_unknown_category_rejected(self):
        with self.assertRaises(ValueError):
            StorageInventoryService([StorageRoot("user-delete-all",self.root)])


class ReleaseBoundaryTests(unittest.TestCase):
    setUp = StorageInventoryTests.setUp
    tearDown = StorageInventoryTests.tearDown
    write = StorageInventoryTests.write
    def test_runtime_and_public_reference_spectra_allowed(self):
        self.write("release/PlantMS-Studio.exe")
        self.write("release/_internal/skill/resources/reference.mgf")
        self.write("release/_worker_internal/pyopenms/share/OpenMS/CHEMISTRY/resource.json")
        result = build_release_manifest(self.root/"release","test")
        self.assertEqual(result["packaging_policy"]["status"],"passed")
        self.assertEqual(result["file_count"],3)

    def test_development_user_data_config_and_raw_samples_block_release(self):
        for name in ("audit/log.txt","build/cache.pyz","workspace/runs/data.txt","config.json",
                     "_internal/skill/tests/test_x.py","_internal/skill/runs/data.txt","nested/1.wiff.scan"):
            with self.subTest(name=name):
                path = self.write("release/"+name)
                self.assertEqual(audit_release_layout(self.root/"release")["status"],"blocked")
                with self.assertRaises(ValueError):
                    build_release_manifest(self.root/"release","bad")
                self.assertFalse((self.root/"release/release-manifest.json").exists())
                path.unlink()
                directory = path.parent
                while directory != self.root/"release" and not any(directory.iterdir()):
                    directory.rmdir()
                    directory = directory.parent

    def test_failed_audit_preserves_existing_manifest(self):
        old = self.write("release/release-manifest.json",b"previous-release")
        self.write("release/knowledge_base/user.xml")
        with self.assertRaises(ValueError):
            build_release_manifest(self.root/"release","bad")
        self.assertEqual(old.read_bytes(),b"previous-release")
