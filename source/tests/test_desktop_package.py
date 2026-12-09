import unittest,tempfile,json,sys,threading,zipfile,os
from pathlib import Path
from unittest.mock import patch
from office import desktop_package as dp,specialists

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.files={dp.MANIFEST:'{"name":"모의 거래","id":"paper-desk"}','desktop/index.html':'<button>열기</button>'}

    def test_product_request_not_ordinary_chat(self):
        self.assertTrue(dp.requested(dict(command='가상 매매프로그램 만들어줘',editCode=True)))
        for text in ['웹 앱 만들어줘','프로그램 기획만 해줘','명령행 프로그램 만들어줘','식당 추천','앱을 어떻게 만들지 설명만']:
            self.assertFalse(dp.requested(dict(command=text)))
        self.assertFalse(dp.requested(dict(command='앱 만들어줘',editCode=False)))

    def test_only_delivery_files_and_safe_names(self):
        _,_,files=dp.payload(dict(self.files,**{'notes.txt':'private'}))
        self.assertNotIn('notes.txt',files)
        for path in ['desktop/../secret','desktop/.env','desktop/INDEX.HTML']:
            with self.assertRaises(ValueError):dp.payload(dict(self.files,**{path:'x'}))
        for name in ['../bad','CON','a.exe']:
            with self.assertRaises(ValueError):dp.payload({**self.files,dp.MANIFEST:json.dumps(dict(name=name,id='demo'))})
        with self.assertRaises(ValueError):dp.payload({'start.py':'print(42)'})

    def test_failed_build_preserves_previous_download(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'result.zip';f.write_bytes(b'previous')
            with patch.object(dp,'assemble',side_effect=OSError('no host')):
                self.assertEqual(dp.verify_delivery(self.files)[0]['status'],'runner_error')
                with self.assertRaises(OSError):dp.archive(f,self.files)
            self.assertEqual(f.read_bytes(),b'previous')

    @unittest.skipUnless(sys.platform=='darwin','macOS only')
    def test_runtime_can_load_stdlib_but_not_sibling_data(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'work';root.mkdir()
            (root.parent/'private.txt').write_text('outside')
            (root/'test_isolation.py').write_text("""import unittest,pathlib
class Isolation(unittest.TestCase):
    def test_boundary(self):
        with self.assertRaises(PermissionError):pathlib.Path('../private.txt').read_text()
        pathlib.Path('fixture.csv').write_bytes(b'x'*(3*1024*1024))
""")
            row=specialists._contained_tests(root,'unittest',[sys.executable,'-B','-m','unittest','discover'],threading.Event())
            self.assertEqual(row['status'],'pass',row)

    def test_no_code_only_completion(self):
        from office.engine import Office
        job=dict(command='가상 매매프로그램 만들어줘',editCode=True,files={})
        draft={'files':[dict(path='main.py',operation='write',content='print(1)')]}
        stage=dict(id='code')
        with self.assertRaisesRegex(ValueError,'실행 앱이 준비되지'):
            Office.accept(None,job,stage,draft,dict(phase='author'))
        self.assertIs(stage['draft'],draft)
        for text in ['기존 앱에 버튼 만들어줘','앱 개발 아이디어를 만들어줘']:
            self.assertFalse(dp.requested(dict(command=text,editCode=True)))
