import io
import os
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from creator_stock import _media_url, _parse, fetch_asset
from video_creator import Media


def page(license_name="Public domain",license_code="pd",url="",restricted=""):
    meta={"License":{"value":license_code},"LicenseShortName":{"value":license_name},
          "Artist":{"value":"<b>Test Author</b>"},"Restrictions":{"value":restricted}}
    if url: meta["LicenseUrl"]={"value":url}
    return {"title":"File:A useful scene.jpg","imageinfo":[{"mime":"image/jpeg","mediatype":"BITMAP",
        "size":2048,"width":1080,"height":720,"extmetadata":meta,
        "url":"https://upload.wikimedia.org/wikipedia/commons/a/ab/x.jpg?utm_source=commons"}]}


class CommonsSearchTest(TestCase):
    def test_license_rules_and_tracking_removal(self):
        image=_parse(page(),"Images")
        self.assertEqual(image.license,"Public domain")
        self.assertEqual(image.author,"Test Author")
        self.assertNotIn("?",image.download_url)
        for x in (page("Unknown","unknown"), page(restricted="Personality rights"),
                  page("CC BY-SA","cc-by-sa-4.0","https://creativecommons.org/licenses/by-sa/4.0/")):
            self.assertIsNone(_parse(x,"Images"))
        cc=_parse(page("CC BY 4.0","cc-by-4.0","https://creativecommons.org/licenses/by/4.0/"),"Images")
        self.assertIn("Test Author",cc.credit())
        self.assertIn("https://creativecommons.org/licenses/by/4.0/",cc.credit())
        for bad in ("http://upload.wikimedia.org/wikipedia/commons/a.jpg",
                    "https://upload.wikimedia.org.example/wikipedia/commons/x",
                    "https://upload.wikimedia.org/wikipedia/commons/../secret",
                    "https://upload.wikimedia.org/wikipedia/commons/%2e%2e/x"):
            self.assertIsNone(_media_url(bad))

    def test_met_requires_explicit_public_domain_an_official_image_and_attribution(self):
        from creator_stock import _met_item
        image = {"title":"Vase", "objectID":42, "isPublicDomain":True, "artistDisplayName":"Test Artist",
                 "primaryImageSmall":"https://images.metmuseum.org/CRDImages/as/web-large/vase.jpg"}
        item = _met_item(image, 42)
        self.assertIn("Met Open Access", item.credit())
        self.assertEqual(item.license, "CC0")
        self.assertIsNone(_met_item({**image, "isPublicDomain":False}, 42))
        self.assertIsNone(_met_item({**image, "primaryImageSmall":"https://images.metmuseum.org/CRDImages/%2e%2e/a.jpg"},42))
        self.assertIsNone(_met_item({**image, "primaryImageSmall":"https://images.metmuseum.org.example/CRDImages/a.jpg"},42))

    def test_video_format_and_size(self):
        fixture=page()
        fixture["title"]="File:test.webm"
        fixture["imageinfo"][0].update(mime="video/webm",mediatype="VIDEO",
            url="https://upload.wikimedia.org/wikipedia/commons/a/ab/test.webm")
        video=_parse(fixture,"Videos")
        with patch("creator_stock._read",return_value=b"\x1a\x45\xdf\xa3demo"):
            self.assertEqual(fetch_asset(video).name,"commons.webm")
        fixture["imageinfo"][0]["size"]=21*1024**2
        self.assertIsNone(_parse(fixture,"Videos"))


@skipUnless(os.name=="nt","Windows creator preview")
class CommonsCreateAppTest(TestCase):
    def test_add_source_to_second_scene_and_download_credits(self):
        from streamlit.testing.v1 import AppTest
        item=_parse(page("CC BY 4.0","cc-by-4.0","https://creativecommons.org/licenses/by/4.0/"),"Images")
        pic=Media("commons.jpg",b"fixture",item.credit(),True)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"EZPROP_LOCAL":"1","EZPROP_SERVER":"1",
                "EZPROP_STORAGE":d,"EZPROP_SHORTS_RESEARCH":"0"}),patch("workspace.DATA",Path(d)/"projects"), \
                patch("video_creator_panel.search",return_value=[item]),patch("video_creator_panel.fetch_asset",return_value=pic):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"src"/"app.py"))
            app.session_state["page"]="Create video"
            app.run()
            self.assertFalse(app.exception)
            app.button(key="create-example").click().run()
            app.text_input(key="create-stock-query").set_value("A useful scene")
            next(w for w in app.button if w.label=="Search reusable media").click().run()
            ids=app.session_state["create-scenes"]
            app.selectbox(key="create-stock-target").select(ids[1]).run()
            app.button(key="create-use-stock").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["create-stock-assets"],{ids[1]:pic})
            def make(scenes,root,*args,**kwargs):
                folder=root/"preview"
                folder.mkdir()
                (folder/"video.mp4").write_bytes(b"a fixture")
                (folder/"credits.txt").write_text(scenes[1].visual.credit,encoding="utf-8")
                return folder,8.
            self.assertFalse(app.checkbox(key="create-end-credits").value)
            with patch("video_creator_panel.build",side_effect=make):
                app.button(key="create-render").click().run()
            self.assertFalse(app.exception)
            downloads=app.get("download_button")
            self.assertEqual(len(downloads),2)
            self.assertTrue(next(item for item in downloads if item.proto.label=="Download MP4").proto.disabled)
            checkbox=next(item for item in app.checkbox if "include these credits" in item.label)
            checkbox.check().run()
            self.assertFalse(next(item for item in app.get("download_button") if item.proto.label=="Download MP4").proto.disabled)
