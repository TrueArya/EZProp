"""Bounded clip-picking feedback from local observations and opt-in shared research."""
import json
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from heapq import nlargest
from statistics import median

MIN_PUBLIC = 24
MIN_REVIEWS = 12
DURATION_BOUNDS = (15, 25, 35, 50, 75)
OPENING = re.compile(r"^(?:and|but|so|because|well|yeah|um|uh|you know|i mean)\b", re.I)
PROJECT_ID = re.compile(r"[a-f0-9]{64}\Z")


def bucket(seconds):
    return sum(seconds >= bound for bound in DURATION_BOUNDS)


def opening(excerpt):
    start = excerpt.strip().lstrip("\"'“‘")
    if OPENING.search(start):
        return "continuation"
    first = re.search(r"[.!?](?:\s|$)", start[:220])
    return "question" if first and first.group().startswith("?") else "direct"


def read_json_local(path, limit):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open(encoding="utf-8") as stream:
            data = stream.read(limit + 1)
        return json.loads(data) if len(data) <= limit else None
    except (OSError, ValueError):
        return None


def learning_enabled(projects):
    settings = read_json_local(projects.parent / "settings.json", 262144)
    return not isinstance(settings, dict) or settings.get("picker_learning", True) is not False


def public_lengths(cache, now):
    from social_suggestions import recent_posts
    groups = defaultdict(list)
    seen = set()
    from clip_research import EXTRA_PLATFORMS
    supported = ("YouTube Shorts", "Dailymotion", "PeerTube", *EXTRA_PLATFORMS)
    performance = defaultdict(list)
    rows = sorted(recent_posts(cache, now), key=lambda row: row["published"], reverse=True)[:700]
    rows += recent_posts({"posts": cache.get("supplemental", ())}, now)[:500]
    for row in rows:
        seconds, channel = row.get("duration_seconds"), row.get("channel")
        key = row.get("id")
        if (type(seconds) not in (int, float) or not 8 <= seconds <= 180
                or not isinstance(channel, str) or not channel or not isinstance(key, str) or key in seen):
            continue
        platform = row.get("platform") or "YouTube Shorts"
        if platform not in supported:
            continue
        group = groups[(platform, channel.casefold())]
        if len(group) < 4:
            group.append(seconds)
            seen.add(key)
            views, observed = row.get("views"), row.get("observed_at")
            if type(views) is int and views >= 0 and type(observed) is int:
                age = observed - row["published"]
                if 0 <= age <= 14 * 86400:
                    band = 0 if age < 2 * 86400 else 1 if age < 7 * 86400 else 2
                    likes, dislikes = row.get("likes"), row.get("dislikes")
                    mostly_downvoted = (type(likes) is int and type(dislikes) is int
                                       and 0 <= likes < dislikes and likes + dislikes >= 20)
                    performance[(platform, band)].append((views, seconds, channel.casefold(), mostly_downvoted))
    count = len(seen)
    # Give each well-represented platform equal weight; a large channel cannot set the target.
    if count < MIN_PUBLIC or len(groups) < 6:
        return None, count
    by_platform = defaultdict(list)
    for (platform, _), lengths in groups.items():
        by_platform[platform].append(median(lengths))
    targets = [median(values) for values in by_platform.values() if len(values) >= 3]
    # Compare view counts only inside the same platform and publication-age band.
    # Blend the above-median examples lightly; a reach association is not a causal result.
    by_performance = defaultdict(list)
    for (platform, _), rows in performance.items():
        if len(rows) < 8 or len({channel for _, _, channel, _ in rows}) < 4:
            continue
        midpoint = median([views for views, _, _, _ in rows])
        winners = defaultdict(list)
        for views, seconds, channel, mostly_downvoted in rows:
            if views > midpoint and not mostly_downvoted:
                winners[channel].append(seconds)
        if len(winners) >= 3:
            by_performance[platform].append(median([median(lengths) for lengths in winners.values()]))
    if not targets:
        return None, count
    baseline = median(targets)
    if len(by_performance) >= 2:
        stronger = median([median(lengths) for lengths in by_performance.values()])
        baseline += max(-5, min(5, (stronger - baseline) * 0.25))
    return round(baseline, 1), count


def review_samples(projects, fps, *, exclude=None):
    def recent_projects():
        for folder in projects.iterdir():
            try:
                if (folder != exclude and PROJECT_ID.fullmatch(folder.name) and not folder.is_symlink()
                        and folder.is_dir()):
                    path = folder / "review.json"
                    if path.is_file() and not path.is_symlink():
                        yield path.stat().st_mtime, folder
            except OSError:
                continue

    result = []
    try:
        folders = nlargest(40, recent_projects())
    except OSError:
        return result
    for _, folder in folders:
        review = read_json_local(folder / "review.json", 524288)
        picks = read_json_local(folder / "picks.json", 524288)
        saved = review.get("clips", {}) if isinstance(review, dict) else {}
        if not isinstance(saved, dict) or not isinstance(picks, list):
            continue
        used = 0
        seen = set()
        for clip in picks[:100]:
            if not isinstance(clip, dict) or clip.get("speaker_exchange"):
                continue
            clip_id = clip.get("id")
            if type(clip_id) is not int or clip_id in seen:
                continue
            seen.add(clip_id)
            entry = saved.get(str(clip_id), {})
            decision = entry.get("decision") if isinstance(entry, dict) else None
            start, end, excerpt = (clip.get(key) for key in ("start", "end", "excerpt"))
            if (decision not in ("Approved", "Rejected") or type(start) is not int
                    or type(end) is not int or not 0 < end - start <= 180 * fps
                    or not isinstance(excerpt, str) or not excerpt.strip()):
                continue
            result.append((bucket((end - start) / fps), opening(excerpt), decision == "Approved"))
            used += 1
            if used >= 8:
                break
        if len(result) >= 240:
            break
    return result[:240]


def weights(samples, coordinate, limit):
    approved = sum(row[2] for row in samples)
    if len(samples) < MIN_REVIEWS or min(approved, len(samples) - approved) < 3:
        return {}
    baseline = approved / len(samples)
    totals, accepted = Counter(row[coordinate] for row in samples), Counter(
        row[coordinate] for row in samples if row[2]
    )
    return {feature: round(limit * 2 * (accepted[feature] - n * baseline) / (n + 8), 3)
            for feature, n in totals.items() if n >= 4}


@dataclass(frozen=True)
class PickerProfile:
    public_seconds: float | None = None
    public_count: int = 0
    review_count: int = 0
    lengths: tuple = ()
    openings: tuple = ()
    shared_reference: bool = False
    shared_signals: tuple = ()

    def guidance(self, minimum, maximum):
        notes = []
        if self.public_seconds is not None:
            target = max(minimum, min(maximum, 5 * round(self.public_seconds / 5)))
            notes.append(f"Public short-video samples suggest a typical length around {target} seconds.")
        if self.lengths:
            index, signal = max(self.lengths, key=lambda row: row[1])
            low, high = (0, *DURATION_BOUNDS)[index], (*DURATION_BOUNDS, 180)[index]
            if signal >= .07 and max(minimum, low) < min(maximum, high):
                notes.append(f"Prior approvals favor lengths near {max(minimum, low)} to {min(maximum, high)} seconds.")
        if self.openings:
            label, signal = max(self.openings, key=lambda row: row[1])
            if signal >= .06 and label in {"question", "direct"}:
                notes.append("Prior approvals favor " + ("a clear opening question." if label == "question" else "a direct, self-contained opening."))
        shared=dict(self.shared_signals)
        if shared.get("early_speech",0)>0:
            notes.append("Shared comparisons favor getting to audible speech within the first second when it preserves context.")
        if shared.get("short",0)>0 and minimum<=30<maximum:
            notes.append("Shared comparisons give a mild preference to self-contained clips of 30 seconds or less.")
        return ("For equally accurate, self-contained choices only, consider the following weak preferences. "
                + " ".join(notes) + " Never drop necessary context to fit these preferences. " if notes else "")

    def adjustments(self, seconds, excerpt, minimum, maximum):
        research = 0.0
        if self.public_seconds is not None:
            target = max(minimum, min(maximum, self.public_seconds))
            research = 0.15 * math.exp(-abs(target - seconds) / 10.0)
        if minimum<=30<maximum:
            signal=dict(self.shared_signals).get("short",0)
            if (signal>0 and seconds<=30) or (signal<0 and seconds>30):
                research+=min(.08,abs(signal)*.25)
        reviews = dict(self.lengths).get(bucket(seconds), 0) + dict(self.openings).get(opening(excerpt), 0)
        return research, reviews


def build_profile(cache, samples, now):
    seconds, count = public_lengths(cache, now)
    return PickerProfile(seconds, count, len(samples), tuple(sorted(weights(samples, 0, 0.23).items())),
                         tuple(sorted(weights(samples, 1, 0.17).items())))


def profile_for(projects, fps, *, exclude=None):
    from social_suggestions import local_cache
    from workspace import local_mode
    if not local_mode() or not learning_enabled(projects):
        return PickerProfile()
    now = time.time()
    profile = build_profile(local_cache(), review_samples(projects, fps, exclude=exclude), now)
    from research_library import read_shared_enabled, shared_rows, starter_hint
    if read_shared_enabled(projects):
        from research_brain import active_rows, strong
        signals=strong(active_rows(projects))
        profile=replace(profile,shared_signals=tuple(sorted(signals.items())))
        if profile.public_seconds is None:
            target, count = starter_hint(shared_rows(now), now)
            if target is not None:
                return replace(profile, public_seconds=target, public_count=count, shared_reference=True)
    return profile
