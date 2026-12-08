"""Per-clip caption text overrides. Original transcript, cue timing and review state stay intact."""
import hashlib
import json
import math
import unicodedata
from difflib import SequenceMatcher

MAX_TEXT = 160
MAX_CUES = 600
MAX_BYTES = 262_144
_UNREAD = object()


class CorrectedWords(list):
    """Retain the untouched cue layout and timing while displaying replacement tokens."""

    def __init__(self, original, replacements):
        super().__init__(original)
        self.original = original
        self.by_identity = {}
        for index, row in replacements.items():
            self.by_identity[id(original[index])] = row
            self[index] = row


def edit_path(project, clip_id):
    if type(clip_id) is not int or clip_id < 1:
        raise ValueError("Invalid clip.")
    return project / f"clip-{clip_id:02}.captions.json"


def snapshot(project, clip_id):
    path = edit_path(project, clip_id)
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None, {}
    if len(raw) <= MAX_BYTES:
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("edits"), dict):
                return hashlib.sha256(raw).hexdigest(), data
        except (ValueError, UnicodeError):
            pass
    raise ValueError("Saved subtitle corrections could not be read.")


def revision(project, clip_id):
    return snapshot(project, clip_id)[0]


def _groups(clip, words):
    from pipeline import FPS, caption_cues

    start, end = clip["start"] / FPS, clip["end"] / FPS
    return [rows for _, rows in caption_cues(words, start, end)]


def _cue_key(group):
    payload = json.dumps(group, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _editor_text(value):
    value = " ".join(value.split())
    if not value or len(value) > MAX_TEXT:
        raise ValueError(f"Each subtitle line needs 1 to {MAX_TEXT} characters.")
    if any(unicodedata.category(c) in {"Cc", "Cs"} for c in value):
        raise ValueError("Subtitle lines cannot contain control characters.")
    return value


def _valid_edits(clip, data):
    if data.get("range") != [clip["start"], clip["end"]]:
        return {}
    return data.get("edits", {})


def editor_rows(project, clip, words):
    version, data = snapshot(project, clip["id"])
    edited = _valid_edits(clip, data)
    rows = []
    for index, group in enumerate(_groups(clip, words)):
        key = _cue_key(group)
        original = " ".join(" ".join(word[2].split()) for word in group)
        rows.append((index, group[0][0], original, edited.get(key, original)))
    return version, rows


def save(project, clip, words, changes, *, expected, reset=False):
    from pipeline import write_json
    from publishing import REVIEW_LOCK, read_review, review_decision

    with REVIEW_LOCK:
        decision = review_decision(read_review(project)["clips"].get(str(clip["id"]), {}))
        if decision != "Waiting":
            raise ValueError("Return the clip to Needs review before editing subtitles.")
        version, data = snapshot(project, clip["id"])
        if version != expected:
            raise ValueError("Subtitles changed in another window. Reopen the editor and try again.")
        groups = _groups(clip, words)
        edited = _valid_edits(clip, data).copy()
        if reset:
            updated = {}
        else:
            updated = edited.copy()
            for index, value in changes.items():
                if type(index) is not int or not 0 <= index < len(groups):
                    raise ValueError("This subtitle line no longer exists.")
                group = groups[index]
                key = _cue_key(group)
                original = " ".join(" ".join(word[2].split()) for word in group)
                # A rare overlong source token can remain unchanged.
                if " ".join(value.split()) == original:
                    updated.pop(key, None)
                else:
                    updated[key] = _editor_text(value)
        if updated == edited:
            return False
        if len(updated) > MAX_CUES:
            raise ValueError(f"At most {MAX_CUES} lines can be corrected per clip.")
        payload = {"range": [clip["start"], clip["end"]], "edits": updated}
        if len(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")) > MAX_BYTES:
            raise ValueError("This clip has too many subtitle corrections.")
        write_json(edit_path(project, clip["id"]), payload)
        return True


def _retime(group, text):
    """Keep all word slots; align unchanged tokens and give replacements the nearest slots."""
    before = [" ".join(word[2].split()) for word in group]
    after = text.split()
    assigned = [[] for _ in before]
    matcher = SequenceMatcher(a=[w.casefold() for w in before],
                              b=[w.casefold() for w in after], autojunk=False)
    for tag, start, stop, left, right in matcher.get_opcodes():
        span = stop - start
        if tag == "insert":
            # Prepend a leading insertion. Otherwise append to the preceding word.
            at = max(0, start - 1)
            assigned[at][:] += after[left:right]
        elif tag in {"equal", "replace"}:
            for position, token in enumerate(after[left:right]):
                at = start + min(span - 1, position * span // (right - left))
                assigned[at].append(token)
    return [(word[0], word[1], " ".join(chunk)) for word, chunk in zip(group, assigned)]


def effective_words(project, clip, words, *, saved=_UNREAD):
    if saved is _UNREAD:
        _, saved = snapshot(project, clip["id"])
    edits = _valid_edits(clip, saved)
    if not edits:
        return words
    # Use the exact same cue boundaries as the editor, even if a word
    # overlaps the start of the clip or the recording has very long pauses.
    groups = _groups(clip, words)
    touched = {id(word) for group in groups if _cue_key(group) in edits for word in group}
    index = {id(word): offset for offset, word in enumerate(words) if id(word) in touched}
    replacements = {}
    for group in groups:
        text = edits.get(_cue_key(group))
        if not isinstance(text, str):
            continue
        text = _editor_text(text)
        for old, new in zip(group, _retime(group, text)):
            replacements[index[id(old)]] = new
    return CorrectedWords(words, replacements) if replacements else words
