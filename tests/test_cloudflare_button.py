from unittest import TestCase, mock
import os
import research_cloud as cloud
from streamlit.testing.v1 import AppTest

SRC = "from research_library_panel import cloud_connection_panel\ncloud_connection_panel('settings')"

class CloudflareButtonTest(TestCase):
    def test_enrolled_device_is_one_click_and_no_keys_are_shown(self):
        with mock.patch.dict(os.environ, {"EZPROP_LOCAL":"1"}), \
                mock.patch.object(cloud,"operator_setup_available",return_value=True), \
                mock.patch.object(cloud,"connect_using_operator_setup") as connect:
            app=AppTest.from_string(SRC).run()
            self.assertFalse(app.exception)
            field=app.text_input(key="cloudflare-username-settings")
            self.assertIn("not sent to Cloudflare",field.proto.help)
            field.set_value("ClipFan_7")
            app.button(key="cloudflare-connect-settings").click().run()
            connect.assert_called_once_with(username="ClipFan_7")
            self.assertEqual(len(app.text_input),1)
            self.assertTrue(any("Connected to the approved" in x.value for x in app.success))

    def test_unenrolled_device_opens_password_form_without_uploading(self):
        with mock.patch.dict(os.environ, {"EZPROP_LOCAL":"1"}), \
                mock.patch.object(cloud,"operator_setup_available",return_value=False), \
                mock.patch.object(cloud,"connect") as connect:
            app=AppTest.from_string(SRC).run()
            app.button(key="cloudflare-connect-settings").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([x.label for x in app.text_input],
                             ["Research username (optional)","Cloudflare Worker URL","Reader key","Contributor key (optional)"])
            connect.assert_not_called()
            app.text_input(key="cloudflare-username-settings").set_value("Example_7")
            next(b for b in app.button if b.label=="Verify and connect").click().run()
            connect.assert_called_once_with("", "", "", username="Example_7")

    def test_automatic_setup_never_requires_a_contributor_key(self):
        with mock.patch.dict(os.environ, {"EZPROP_RESEARCH_ORIGIN":"https://private.example.workers.dev",
                                          "EZPROP_RESEARCH_READER_KEY":"a"*64,
                                          "EZPROP_RESEARCH_CONTRIBUTOR_KEY":"",
                                          "EZPROP_RESEARCH_CONTRIBUTOR_KEY_FILE":""}), \
                mock.patch.object(cloud,"connect") as connect:
            self.assertTrue(cloud.operator_setup_available())
            cloud.connect_using_operator_setup()
            connect.assert_called_once_with("https://private.example.workers.dev","a"*64,"",username="")
