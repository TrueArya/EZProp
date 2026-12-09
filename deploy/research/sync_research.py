"""Private EZProp Cloudflare R2 pilot. Requires a scoped token for the chosen command."""
import argparse
from getpass import getpass
import os
from pathlib import Path
import re
import sys
from urllib import error, request
from urllib.parse import urlsplit
from uuid import uuid4

NAME = re.compile(r"ezprop-contribution-[a-f0-9]{32}\.json\Z")
TOKEN = re.compile(r"[a-f0-9]{64}\Z")

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def http(base, key, method, path, cap=0, body=None, name=None, conflict_ok=False):
    headers = {"Authorization": "Bearer " + key, "User-Agent": "EZProp-Research/1.0"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if name:
        headers["X-EZProp-Bundle"] = name
    try:
        with request.build_opener(NoRedirect()).open(
            request.Request(base+path, data=body, headers=headers, method=method), timeout=12
        ) as resp:
            data=resp.read(cap+1)
            if len(data)>cap:
                raise ValueError("Cloudflare reply exceeds the research size limit.")
            return data
    except error.HTTPError as exc:
        if conflict_ok and exc.code == 409:
            return None
        raise OSError(f"Research transfer rejected (HTTP {exc.code}).") from None
    except error.URLError:
        raise OSError("Could not connect to the private research gateway.") from None

def read_file(path, cap):
    if not path.is_file() or path.is_symlink():
        raise ValueError("Use a regular local JSON file.")
    with path.open("rb") as f:
        data=f.read(cap+1)
    if len(data)>cap:
        raise ValueError("Research bundle exceeds the size limit.")
    return data

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app", required=True, type=Path, help="EZProp test checkout")
    p.add_argument("--origin", required=True, help="Exact HTTPS workers.dev origin")
    sub=p.add_subparsers(dest="mode",required=True)
    for mode in ("pull","submit","publish"):
        s=sub.add_parser(mode)
        s.add_argument("file",type=Path)
    curator=sub.add_parser("curate")
    curator.add_argument("vault",type=Path,help="Owner-only local working folder")
    curator.add_argument("--allow-platform",action="append",required=True)
    a=p.parse_args()
    origin=urlsplit(a.origin)
    if (origin.scheme!="https" or not origin.hostname or not re.fullmatch(
        r"[a-z0-9-]+\.[a-z0-9-]+\.workers\.dev",origin.hostname)
        or origin.netloc!=origin.hostname or origin.path not in ("","/") or origin.query or origin.fragment):
        p.error("Use only the exact HTTPS workers.dev origin for this pilot.")
    base="https://"+origin.hostname
    sys.path.insert(0,str(a.app.resolve()/"src"))
    from research_library import MAX_BYTES, MAX_SHARED_BYTES, encode, read_bundle, write_bundle
    import research_counts as counts
    names={"pull":"READER","submit":"CONTRIBUTOR","publish":"CURATOR","curate":"CURATOR"}
    secret=os.environ.get("EZPROP_R2_"+names[a.mode]+"_KEY") or getpass("Scoped research key (not echoed): ")
    if not TOKEN.fullmatch(secret):
        p.error("Invalid scoped research key format.")
    if a.mode=="pull":
        data=http(base,secret,"GET","/v1/approved",counts.MAX_METADATA_BYTES)
        a.file.parent.mkdir(parents=True,exist_ok=True)
        a.file.write_bytes(counts.encode(counts.decode_cloud(data)))
        print("Approved research refreshed.")
    elif a.mode=="submit":
        rows=read_bundle(read_file(a.file,MAX_BYTES))
        if not rows:
            raise ValueError("No eligible public observations to submit.")
        name=f"ezprop-contribution-{uuid4().hex}.json"
        http(base,secret,"POST","/v1/contributions",body=encode(rows),name=name)
        print("Opt-in research sent for review. Nothing was added to the approved library.")
    elif a.mode=="publish":
        data=read_file(a.file,counts.MAX_METADATA_BYTES)
        http(base,secret,"PUT","/v1/curator/approved",body=counts.encode(counts.decode(data)))
        print("Approved research snapshot published to authorized readers.")
    else:
        import json
        from research_curator import tick
        root=a.vault.resolve()
        inbox, approved, ledger = root/"inbox", root/"approved"/"approved.json", root/"curator"/"ledger.sqlite3"
        for d in (inbox,approved.parent,ledger.parent):
            d.mkdir(parents=True,exist_ok=True)
        keys=json.loads(http(base,secret,"GET","/v1/curator/inbox",8192))
        if (not isinstance(keys,list) or len(keys)>100 or
           not all(isinstance(k,str) and NAME.fullmatch(k) for k in keys)):
            raise ValueError("Invalid curator inbox list.")
        for key in keys:
            path=inbox/key
            if path.exists():
                continue
            data=http(base,secret,"GET","/v1/curator/inbox/"+key,MAX_BYTES)
            write_bundle(path,read_bundle(data))
        result=tick(inbox,approved,ledger,a.allow_platform)
        if approved.is_file():
            snapshot=read_bundle(read_file(approved,MAX_SHARED_BYTES),snapshot=True)
            http(base,secret,"PUT","/v1/curator/approved",body=counts.encode(counts.approved_count(snapshot)))
        print(json.dumps(result))
if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError) as exc:
        sys.exit(str(exc))
