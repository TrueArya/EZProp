import base64
import os
import threading
import time

import requests

from pipeline import clip_file, read_json, write_json

DESTINATIONS = {
    "youtube": "YouTube Shorts",
    "instagram": "Instagram Reels",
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
            reviews[project]["clips"][str(clip_id)]["decision"] = "Trash"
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
    def __init__(self, token, organization, channels):
        self.headers = {"Authorization": f"Bearer {token}"}
        self.organization = organization
        self.channels = channels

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
            json={"query": query, "variables": variables}, timeout=40,
        )
        if response.status_code in {400, 401, 403, 429}:
            raise DraftRejected(f"Buffer rejected the request (HTTP {response.status_code}).")
        response.raise_for_status()
        data = response.json()
        if data.get("errors"):
            raise RuntimeError(data["errors"][0]["message"])
        return data["data"]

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
                "https://uploads.buffer.com/uploads", headers=headers, data=video, timeout=90
            )
        response.raise_for_status()
        asset = response.json()
        if asset.get("type") != "video" or asset.get("status") != "ready":
            raise RuntimeError("Buffer did not return a ready video asset.")
        return asset["id"]

    def draft(self, channel, destination, caption, asset_id):
        metadata = {}
        if destination == "youtube":
            title = " ".join(caption.split())[:100].strip()
            metadata["youtube"] = {
                "type": "short", "title": title, "categoryId": "22",
                "privacy": "private", "notifySubscribers": False,
            }
        elif destination == "instagram":
            metadata["instagram"] = {"type": "reel", "shouldShareToFeed": False}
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
                "mode": "addToQueue", "schedulingType": "automatic",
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


def submit_drafts(project, picks, buffer, report):
    channels = buffer.connected_channels()
    assets = {}
    for row in queue(project, picks):
        if row["draft"]["status"] not in RETRYABLE:
            continue
        key, destination = row["key"], row["destination"]
        channel = channels.get(destination)
        report(f"Preparing {row['label']} · {DESTINATIONS[destination]}")
        # Claim the destination before sending media or creating a draft. A crash or
        # uncertain response after the mutation leaves the attempt blocked on retry.
        with REVIEW_LOCK:
            review = read_review(project)
            latest = review["clips"].get(str(row["clip_id"]), {})
            if (latest.get("decision") != "Approved" or destination not in review["destinations"]
                    or review["drafts"].get(key, {}).get("status", "Pending") not in RETRYABLE):
                continue
            caption = latest["copy"]
            review["drafts"][key] = {"status": "Submitting", "copy": caption}
            write_json(project / "review.json", review)
        if not channel:
            update_draft(project, key, "Failed", message="No connected test channel configured.")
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
