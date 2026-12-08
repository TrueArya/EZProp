from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
from unittest.mock import patch
import json
import os
import subprocess

import startup_updater as u


class StartupUpdateTest(TestCase):
    def bundle(self, folder, additions=()):
        path=folder/"bundle.zip"
        with ZipFile(path,"w") as z:
            for n,d in [("src/app.py","print('new app')"),("src/server.py","print('new server')"),("README.md","New"),*additions]:
                z.writestr(n,d)
        return path

    def test_rejects_protected_and_duplicate_names(self):
        for name in (".env","../settings.json","src/startup_updater.py","src/STARTUP_UPDATER.py","SRC/app.py","data/private.json",
                     "assets/../README.md","assets/CON.txt","assets/config.txt:stream"):
            with TemporaryDirectory() as temp:
                folder=Path(temp)
                with self.assertRaises(ValueError):
                    u.extract(self.bundle(folder,[(name,"ignored")]),folder/"stage")

    def test_only_retires_unchanged_managed_files_and_can_rollback(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            app=folder/"installed"
            (app/"src").mkdir(parents=True)
            (app/".env").write_text("keep me")
            (app/"src/app.py").write_text("old app")
            obsolete=app/"src/obsolete.py"
            obsolete.write_text("old")
            edited=app/"src/edited.py"
            edited.write_text("original")
            previous={"sequence":1,"files":{"src/obsolete.py":u.digest(obsolete),"src/edited.py":u.digest(edited)}}
            edited.write_text("edited locally")
            stage=folder/"stage"
            files=u.extract(self.bundle(folder),stage)
            work=folder/"work"
            self.assertEqual(u.install(app,work,stage,previous,{"sequence":2,"files":files}),1)
            self.assertFalse(obsolete.exists())
            self.assertEqual(edited.read_text(),"edited locally")
            self.assertEqual((app/".env").read_text(),"keep me")
            self.assertTrue(u.restore(app,work))
            self.assertEqual((app/"src/app.py").read_text(),"old app")
            self.assertEqual(obsolete.read_text(),"old")
            self.assertFalse((app/"src/server.py").exists())

    def test_persisted_commit_is_not_rolled_back(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            app=folder/"installed"
            app.mkdir()
            stage=folder/"stage"
            work=folder/"work"
            files=u.extract(self.bundle(folder),stage)
            result={"sequence":1,"files":files}
            u.install(app,work,stage,{"sequence":0,"files":{}},result)
            u.atomic(work/"state.json",json.dumps(result).encode("ascii"))
            self.assertFalse(u.restore(app,work))
            self.assertTrue((app/"src/app.py").exists())

    def test_missing_key_does_not_contact_release_host(self):
        with TemporaryDirectory() as temp,patch("startup_updater.download") as download:
            self.assertIsNone(u.check_updates(Path(temp),Path(temp)))
            download.assert_not_called()

    def test_release_flow_enforces_sequence_runtime_and_package_checksum(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            app=folder/"app"
            (app/"requirements").mkdir(parents=True)
            (app/u.LOCK).write_text("runtime")
            (app/u.KEY).write_text("mocked key")
            work=folder/"work"
            bundle=self.bundle(folder)
            manifest={"sequence":5,"tag":"v1.2.0","size":bundle.stat().st_size,
                      "sha256":u.digest(bundle),"runtime_sha256":u.digest(app/u.LOCK)}
            requests=[]
            def serve(url,path,limit):
                requests.append(url)
                if url.endswith(u.MANIFEST):
                    path.write_text(json.dumps(manifest))
                elif url.endswith(u.SIGNATURE):
                    path.write_bytes(b"verified separately")
                else:
                    self.assertIn("/download/v1.2.0/",url)
                    path.write_bytes(bundle.read_bytes())
            with patch("startup_updater.download",side_effect=serve),patch("startup_updater.verify_signature") as verify:
                result,tag,removed=u.check_updates(app,work)
                self.assertEqual((result["sequence"],tag,removed),(5,"v1.2.0",0))
                self.assertEqual(verify.call_count,1)
                self.assertTrue((app/"src/app.py").is_file())
                u.atomic(work/"state.json",json.dumps(result).encode("ascii"))
                self.assertFalse(u.restore(app,work))
                requests.clear()
                self.assertIsNone(u.check_updates(app,work))
                self.assertFalse(any(url.endswith(".zip") for url in requests))
                manifest["sequence"]=6
                manifest["sha256"]="0"*64
                with self.assertRaisesRegex(ValueError,"checksum"):
                    u.check_updates(app,work)
                self.assertEqual(u.state(work/"state.json")["sequence"],5)
                manifest["runtime_sha256"]="0"*64
                with self.assertRaisesRegex(ValueError,"new prerequisites"):
                    u.check_updates(app,work)
                self.assertEqual(u.state(work/"state.json")["sequence"],5)

    def test_windows_verifies_a_real_signature_and_refuses_tampering(self):
        if os.name!="nt":
            self.skipTest("Windows verification")
        with TemporaryDirectory() as temp:
            root=Path(temp)
            manifest=root/"manifest.json"
            manifest.write_bytes(b'{"sequence":1}')
            ps=r"""
$ErrorActionPreference='Stop'
$key=[System.Security.Cryptography.RSACryptoServiceProvider]::new(2048)
$key.PersistKeyInCsp=$false
try {
    [IO.File]::WriteAllText('trusted.xml',$key.ToXmlString($false))
    $oid=[System.Security.Cryptography.CryptoConfig]::MapNameToOID('SHA256')
    [IO.File]::WriteAllBytes('manifest.sig',$key.SignData([IO.File]::ReadAllBytes('manifest.json'),$oid))
} finally {$key.Dispose()}
"""
            shell=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32/WindowsPowerShell/v1.0/powershell.exe"
            subprocess.run([str(shell),"-NoProfile","-NonInteractive","-Command",ps],cwd=root,check=True,timeout=15)
            u.verify_signature(root)
            manifest.write_bytes(b'{"sequence":2}')
            with self.assertRaises(ValueError):
                u.verify_signature(root)
