"""Private submission receipts on the contributing Windows installation."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile
from uuid import uuid4

import research_cloud as cloud
from research_curator import SUBMISSION
from research_patterns import SPECS

CAP=1536


def root():
    from workspace import storage
    return storage() / "research-receipts"


def _write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    encrypted=cloud._windows_crypt(json.dumps(value,separators=(",",":")).encode("ascii"),True)
    with NamedTemporaryFile(dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        f.write(encrypted)
    try:
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def _read(path):
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size>8192:
            return None
        data=json.loads(cloud._windows_crypt(path.read_bytes()))
        if not isinstance(data,dict) or not cloud.ORIGIN_RE.fullmatch(data.get("origin","")) or not cloud.KEY_RE.fullmatch(data.get("key","")):
            return None
        return data
    except (OSError,ValueError,TypeError):
        return None


def reserve(origin):
    if os.name!="nt":
        return None
    name=f"ezprop-contribution-{uuid4().hex}.json"
    key=secrets.token_hex(32)
    _write(root()/name,{"origin":origin,"key":key,"report":None})
    return name,key


def parse(raw):
    v=json.loads(raw)
    if (not isinstance(v,dict) or set(v)!={"v","received","platforms","traits","status","accepted","added"}
            or type(v["v"]) is not int or v["v"]!=1 or type(v["received"]) is not int or not 0<=v["received"]<5_000_000_000_000
            or v["status"] not in ("pending","approved","rejected")
            or not isinstance(v["platforms"],list) or not 1<=len(v["platforms"])<=3
            or not isinstance(v["traits"],list) or len(v["traits"])!=len(SPECS)):
        raise ValueError("Invalid private result.")
    from research_library import PLATFORMS
    for r in v["platforms"]:
        if not isinstance(r,list) or len(r)!=2 or r[0] not in PLATFORMS or type(r[1]) is not int or not 1<=r[1]<=25000:
            raise ValueError("Invalid contribution totals.")
    sent=sum(r[1] for r in v["platforms"])
    if sent>25000 or len({r[0] for r in v["platforms"]})!=len(v["platforms"]):
        raise ValueError("Invalid contribution totals.")
    for r in v["traits"]:
        if not isinstance(r,list) or len(r)!=2 or not all(type(n) is int for n in r) or not 0<=r[0]<=r[1]<=sent:
            raise ValueError("Invalid editing totals.")
    accepted,added=v["accepted"],v["added"]
    if v["status"]=="pending":
        if accepted is not None or added is not None:
            raise ValueError("Invalid pending totals.")
    elif (type(accepted) is not int or type(added) is not int or not 0<=added<=accepted<=sent
            or (v["status"]=="rejected" and accepted!=0)):
        raise ValueError("Invalid review totals.")
    return v


def results(refresh=False):
    folder=root()
    if not folder.is_dir() or folder.is_symlink():
        return [],0
    rows, failed, pulls = [],0,0
    paths=sorted((p for p in folder.glob("ezprop-contribution-*.json") if SUBMISSION.fullmatch(p.name)),
                 key=lambda p:p.stat().st_mtime, reverse=True)[:25]
    for path in paths:
        rec=_read(path)
        if not rec:
            continue
        report=rec.get("report")
        if refresh and pulls<6 and (not report or report["status"]=="pending"):
            pulls+=1
            try:
                raw=cloud._call(rec["origin"],"CONTRIBUTOR","/v1/contribution-results",max_size=CAP,timeout=2,
                                receipt=(path.name,rec["key"]),receipt_only=True)
                report=parse(raw)
                rec["report"]=report
                _write(path,rec)
            except (OSError,ValueError):
                failed+=1
        if report:
            try:
                report=parse(json.dumps(report).encode())
                rows.append(report)
            except (TypeError,ValueError):
                pass
    return rows,failed


def format_time(value):
    return datetime.fromtimestamp(value/1000,timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
