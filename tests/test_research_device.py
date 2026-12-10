import json,os
from pathlib import Path
import tempfile,unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
import research_cloud as cloud
import research_device as dev

BASE="https://research.example.workers.dev"
READER="a"*64
WRITER="b"*64
NAME="SameName"
HISTORY={"v":1,"more":False,"items":[{"v":1,"received":1700000000000,
    "platforms":[["YouTube Shorts",1]],"traits":[[0,0]]*6,"status":"pending","accepted":None,"added":None}]}

@unittest.skipUnless(os.name=="nt","Windows device encryption")
class DeviceHistoryTest(unittest.TestCase):
    def test_windows_key_is_encrypted_stable_and_distinct_for_same_nickname(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"EZPROP_DEVICE_RESEARCH":"1"}):
            def use(folder):
                return patch.dict(os.environ,{"EZPROP_STORAGE":str(Path(d)/folder)})
            with use("a"), patch.object(cloud,"_call",return_value=b'{"v":2,"n":0}'):
                cloud.connect(BASE,READER,WRITER,username=NAME)
                a=dev.device_key(BASE)
                keyfile=next((Path(d)/"a"/"research-devices").glob("*.dpapi"))
                self.assertNotIn(a.encode(),keyfile.read_bytes())
                cloud.disconnect()
                cloud.connect(BASE,READER,WRITER,username=NAME)
                self.assertEqual(dev.device_key(BASE),a)
                self.assertIsNone(dev.device_key("https://other.example.workers.dev"))
            with use("b"), patch.object(cloud,"_call",return_value=b'{"v":2,"n":0}'):
                cloud.connect(BASE,READER,WRITER,username=NAME)
                self.assertNotEqual(dev.device_key(BASE),a)
            with use("a"), patch.object(cloud,"_call",return_value=json.dumps(HISTORY).encode()) as network:
                self.assertEqual(dev.history(BASE),(HISTORY["items"],False))
                network.assert_called_once_with(BASE,"READER","/v1/device-history",max_size=32768,device=a)
            with use("a"), patch.object(cloud,"_call") as network:
                cloud.submit(BASE,b'{"fixture":true}')
                self.assertEqual(network.call_args.kwargs["device"],a)
                self.assertNotIn(NAME,str(network.call_args))
    def test_duplicate_message_does_not_replace_local_connection(self):
        from urllib.error import HTTPError
        with patch.object(dev,"device_key",return_value="d"*64), \
             patch.object(cloud,"_save") as save, \
             patch.object(cloud.request,"build_opener") as opener:
            response=opener.return_value.open
            response.side_effect=[self._approved_response(),
                HTTPError(BASE,409,"Conflict",{},None)]
            with self.assertRaisesRegex(ValueError,"username is already taken"):
                cloud.connect(BASE,READER,WRITER,username=NAME)
            save.assert_not_called()
    @staticmethod
    def _approved_response():
        from unittest.mock import MagicMock
        response=MagicMock()
        response.__enter__.return_value.status=200
        response.__enter__.return_value.read.return_value=b'{"v":2,"n":0}'
        return response

    def test_history_ui_loads_only_on_request(self):
        with patch.dict(os.environ,{"EZPROP_DEVICE_RESEARCH":"1"}), \
             patch.object(cloud,"connection_username",return_value=NAME), \
             patch.object(cloud,"origin",return_value=BASE), \
             patch.object(dev,"history",return_value=(HISTORY["items"],False)) as fetch:
            app=AppTest.from_string("from research_library_panel import device_history_panel\ndevice_history_panel()").run()
            self.assertFalse(app.exception)
            fetch.assert_not_called()
            app.button(key="device-research-history").click().run()
            self.assertFalse(app.exception)
            fetch.assert_called_once_with(BASE)
            self.assertIn("Download my research summaries",[b.proto.label for b in app.get("download_button")])
