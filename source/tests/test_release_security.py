"""Failure paths use disposable data only."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from release import security as audit


class ReleaseSecurity(unittest.TestCase):
    def test_terminal_versions_are_package_versions_without_wheel_suffixes(self):
        packages=audit.terminal_versions()
        self.assertEqual({name for _,name,_ in packages},{"prompt-toolkit","wcwidth"})
        for _,name,version in packages:
            self.assertRegex(version,r"^[0-9]+(?:[.][0-9]+)+$",name)

    def test_vendor_exception_requires_exact_content_even_inside_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'bundle.zip'
            item='BREMEN/'+audit.XTERM
            row=dict(RuleID='generic-api-key',Match='t.FourKeyMap=REDACTED',File=str(path)+'!'+item)
            original=(audit.ROOT/audit.XTERM).read_bytes()
            for data,accepted in ((original,True),(original+b'changed',False)):
                with zipfile.ZipFile(path,'w') as z:z.writestr(item,data)
                self.assertEqual(audit.vetted_xterm(row),accepted)
            self.assertFalse(audit.vetted_xterm(dict(row,RuleID='other')))
            self.assertFalse(audit.vetted_xterm(dict(row,Match='different')))

    def test_scanner_errors_and_unreviewed_matches_block_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)
            for status,rows in [(2,[]),(19,[dict(RuleID='sample',File='fixture',StartLine=1)]),(19,[])]:
                (path/'dir.json').write_text(json.dumps(rows))
                with patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],status)),self.assertRaises(RuntimeError):
                    audit.scan('test',path,'dir',path)

    def test_unverified_scanner_is_never_extracted(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(audit,'public',return_value=b'wrong'),self.assertRaisesRegex(RuntimeError,'checksum'):
            audit.scanner(Path(folder))

    def test_advisory_match_and_incomplete_response_block_release(self):
        with patch.object(audit,'inventory',return_value=[('pip','pip','26.3')]):
            for reply in ({'error':'unavailable'},[{'ghsa_id':'test-advisory'}]):
                with patch.object(audit,'public',side_effect=[json.dumps(reply),'{"sha":"example"}','{}']),self.assertRaises(RuntimeError):
                    audit.advisories()
