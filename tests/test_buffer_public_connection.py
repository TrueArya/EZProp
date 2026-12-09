import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit
import buffer_connection as b
from test_buffer_connection import req


class BufferPublicConnectionTest(unittest.TestCase):
    def test_public_callback_keeps_pkce_and_checks_exact_loopback_host(self):
        callback = "https://example.org/ezprop/buffer/callback.html"
        with patch.dict("os.environ",{
            "BUFFER_OAUTH_CLIENT_ID":"public",
            "BUFFER_OAUTH_REDIRECT_URI":callback,
            "EZPROP_LOCAL_PORT":"5014",
        }):
            self.assertEqual(b.start(req(host="example.org")).status_code,404)
            start=b.start(req(host="localhost:5014"))
            args=parse_qs(urlsplit(start.headers["location"]).query)
            self.assertEqual(args["redirect_uri"],[callback])
            self.assertEqual(args["code_challenge_method"],["S256"])
            self.assertTrue(args["state"][0].startswith("ezp1.5014."))
            cookie=start.headers["set-cookie"].split(";",1)[0]
            query=urlencode({"state":args["state"][0],"code":"fixture"})
            with patch.object(b.requests, "post") as request:
                self.assertIn("not_connected",b.callback(req(query,host="localhost:5014")).headers["location"])
                request.assert_not_called()
                request.return_value=Mock(status_code=200)
                request.return_value.json.return_value={"access_token":"fixture","expires_in":600}
                result=b.callback(req(query,cookie,host="localhost:5014"))
                self.assertEqual(result.headers["location"],"/?buffer=connected")
                self.assertEqual(request.call_args.kwargs["data"]["redirect_uri"],callback)
                self.assertIn("code_verifier",request.call_args.kwargs["data"])
                self.assertNotIn("client_secret",request.call_args.kwargs["data"])
            b.forget(cookie.split("=",1)[1])
