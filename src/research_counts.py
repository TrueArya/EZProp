"""Device-only labels and a minimal approved, shared count."""
import json
from collections import Counter
from pathlib import Path

MAX_TOTAL = 100_000
MAX_METADATA_BYTES = 64
LABELS = ("30 sec or less", "31–60 sec", "Over 60 sec", "View count available")

def label_counts(rows):
    """Count each platform/fingerprint pair once, not each time it was scanned."""
    result = Counter()
    seen = set()
    for platform, fingerprint, _, _, seconds, reach in rows:
        identity = (platform, fingerprint)
        if identity in seen:
            continue
        seen.add(identity)
        result[LABELS[0 if seconds <= 30 else 1 if seconds <= 60 else 2]] += 1
        if reach is not None:
            result[LABELS[3]] += 1
    return [(label, result[label]) for label in LABELS if result[label]]

def approved_count(rows):
    return len({(row[0], row[1]) for row in rows})

def encode(total):
    if type(total) is not int or not 0 <= total <= MAX_TOTAL:
        raise ValueError("Invalid approved research total.")
    return json.dumps({"v":2,"n":total}, separators=(",",":")).encode("ascii")

def decode(raw):
    if len(raw) > MAX_METADATA_BYTES:
        raise ValueError("Approved metadata is too large.")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid approved research metadata.") from exc
    if (not isinstance(data,dict) or set(data) != {"v","n"} or
        type(data.get("v")) is not int or data["v"] != 2):
        raise ValueError("Only the approved total is accepted.")
    encode(data["n"])
    return data["n"]

def publish_payload(path):
    """Generate the entire reader-facing document from reviewed curator data."""
    from research_library import load_bundle
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError("Use a regular curator snapshot.")
    return encode(approved_count(load_bundle(path, snapshot=True)))


def study_counts(rows):
    """Count observed patterns in the already-deduplicated, device-only study."""
    cut = sum(r.get("seconds", 0) >= 3 and r.get("first_cut") is not None
              and r["first_cut"] <= 3 for r in rows)
    sound = sum(r.get("first_sound") is not None and r["first_sound"] <= 1 for r in rows)
    question = sum(r.get("speech") == "Opening question" for r in rows)
    return [(label, n) for label,n in (("Cut in first 3 sec",cut),("Sound in first sec",sound),
                                        ("Opening question",question)) if n]

def decode_cloud(raw):
    # Only the known empty payload from the pre-aggregate pilot is compatible.
    if raw == b'{"version":1,"rows":[]}':
        return 0
    return decode(raw)
