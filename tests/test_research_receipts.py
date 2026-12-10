import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

import research_receipts as r
import research_cloud as c


class ReceiptTest(TestCase):
    def test_private_fields_and_counts(self):
        value=dict(v=1,received=1800000000000,platforms=[["PeerTube",3]],traits=[[1,2]]*6,
                   status="approved",accepted=2,added=1)
        data=json.dumps(value).encode()
        self.assertEqual(r.parse(data)["added"],1)
        for edit in (dict(key="secret"),dict(accepted=4),dict(status="pending"),dict(traits=[[3,4]]*6)):
            with self.assertRaises(ValueError):
                r.parse(json.dumps(dict(value,**edit)).encode())

    def test_submission_uses_reserved_handle(self):
        with patch.object(r,"reserve",return_value=("ezprop-contribution-"+"1"*32+".json","2"*64)), patch.object(c,"_call") as call:
            c.submit("https://research.test.workers.dev",b"{}",learning=True)
            self.assertEqual(call.call_args.args[2],"/v1/learning/contributions")
            self.assertEqual(call.call_args.kwargs["receipt"][1],"2"*64)

    @skipUnless(os.name == "nt", "Private receipts use Windows DPAPI")
    def test_approved_receipt_is_encrypted_cached_and_not_refetched(self):
        value = dict(v=1, received=1800000000000, platforms=[["PeerTube", 3]],
                     traits=[[1, 2]] * len(r.SPECS), status="approved", accepted=2, added=1)
        origin = "https://research.test.workers.dev"
        with TemporaryDirectory() as directory, patch.object(r, "root", return_value=Path(directory)):
            name, key = r.reserve(origin)
            receipt = Path(directory) / name
            self.assertNotIn(key.encode("ascii"), receipt.read_bytes())
            self.assertEqual(r.results(), ([], 0))
            with patch.object(c, "_call", return_value=json.dumps(value).encode()) as fetch:
                self.assertEqual(r.results(refresh=True), ([value], 0))
                self.assertEqual(fetch.call_args.kwargs["receipt"], (name, key))
                self.assertIs(fetch.call_args.kwargs["receipt_only"], True)
                self.assertEqual(r.results(refresh=True), ([value], 0))
                fetch.assert_called_once()
            self.assertNotIn(key.encode("ascii"), receipt.read_bytes())
            self.assertNotIn(b"PeerTube", receipt.read_bytes())
            self.assertEqual([p.name for p in receipt.parent.iterdir()], [name])
            receipt.write_bytes(b"unreadable fixture")
            with patch.object(c, "_call") as fetch:
                self.assertEqual(r.results(refresh=True), ([], 0))
                fetch.assert_not_called()
