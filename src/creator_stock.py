"""Bounded, opt-in search and retrieval of reusable Wikimedia Commons media."""
from dataclasses import dataclass
import json
import re
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import URLError

API = "https://commons.wikimedia.org/w/api.php"
UA = "EZPropCreator/0.1 (https://github.com/TrueArya/EZProp; reuse search)"
MAX_BYTES = 20 * 1024 * 1024
MIME = {"image/jpeg": ".jpg", "image/png": ".png", "video/webm": ".webm",
        "video/ogg": ".ogv", "application/ogg": ".ogv", "video/mp4": ".mp4"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def _valid_url(url, host, prefix):
    if not isinstance(url,str) or len(url)>1500 or any(c.isspace() for c in url) or "\\" in url:
        return False
    try:
        u=urlsplit(url)
        return (u.scheme=="https" and u.netloc==host and u.path.startswith(prefix)
                and not u.query and not u.fragment)
    except ValueError:
        return False


def _media_url(url):
    if not isinstance(url,str) or len(url)>1500:
        return None
    try:
        u=urlsplit(url)
        clean=u._replace(query="",fragment="").geturl()
        host=u.netloc
        prefix="/wikipedia/commons/thumb/" if host=="thumb.wikimedia.org" else "/wikipedia/commons/"
        path=unquote(u.path)
        if (host in {"upload.wikimedia.org","thumb.wikimedia.org"} and _valid_url(clean,host,prefix)
                and not any(x in (".","..") for x in path.split("/"))
                and not any(ord(c)<32 or c=="\\" for c in path)):
            return clean
    except ValueError:
        pass
    return None


def _read(url, limit):
    req=Request(url,headers={"User-Agent":UA})
    with build_opener(_NoRedirect).open(req,timeout=12) as response:
        if response.headers.get("Content-Length","").isdigit() and int(response.headers["Content-Length"])>limit:
            raise ValueError("This file is too large for the preview.")
        data=response.read(limit+1)
    if not data or len(data)>limit:
        raise ValueError("The response was empty or too large.")
    return data


class _Plain(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts=[]
    def handle_data(self,data):
        self.parts.append(data)


def _plain(raw, limit=160):
    p=_Plain()
    p.feed(str(raw)[:2500])
    clean="".join(c for c in " ".join(p.parts) if c.isprintable() or c.isspace())
    return " ".join(clean.split())[:limit]


@dataclass(frozen=True)
class Stock:
    title: str
    author: str
    license: str
    license_url: str
    source: str
    download_url: str
    suffix: str
    notices: tuple[str,...] = ()

    def credit(self):
        return f"{self.title} — {self.author}\n{self.license}" + (
            f": {self.license_url}" if self.license_url else ""
        ) + f"\nSource: {self.source}" + "".join("\n"+notice for notice in self.notices)


def _parse(page, kind):
    if not isinstance(page,dict):
        return None
    title=page.get("title","")
    files=page.get("imageinfo") or []
    if not isinstance(title,str) or not title.startswith("File:") or not files or not isinstance(files[0],dict):
        return None
    info=files[0]
    data=info.get("extmetadata",{})
    if not isinstance(data,dict): return None
    def meta(field):
        value=data.get(field,{})
        return value.get("value","") if isinstance(value,dict) else ""
    name=_plain(meta("LicenseShortName"))
    url=meta("LicenseUrl")
    artist=_plain(meta("Artist"))
    if _plain(meta("Restrictions")):
        return None
    if name in ("Public domain","PD") and _plain(meta("License")).casefold() in ("pd","public-domain"):
        license_name, license_url = "Public domain",""
    elif isinstance(url,str) and re.fullmatch(r"https?://creativecommons\.org/publicdomain/zero/1\.0/?",url):
        license_name, license_url = "CC0 1.0","https://creativecommons.org/publicdomain/zero/1.0/"
    elif isinstance(url,str) and (match:=re.fullmatch(r"https?://creativecommons\.org/licenses/by/(2\.0|2\.5|3\.0|4\.0)/?",url)) and artist:
        license_name, license_url = f"CC BY {match[1]}", f"https://creativecommons.org/licenses/by/{match[1]}/"
    else:
        return None
    suffix=MIME.get(info.get("mime"))
    if kind=="Images":
        original_suffix=PathlessSuffix(title)
        if original_suffix==".svg" and info.get("thumbmime")=="image/png":
            suffix=".png"
        if suffix not in (".jpg",".png"): return None
        size,w,h=info.get("size"),info.get("width"),info.get("height")
        if all(type(n) is int and n>0 for n in (size,w,h)) and size<=MAX_BYTES and w*h<=12_000_000 and original_suffix!=".svg":
            url=_media_url(info.get("url"))
        else:
            url=_media_url(info.get("thumburl"))
    else:
        if suffix not in (".mp4",".webm",".ogv") or info.get("mediatype")!="VIDEO":
            return None
        size=info.get("size")
        if type(size) is not int or size>MAX_BYTES: return None
        url=_media_url(info.get("url"))
    if url is None:
        return None
    notices=tuple(f"{label}: {value}" for field,label in (
        ("Attribution","Requested credit"),("CopyrightNotice","Copyright notice"),
        ("LicenseNotice","License notice"),("Disclaimer","Disclaimer"))
        if (value:=_plain(meta(field),500)))
    return Stock(_plain(title[5:]),artist or "See source for creator",license_name,license_url,
                 "https://commons.wikimedia.org/wiki/"+quote(title.replace(" ","_"),safe=":"),url,suffix,notices)


def PathlessSuffix(name):
    return "."+name.rsplit(".",1)[-1].lower() if "." in name else ""


def search(query,kind):
    query=" ".join(query.split())
    if kind not in ("Images","Videos") or not 2<=len(query)<=100:
        raise ValueError("Enter a search from 2 to 100 characters.")
    query=f"{query} filetype:{'video' if kind=='Videos' else 'bitmap'}"
    params={"action":"query","format":"json","formatversion":2,"generator":"search","gsrnamespace":6,
            "gsrsearch":query,"gsrlimit":36,"prop":"imageinfo",
            "iiprop":"url|mime|mediatype|size|extmetadata","iiextmetadatafilter":"License|LicenseShortName|LicenseUrl|Artist|Restrictions|Attribution|CopyrightNotice|LicenseNotice|Disclaimer"}
    if kind=="Images": params["iiurlwidth"]=960
    try:
        result=json.loads(_read(API+"?"+urlencode(params),1_600_000))
        if "error" in result: raise ValueError("Commons rejected the request.")
        pages=result.get("query",{}).get("pages",[])
        rows=(item for p in sorted(pages,key=lambda p:p.get("index",999)) if (item:=_parse(p,kind)))
        from itertools import islice
        return list(islice(rows,12))
    except (OSError,URLError,ValueError,TypeError,AttributeError) as exc:
        raise ValueError("Wikimedia Commons search is temporarily unavailable.") from exc


def fetch_asset(item):
    from video_creator import Media, _validate_media
    if not isinstance(item,Stock) or _media_url(item.download_url)!=item.download_url:
        raise ValueError("This source could not be verified.")
    try:
        data=_read(item.download_url,MAX_BYTES)
    except (OSError,URLError) as exc:
        raise ValueError("Commons could not supply this file. Try another result.") from exc
    asset=Media("commons"+item.suffix,data,item.credit(),item.license.startswith("CC BY "))
    _validate_media(asset,"visual")
    return asset
