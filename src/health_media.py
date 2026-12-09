"""Direct-download health media reviewed per file, never inferred from a feed or domain."""
from dataclasses import dataclass
from urllib.error import URLError


@dataclass(frozen=True)
class HealthDownload:
    title: str
    source: str
    page: str
    url: str
    thumbnail: str
    terms: str
    seconds: float


FDA_TOOLKIT = "https://www.fda.gov/food/food-allergies/faster-act-social-media-toolkit"
HEALTH_DOWNLOADS = (
    HealthDownload(
        "Sesame allergen labeling (FDA FASTER Act)",
        "FDA social media toolkit",
        FDA_TOOLKIT,
        "https://www.fda.gov/media/177525/download?attachment=",
        "https://www.fda.gov/files/FASTER-toolkit-FBIN.jpg",
        "https://www.fda.gov/about-fda/about-website/website-policies",
        8.0,
    ),
)


def health_download(url):
    return next((item for item in HEALTH_DOWNLOADS if item.url == url), None)


def fetch_health_visual(url):
    # Only exact catalog URLs may be fetched. The stock reader caps bytes, times out, and refuses redirects.
    from creator_stock import _read, MAX_BYTES
    from video_creator import Media, _validate_media

    item = health_download(url)
    if not item:
        raise ValueError("This health download isn't in the reviewed catalog.")
    try:
        data = _read(item.url, MAX_BYTES)
    except (OSError, URLError) as exc:
        raise ValueError("The original FDA download is unavailable. Try again or open the source.") from exc
    if len(data) < 12 or data[4:8] != b"ftyp":
        raise ValueError("The original download did not provide an MP4.")
    credit = (f"{item.title} - U.S. Food and Drug Administration\n"
              f"FDA public-sharing toolkit; publisher reuse policy: {item.terms}\n"
              f"Source: {item.page}\n"
              "Keep the original health context intact. Use does not imply U.S. government or FDA endorsement.")
    asset = Media("fda-faster-act.mp4", data, credit, True)
    _validate_media(asset, "visual")
    return asset
