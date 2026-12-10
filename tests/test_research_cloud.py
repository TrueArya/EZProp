import os
from unittest import TestCase, mock
import research_library as lib
import research_cloud as cloud

ORIGIN = "https://dedicated.example.workers.dev"
class CloudResearchTest(TestCase):
    def test_username_stays_in_encrypted_local_settings(self):
        with mock.patch.object(cloud, "_call", return_value=b'{"v":2,"n":0}') as network, \
                mock.patch.object(cloud, "_save") as save:
            cloud.connect(ORIGIN, "a"*64, username="  ClipFan_7 ")
            network.assert_called_once_with(ORIGIN, "READER", "/v1/approved",
                                            max_size=mock.ANY, key="a"*64)
            self.assertEqual(save.call_args.args[0]["username"], "ClipFan_7")
            with self.assertRaises(ValueError):
                cloud.connect(ORIGIN, "a"*64, username="user@example.com")
            self.assertEqual(network.call_count, 1)
            self.assertEqual(save.call_count, 1)

    def test_old_config_and_disconnect(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        old={"url":ORIGIN,"reader":"a"*64,"contributor":""}
        with TemporaryDirectory() as tmp, \
                mock.patch.object(cloud, "_config", return_value=Path(tmp)/"research.dpapi"), \
                mock.patch.object(cloud, "_windows_crypt", side_effect=lambda data, *_: data):
            cloud._save(old)
            self.assertEqual(cloud.connection_username(),"")
            self.assertEqual(cloud.role_key("READER"),"a"*64)
            cloud._save({**old,"username":"ClipFan_7"})
            self.assertEqual(cloud.connection_username(),"ClipFan_7")
            cloud.disconnect()
            self.assertEqual(cloud.connection_username(),"")
            self.assertIsNone(cloud.origin())

    def test_cloud_read_fails_back_to_local(self):
        with mock.patch.dict(os.environ, {"EZPROP_RESEARCH_ORIGIN": ORIGIN}), \
                mock.patch.object(cloud,"read",side_effect=OSError):
            rows,status=lib.shared_library()
            self.assertEqual(status,"unavailable")

    def test_approved_snapshot_is_read_only(self):
        with mock.patch.dict(os.environ, {"EZPROP_RESEARCH_ORIGIN": ORIGIN}), \
                mock.patch.object(cloud,"read",return_value=lib.encode(())), \
                mock.patch.object(cloud,"submit") as send:
            self.assertEqual(lib.shared_library()[1],"connected")
            send.assert_not_called()

    def test_upload_requires_prior_consent(self):
        day=lib.today()
        item=(lib.PLATFORMS[0],"0"*32,day,day,25,1)
        with mock.patch.dict(os.environ, {"EZPROP_RESEARCH_ORIGIN": ORIGIN, "EZPROP_RESEARCH_CONTRIBUTOR_KEY":"a"*64}), \
                mock.patch.object(lib,"enabled",return_value=True), \
                mock.patch.object(lib,"local_rows",return_value=[item]), \
                mock.patch.object(cloud,"submit") as send:
            with self.assertRaises(ValueError):
                lib.save_contribution([item[0]],permission=False)
            send.assert_not_called()
            lib.save_contribution([item[0]],permission=True)
            send.assert_called_once_with(ORIGIN, lib.encode([item]))

    def test_rejects_bad_origin(self):
        for val in ("http://a.b.workers.dev","https://a.b.workers.dev/elsewhere","https://a.b.workers.dev@fake.com"):
            with mock.patch.dict(os.environ, {"EZPROP_RESEARCH_ORIGIN":val}):
                self.assertIsNone(cloud.origin())
