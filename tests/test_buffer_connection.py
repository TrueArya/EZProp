import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from starlette.requests import Request

import buffer_connection as b


def req(query="", cookie="", host="localhost:5443"):
    return Request({"type": "http", "headers": [(b"host", host.encode()), (b"cookie", cookie.encode())],
                    "query_string": query.encode()})


class BufferConnectionTest(unittest.TestCase):
    def test_oauth_rejects_wrong_browser_or_state_and_consumes_code_once(self):
        with patch.dict(os.environ, {"BUFFER_OAUTH_CLIENT_ID": "test", "BUFFER_OAUTH_ORIGIN": "https://localhost:5443"}):
            start = b.start(req())
            self.assertEqual(start.status_code, 303)
            self.assertIn("Secure", start.headers["set-cookie"])
            self.assertIn("HttpOnly", start.headers["set-cookie"])
            cookie = start.headers["set-cookie"].split(";", 1)[0]
            args = parse_qs(urlsplit(start.headers["location"]).query)
            self.assertEqual(args["code_challenge_method"], ["S256"])
            self.assertEqual(args["scope"], ["account:read posts:write assets:write"])
            query = urlencode({"state": args["state"][0], "code": "test-code"})
            with patch("buffer_connection.requests.post") as send:
                self.assertIn("not_connected", b.callback(req(query)).headers["location"])
                self.assertIn("not_connected", b.callback(req("state=bad&code=test", cookie)).headers["location"])
                send.assert_not_called()
                send.return_value = Mock(status_code=200)
                send.return_value.json.return_value = {"access_token": "synthetic", "expires_in": 600}
                self.assertEqual(b.callback(req(query, cookie)).headers["location"], "/?buffer=connected")
                self.assertEqual(b.callback(req(query, cookie)).headers["location"], "/?buffer=not_connected")
                self.assertEqual(send.call_count, 1)
                self.assertNotIn("client_secret", send.call_args.kwargs["data"])
            browser = cookie.split("=", 1)[1]
            self.assertEqual(b.token_for(browser), "synthetic")
            b.forget(browser)
            self.assertIsNone(b.token_for(browser))
            self.assertEqual(b.start(req(host="wrong.example")).status_code, 404)
