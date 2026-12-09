"""Bounded, opt-in search and retrieval of reusable Wikimedia Commons media."""
from dataclasses import dataclass
import json
import re
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import URLError

API = "https://commons.wikimedia.org/w/api.php"
MET_API = "https://collectionapi.metmuseum.org/public/collection/v1"
MET_IMAGE_HOST = "images.metmuseum.org"
MET_CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
UA = "EZPropCreator/0.1 (https://github.com/TrueArya/EZProp; reuse search)"
MAX_BYTES = 20 * 1024 * 1024
MIME = {"image/jpeg": ".jpg", "image/png": ".png", "video/webm": ".webm",
        "video/ogg": ".ogv", "application/ogg": ".ogv", "video/mp4": ".mp4",
        "audio/ogg": ".ogg", "audio/opus": ".ogg", "audio/mpeg": ".mp3",
        "audio/wav": ".wav", "audio/x-wav": ".wav"}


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


def _parse(page, kind, *, study=False):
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
    elif study and isinstance(url, str) and artist and (
            match := re.fullmatch(r"https?://creativecommons\.org/licenses/by-sa/(2\.0|2\.5|3\.0|4\.0)/?", url)):
        license_name, license_url = f"CC BY-SA {match[1]}", f"https://creativecommons.org/licenses/by-sa/{match[1]}/"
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
    elif kind=="Audio":
        if info.get("mediatype")!="AUDIO":
            return None
        if info.get("mime")=="application/ogg":
            suffix=".ogg"
        size=info.get("size")
        if suffix not in (".mp3",".wav",".ogg") or type(size) is not int or not 0<size<=10*1024*1024:
            return None
        url=_media_url(info.get("url"))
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


def _met_image(url):
    if not _valid_url(url, MET_IMAGE_HOST, "/CRDImages/"):
        return None
    path = unquote(urlsplit(url).path)
    if any(part in {".", ".."} for part in path.split("/")) or any(ord(c) < 32 or c == "\\" for c in path):
        return None
    return url if path.lower().endswith((".jpg", ".jpeg")) else None


def _met_item(row, object_id):
    if not isinstance(row, dict) or row.get("isPublicDomain") is not True or row.get("objectID") != object_id:
        return None
    image = _met_image(row.get("primaryImageSmall", ""))
    source = f"https://www.metmuseum.org/art/collection/search/{object_id}"
    title = _plain(row.get("title", ""))
    if image and title:
        return Stock(title, _plain(row.get("artistDisplayName", "")) or "The Metropolitan Museum of Art",
                     "CC0", MET_CC0, source, image, ".jpg", ("Collection: Met Open Access",))
    return None


def met_search(query):
    """Only Open Access photographs explicitly marked public domain by The Met."""
    from concurrent.futures import ThreadPoolExecutor
    params = urlencode({"q": query, "hasImages": "true", "limit": 8})
    found = json.loads(_read(f"{MET_API}.1/search?{params}", 80_000))
    ids = tuple(dict.fromkeys(n for n in (found.get("objectIDs") or [])[:8]
                              if type(n) is int and 1 <= n < 10_000_000))
    def look_up(object_id):
        try:
            row = json.loads(_read(f"{MET_API}/objects/{object_id}", 250_000))
            return _met_item(row, object_id)
        except (ValueError, OSError, AttributeError):
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [item for item in pool.map(look_up, ids) if item is not None]


def search(query, kind):
    from concurrent.futures import ThreadPoolExecutor
    from itertools import islice
    query = " ".join(query.split())
    if kind not in {"Images", "Videos", "Audio"} or not 2 <= len(query) <= 100:
        raise ValueError("Enter a search from 2 to 100 characters.")
    if kind != "Images":
        return list(islice(iter_search(query, kind, page_limit=2), 24))
    with ThreadPoolExecutor(max_workers=2) as pool:
        commons = pool.submit(lambda: list(islice(iter_search(query, kind, page_limit=2), 20)))
        museum = pool.submit(met_search, query)
        items, failures = [], 0
        for task in (commons, museum):
            try:
                items.extend(task.result())
            except (OSError, ValueError, AttributeError, TypeError):
                failures += 1
        if failures == 2:
            raise ValueError("Stock search is temporarily unavailable.")
    return list({item.download_url: item for item in items}.values())


def iter_search(query, kind, *, page_limit=1, study=False):
    query = " ".join(query.split())
    formats={"Images":"bitmap","Videos":"video","Audio":"audio"}
    if kind not in formats or not 2 <= len(query) <= 100:
        raise ValueError("Enter a search from 2 to 100 characters.")
    query = f"{query} filetype:{formats[kind]}"
    params = {"action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrnamespace": 6,
              "gsrsearch": query, "gsrlimit": 36, "prop": "imageinfo",
              "iiprop": "url|mime|mediatype|size|extmetadata",
              "iiextmetadatafilter": "License|LicenseShortName|LicenseUrl|Artist|Restrictions|Attribution|CopyrightNotice|LicenseNotice|Disclaimer"}
    if kind == "Images":
        params["iiurlwidth"] = 960
    for _ in range(max(1, min(4, page_limit))):
        try:
            result = json.loads(_read(API+"?"+urlencode(params), 1_600_000))
            if "error" in result:
                raise ValueError("Commons rejected the request.")
            pages = result.get("query", {}).get("pages", [])
            for page in sorted(pages, key=lambda p: p.get("index", 999)):
                if item := _parse(page, kind, study=study):
                    yield item
            more = result.get("continue", {})
            offset = more.get("gsroffset")
            if type(offset) is not int or not params.get("gsroffset", -1) < offset <= 150:
                break
            params.update(gsroffset=offset, **{"continue": "-||"})
        except (OSError, URLError, ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Wikimedia Commons search is temporarily unavailable.") from exc


def fetch_asset(item, *, kind="visual"):
    from video_creator import MAX_MUSIC, Media, _validate_media
    if not isinstance(item,Stock):
        raise ValueError("This source could not be verified.")
    is_met = (kind == "visual" and item.license == "CC0" and item.license_url == MET_CC0
              and item.suffix == ".jpg" and _met_image(item.download_url) == item.download_url
              and bool(re.fullmatch(r"https://www\.metmuseum\.org/art/collection/search/[1-9][0-9]{0,6}", item.source)))
    if not is_met and _media_url(item.download_url) != item.download_url:
        raise ValueError("This source could not be verified.")
    try:
        data=_read(item.download_url,MAX_MUSIC if kind=="music" else MAX_BYTES)
    except (OSError,URLError) as exc:
        raise ValueError("Commons could not supply this file. Try another result.") from exc
    asset=Media(("met" if is_met else "commons")+item.suffix,data,item.credit(),item.license.startswith("CC BY "))
    _validate_media(asset,kind)
    return asset
