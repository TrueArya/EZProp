import base64
import hashlib
import os
import threading
import sqlite3
from contextlib import closing
import time

import requests

from pipeline import clip_file, read_json, write_json
from update_control import protect_work

DESTINATIONS = {
    "youtube": "YouTube Shorts",
    "instagram": "Instagram Reels",
    "facebook": "Facebook Reels",
    "tiktok": "TikTok",
}
REVIEW_LOCK = threading.Lock()
RETRYABLE = {"Pending", "Failed"}


def read_review(project):
    path = project / "review.json"
    return read_json(path) if path.exists() else {"destinations": [], "clips": {}, "drafts": {}}


def review_decision(saved):
    decision = saved.get("decision")
    return {"Skipped": "Rejected", None: "Waiting", "Needs review": "Waiting"}.get(decision, decision)


def save_review(project, clip_id, decision, copy, *, expected=None, title=None, hashtags=None):
    with REVIEW_LOCK:
        review = read_review(project)
        key = str(clip_id)
        saved = review["clips"].get(key, {})
        if expected is not None and review_decision(saved) != expected:
            return False
        review["clips"][key] = {**saved, "decision": decision, "copy": copy.strip()}
        if title is not None:
            review["clips"][key]["title"] = " ".join(title.split())[:100].strip()
        if hashtags is not None:
            review["clips"][key]["hashtags"] = " ".join(hashtags.split())[:160].strip()
        if decision == "Waiting":
            review["clips"][key].pop("rejected_at", None)
        if decision == "Trash" and review_decision(saved) != "Trash":
            review["clips"][key]["trashed_at"] = time.time()
        elif decision != "Trash":
            review["clips"][key].pop("trashed_at", None)
        if decision in {"Rejected", "Trash"}:
            review["clips"][key]["rejected_at"] = saved.get("rejected_at", time.time())
        write_json(project / "review.json", review)
        return True


def clean_rejected(projects):
    """Archive one batch across the library while leaving clip and source files in place."""
    with REVIEW_LOCK:
        reviews = {project: read_review(project) for project in projects}
        rejected = []
        for project, review in reviews.items():
            for clip_id, saved in review["clips"].items():
                if review_decision(saved) == "Rejected":
                    rejected.append((saved.get("rejected_at", 0), project, int(clip_id)))
        if len(rejected) <= 50:
            return
        changed = set()
        for _, project, clip_id in sorted(rejected)[:10]:
            reviews[project]["clips"][str(clip_id)].update(decision="Trash", trashed_at=time.time())
            changed.add(project)
        for project in changed:
            write_json(project / "review.json", reviews[project])


def save_destinations(project, destinations):
    with REVIEW_LOCK:
        review = read_review(project)
        review["destinations"] = [item for item in destinations if item in DESTINATIONS]
        write_json(project / "review.json", review)


def labeled_clips(picks):
    position = 0
    for clip in picks:
        if clip.get("speaker_exchange"):
            yield clip, "Speaker exchange"
        else:
            position += 1
            yield clip, f"Clip {position}"


def queue(project, picks, *, review=None):
    if review is None:
        review = read_review(project)
    rows = []
    for clip, label in labeled_clips(picks):
        clip_id = clip["id"]
        decision = review["clips"].get(str(clip_id), {})
        if decision.get("decision") != "Approved":
            continue
        for destination in review["destinations"]:
            key = f"{clip_id}/{destination}"
            rows.append({
                "key": key, "clip_id": clip_id, "label": label,
                "destination": destination, "copy": decision["copy"],
                "file": clip_file(project, clip_id),
                "draft": review["drafts"].get(key, {"status": "Pending"}),
            })
    return rows


class DraftRejected(Exception):
    pass


class Buffer:
    def __init__(self, token, organization, channels, notification=()):
        self.headers = {"Authorization": f"Bearer {token}"}
        self.organization = organization
        self.channels = channels
        self.notification = frozenset(notification)

    @classmethod
    def configured(cls):
        if os.getenv("BUFFER_DRAFTS_ENABLED", "false").lower() != "true":
            return None
        token = os.getenv("BUFFER_API_KEY")
        organization = os.getenv("BUFFER_ORGANIZATION_ID")
        channels = {
            service: os.getenv(f"BUFFER_{service.upper()}_CHANNEL_ID")
            for service in DESTINATIONS
        }
        channels = {service: channel for service, channel in channels.items() if channel}
        return cls(token, organization, channels) if token and organization and channels else None

    def graphql(self, query, variables):
        response = requests.post(
            "https://api.buffer.com", headers=self.headers,
            json={"query": query, "variables": variables}, timeout=40, allow_redirects=False,
        )
        if response.status_code in {400, 401, 403, 429}:
            raise DraftRejected(f"Buffer rejected the request (HTTP {response.status_code}).")
        response.raise_for_status()
        data = response.json()
        if data.get("errors"):
            raise RuntimeError(data["errors"][0]["message"])
        return data["data"]

    @classmethod
    def list_organizations(cls, token):
        api = cls(token, "", {})
        result = api.graphql("query EZPropOrgs { account { organizations { id name } } }", {})
        return [(row["id"], row["name"]) for row in result["account"]["organizations"]]

    @classmethod
    def list_channels(cls, token, organization):
        api = cls(token, organization, {})
        result = api.graphql(
            """query EZPropChannels($input: ChannelsInput!) {
                channels(input: $input) { id service name displayName isDisconnected isLocked }
            }""",
            {"input": {"organizationId": organization}},
        )
        return [(c["id"], c["service"], c.get("displayName") or c.get("name") or c["service"])
                for c in result["channels"] if c["service"] in {"youtube", "instagram", "facebook"}
                and not (c["isDisconnected"] or c["isLocked"])]

    def connected_channels(self):
        result = self.graphql(
            """query TestChannels($input: ChannelsInput!) {
                channels(input: $input) { id service isDisconnected isLocked }
            }""",
            {"input": {"organizationId": self.organization}},
        )
        available = {channel["service"]: channel["id"] for channel in result["channels"]
                     if not (channel["isDisconnected"] or channel["isLocked"])
                     and channel["id"] == self.channels.get(channel["service"])}
        return available

    def upload(self, clip):
        def encode(text):
            return base64.b64encode(text.encode()).decode("ascii")

        if not 0 < clip.stat().st_size <= 100_000_000:
            raise ValueError("For this Buffer export, choose a rendered MP4 under 100 MB.")
        headers = {
            **self.headers,
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(clip.stat().st_size),
            "Upload-Metadata": (f"filename {encode(clip.name)},"
                                f"organizationId {encode(self.organization)}"),
        }
        with clip.open("rb") as video:
            response = requests.post(
                "https://uploads.buffer.com/uploads", headers=headers, data=video, timeout=90, allow_redirects=False
            )
        if response.status_code != 201:
            raise RuntimeError(f"Buffer did not accept the upload (HTTP {response.status_code}).")
        asset = response.json()
        if asset.get("type") != "video" or asset.get("status") != "ready":
            raise RuntimeError("Buffer did not return a ready video asset.")
        return asset["id"]

    def draft(self, channel, destination, caption, asset_id, *, title=None):
        metadata = {}
        if destination == "youtube":
            title = " ".join((title or caption).split())[:100].strip()
            metadata["youtube"] = {
                "type": "short", "title": title, "categoryId": "22",
                "privacy": "private", "notifySubscribers": False,
            }
        elif destination == "instagram":
            metadata["instagram"] = {"type": "reel", "shouldShareToFeed": False}
        elif destination == "facebook":
            metadata["facebook"] = {"type": "reel"}
        result = self.graphql(
            """mutation CreateDraft($input: CreatePostInput!) {
                createPost(input: $input) {
                    ... on PostActionSuccess { post { id status } }
                    ... on MutationError { message }
                }
            }""",
            {"input": {
                "channelId": channel, "text": caption, "aiAssisted": True,
                "assets": [{"video": {"id": asset_id}}],
                "mode": "addToQueue",
                "schedulingType": "notification" if destination in self.notification else "automatic",
                "needsApproval": False, "saveToDraft": True, "metadata": metadata,
            }},
        )["createPost"]
        if result.get("message"):
            raise DraftRejected(result["message"])
        post = result["post"]
        if post["status"] != "draft":
            raise RuntimeError(f"Buffer returned unexpected status {post['status']} for {post['id']}.")
        return post["id"]


def update_draft(project, key, status, **details):
    with REVIEW_LOCK:
        review = read_review(project)
        review["drafts"][key] = {"status": status, **details}
        write_json(project / "review.json", review)


@protect_work
def submit_drafts(project, picks, buffer, report, *, only=None, exported=None):
    channels = buffer.connected_channels()
    assets = {}
    if exported is None:
        rows = queue(project, picks)
    else:
        clip_id, destination, video = exported
        key = f"{clip_id}/{destination}"
        rows = [{"key": key, "clip_id": clip_id, "label": f"Clip {clip_id}",
                 "destination": destination, "file": video,
                 "draft": read_review(project)["drafts"].get(key, {"status": "Pending"})}]
    for row in rows:
        if (only is not None and row["key"] not in only) or row["draft"]["status"] not in RETRYABLE:
            continue
        key, destination = row["key"], row["destination"]
        channel = channels.get(destination)
        report(f"Preparing {row['label']} · {DESTINATIONS[destination]}")
        # Claim the destination before sending media or creating a draft. A crash or
        # uncertain response after the mutation leaves the attempt blocked on retry.
        with REVIEW_LOCK:
            review = read_review(project)
            latest = review["clips"].get(str(row["clip_id"]), {})
            if (latest.get("decision") != "Approved"
                    or (exported is None and destination not in review["destinations"])
                    or review["drafts"].get(key, {}).get("status", "Pending") not in RETRYABLE):
                continue
            caption = latest["copy"]
            review["drafts"][key] = {"status": "Submitting", "copy": caption}
            write_json(project / "review.json", review)
        if not channel:
            update_draft(project, key, "Failed", message="No connected Buffer channel selected.")
            continue
        try:
            if row["file"] not in assets:
                assets[row["file"]] = buffer.upload(row["file"])
        except (OSError, requests.RequestException, ValueError, KeyError, RuntimeError) as error:
            update_draft(project, key, "Failed", message=f"Media upload failed. {error}")
            continue
        try:
            remote_id = buffer.draft(channel, destination, caption, assets[row["file"]])
        except DraftRejected as error:
            update_draft(project, key, "Failed", message=str(error))
        except (requests.RequestException, ValueError, TypeError, KeyError, RuntimeError) as error:
            update_draft(project, key, "Check Buffer", copy=caption, message=str(error))
        else:
            update_draft(project, key, "Draft created", copy=caption, id=remote_id)


def submit_exported_draft(project, clip_id, destination, video, buffer, *, approved=False):
    """Send one rendered export while sharing the existing clip duplicate guard."""
    if not approved:
        raise ValueError("Confirm you have permission to send this clip.")
    if destination not in DESTINATIONS or not buffer.channels.get(destination):
        raise ValueError("Choose a connected Buffer channel.")
    if video.suffix.lower() != ".mp4" or not video.is_file():
        raise ValueError("Generate a preview for this export first.")
    key = f"{clip_id}/{destination}"
    review = read_review(project)
    if review["clips"].get(str(clip_id), {}).get("decision") != "Approved":
        raise ValueError("This clip is no longer approved.")
    current = review["drafts"].get(key, {"status": "Pending"})
    if current["status"] in RETRYABLE:
        submit_drafts(project, (), buffer, lambda _: None, exported=(clip_id, destination, video))
    return read_review(project)["drafts"].get(key, {"status": "Pending"})


CREATOR_DESTINATIONS = ("youtube", "instagram", "facebook")
CREATOR_POST_LIMIT = 2000


def creator_post_text(caption, credits=""):
    post = "\n\n".join(part.strip() for part in (caption, credits) if part.strip())
    if len(post) > CREATOR_POST_LIMIT:
        raise ValueError("Shorten your post text so the full media credits fit. No credits will be cut.")
    return post


@protect_work
def submit_creator_draft(folder, ledger, buffer, destination, title, caption, *, credits_required=False, approved=False):
    """Upload one current render on explicit approval, with a local duplicate guard."""
    if not approved:
        return "Failed", "Confirm you can share the included media first."
    if destination not in CREATOR_DESTINATIONS or not (channel := buffer.channels.get(destination)):
        return "Failed", "Choose a connected Buffer destination."
    title = " ".join(title.split()).strip()[:100]
    if not title:
        return "Failed", "Enter a title for this video."
    video, credit_file = folder / "video.mp4", folder / "credits.txt"
    try:
        if video.stat().st_size not in range(1, 100_000_001):
            return "Failed", "Choose a rendered MP4 under 100 MB."
        credits = credit_file.read_text(encoding="utf-8").strip() if credit_file.is_file() else ""
        if credits_required and not credits:
            return "Failed", "Required credits are missing. Render again before sending."
        post = creator_post_text(caption or title, credits)
        with video.open("rb") as media:
            video_digest = hashlib.file_digest(media, "sha256").hexdigest()
        key = hashlib.sha256(f"{buffer.organization}:{channel}:{video_digest}".encode()).hexdigest()
    except (OSError, ValueError) as error:
        return "Failed", str(error) if isinstance(error, ValueError) else "Could not read the current preview."
    try:
        if buffer.connected_channels().get(destination) != channel:
            return "Failed", "The selected Buffer channel is no longer connected."
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return "Failed", "Could not check the Buffer connection. Reconnect and try again."

    def finish(status, value):
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("UPDATE creator_draft SET status=?, result=? WHERE key=?", (status, value, key))
        return status, value

    try:
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS creator_draft (key TEXT PRIMARY KEY, status TEXT, result TEXT)")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, result FROM creator_draft WHERE key=?", (key,)).fetchone()
            if row and row[0] != "Failed":
                return ("Check Buffer", "A submission is in progress or was interrupted. Check Buffer before retrying.") if row[0] == "Submitting" else row
            db.execute("INSERT OR REPLACE INTO creator_draft VALUES (?, 'Submitting', '')", (key,))
    except sqlite3.Error:
        return "Failed", "Could not save the local duplicate check. No video was sent."
    try:
        asset = buffer.upload(video)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return finish("Failed", "The video upload failed. No draft was created.")
    try:
        remote_id = buffer.draft(channel, destination, post, asset, title=title)
    except DraftRejected:
        return finish("Failed", "Buffer rejected the draft. Check its channel settings and video format.")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return finish("Check Buffer", "Buffer did not confirm the result. Check Drafts before trying again.")
    return finish("Draft created", str(remote_id))
