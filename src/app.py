import json
import hashlib
import math
import logging
import os
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, replace
from html import escape
from pathlib import Path

import streamlit as st

from clip_export import (
    ASPECT_RATIOS, CAPTION_MODES, SAFE_ZONES, choose_folder, export_stem, prepare_export,
    safe_insets, save_approved_batch, save_export,
)
from manual_layout import MANUAL_FRAMINGS, Panel, default_panels
from subtitle_edits import revision as subtitle_revision
from feeds import (
    ArchiveIndex, DiscoveryMetrics, FEEDS, HISTORY_FOCUSES, RIGHT_LEANING_ARCHIVES, TOPICS, VIDEO_ARCHIVES,
    collect_feeds, collect_followed_feeds, collect_video_catalog, followed_articles, group_stories,
    rank_stories, snapshot_details, snapshot_selection, with_video_metrics,
)
from clip_research import (
    EXTRA_PLATFORMS, IMPORT_LIMIT, import_path as research_import_path, parse_observations,
    report as clip_research_report, twitch_config,
)
from discovery_publishers import (
    Publisher, deep_discover_publishers, discover_publishers, load_publishers, themed_discover_publishers,
    PublisherDirectory, ranked_publishers, update_publishers,
)
from pipeline import (
    FPS, IDEOLOGIES, RESOLUTIONS, SOURCE_FRAMINGS, ClipSettings, ExportSettings, active_speaker_color, clip_file,
    project_settings, read_json, render_is_current, write_json,
)
from movie_discovery import CUSTOM as CUSTOM_MOVIE_TOPIC, FEATURED_GENRES, discover_movie_clips, mixed_movie_clips
from publisher_articles import article_feed_url
from xml.etree.ElementTree import ParseError
from jobs import STAGE_LABELS, active_job, enqueue, list_jobs, restore_source, retry_job, trash_source, trashed_sources
from publishing import (
    DESTINATIONS, RETRYABLE, Buffer, clean_rejected, labeled_clips, queue, read_review,
    review_decision, save_destinations, save_review, submit_drafts,
)
from social_suggestions import active as shorts_research_active, local_cache, short_title, topic_hashtags, typical_title_words
from workspace import COOKIE, LOCAL_OWNER, local_mode, project_root, session_owner, sign_out
from youtube import link_thumbnail, search_youtube, video_id, youtube_url

SAMPLE_VIDEO = Path(__file__).resolve().parents[1] / "assets/sample.mp4"
ONLINE_SAMPLE_URL = "https://www.youtube.com/watch?v=pRSaSwbiMhE"
SELECTED_SAMPLE_NAME = "selected-sample.mp4"
SELECTED_SAMPLE_ORIGIN = ONLINE_SAMPLE_URL + "&t=84s"
APP_NAME = "EZProp"
PAGES = {
    "Home": ("home", "Home"), "Find Content": ("discover", "Discover"), "Add Source": ("add", "Add video"),
    "Saved": ("saved", "Saved videos"), "Queue": ("queue", "Processing queue"), "Review": ("review", "Review clips"),
    "Waiting": ("waiting", "Needs review"), "Approved": ("approved", "Approved clips"),
    "Rejected": ("rejected", "Rejected clips"), "Settings": ("settings", "Settings"),
    "How it works": ("how-it-works", "How it works"),
    "Create video": ("create-video", "Create video"),
}
JOB_STEPS = {"Importing": "Import", "Transcribing": "Transcribe", "Finding moments": "Find moments", "Rendering": "Render"}
VOLUME_CONTROL = """<label class="preview-volume"><input class="ez-range" type="range" min="0" max="100" value="100"
    aria-label="Preview volume"><output>100%</output></label>"""

st.set_page_config(page_title=f"{PAGES[st.session_state.get('page', 'Home')][1]} · {APP_NAME}", layout="wide",
                   initial_sidebar_state=256)


@st.cache_resource
def processing_lock():
    return threading.Lock()


def current_owner():
    return LOCAL_OWNER if local_mode() else session_owner(st.context.cookies.get(COOKIE))


def media_url(path):
    return f"/private-media/{path.parent.name}/{path.name}"


def preview_video(path, label):
    name = escape(label, quote=True)
    st.html(
        f'<div class="ez-player"><video playsinline preload="metadata" data-src="{media_url(path)}#t=0.1" '
        f'aria-label="{name}"></video>'
        f'<button type="button" class="ez-player-toggle" data-name="{name}" aria-label="Play {name}"></button>'
        f'<div class="ez-player-bar"><input class="ez-range" type="range" min="0" max="1000" value="0" aria-label="Seek {name}">'
        '<span class="ez-player-time">0:00</span>'
        '<button type="button" class="ez-player-mute" aria-label="Mute"></button>'
        '<button type="button" class="ez-player-full" aria-label="Full screen"></button></div></div>'
    )


def empty_state(title, detail=""):
    st.html(f'<div class="empty-state"><strong>{escape(title)}</strong>{f"<p>{escape(detail)}</p>" if detail else ""}</div>')


def skeleton(count, cell="19rem", tall="17rem"):
    """Hold the space results will fill. Empty the returned slot when they arrive."""
    slot = st.empty()
    slot.html(f'<div class="skeleton" role="status" aria-label="Loading" style="--cell:{cell};--tall:{tall}">{"<i></i>" * count}</div>')
    return slot


def page_head(title):
    """Title on the left, the page's own actions on the right."""
    head = st.container(key=f"head-{title.lower().replace(' ', '-')}", horizontal=True,
                        horizontal_alignment="distribute", vertical_alignment="center")
    head.title(title, anchor=False)
    return head


def format_time(seconds, precise=False):
    tenths = round(seconds * 10) % 10
    if precise:
        seconds = round(seconds * 10) / 10
    whole = int(seconds)
    hours, remainder = divmod(whole, 3600)
    minutes, seconds = divmod(remainder, 60)
    clock = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"
    return f"{clock}.{tenths}" if precise else clock


def source_name(metadata):
    return metadata.get("display_name") or Path(metadata["name"]).stem


def open_source(source_id):
    st.session_state["source_selection"] = source_id
    set_page("Review")


def open_source_clips(source_id):
    set_page("Waiting")
    st.session_state["waiting_source"] = source_id


def saved_picks(project):
    path = project / "picks.json"
    return read_json(path) if path.exists() else None


def clip_decisions(project, picks):
    review = read_review(project)["clips"]
    decisions = {clip["id"]: review_decision(review.get(str(clip["id"]), {})) for clip in picks or []}
    return {clip_id: decision for clip_id, decision in decisions.items() if decision != "Trash"}


def decision_counts(decisions):
    values = list(decisions.values())
    return [(decision, values.count(decision), label) for decision, label in (
        ("Waiting", "to review"), ("Approved", "approved"), ("Rejected", "rejected"),
    ) if decision in values]


def cut_map(metadata, picks, decisions, *, key=False):
    """Draw the recording as a track with each clip where it was cut."""
    if not decisions:
        return ""
    frames = max(metadata["duration"] * FPS, 1)
    cuts = "".join(
        f'<i class="is-{decisions[clip["id"]].lower()}" style="--n:{index};left:{clip["start"] / frames:.2%};'
        f'width:{(clip["end"] - clip["start"]) / frames:.2%}"></i>'
        for index, clip in enumerate(picks) if clip["id"] in decisions
    )
    counts = decision_counts(decisions)
    label = "Clips in this video: " + ", ".join(f"{count} {name}" for _, count, name in counts)
    legend = "".join(f'<span class="is-{decision.lower()}">{count} {name}</span>' for decision, count, name in counts)
    return (f'<div class="cut-map" role="img" aria-label="{label}">{cuts}</div>'
            + (f'<div class="cut-key" aria-hidden="true">{legend}</div>' if key else ""))


def source_summary(metadata, picks, decisions):
    kind = "YouTube" if metadata.get("youtube_id") else metadata.get("link_host", "MP4")
    details = [kind, format_time(metadata["duration"])]
    if ideology := metadata.get("ideology"):
        details.append(ideology)
    if picks is None:
        details.append("Processing incomplete")
    elif decisions:
        details += [f"{count} {name}" for _, count, name in decision_counts(decisions)]
    else:
        details.append("No clips")
    st.html(
        f'<div class="source-summary"><h3>{escape(source_name(metadata))}</h3>'
        f'<p>{" · ".join(f"<span>{escape(detail)}</span>" for detail in details)}</p>{cut_map(metadata, picks, decisions)}</div>'
    )


def source_poster(project, metadata, decisions):
    preview = next((video for clip_id in decisions if (video := clip_file(project, clip_id)).is_file()), None)
    if preview:
        media = f'<video muted loop playsinline preload="metadata" data-src="{media_url(preview)}#t=0.6"></video>'
    elif thumbnail := link_thumbnail(metadata.get("thumbnail"), metadata.get("youtube_id")):
        media = f'<img src="{escape(thumbnail, quote=True)}" alt="" loading="lazy" referrerpolicy="no-referrer">'
    else:
        media = ""
    st.html(f'<div class="source-poster" aria-hidden="true">{media}</div>')


@st.dialog("Move this video to Trash?")
def confirm_source_deletion(project_id):
    st.markdown("Its clips and review history move with it. You can restore everything from **Show deleted videos**.")
    cancel, confirm = st.columns(2)
    if cancel.button("Cancel", width="stretch"):
        st.rerun()
    if confirm.button("Move to Trash", key="confirm-trash", type="primary", width="stretch"):
        account = current_owner()
        if account is None:
            st.rerun()
        try:
            trash_source(account, project_id)
        except ValueError as error:
            st.error(str(error))
        except OSError:
            st.error("EZProp couldn't move the source. Close any open previews and try again.")
        else:
            if st.session_state.get("source_selection") == project_id:
                st.session_state.pop("source_selection", None)
            st.session_state["source_deleted"] = True
            st.rerun()


def source_library(projects):
    head = page_head("Saved videos")
    if st.session_state.pop("source_deleted", False):
        st.toast("Video moved to Trash.", icon=":material/delete:")
    if head.toggle("Show deleted videos", key="show_source_trash"):
        trashed = trashed_sources(owner)
        if not trashed:
            empty_state("Trash is empty")
        for entry in trashed:
            with st.container(key=f"card-trash-{entry.name}", border=True, horizontal=True,
                              horizontal_alignment="distribute", vertical_alignment="center"):
                st.text(source_name(read_json(entry / "source.json")))
                if st.button("Restore video", key=f"restore-{entry.name}", icon=":material/restore_from_trash:"):
                    try:
                        restore_source(owner, entry.name)
                    except (ValueError, OSError) as error:
                        st.error(str(error))
                    else:
                        st.rerun()
        return
    if not projects:
        empty_state("Your library starts with one video", "Add a recording and its clips will be kept here.")
        with st.container(horizontal=True, horizontal_alignment="center"):
            st.button("Add video", key="library-add", type="primary", icon=":material/add:", on_click=open_upload)
        return

    with st.container(key="source-library"):
        search, order = st.columns([3, 1], vertical_alignment="bottom")
        query = search.text_input(
            "Search saved videos", placeholder="Search titles or links", live=True,
        ).strip().casefold()
        sort = order.selectbox("Sort by", ["Recently added", "Name A–Z"])
        matches = [
            (project, metadata) for project, metadata in projects.items()
            if any(query in value.casefold() for value in (
                source_name(metadata), metadata["name"], metadata.get("url", ""),
            ))
        ]
        if sort == "Name A–Z":
            matches.sort(key=lambda item: source_name(item[1]).casefold())
        if not matches:
            empty_state("No saved videos match your search")
            return

        for project, metadata in matches:
            picks = saved_picks(project)
            decisions = clip_decisions(project, picks)
            with st.container(key=f"card-source-{project.name}", border=True):
                with st.container(horizontal=True, wrap=True, vertical_alignment="center"):
                    with st.container(width=66):
                        source_poster(project, metadata, decisions)
                    with st.container(width="stretch"):
                        source_summary(metadata, picks, decisions)
                with st.container(horizontal=True, wrap=True, vertical_alignment="center"):
                    st.button("Review clips", key=f"review-{project.name}", type="primary",
                              on_click=open_source_clips, args=(project.name,))
                    st.button("Video details", key=f"open-{project.name}",
                              on_click=open_source, args=(project.name,))
                    if st.button("Move to Trash", key=f"delete-{project.name}", type="tertiary",
                                 icon=":material/delete:"):
                        confirm_source_deletion(project.name)


def set_page(page):
    st.session_state.pop("settings_open_picker", None)
    st.session_state["page"] = page
    st.session_state.pop("waiting_source", None)


def open_upload():
    open_story_source("", "Upload MP4")


def open_story_source(url, method):
    st.session_state["add_source_url"] = url
    st.session_state["source_method"] = method
    set_page("Add Source")


def open_selected_sample(path):
    open_story_source(SELECTED_SAMPLE_ORIGIN, "Local path")
    st.session_state["local_video_path"] = str(path)


@st.cache_resource(show_spinner=False)
def fetchers():
    return ThreadPoolExecutor(max_workers=8, thread_name_prefix="fetch")


def fetch(function, *args):
    """Wait for a slow source without holding the visitor on this page."""
    result = fetchers().submit(function, *args)
    while not result.done():
        # Streamlit switches pages when a script touches it, and a plain network wait never does.
        st.session_state.get("page")
        wait((result,), timeout=0.05)
    return result.result()


@st.cache_data(ttl=1800, show_spinner=False)
def feed_snapshot(include_pbs, followed=()):
    stories, unavailable = collect_feeds(include_pbs=include_pbs)
    if followed:
        extra, failed = collect_followed_feeds(followed)
        return group_stories((*extra, *stories)), [*unavailable, *failed]
    return stories, unavailable


@st.cache_resource(show_spinner=False)
def video_catalog_index():
    return ArchiveIndex(collect_video_catalog)


@st.fragment(run_every=1.5)
def archive_refresh_status(include_pbs, followed, displayed_version):
    (_, loading, version, _) = video_catalog_index().peek(include_pbs, followed)
    if not loading or version != displayed_version:
        st.rerun()
    st.caption("Checking more archive sources. You can use the results already shown.")


def archive_seed(followed):
    current_follow_names = {item.name for item in followed}
    return tuple(story for story in st.session_state.get("archive_feed_seed", ())
                 if story.recording and (not story.followed or story.source in current_follow_names))



def set_content_page(page):
    st.session_state["content-page"] = page


@st.cache_resource(show_spinner=False)
def discovery_metrics_cache():
    return DiscoveryMetrics()


@st.fragment(run_every=1)
def refresh_discover_metrics(ids, visible_count):
    found, pending = discovery_metrics_cache().snapshot(ids)
    if len(found) != visible_count or not pending:
        st.rerun()


def discover_ranked(stories, *, query=(), order="Top stories", offset=0):
    base = rank_stories(stories, query=query, order=order)
    # Fixed slice of the original ordering: a completed lookup cannot trigger
    # lookups for an ever-growing list or block the archive's background scan.
    store = discovery_metrics_cache()
    seeds = (story for story in base[offset:offset + 12] if story.recording)
    ids = store.start(tuple(story for _, story in zip(range(6), seeds)))
    current, pending = store.snapshot(ids)
    if pending:
        refresh_discover_metrics(ids, len(current))
    known, _ = store.snapshot(tuple(dict.fromkeys(identifier for story in base
                                                   if (identifier := store.identifier(story)))))
    if not known:
        return base
    return rank_stories(
        (with_video_metrics(story, known[identifier]) if (identifier := store.identifier(story)) in known
         else story for story in base), query=query, order=order,
    )


def story_action_key(story):
    return hashlib.sha256((story.url + "\0" + story.recording).encode()).hexdigest()[:20]


def story_card(index, story, details):
    thumbnail = link_thumbnail(story.thumbnail)
    if not thumbnail and story.recording:
        try:
            thumbnail = link_thumbnail(None, video_id(story.recording))
        except ValueError:
            pass
    action_key = story_action_key(story)
    label = "Video" if story.recording else "Article"
    picture = (f'<img src="{escape(thumbnail, quote=True)}" alt="" loading="lazy" referrerpolicy="no-referrer">'
               if thumbnail else "")
    if story.published:
        details = [*details, "Posted " + story.published.strftime("%b %d, %Y")]
    if counts := story_engagement_text(story):
        details = [*details, counts]
    with st.container(key=f"card-story-{index}", border=True):
        st.html(f'<div class="discover-preview"><span>{label}</span>{picture}</div>')
        st.text(story.title)
        st.caption(" · ".join(details))
        with st.container(key=f"story-actions-{index}", horizontal=True, vertical_alignment="center"):
            if story.recording and local_mode():
                st.button("Use this video", key=f"story-link-{action_key}", icon=":material/content_cut:", width="stretch",
                          on_click=open_story_source, args=(story.recording, "Link"))
            if story.recording:
                st.link_button("Watch", story.recording, type="tertiary", icon=":material/play_circle:")
            if story.url != story.recording:
                st.link_button("Read", story.url, type="tertiary", icon=":material/article:")
            st.button("Upload MP4", key=f"story-upload-{action_key}", type="tertiary", icon=":material/upload:",
                      on_click=open_story_source, args=(story.recording or story.url, "Upload MP4"))
        if story.related:
            with st.expander("Related coverage"):
                for source, url in story.related:
                    st.link_button(source, url, type="tertiary")


def archives_panel(followed=()):
    is_local = local_mode()
    result, loading, version, error = video_catalog_index().get(
        is_local, followed, seed=archive_seed(followed),
        refresh=st.session_state.pop("archive_refresh_requested", False),
    )
    stories, unavailable_feeds, unavailable_archives = result
    if loading:
        archive_refresh_status(is_local, followed, version)
    elif error:
        st.caption("Some archive checks could not finish. Use Refresh to retry.")
    publishers = sorted({story.source for story in stories}, key=str.casefold)
    search, topics, sources, order = st.columns([2, 1, 1, 1.25])
    query = search.text_input(
        "Search recordings", placeholder="Search headlines, videos, or publishers",
        key="content-query", on_change=set_content_page, args=(1,),
    ).casefold().split()
    topic = topics.selectbox(
        "Topic", ("All topics", *TOPICS), key="content-topic", on_change=set_content_page, args=(1,),
    )
    publisher = sources.selectbox(
        "Publisher", ("All publishers", *publishers), key="content-publisher", on_change=set_content_page, args=(1,),
    )
    sort_order = order.selectbox(
        "Sort order", ("Top stories", "Newest", "Most viewed", "Right-leaning first"),
        key="content-sort", on_change=set_content_page, args=(1,),
    )
    history_focus = "All history"
    if topic == "History":
        history_focus = st.selectbox(
            "History focus", (history_focus, *HISTORY_FOCUSES), width=340,
            key="content-history-focus", on_change=set_content_page, args=(1,),
        )
    if unavailable_feeds or unavailable_archives:
        with st.expander("Some sources are temporarily unavailable"):
            if unavailable_feeds:
                st.text("Article feeds · " + ", ".join(unavailable_feeds))
            if unavailable_archives:
                st.text("Video archives · " + ", ".join(unavailable_archives))
    matches = [
        story for story in stories
        if story.recording and (topic in {"All topics", story.topic} or (topic == "History" and story.history_tags))
        and (history_focus == "All history" or history_focus in story.history_tags)
        and (publisher == "All publishers" or story.source == publisher)
        and all(term in " ".join((story.title, story.source, *story.history_tags)).casefold() for term in query)
    ]
    if not matches:
        if loading:
            skeleton(6)
        elif stories:
            empty_state("No recordings match these filters")
        else:
            empty_state("No recordings are available right now", "Use Refresh to check the sources again.")
        return

    page_size = 25
    pages = math.ceil(len(matches) / page_size)
    page = min(st.session_state.get("content-page", 1), pages)
    if st.session_state.get("content-page") != page:
        set_content_page(page)
    start = (page - 1) * page_size
    matches = discover_ranked(matches, query=query, order=sort_order, offset=start)
    end = min(start + page_size, len(matches))
    result_publishers = len({story.source for story in matches})
    publisher_label = "publisher" if result_publishers == 1 else "publishers"
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.caption(f"{start + 1:,}–{end:,} of {len(matches):,} recordings · {result_publishers:,} {publisher_label}")
        if pages > 1:
            with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
                st.button("Previous", key="content-previous", type="tertiary", icon=":material/chevron_left:",
                          disabled=page == 1, on_click=set_content_page,
                          args=(page - 1,))
                st.number_input("Page number", 1, pages, step=1, key="content-page", width=110,
                                label_visibility="collapsed")
                st.button("Next", key="content-next", type="tertiary", icon=":material/chevron_right:",
                          icon_position="right", disabled=page == pages, on_click=set_content_page,
                          args=(page + 1,))
    with st.container(key="story-grid"):
        for index, story in enumerate(matches[start:end], start):
            details = [story.source, "History" if topic == "History" else story.topic, *story.history_tags]
            if story.source in RIGHT_LEANING_ARCHIVES:
                details.append("Right-leaning publisher")
            story_card(index, story, details)


def refresh_discovery():
    feed_snapshot.clear()
    st.session_state['archive_refresh_requested'] = True
    home_snapshot.clear()
    set_content_page(1)
    st.session_state["finder_limit"] = 30
    st.session_state["discovery_notice"] = "Requested fresh results from the current sources."


def current_followed():
    if not local_mode():
        return ()
    try:
        return load_publishers(DATA.parent / "followed-publishers.json")
    except (OSError, ValueError):
        st.warning("Couldn't read followed publishers. Your saved list was not changed.")
        return None


def change_follow(item, topic=None):
    path = DATA.parent / "followed-publishers.json"
    try:
        if topic is None:
            update_publishers(path, remove=item.channel_id)
        else:
            update_publishers(path, follow=Publisher(item.channel_id, item.name, topic))
    except (OSError, ValueError) as error:
        action = "unfollow" if topic is None else "follow"
        reason = str(error) if isinstance(error, ValueError) else "Couldn't save your followed publishers."
        st.session_state["publisher_action_error"] = f"Couldn't {action}: {reason}"
    else:
        feed_snapshot.clear()
        home_snapshot.clear()
        st.session_state["archive_refresh_requested"] = True


@st.cache_resource(show_spinner=False)
def publisher_directory():
    return PublisherDirectory()


@st.fragment(run_every=3)
def automatic_publishers(followed):
    st.markdown("#### Publisher rankings")
    st.caption("YouTube movie and video channels refresh automatically. Rank uses each channel's most-viewed matching video, not lifetime channel views.")
    refresh = st.button("Refresh publishers", key="auto-publisher-refresh")
    rows, failed, loading = publisher_directory().get(refresh=refresh)
    rows = ranked_publishers(rows, st.session_state.get("publisher_candidates") or ())
    if loading:
        st.caption("Looking for publishers on YouTube…")
    if failed:
        st.info("Some searches didn't respond. Results from any successful searches are shown.")
    if not rows:
        if not loading:
            st.caption("No publishers found. Try refreshing or searching by topic.")
        return
    known = {item.channel_id for item in followed}
    topic = st.selectbox("File followed channels under", ("Other", *TOPICS), key="directory-follow-topic")
    pages = (len(rows) + 14) // 15
    page = st.selectbox("Publisher page", range(1, pages + 1), key="publisher-directory-page") if pages > 1 else 1
    start = (page - 1) * 15
    st.caption(f"Showing {start + 1}–{min(start + 15, len(rows))} of {len(rows)} channels.")
    for rank, item in enumerate(rows[start:start + 15], start + 1):
        with st.container(horizontal=True, vertical_alignment="center", key=f"directory-{item.channel_id}"):
            label = f"#{rank} · {item.name} · {item.sample_views:,} views" if item.sample_views is not None else f"{item.name} · Views unavailable"
            st.text(label, width="stretch")
            st.link_button("View channel", item.url, type="tertiary", icon=":material/open_in_new:")
            if st.button("Following" if item.channel_id in known else "Follow",
                         key=f"directory-follow-{item.channel_id}", disabled=item.channel_id in known,
                         on_click=change_follow, args=(item, topic)):
                st.rerun()


def publisher_panel(path, followed):
    with st.expander("Find new publishers", key="publisher-finder-open", on_change="rerun", icon=":material/person_search:"):
        if message := st.session_state.pop("publisher_action_error", None):
            st.warning(message)
        st.caption("Search YouTube channels by topic. Only follow the publishers you choose.")
        with st.form("publisher-search"):
            query = st.text_input("Topic or publisher name", max_chars=120,
                                  placeholder="For example, archaeology documentaries")
            quick, deep = st.columns(2)
            submitted = quick.form_submit_button("Find publishers", type="primary")
            deeper = deep.form_submit_button("Deep search", help="Try several versions of the topic for up to 40 channels. Takes longer.")
            movies, videos = st.columns(2)
            find_movies = movies.form_submit_button("Find movie publishers", help="Search a wider mix of film and studio channels. Topic optional.")
            find_videos = videos.form_submit_button("Find video publishers", help="Search a wider mix of documentary, culture, and news channels. Topic optional.")
        if submitted or deeper or find_movies or find_videos:
            st.session_state.pop("publisher_candidates", None)
            st.session_state.pop("publisher_search_summary", None)
            try:
                with st.spinner("Looking for publishers on YouTube"):
                    exclusions = dict(
                        excluded_names=(*FEEDS, *VIDEO_ARCHIVES),
                        excluded_ids=tuple(item.channel_id for item in followed),
                        excluded_handles=tuple(channel for _, channel in VIDEO_ARCHIVES.values()),
                    )
                    if find_movies or find_videos:
                        result = themed_discover_publishers("movie" if find_movies else "video", query, **exclusions)
                        candidates = result.publishers
                        st.session_state["publisher_search_summary"] = (result.searches, result.failures)
                    elif deeper:
                        result = deep_discover_publishers(query, **exclusions)
                        candidates = result.publishers
                        st.session_state["publisher_search_summary"] = (result.searches, result.failures)
                    else:
                        candidates = discover_publishers(query, **exclusions)
            except (ValueError, RuntimeError) as error:
                st.warning(str(error))
            else:
                st.session_state["publisher_candidates"] = candidates

        known = {item.channel_id for item in followed}
        candidates = st.session_state.get("publisher_candidates")
        if candidates is not None:
            available = [item for item in candidates if item.channel_id not in known]
            if summary := st.session_state.get("publisher_search_summary"):
                searches, failures = summary
                st.caption(f"{len(available)} new channels from {searches - failures} of {searches} searches.")
                if failures:
                    st.info("Some searches didn't respond. Showing results from the ones that worked.")
            if not candidates:
                st.info("No new channels found for this search. Try a different topic or channel name.")
            else:
                topic = st.selectbox("File followed channels under", ("Other", *TOPICS), key="publisher-follow-topic")
                for rank, item in enumerate(ranked_publishers(candidates), 1):
                    with st.container(horizontal=True, vertical_alignment="center", key=f"publisher-row-{item.channel_id}"):
                        label = f"#{rank} · {item.name} · {item.sample_views:,} views" if item.sample_views is not None else item.name
                        st.text(label, width="stretch")
                        st.link_button("View channel", item.url, type="tertiary", icon=":material/open_in_new:")
                        st.button("Following" if item.channel_id in known else "Follow",
                                  key=f"follow-{item.channel_id}", disabled=item.channel_id in known,
                                  on_click=change_follow, args=(item, topic))

        if followed:
            st.markdown("**Followed publishers**")
            for item in followed:
                with st.container(horizontal=True, vertical_alignment="center", key=f"publisher-row-followed-{item.channel_id}"):
                    st.text(item.name, width="stretch")
                    st.link_button("View channel", item.url, type="tertiary", icon=":material/open_in_new:")
                    st.button("Unfollow", key=f"unfollow-{item.channel_id}",
                              on_click=change_follow, args=(item,))

            with st.form("publisher-article-feed", clear_on_submit=True):
                target = st.selectbox("Publisher for articles", tuple(item.channel_id for item in followed),
                                      format_func=lambda key: next(item.name for item in followed if item.channel_id == key))
                rss = st.text_input("Publisher’s official article RSS or Atom URL", max_chars=1000,
                                    help="Paste the final public HTTPS feed URL, not the website homepage.")
                save = st.form_submit_button("Add article feed")
                remove = st.form_submit_button("Remove article feed")
            if save or remove:
                item = next(item for item in followed if item.channel_id == target)
                try:
                    url = article_feed_url(rss) if save else ""
                    if save and not url:
                        raise ValueError("Paste the publisher's RSS or Atom URL.")
                    if save and not followed_articles(replace(item, article_feed=url)):
                        raise ValueError("The feed didn't return any article links on the publisher's site.")
                    update_publishers(path, articles=(target, url))
                except (OSError, ParseError, ValueError) as error:
                    st.warning(str(error) if isinstance(error, ValueError) else "Couldn't add or read the article feed.")
                else:
                    st.session_state["discovery_notice"] = ("Article feed added to Discover and Today’s snapshot."
                                                            if save else "Article feed removed.")
                    st.session_state["find-content-show"] = "All"
                    st.rerun()


@st.cache_data(ttl=1800, max_entries=64, show_spinner=False)
def movie_search_snapshot(topic, query):
    return discover_movie_clips(topic, query)


def movie_clips_panel():
    st.subheader("Movie clips", anchor=False)
    st.caption("YouTube scenes from films. Compare how stories are told; these are not historical evidence.")
    st.caption("Westerns, war films, and heroic epics are featured first, alongside Egypt and mythology.")
    with st.form("movie-clip-search"):
        query = st.text_input("Film or scene (optional)", placeholder="Try Tombstone, Troy, or a character or theme",
                              max_chars=120).strip()
        search = st.form_submit_button("Find movie clips", type="primary", icon=":material/search:")
    if search:
        if not query:
            st.session_state.pop("movie_query_results", None)
        else:
            with st.spinner("Searching YouTube for film scenes"):
                try:
                    found = fetch(movie_search_snapshot, CUSTOM_MOVIE_TOPIC, query)
                except RuntimeError:
                    st.warning("YouTube search is unavailable right now. Try again in a moment.")
                    st.session_state.pop("movie_query_results", None)
                else:
                    st.session_state["movie_query_results"] = (query, found)
    saved_query, found = st.session_state.get("movie_query_results", ("", []))
    if query and saved_query == query:
        rows = found
        if not rows:
            st.info("No matching film scenes found. Try a specific film title or character.")
    else:
        browse_more = st.session_state.get("movie_mix_page", 0)
        if st.button("Find more suggestions", key="movie-more", disabled=browse_more >= len(FEATURED_GENRES)):
            genre = FEATURED_GENRES[browse_more]
            with st.spinner("Looking for more film scenes"):
                try:
                    extra = fetch(movie_search_snapshot, genre, "")
                except RuntimeError:
                    st.warning("YouTube search is unavailable right now. Try again in a moment.")
                else:
                    st.session_state["movie_mix_page"] = browse_more + 1
                    st.session_state.setdefault("movie_mix_more", []).extend(
                        {**row, "genre": genre} for row in extra[:4])
                    st.rerun()
        # Preserve the mixed-front ordering and use the initial curated card on duplicates.
        all_rows = mixed_movie_clips() + st.session_state.get("movie_mix_more", [])
        by_url = {}
        for row in all_rows:
            by_url.setdefault(row["url"], row)
        rows = list(by_url.values())
    if not rows:
        return
    st.caption("Watching opens the original upload. Check usage rights before importing or sharing clips.")
    with st.container(key="story-grid"):
        for row in rows:
            identifier = video_id(row["url"])
            thumbnail = link_thumbnail(None, identifier)
            details = [row.get("channel") or "YouTube", row.get("genre", "Film scene")]
            duration = row.get("duration")
            if type(duration) is int or type(duration) is float:
                details.append(format_time(duration))
            if date := row.get("post_date"):
                details.append("Posted " + date)
            if counts := engagement_text(row):
                details.append(counts)
            with st.container(key=f"card-movie-{identifier}", border=True):
                st.html(f'<div class="discover-preview"><span>Film scene</span>'
                        f'<img src="{escape(thumbnail, quote=True)}" alt="" loading="lazy" referrerpolicy="no-referrer"></div>')
                st.text(row["title"])
                st.caption(" · ".join(details))
                if why := row.get("why"):
                    st.caption(why)
                with st.container(horizontal=True):
                    st.link_button("Watch on YouTube", row["url"], type="tertiary", icon=":material/play_circle:")
                    if local_mode():
                        st.button("Use this video", key=f"movie-use-{identifier}", on_click=open_story_source,
                                  args=(row["url"], "Link"), icon=":material/content_cut:")


def show_movie_mix():
    st.session_state["discover-browse"] = "Movie clips"


def featured_movie_shelf():
    with st.container(key="featured-movies", border=True):
        title, action = st.columns([3, 1], vertical_alignment="center")
        title.markdown("**Featured movie clips**")
        action.button("Browse movie clips", key="discover-movies", on_click=show_movie_mix, type="tertiary")
        for column, row in zip(st.columns(3), mixed_movie_clips()[:3]):
            column.caption(row["genre"])
            column.link_button(row["title"], row["url"], type="tertiary")


@st.fragment(run_every=30)
def clip_research_status():
    import time
    if not shorts_research_active():
        return
    summary = clip_research_report(local_cache(), time.time())
    counts = ", ".join(f"{platform}: {count}" for platform, count in sorted(summary["platforms"].items()))
    note = f"Clip research: {summary['total']}/{summary['target']} public posts in the last 12 hours."
    with st.expander("Research coverage and observations"):
        st.caption(note + (f" {counts}." if counts else " The first scan is still pending."))
        st.caption("Views show reach, not approval. A blank metric means unavailable, not zero.")
        if not twitch_config():
            st.caption("Automatic Twitch Clips sampling is not configured. See the README for optional setup.")
        elif "Twitch Clips" not in summary["platforms"]:
            st.caption("No recent Twitch Clips samples. If this persists, check the app token and broadcaster IDs.")
        for platform, fields in sorted(summary["metrics"].items()):
            metrics = ", ".join(f"{n} with {key}" for key, n in fields.items() if n)
            st.caption(f"{platform}: {metrics or 'duration only'}")
        if summary["imported"]:
            counts = ", ".join(f"{name}: {count}" for name, count in sorted(summary["imported"].items()))
            st.caption(f"Imported observations (separate from the automatic quota): {counts}.")
        st.caption("Import only public observations or creator metrics you're authorized to use. No post text, footage, or credentials.")
        st.caption("Platforms: " + ", ".join(EXTRA_PLATFORMS) + ". Timestamps need a timezone, such as 2026-12-08T12:00:00Z.")
        st.code("platform,id,publisher,published_at,duration_seconds,views,likes,dislikes,comments", language=None)
        upload = st.file_uploader("Local observation CSV", type=["csv"], key="research_observations")
        if st.button("Replace imported observations", disabled=upload is None):
            try:
                if upload.size > IMPORT_LIMIT:
                    raise ValueError("Use a CSV under 250 KB.")
                rows = parse_observations(upload.getvalue(), int(time.time()))
                path = research_import_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                write_json(path, rows)
            except (OSError, ValueError) as exc:
                st.error(str(exc) if isinstance(exc, ValueError) else "Could not save local observations.")
            else:
                st.success(f"Saved {len(rows)} unique observations locally. Coverage updates shortly.")
        if research_import_path().is_file() and st.button("Clear imported observations"):
            try:
                write_json(research_import_path(), [])
            except OSError:
                st.error("Could not clear local observations.")
            else:
                st.success("Imported observations cleared.")


def find_content_panel():
    head = page_head("Discover")
    st.caption("Browse a source, then choose Use this video to open it in Add video.")
    is_local = local_mode()
    views = ("Public feeds", "Video archives", "Movie clips") + (("Publishers", "Research library") if is_local else ())
    browse = st.radio("Browse", views, horizontal=True,
                      label_visibility="collapsed", key="discover-browse")
    if browse == "Research library":
        from research_library_panel import library_panel
        library_panel(DATA, lambda: set_page("Settings"))
        return
    clip_research_status()
    if browse == "Movie clips":
        movie_clips_panel()
        return
    followed = ()
    if is_local:
        head.button("Refresh", icon=":material/refresh:", on_click=refresh_discovery,
                    help="Fetch current posts and recordings instead of using the 30-minute cache.")
        if notice := st.session_state.pop("discovery_notice", None):
            st.toast(notice)
        followed = current_followed()
        if browse == "Publishers":
            if followed is not None:
                publisher_panel(DATA.parent / "followed-publishers.json", followed)
                automatic_publishers(followed)
            return
        with st.container(key="discover-tools"):
            if followed is not None:
                publisher_panel(DATA.parent / "followed-publishers.json", followed)
            with st.expander("Search videos", icon=":material/video_search:"):
                video_search_panel()
        followed = followed or ()
    if browse == "Video archives":
        archives_panel(followed)
        return
    query = st.text_input("Search stories", placeholder="Search headlines or publishers").casefold().split()
    with st.expander("Story filters and sorting"):
        topic = st.selectbox("Topic", ("All topics", *TOPICS))
        publisher_slot = st.empty()
        sort_order = st.selectbox("Sort order", ("Top stories", "Newest", "Most viewed"), key="feed-sort")
        view = st.radio("Show", ("With video links", "Story leads", "All"), horizontal=True, key="find-content-show")
    featured_movie_shelf()
    waiting = skeleton(6)
    stories, unavailable = fetch(feed_snapshot, local_mode(), followed)
    waiting.empty()
    st.session_state['archive_feed_seed'] = tuple(stories)

    publishers = sorted({story.source for story in stories} | {item.name for item in followed}, key=str.casefold)
    publisher = publisher_slot.selectbox(
        "Publisher", ("All publishers", "Right-leaning / libertarian", *publishers),
        help="The grouping describes publishers, not the viewpoint of every video.",
    )
    filters_summary = [view, sort_order]
    if topic != "All topics":
        filters_summary.append(topic)
    if publisher != "All publishers":
        filters_summary.append(publisher)
    st.caption(" · ".join(filters_summary))
    if unavailable:
        st.caption("Feeds currently unavailable: " + ", ".join(unavailable))
    right_leaning = {"Fox News", "Sky News Australia", "ReasonTV"}
    matches = [
        story for story in stories
        if (topic == "All topics" or story.topic == topic)
        and (publisher == "All publishers" or story.source == publisher
             or (publisher == "Right-leaning / libertarian" and story.source in right_leaning))
        and (view == "All" or bool(story.recording) == (view == "With video links"))
        and all(term in f"{story.title} {story.source}".casefold() for term in query)
    ]
    filters = (tuple(query), topic, view, publisher, sort_order)
    page_size = 30
    if st.session_state.get("finder_filters") != filters:
        st.session_state.finder_filters = filters
        st.session_state.finder_limit = page_size
    if not matches:
        if stories:
            empty_state("No stories match these filters")
        else:
            empty_state("No stories are available right now", "The public feeds didn’t respond. Try again in a few minutes.")
        return

    limit = st.session_state.finder_limit
    offset = max(0, limit - page_size)
    # Keep video metrics already fetched for visible results when loading more.
    matches = discover_ranked(matches, query=query, order=sort_order, offset=offset)
    st.caption(f"Showing {min(limit, len(matches))} of {len(matches)} results. "
               "Check playback and usage rights before you clip a video.")
    with st.container(key="story-grid"):
        for index, story in enumerate(matches[:limit]):
            story_card(index, story, [story.source, story.topic])

    if limit < len(matches):
        def load_more():
            st.session_state.finder_limit += page_size

        with st.container(horizontal=True, horizontal_alignment="center"):
            st.button("Load more", on_click=load_more, key="finder_load_more", icon=":material/expand_more:")


def home_panel(projects):
    words = "".join(f'<span style="--word:{index}">{word} </span>'
                    for index, word in enumerate("Turn long videos into clips".split()))
    with st.container(key="home-hero"):
        with st.container(key="home-lead"):
            st.html(f'<div class="ez-hero"><h1>{words}<em>worth sharing</em></h1></div>')
            with st.container(key="home-compose"):
                if local_mode():
                    with st.form("prepare-link", border=False):
                        link, action = st.columns([1, 0.36], vertical_alignment="bottom")
                        url = link.text_input("Video link", placeholder="Paste a video link", label_visibility="collapsed")
                        prepare = action.form_submit_button("Continue", type="primary", width="stretch",
                                                            icon=":material/arrow_forward:", icon_position="right")
                    if prepare and url.strip():
                        open_story_source(url.strip(), "Link")
                        st.rerun()
                with st.container(horizontal=True):
                    st.button(
                        "Upload MP4", type="secondary" if local_mode() else "primary",
                        icon=":material/upload:", on_click=open_upload,
                    )
                    if local_mode():
                        selected_sample = DATA.parent / SELECTED_SAMPLE_NAME
                        if selected_sample.is_file() and not selected_sample.is_symlink():
                            st.button("Try a sample", type="tertiary", icon=":material/play_circle:",
                                      help="Use the selected 20-second Alexander excerpt from this workspace.",
                                      on_click=open_selected_sample, args=(selected_sample,))
                        else:
                            st.button("Try a sample", type="tertiary", icon=":material/play_circle:",
                                      help="Open the Alexander sample from ClipZone on YouTube. Requires internet.",
                                      on_click=open_story_source, args=(ONLINE_SAMPLE_URL, "Link"))
                        if SAMPLE_VIDEO.is_file():
                            st.button("Try offline sample", type="tertiary", icon=":material/movie:",
                                      on_click=open_story_source, args=("", "Sample"))
        st.html('<img class="hero-art" src="/studio/hero.svg" alt="">')

    waiting = st.session_state.get("waiting_clip_count", 0)
    active_count = len(st.session_state.get("active_jobs", ()))
    if waiting or active_count:
        with st.container(key="continue-work", border=True, horizontal=True,
                          vertical_alignment="center", horizontal_alignment="distribute", wrap=True):
            with st.container(width="content"):
                st.subheader("Continue where you left off", anchor=False)
                pending = []
                if waiting:
                    pending.append(f"{waiting} {'clip' if waiting == 1 else 'clips'} to review")
                if active_count:
                    pending.append(f"{active_count} {'job' if active_count == 1 else 'jobs'} in the queue")
                st.caption(" · ".join(pending))
            if waiting:
                st.button("Review clips", key="home-review-clips", type="primary",
                          on_click=set_page, args=("Waiting",))
            if active_count:
                st.button("Open processing queue", key="home-processing-queue",
                          on_click=set_page, args=("Queue",))
    if projects:
        recent_videos(projects)
    home_feeds()


def recent_videos(projects):
    with st.container(key="section-recent", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.subheader("Recent videos", anchor=False)
        st.button("View saved videos", icon=":material/arrow_forward:", icon_position="right", type="tertiary",
                  on_click=set_page, args=("Saved",))

    with st.container(key="home-recent"):
        for column, (project, metadata) in zip(st.columns(3), list(projects.items())[:3]):
            picks = saved_picks(project)
            decisions = clip_decisions(project, picks)
            with column, st.container(key=f"card-recent-{project.name}", border=True):
                poster, details = st.columns([1, 2.5])
                with poster:
                    source_poster(project, metadata, decisions)
                with details:
                    source_summary(metadata, picks, decisions)
                    st.button("Review clips", key=f"recent-{project.name}", width="stretch",
                              on_click=open_source_clips, args=(project.name,))


@st.cache_data(ttl=1800, show_spinner=False)
def home_snapshot(stories):
    return snapshot_details(stories)


def engagement_text(counts, *, include_dislikes=False):
    fields = [("view_count", "views"), ("like_count", "likes")]
    if include_dislikes:
        fields.append(("dislike_count", "dislikes"))
    return " · ".join(
        f"{count:,} {label}"
        for field, label in fields if type(count := counts.get(field)) is int and count >= 0
    )


def story_engagement_text(story):
    counts = engagement_text({"view_count": story.view_count, "like_count": story.like_count})
    return f"Video: {counts}" if counts and story.recording and story.recording != story.url else counts


def home_feeds():
    with st.container(key="section-snapshot", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.subheader("Today’s snapshot", anchor=False)
        st.button("Open Discover", type="tertiary", icon=":material/arrow_forward:", icon_position="right",
                  on_click=set_page, args=("Find Content",))
    waiting = skeleton(6, "26rem", "6.5rem")
    stories, _ = fetch(feed_snapshot, local_mode(), current_followed() or ())
    shortlist = snapshot_selection(stories, recording=True, limit=5)
    articles = snapshot_selection(stories, recording=False)
    enriched = fetch(home_snapshot, tuple(shortlist + articles)) if stories else []
    videos = snapshot_selection(enriched[:len(shortlist)], recording=True)
    entries = videos + enriched[len(shortlist):]
    waiting.empty()
    if not entries:
        st.caption("Public feeds are temporarily unavailable.")
        return

    with st.container(key="home-snapshot"):
        for column, group, heading in zip(st.columns(2, gap="large"), (entries[:len(videos)], entries[len(videos):]),
                                          ("Videos", "Articles")):
            if not group:
                continue
            with column:
                st.markdown(f"#### {heading}")
                for story in group:
                    date = story.published.strftime("%b %d, %Y") if story.published else ""
                    byline = " · ".join(filter(None, (story.source, date, "Following" if story.followed else "")))
                    counts = story_engagement_text(story)
                    thumbnail = (
                        f'<img src="{escape(story.thumbnail)}" alt="" loading="lazy" decoding="async" '
                        'referrerpolicy="no-referrer">'
                        if story.thumbnail else ""
                    )
                    metadata = f'<span class="snapshot-metrics">{escape(counts)}</span>' if counts else ""
                    with st.container(key=f"snapshot-{heading.lower()}-{story_action_key(story)}"):
                        st.html(
                            f'<a class="snapshot-item" href="{escape(story.recording or story.url)}" '
                            'target="_blank" rel="noopener noreferrer">'
                            f'<span class="snapshot-thumbnail" aria-hidden="true">{thumbnail}</span>'
                            f'<span class="snapshot-copy"><strong>{escape(story.title)}</strong>'
                            f'<span class="snapshot-byline">{escape(byline)}</span>{metadata}</span></a>'
                        )
                        if story.recording and local_mode():
                            st.button("Use this video", key=f"home-story-{story_action_key(story)}", type="tertiary",
                                      icon=":material/content_cut:", on_click=open_story_source, args=(story.recording, "Link"))


def source_settings(defaults, *, preset_revision=None):
    clips = ClipSettings(**defaults.get("clips", {}))
    export = ExportSettings.from_saved(defaults.get("export", {}))
    draft = st.session_state.get("source_settings_version", 0)
    if preset_revision is not None:
        draft = f"add-{draft}-{preset_revision}"
    left, right = st.columns([2.4, 1], gap="large")
    with left:
        st.markdown("#### Clips")
        perspectives = (*IDEOLOGIES, "")
        default_ideology = clips.ideology if clips.ideology in IDEOLOGIES else ""
        ideology = st.selectbox(
            "Ideology or worldview", perspectives, index=perspectives.index(default_ideology),
            format_func=lambda value: value or "No preference", key=f"ideology-{draft}",
            help="Prioritizes relevant moments and guides hooks and suggested captions.",
        )
        minimum, maximum = st.slider(
            "Clip length range (seconds)", 5, 120, (clips.minimum, clips.maximum),
            key=f"clip-length-{draft}",
            help="EZProp prefers this range. To keep complete thoughts, it may go 10% under or over the nearest limit, up to 3 seconds.",
        )
        count = st.slider(
            "Target clip count", 1, 20, clips.count,
            key=f"clip-count-{draft}",
            help="EZProp may return fewer clips when fewer moments meet the selection criteria.",
        )
        st.markdown("#### Picture")
        size, crop = st.columns(2)
        resolution = size.selectbox(
            "Resolution", list(RESOLUTIONS), index=list(RESOLUTIONS).index(export.resolution),
            key=f"resolution-{draft}",
        )
        framings = SOURCE_FRAMINGS
        framing = crop.selectbox(
            "Framing", framings, index=framings.index(export.framing),
            key=f"framing-{draft}",
            help="Auto speaker tracking crops the vertical clip around the visible speaker.",
        )
        st.markdown("#### Captions")
        captions = st.toggle("Burn captions into video", export.captions, key=f"captions-{draft}")
        text, highlight = st.columns(2)
        text_color = text.color_picker("Text color", export.text_color, disabled=not captions,
                                       key=f"text-color-{draft}")
        highlight_color = highlight.color_picker(
            "Default active word color", export.highlight_color, disabled=not captions,
            key=f"highlight-{draft}",
        )
        speaker_modes = ("Off", "Auto-detect", "On")
        speaker_mode = st.selectbox(
            "Speaker colors", speaker_modes, index=speaker_modes.index(export.speaker_color_mode),
            disabled=not captions, key=f"speaker-color-mode-{draft}",
            help="Auto-detect uses two colors only when two distinct voices are clearly detected. "
                 "One voice, uncertain audio, or missing NVIDIA tools use regular captions. "
                 "On keeps the existing speaker-color behavior.",
        )
        speaker_colors = speaker_mode == "On"
        use_speaker_preview = captions and speaker_mode != "Off"
        first_speaker, second_speaker = st.columns(2)
        first_speaker_color = first_speaker.color_picker(
            "Speaker 1", export.first_speaker_color, disabled=not use_speaker_preview,
            key=f"speaker-one-{draft}",
        )
        second_speaker_color = second_speaker.color_picker(
            "Speaker 2", export.second_speaker_color, disabled=not use_speaker_preview,
            key=f"speaker-two-{draft}",
        )
        font_size = st.slider("Text size", 32, 72, export.font_size, disabled=not captions,
                              key=f"font-size-{draft}")
        bottom_margin = st.slider(
            "Distance from bottom (%)", 5, 45, round(export.bottom_margin / 12.8), disabled=not captions,
            key=f"bottom-margin-{draft}",
        )
    with right, st.container(key="caption-stage"):
        st.subheader("Caption preview")
        if use_speaker_preview:
            if speaker_mode == "Auto-detect":
                st.caption("Example colors when two voices are detected.")
            first_preview, second_preview = st.columns(2)
            with first_preview:
                caption_preview(first_speaker_color, bottom_margin, font_size,
                                active_speaker_color(first_speaker_color), "Speaker 1")
            with second_preview:
                caption_preview(second_speaker_color, bottom_margin, font_size,
                                active_speaker_color(second_speaker_color), "Speaker 2")
        elif captions:
            caption_preview(text_color, bottom_margin, font_size, highlight=highlight_color)
        else:
            st.caption("Captions are off.")

    destinations = st.multiselect(
        "Destinations", list(DESTINATIONS),
        default=defaults.get("destinations", []), format_func=DESTINATIONS.get,
        key=f"destinations-default-{draft}", placeholder="No destinations selected",
        help="Not needed to generate, review, or export clips. Selecting destinations does not post.",
    )
    margin = (export.bottom_margin if bottom_margin == round(export.bottom_margin / 12.8)
              else round(bottom_margin * 12.8))
    settings = ExportSettings(
        resolution, framing, captions, text_color.upper(), highlight_color.upper(),
        font_size, margin, speaker_colors, first_speaker_color.upper(), second_speaker_color.upper(),
        auto_speaker_colors=speaker_mode == "Auto-detect",
    )
    return {"clips": asdict(ClipSettings(minimum, maximum, count, ideology)),
            "export": asdict(settings), "destinations": destinations}


def caption_preview(color, bottom_margin, font_size, highlight="", speaker=""):
    sample = ""
    label = "Caption styling preview"
    if highlight:
        label = f"{speaker} caption preview" if speaker else label
        active = f'<span style="color:{highlight}">{{}}</span>'
        words = (
            "LET’S " + active.format("BEGIN") if speaker == "Speaker 1" else
            "I " + active.format("AGREE") if speaker else
            f'YOUR {active.format("CAPTIONS")} HERE'
        )
        sample = (f'<div style="bottom:{bottom_margin}%;font-size:clamp(8px, {font_size / 7.2:.2f}cqw, 24px);color:{color}">'
                  f"{words}</div>")
    st.html(f'<div class="caption-preview" role="img" aria-label="{label}">{sample}</div>')
    if speaker:
        st.caption(speaker)


def job_status(job):
    message = job["message"]
    if job["state"] != "running":
        return message
    seconds = job["eta_seconds"]
    if seconds is None:
        return f"{message} · Estimating time remaining…"
    if seconds < 60:
        remaining = f"{math.ceil(seconds / 5) * 5} sec"
    else:
        remaining = f"{math.ceil(seconds / 60)} min"
    return f"{message} · About {remaining} left"


def job_track(job):
    """Show the four processing steps, with clips rendered as the last step's progress."""
    if job["state"] == "complete" or job["step"] not in JOB_STEPS:
        return ""
    current = list(JOB_STEPS).index(job["step"])
    items = []
    for index, label in enumerate(JOB_STEPS.values()):
        style = ""
        if index < current:
            state = "is-done"
        elif index > current:
            state = ""
        elif job["state"] == "failed":
            state = "is-failed"
        else:
            state = "is-now"
            if job["step"] == "Rendering" and job["total"]:
                style = f' style="--done:{job["rendered"] / job["total"]:.0%}"'
        items.append(f'<li class="{state}"{style}{" aria-current=step" if index == current else ""}>{label}</li>')
    return f'<ol class="job-track">{"".join(items)}</ol>'


def active_job_ids(jobs):
    return {job["id"] for job in jobs if job["state"] in {"queued", "running"}}


@st.fragment(run_every=2)
def jobs_panel():
    account = current_owner()
    if account is None:
        st.rerun()
    controls = page_head("Processing queue")
    show_completed = controls.toggle("Show completed jobs", value=True, key="show_completed_jobs")
    if controls.button("Review clips", key="queue-review-clips"):
        set_page("Waiting")
        st.rerun()
    jobs = list_jobs(account, include_completed=show_completed)
    active = active_job_ids(jobs)
    if active != st.session_state.get("active_jobs", active):
        st.rerun()  # The sidebar counts changed too.
    st.caption(f"{len(active)} {'job' if len(active) == 1 else 'jobs'} in progress or queued. "
               "When clips are ready, they go to Needs review.")
    if not jobs:
        if show_completed:
            empty_state("No jobs yet", "Add a video to start generating clips.")
            st.button("Add video", key="queue-add-video", type="primary", on_click=open_upload)
        else:
            empty_state("Nothing is processing", "Turn on Show completed jobs to see previous runs.")
        return
    if active:
        st.caption("Processing continues if you close this tab.")
    for job in jobs:
        label, thumbnail = job["label"], job["thumbnail"]
        source = project_root(account) / job["project"] / "source.json" if job["project"] else None
        ready = source is not None and source.is_file()
        if job["kind"] == "link" and ready:
            metadata = read_json(source)
            if label == "Video link":
                label = source_name(metadata)
            thumbnail = thumbnail or link_thumbnail(metadata.get("thumbnail"), metadata.get("youtube_id"))
        state = {"queued": "Pending", "complete": "Complete", "failed": "Failed"}.get(job["state"])
        note = " · ".join(dict.fromkeys(filter(None, (state, job_status(job)))))
        times = " · ".join(
            f"{name} {format_time(round(job['stage_seconds'][stage])) if job['stage_seconds'][stage] >= 1 else '<1 sec'}"
            for stage, name in STAGE_LABELS.items() if stage in job["stage_seconds"]
        )
        with st.container(key=f"card-job-{job['id']}", border=True, horizontal=True, vertical_alignment="center", gap="medium"):
            if thumbnail:
                with st.container(width=150):
                    st.html(f'<div class="discover-preview"><img src="{escape(thumbnail, quote=True)}" alt="" '
                            'referrerpolicy="no-referrer"></div>')
            with st.container(width="stretch"):
                st.html(f'<p class="job-title">{escape(label)}</p><p class="job-note">{escape(note)}</p>{job_track(job)}'
                        + (f'<p class="job-times">{escape(times)}</p>' if times else ""))
            if ready and st.button("Video details", key=f"job-source-{job['id']}",
                                   type="primary" if job["state"] == "complete" else "secondary"):
                open_source(job["project"])
                st.rerun()
            if ready and job["state"] == "complete" and st.button(
                    "Review this video", key=f"job-review-{job['id']}", on_click=open_source_clips, args=(job["project"],)):
                st.rerun()
            if job["state"] == "failed" and st.button("Retry job", key=f"retry-{job['id']}", type="primary",
                                                      icon=":material/replay:"):
                try:
                    retry_job(account, job["id"])
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.rerun()


def queue_render(project, metadata, kind="render", export=None):
    payload = {"export": asdict(export)} if export is not None else {}
    try:
        enqueue(owner, kind, source_name(metadata), payload, project=project.name)
    except ValueError as error:
        st.error(str(error))
    else:
        set_page("Queue")
        st.rerun()


def video_search_panel():
    with st.form("video-search"):
        provider = st.selectbox("Search in", ("YouTube", "Public feed recordings"))
        query = st.text_input("Video title or topic", placeholder="For example, NASA Landsat", max_chars=200)
        search = st.form_submit_button("Search videos", type="primary", icon=":material/search:")

    if search:
        st.session_state.pop("video_search_results", None)
        if not query.strip():
            st.info("Enter a video title or topic.")
        else:
            with st.spinner("Finding videos"):
                try:
                    if provider == "YouTube":
                        videos = search_youtube(query)
                    else:
                        stories, unavailable = feed_snapshot(True, current_followed() or ())
                        terms = query.casefold().split()
                        videos = [
                            {"url": story.recording, "title": story.title, "channel": story.source,
                             "post_date": story.published.date().isoformat() if story.published else None,
                             "view_count": story.view_count, "like_count": story.like_count}
                            for story in rank_stories(stories, query=terms) if story.recording and
                            all(term in f"{story.title} {story.source}".casefold() for term in terms)
                        ][:10]
                        if unavailable:
                            st.caption("Feeds currently unavailable: " + ", ".join(unavailable))
                except RuntimeError as error:
                    st.error(str(error))
                else:
                    st.session_state["video_search_results"] = videos

    videos = st.session_state.get("video_search_results")
    if videos == []:
        st.info("No videos matched that search.")
    for index, video in enumerate(videos or ()):
        with st.container(key=f"card-search-{index}", border=True):
            st.text(video["title"])
            details = [video["channel"]] if video.get("channel") else []
            if video.get("post_date"):
                details.append(f"Posted {video['post_date']}")
            if video.get("duration"):
                details.append(format_time(video["duration"]))
            if details:
                st.caption(" · ".join(details))
            if counts := engagement_text(video, include_dislikes=True):
                st.caption(counts)
            with st.container(horizontal=True):
                st.button("Use this video", key=f"search-video-{index}", icon=":material/content_cut:", on_click=open_story_source,
                          args=(video["url"], "Link"))
                st.link_button("Watch", video["url"], type="tertiary", icon=":material/play_circle:")


def source_preset_controls(defaults):
    from clip_presets import preset_path, read_presets

    version = st.session_state.get("source_settings_version", 0)
    state = st.session_state.get("source_preset_draft", {})
    if state.get("version") != version:
        state = {"version": version, "revision": 0}
    presets = {}
    available = True
    try:
        presets = read_presets(preset_path())
    except ValueError as exc:
        available = False
        st.error(str(exc))

    st.markdown("#### Presets")
    if message := st.session_state.pop("source_preset_notice", None):
        st.success(message)
    st.caption("Presets reuse clip, framing, and caption settings. They don't change defaults or publishing destinations.")
    name, apply, reset = st.columns([2, 1, 1], vertical_alignment="bottom")
    selected_key = name.selectbox("Saved preset", [None, *sorted(presets)],
                                  format_func=lambda key: presets[key]["name"] if key else "Choose a preset",
                                  disabled=not presets, key="saved_source_preset")
    selected = presets.get(selected_key)
    use_preset = apply.button("Apply preset", disabled=not selected, width="stretch")
    reset_settings = reset.button("Use defaults", width="stretch")
    if use_preset or reset_settings:
        draft_key = f"destinations-default-add-{version}-{state['revision']}"
        destinations = list(st.session_state.get(draft_key, defaults.get("destinations", [])))
        state = {"version": version, "revision": state["revision"] + 1,
                 "seed": {key: selected[key] for key in ("clips", "export")} if use_preset else {},
                 "destinations": destinations}
        st.session_state.source_preset_draft = state
        st.success(f"Applied {selected['name']} to this video." if use_preset else "Default settings restored for this video.")
    seed = {**defaults, **state.get("seed", {})}
    if "destinations" in state:
        seed["destinations"] = state["destinations"]
    return seed, state["revision"], selected, available


def source_preset_save_controls(settings, selected, available):
    from clip_presets import change_preset, preset_path

    if not available:
        return
    with st.container(border=True):
        st.caption("Save the settings above as a reusable preset.")
        name, save_new = st.columns([2, 1], vertical_alignment="bottom")
        new_name = name.text_input("New preset name", max_chars=40, key="new_source_preset_name")
        create = save_new.button("Save preset", disabled=not new_name.strip(), width="stretch")
        replace_preset = delete_preset = False
        if selected:
            confirmations, replace_btn, delete_btn = st.columns([2, 1, 1], vertical_alignment="bottom")
            # If another window changes the item, require confirmation of the new snapshot.
            revision = hashlib.sha256(repr(selected).encode()).hexdigest()
            confirm = confirmations.checkbox(f"Allow changes to {selected['name']}",
                                             key=f"confirm_preset_{revision}")
            replace_preset = replace_btn.button("Replace preset", disabled=not confirm, width="stretch") and confirm
            delete_preset = delete_btn.button("Delete preset", disabled=not confirm, width="stretch") and confirm
        action = "create" if create else "replace" if replace_preset else "delete" if delete_preset else None
        if action:
            label = new_name if create else selected["name"]
            try:
                change_preset(preset_path(), action, label, settings, expected=selected)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.source_preset_notice = {
                    "create": "Preset saved.", "replace": "Preset updated.", "delete": "Preset deleted.",
                }[action]
                st.rerun()


def source_panel(defaults):
    head = page_head("Add video")
    if local_mode():
        head.link_button("Cut a clip by hand", "/clip-editor/", type="tertiary", icon=":material/content_cut:")
    methods = ["Link", "Upload MP4", "Local path"]
    if SAMPLE_VIDEO.is_file():
        methods.append("Sample")
    method = st.radio("Input", methods, horizontal=True, key="source_method", label_visibility="collapsed") if local_mode() else "Upload MP4"
    upload, local_path, url = None, "", ""
    if method == "Upload MP4":
        with st.container(key="mp4-upload"):
            upload = st.file_uploader("MP4 file", type=["mp4"])
            st.html('<p class="upload-message" role="status">Uploading MP4…</p>')
    elif method == "Local path":
        local_path = st.text_input("MP4 file path", placeholder="C:\\Videos\\episode.mp4", key="local_video_path")
    elif method == "Sample":
        st.caption("A 37-second conversation between two speakers, made for trying EZProp.")
        local_path = str(SAMPLE_VIDEO)
    if method == "Link":
        url = st.text_input("Link", placeholder="Paste a video link", key="add_source_url")
    elif method != "Sample":
        with st.expander("Original recording link (optional)"):
            url = st.text_input("Original recording link (optional)",
                                placeholder="Paste the original link for reference", key="add_source_url",
                                label_visibility="collapsed")
    summary = st.empty()
    with st.expander("Clip length, framing and captions", icon=":material/tune:"):
        if local_mode():
            seed, revision, selected, available = source_preset_controls(defaults)
            settings = source_settings(seed, preset_revision=revision)
            source_preset_save_controls(settings, selected, available)
        else:
            settings = source_settings(defaults)
        save = st.button("Save settings as defaults", type="tertiary")
    clips, export = settings["clips"], settings["export"]
    summary.caption(f"This video: up to {clips['count']} clips · {clips['minimum']}–{clips['maximum']} sec "
                    f"· {export['framing']} · {'Burned-in captions' if export['captions'] else 'No burned-in captions'}")
    with st.container(horizontal=True, vertical_alignment="center"):
        submitted = st.button("Generate clips", type="primary", icon=":material/content_cut:")
    if not (submitted or save):
        return
    if settings["clips"]["minimum"] >= settings["clips"]["maximum"]:
        st.error("Choose a range with different minimum and maximum lengths.")
    elif save:
        update_defaults(settings)
        st.success("Settings saved for future videos.")
    else:
        submit_source(settings,
                      "Local path" if method == "Sample" else method,
                      url, upload, local_path)


def update_defaults(changes):
    with processing_lock():
        latest = read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
        write_json(DEFAULTS_PATH, {**latest, **changes})


def export_folder_picker():
    stored = read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
    folder = Path(stored.get("export_folder") or Path.home() / "Downloads")
    row = st.container(key="export-folder", horizontal=True, vertical_alignment="center")
    location = row.empty()
    if row.button("Choose folder", icon=":material/folder_open:"):
        try:
            selected = choose_folder(folder if folder.is_dir() else Path.home())
            if selected:
                update_defaults({"export_folder": str(selected)})
                folder = selected
        except (OSError, subprocess.SubprocessError):
            logging.exception("Could not choose export folder")
            st.error("Could not open the folder picker.")
    location.html(f'<p>Save to <strong>{escape(str(folder))}</strong></p>')
    return folder


def how_it_works_panel():
    from picker_learning import MIN_PUBLIC, MIN_REVIEWS

    page_head("How it works")
    st.markdown("**EZProp turns long videos into short, captioned clips. You choose which ones to keep.**")
    st.markdown("**Clip a recording:** Discover or Add video → Processing queue → Needs review → Approved → Export.\n\n"
                "**Start from scratch:** Create video → Add scenes and narration → Preview → Download MP4.")
    with st.container(key="guide-features", border=True):
        st.subheader("What makes it useful", anchor=False)
        st.markdown(
            "- **Find sources fast.** Discover surfaces news, videos, and movie scenes. Follow publishers to see them on Home.\n"
            "- **Get picks from across the video.** The picker looks beyond the intro. On your PC, it can learn "
            "from public clip lengths and the clips you approve or reject.\n"
            "- **Get clips ready for short-form.** EZProp reframes around the speaker and adds timed subtitles. "
            "Optional speaker colors help tell two voices apart.\n"
            "- **Stay in control.** Edit suggested titles, post captions, and hashtags. Export one approved clip "
            "or save a batch with optional SRTs and post copy on desktop."
        )
    with st.expander("How picker learning works", icon=":material/psychology:"):
        st.markdown(
            "**Public research** compares clip lengths from public posts without downloading the videos. "
            f"It needs at least {MIN_PUBLIC} usable samples from several publishers.\n\n"
            "**Your reviews** help the picker spot which lengths and openings you keep. "
            f"It needs at least {MIN_REVIEWS} eligible decisions, including three approvals and three rejections.\n\n"
            "These are hints for new picks, not a prediction of views. Existing clips stay unchanged. "
            "Feedback stays on your PC and applies to Basic and on-device Ollama."
        )
        if local_mode():
            st.button("Open picker settings", key="guide-picker-settings", on_click=open_picker_settings)
    st.caption("Default processing runs on your PC. Public discovery uses the internet. Exporting does not post.")
    st.button("Open Discover", key="guide-discover", on_click=set_page, args=("Find Content",))


def open_picker_settings():
    set_page("Settings")
    st.session_state["settings_open_picker"] = True


def settings_panel(projects, defaults):
    open_picker = st.session_state.get("settings_open_picker", False)
    page_head("Settings").caption("Changes save automatically", width="content")

    if local_mode():
        def save_research_library():
            use_library = st.session_state["research_library_enabled"]
            update_defaults({"research_library_enabled": use_library})
            if use_library and shorts_research_active():
                import sqlite3
                from research_library import archive_posts
                from social_suggestions import cache_path, read_cache
                try:
                    archive_posts(read_cache(cache_path())["posts"])
                except (OSError, sqlite3.Error):
                    logging.warning("Existing public observations could not initialize the research archive.")
        with st.expander("General", icon=":material/settings:", expanded=not open_picker):
            st.toggle(
                "Research library", value=defaults.get("research_library_enabled", False),
                key="research_library_enabled", on_change=save_research_library,
                help="Saves up to 180 days of public clip patterns: platform, clip fingerprint, days, rounded "
                     "length, and if available a view-count band. Lets you use trusted shared research. "
                     "It never records your searches, private projects, clips, transcripts, reviews, "
                     "CSV imports, account details, or credentials. Nothing is uploaded automatically. "
                     "Turning this off pauses archiving and use of shared bundles without deleting saved data.",
            )

    def change_cleanup():
        cleanup = st.session_state["auto_clean_rejected"]
        update_defaults({"auto_clean_rejected": cleanup})
        if cleanup:
            clean_rejected(projects)

    saved = {
        "clips": asdict(ClipSettings(**defaults.get("clips", {}))),
        "export": asdict(ExportSettings.from_saved(defaults.get("export", {}))),
        "destinations": defaults.get("destinations", []),
    }
    with st.expander("Defaults for new videos", icon=":material/tune:", expanded=not open_picker):
        settings = source_settings(defaults)
        if settings["clips"]["minimum"] >= settings["clips"]["maximum"]:
            st.error("Choose a range with different minimum and maximum lengths.")
        elif settings != saved:
            update_defaults(settings)
    if local_mode() and os.name == "nt":
        with st.expander("Export folder", icon=":material/folder_open:"):
            export_folder_picker()
    if local_mode():
        from picker_learning import profile_for
        with st.expander("Picker learning", icon=":material/psychology:", expanded=open_picker):
            st.toggle(
                "Learn from public research and my reviews",
                value=defaults.get("picker_learning", True),
                key="picker_learning",
                on_change=lambda: update_defaults({"picker_learning": st.session_state["picker_learning"]}),
            )
            st.caption("Applies to new Basic and on-device Ollama picks. Hosted rankers don’t receive this feedback. Existing clips stay unchanged.")
            if st.session_state["picker_learning"]:
                profile = profile_for(DATA, FPS)
                public = (f"Typical public length: {profile.public_seconds:g} s."
                          if profile.public_seconds is not None else "Public length signal is still warming up.")
                feedback = ("Review preferences are active." if profile.lengths or profile.openings
                            else "Review signal needs more approvals and rejections.")
                origin = "shared public samples" if profile.shared_reference else "local public samples"
                st.caption(f"{profile.public_count} usable {origin}. {public} "
                           f"{profile.review_count} recent decisions. {feedback}")
    with st.expander("Rejected clip cleanup", icon=":material/delete:"):
        st.toggle(
            "Automatically move older rejected clips to Trash",
            value=defaults.get("auto_clean_rejected", False),
            help="When more than 50 clips are rejected, move the 10 oldest to recoverable Trash.",
            key="auto_clean_rejected", on_change=change_cleanup,
        )


def show_clip_context(clip):
    if clip.get("required_context"):
        st.caption("Context to keep")
        for phrase in clip["required_context"]:
            st.text(phrase)
    for field, label in (("hook", "Hook"), ("pacing", "Pacing"), ("caption_or_framing", "Caption or framing")):
        if value := clip.get("presentation", {}).get(field):
            st.caption(label)
            st.text(value)
    for index, url in enumerate(clip.get("evidence_urls", []), 1):
        st.link_button(f"Evidence {index}", url, type="tertiary")


def submit_source(defaults, method, url, upload=None, local_path=""):
    if method == "Upload MP4" and upload is None:
        st.error("Choose an MP4 to upload.")
        return
    if method == "Local path" and not local_path.strip():
        st.error("Enter the path to an MP4.")
        return

    if method == "Link" and not url.strip():
        st.error("Enter a video link.")
        return

    try:
        with st.spinner("Saving source for background processing"):
            if method == "Upload MP4":
                enqueue(owner, "upload", upload.name, {
                    "name": upload.name, "url": url, "defaults": defaults,
                }, upload=upload)
            elif method == "Local path":
                path = Path(local_path.strip().strip('"'))
                enqueue(owner, "local", path.name, {"path": str(path), "url": url, "defaults": defaults})
            else:
                enqueue(owner, "link", "Video link", {"url": url, "defaults": defaults})
    except ValueError as error:
        st.error(str(error))
        return
    except Exception:
        logging.exception("Could not queue source")
        st.error("Could not save the source for processing.")
        return
    st.session_state.source_settings_version = st.session_state.get("source_settings_version", 0) + 1
    set_page("Queue")
    st.rerun()


def rename_source(project, metadata):
    with st.popover("Rename", type="tertiary", icon=":material/edit:"):
        with st.form(f"rename-{project.name}", border=False):
            name = st.text_input(
                "Display name", source_name(metadata), max_chars=250,
            ).strip()
            if st.form_submit_button("Save name", type="primary"):
                if not name:
                    st.error("Enter a display name.")
                else:
                    path = project / "source.json"
                    with processing_lock():
                        latest = read_json(path)
                        latest["display_name"] = name
                        write_json(path, latest)
                    st.rerun()


def reset_export_dialog():
    preview = st.session_state.pop("export_preview", None)
    if preview:
        preview[1].cleanup()
    st.session_state.pop("export_saved_files", None)


def export_panels(framing, key):
    if framing not in MANUAL_FRAMINGS:
        return None
    labels = ("Speaker 1 (top)", "Speaker 2 (bottom)") if framing == "Stacked speakers" else (
        "Screen (top)", "Presenter (bottom)",
    )
    st.caption("Each panel uses a fixed crop of the same recording. Generate a preview to check both crops.")
    panels = []
    with st.expander("Position both panels", expanded=True):
        for i, (label, col, default) in enumerate(zip(labels, st.columns(2), default_panels(framing))):
            with col:
                st.markdown(f"**{label}**")
                x = st.slider("Left to right", 0, 100, default.x, key=f"{key}-{i}-x")
                y = st.slider("Top to bottom", 0, 100, default.y, key=f"{key}-{i}-y")
                zoom = st.slider("Zoom (%)", 100, 300, default.zoom, step=5, key=f"{key}-{i}-zoom")
                panels.append(Panel(x=x, y=y, zoom=zoom))
    return tuple(panels)


def show_export_preview(work, aspect, guide):
    subtitles = work / "clip.srt"
    width = {"Vertical (9:16)": 215, "Landscape (16:9)": 560, "Square (1:1)": 360}[aspect]
    insets = safe_insets(aspect, guide)
    rule = "inset:" + " ".join(f"{value}%" for value in insets) if insets else "display:none"
    unit_x, unit_y = ASPECT_RATIOS[aspect]
    st.html(f"<style>.st-key-export-preview-media .ez-player{{aspect-ratio:{unit_x}/{unit_y};}}"
            f".st-key-export-preview-media .ez-player::after{{{rule};}}</style>")
    with st.container(key="export-preview-media"):
        st.video(str(work / "clip.mp4"), subtitles={"Captions": subtitles} if subtitles.is_file() else None,
                 width=width, alt="Export preview")
    if insets:
        st.caption("Guide only. Keep important text and faces inside the box. Platform overlays vary; the box is never exported.")


@st.dialog("Export MP4", width="medium", on_dismiss=reset_export_dialog)
def export_dialog(project, metadata, clip):
    settings = project_settings(project)[1]
    st.html(f'<p class="export-name">{escape(source_name(metadata))}</p>')
    layout, captions = st.columns(2)
    aspect = layout.selectbox("Aspect ratio", ASPECT_RATIOS)
    caption_mode = captions.selectbox("Captions", CAPTION_MODES, index=0 if settings.captions else 2)
    framing_options = (*SOURCE_FRAMINGS, *MANUAL_FRAMINGS)
    framing = st.selectbox("Framing", framing_options,
                           index=framing_options.index(settings.framing) if settings.framing in framing_options else 0)
    panels = export_panels(framing, f"export-{project.name}-{clip['id']}-{framing}")
    guide = st.selectbox("Preview guides", SAFE_ZONES, help="Show an estimate of where to keep text and faces clear.")
    margin = settings.bottom_margin
    if caption_mode == "Burned in":
        position = st.slider("Caption distance from bottom (%)", 5, 45, round(margin / 12.8))
        if position != round(margin / 12.8):
            margin = round(position * 12.8)

    folder = export_folder_picker()

    try:
        captions_revision = (subtitle_revision(project, clip["id"]),) if caption_mode != "None" else None
    except (OSError, ValueError):
        reset_export_dialog()
        st.error("Saved subtitle corrections could not be read. Choose None to export without subtitles.")
        return
    options = (project, clip["id"], clip["start"], clip["end"], aspect, caption_mode, framing, margin,
               settings, panels, captions_revision)
    preview = st.session_state.get("export_preview")
    if preview and preview[0] != options:
        st.session_state.pop("export_preview")
        preview[1].cleanup()
        preview = None

    preview_column, export_column = st.columns(2)
    show_preview = preview_column.button("Generate preview", disabled=preview is not None, width="stretch")
    save = export_column.button("Save MP4", type="primary", disabled=not folder.is_dir(), width="stretch")
    if (show_preview or save) and preview is None:
        temp = tempfile.TemporaryDirectory(prefix="ezprop-export-")
        try:
            with st.spinner("Rendering preview…" if show_preview else "Rendering MP4…"):
                prepare_export(project, clip, Path(temp.name), aspect, caption_mode, framing, margin, panels=panels)
        except ValueError as error:
            temp.cleanup()
            st.error(str(error))
        except (RuntimeError, OSError):
            temp.cleanup()
            logging.exception("Could not render export")
            st.error("Could not render this clip.")
        else:
            preview = (options, temp)
            st.session_state["export_preview"] = preview

    if preview:
        work = Path(preview[1].name)
        if save:
            try:
                stem = export_stem(source_name(metadata), clip["id"], clip["start"], aspect)
                st.session_state["export_saved_files"] = save_export(
                    project, clip["id"], work, folder, stem, expected_subtitles=captions_revision,
                )
            except ValueError as error:
                st.error(str(error))
            except OSError:
                logging.exception("Could not save export")
                st.error("Could not write to the export folder. Choose another folder and try again.")
    if paths := st.session_state.get("export_saved_files"):
        st.success("Saved " + " and ".join(path.name for path in paths))
        if st.button("Open folder", icon=":material/folder_open:"):
            try:
                os.startfile(paths[0].parent)
            except OSError:
                st.error("Could not open the export folder.")
    if preview:
        show_export_preview(work, aspect, guide)


def clip_actions(project, metadata, clip, saved, decision, video, key, allow_export, trends, *, stale_subtitles=False):
    """Show the copy and controls for a clip's current decision. Return the chosen decision, caption, and edited fields."""
    if discovery := clip.get("discovery"):
        with st.expander("Source and context"):
            st.link_button("Watch recording", discovery["source_url"], type="tertiary", icon=":material/play_circle:")
            show_clip_context(discovery)
    elif clip.get("required_context") or any(clip.get("presentation", {}).values()):
        with st.expander("Editing notes"):
            show_clip_context(clip)

    caption = saved.get("copy", clip["copy"])
    trends = trends or {}
    title_source = clip.get("excerpt") if clip.get("speaker_exchange") else clip["copy"]
    post_title = saved.get("title", clip.get("title") or short_title(title_source, typical_title_words(trends)))
    if "hashtags" in saved:
        hashtags = saved["hashtags"]
    elif decision == "Waiting":
        hashtags = " ".join(topic_hashtags(clip.get("excerpt", ""), trends))
    else:
        hashtags = ""
    next_decision = None
    if decision == "Waiting":
        with st.form(f"review-{key}", border=False, enter_to_submit=False):
            with st.expander("Edit suggested post text"):
                post_title = st.text_input("Suggested title", post_title, max_chars=100)
                caption = st.text_area(
                    "Suggested caption", caption, height=95,
                    help="Editable text for your social post. This does not change the subtitles in the video.",
                )
                hashtags = st.text_input("Suggested hashtags", hashtags, max_chars=160,
                                         help="Optional. Keep, edit, or clear them. They are not inserted into your caption.")
                if shorts_research_active():
                    st.caption("Based on public short-video samples, not platform-wide trends." if hashtags
                               else "No relevant tags in recent public short-video samples yet.")
                edited = st.form_submit_button("Save edits", width="stretch")
            left, right = st.columns(2)
            approved = left.form_submit_button("Approve", type="primary", width="stretch", disabled=stale_subtitles)
            rejected = right.form_submit_button("Reject", width="stretch")
        if approved or rejected or edited:
            next_decision = "Approved" if approved else "Rejected" if rejected else "Waiting"
    else:
        if "title" in saved and post_title:
            st.text(post_title)
        if hashtags:
            st.text(hashtags)
        if caption:
            st.text(caption)
    if decision == "Waiting":
        return next_decision, caption, {"title": post_title, "hashtags": hashtags}
    if decision == "Approved":
        if allow_export and video.is_file():
            if local_mode() and os.name == "nt":
                if st.button("Export MP4", key=f"export-{key}", type="primary", width="stretch", icon=":material/ios_share:"):
                    reset_export_dialog()
                    export_dialog(project, metadata, clip)
            else:
                st.link_button("Export MP4", f"{media_url(video)}?download=1", type="primary", width="stretch",
                               icon=":material/download:")
        label, target, icon = "Undo approval", "Waiting", ":material/undo:"
    elif decision == "Rejected":
        label, target, icon = "Move to Trash", "Trash", ":material/delete:"
    else:
        label, target, icon = "Restore to Rejected", "Rejected", ":material/restore_from_trash:"
    chosen = st.button(label, key=f"decision-{key}", type="tertiary", icon=icon, width="stretch")
    return (target if chosen else None), caption, {}


def edit_clip_subtitles(project, metadata, clip, key):
    from subtitle_edits import MAX_TEXT, edit_path, editor_rows, save

    clip_id = clip["id"]
    path = project / "transcript.json"
    if not path.is_file():
        return False
    edited = edit_path(project, clip_id).is_file()
    stale = edited and project_settings(project)[1].captions and not render_is_current(project, clip_id)
    if stale:
        st.warning("This preview has old subtitles. Refresh it before reviewing and approving.")
        if st.button("Refresh clip preview", key=f"subtitles-rebuild-{key}",
                     icon=":material/refresh:", width="stretch"):
            queue_render(project, metadata)
    token = "open-subtitle-editor"
    opened = st.session_state.get(token) == key
    if st.button("Close subtitle editor" if opened else "Edit subtitles", key=f"subtitles-toggle-{key}",
                 icon=":material/subtitles:", width="stretch"):
        st.session_state[token] = None if opened else key
        st.rerun()
    if not opened:
        return stale
    try:
        words = read_json(path)
        version, rows = editor_rows(project, clip, words)
    except (OSError, ValueError):
        st.error("Could not open subtitles for this clip.")
        return stale
    if not rows:
        st.caption("No timed subtitles for this clip.")
        return stale
    page_size = 8
    page_count = (len(rows) + page_size - 1) // page_size
    selected = 0
    if page_count > 1:
        selected = st.selectbox("Subtitle page", range(page_count),
                                format_func=lambda n: f"{n + 1} of {page_count}",
                                key=f"subtitles-page-{key}-{page_count}")
    st.caption("Fix text here without changing its timing. These are video subtitles, not your suggested post caption.")
    if not project_settings(project)[1].captions:
        st.caption("This preview has captions off. Your corrections still apply when you export with captions.")
    with st.form(f"subtitle-lines-{key}-{selected}", border=False):
        fields = {}
        for index, when, original, value in rows[selected * page_size:(selected + 1) * page_size]:
            position = format_time(max(0, when - clip["start"] / FPS), precise=True)
            fields[index] = st.text_input(f"Line {index + 1} at {position}", value,
                                         help=f"Original: {original}",
                                         max_chars=max(MAX_TEXT, len(original), len(value)),
                                         key=f"subtitle-text-{key}-{version or 'original'}-{index}")
        saved = st.form_submit_button("Save subtitle corrections", type="primary")
        if edited:
            confirmed = st.checkbox("Confirm restoring all original lines", key=f"subtitle-reset-ok-{key}-{version}")
            reset = st.form_submit_button("Restore original subtitles")
        else:
            reset = confirmed = False
    if saved or reset:
        if reset and not confirmed:
            st.info("Check the confirmation box to restore the original text.")
            return stale
        try:
            changed = save(project, clip, words, fields, expected=version, reset=reset)
        except (OSError, ValueError) as exc:
            st.error(str(exc) if isinstance(exc, ValueError) else "Could not save subtitle corrections.")
        else:
            if changed:
                st.session_state["subtitle-notice"] = (key, "Original subtitles restored." if reset else "Subtitle corrections saved.")
                st.rerun()
            st.info("No subtitle changes to save.")
    return stale


def review_card(project, metadata, clip, title, saved, decision, *, allow_export=False,
                within_source=False, trends=None):
    clip_id = clip["id"]
    key = f"{project.name}-{clip_id}"
    start, end = clip["start"] / FPS, clip["end"] / FPS
    video = clip_file(project, clip_id)
    # A video's own page mixes decisions. The other pages mix videos.
    state = {"Waiting": "Needs review"}.get(decision, decision) if within_source else ""
    source = "" if within_source else f'<p class="clip-meta">{escape(source_name(metadata))}</p>'
    with st.container(key=f"card-clip-{key}", border=True), st.container(horizontal=True, wrap=True):
        if video.is_file():
            with st.container(width=212):
                preview_video(video, title)
        with st.container(width="stretch"):
            st.html(
                f'<div class="clip-head"><h4>{escape(title)}</h4><span class="clip-state is-{decision.lower()}">{state}</span></div>'
                f'{source}<p class="clip-meta"><span class="clip-time">{format_time(start, True)}–{format_time(end, True)}</span>'
                f' · {end - start:.1f} s</p><p class="clip-reason">{escape(clip["reason"])}</p>'
            )
            if signals := clip.get("picker_signals"):
                labels = {"public lengths": "public clip-length patterns", "review feedback": "your review history"}
                notes = ", ".join(labels[signal] for signal in signals if signal in labels)
                if notes:
                    st.caption(f"Picker considered {notes}.")
            notice = st.session_state.get("subtitle-notice")
            if notice and notice[0] == key:
                st.success(notice[1])
                st.session_state.pop("subtitle-notice", None)
            stale_subtitles = edit_clip_subtitles(project, metadata, clip, key) if decision == "Waiting" else False
            next_decision, caption, details = clip_actions(
                project, metadata, clip, saved, decision, video, key, allow_export, trends,
                stale_subtitles=stale_subtitles,
            )
        if next_decision:
            if next_decision == "Approved" and not caption.strip():
                st.error("Add a caption before approving.")
                return
            changed = save_review(project, clip_id, next_decision, caption, expected=decision, **details)
            if changed and decision == "Waiting" and next_decision == "Rejected":
                with processing_lock():
                    if DEFAULTS_PATH.exists() and read_json(DEFAULTS_PATH).get("auto_clean_rejected", False):
                        clean_rejected(projects)
            st.rerun()


def clip_rows(projects, view, focus=None):
    rows = []
    for project, metadata in projects.items():
        if focus is not None and project.name != focus:
            continue
        picks = saved_picks(project)
        if not picks:
            continue
        review = read_review(project)["clips"]
        for clip, label in labeled_clips(picks):
            saved = review.get(str(clip["id"]), {})
            if review_decision(saved) != view:
                continue
            if view == "Waiting" and not clip_file(project, clip["id"]).is_file():
                continue
            rows.append((project, metadata, clip, label, saved))
    return rows


def toggle_approved_batch():
    st.session_state["approved_batch_open"] = not st.session_state.get("approved_batch_open", False)
    st.session_state.pop("approved_batch_result", None)


def approved_batch_panel(rows):
    options = {f"{project.name}-{clip['id']}": (project, source_name(metadata), clip)
               for project, metadata, clip, _, _ in rows}
    chosen = st.multiselect(
        "Approved clips", tuple(options),
        format_func=lambda key: f"{options[key][1]} · Clip {options[key][2]['id']} · "
                                f"{format_time(options[key][2]['start'] / FPS)}",
        max_selections=50,
    )
    include_srt = st.checkbox("Include separate SRT captions", value=True)
    st.caption("Uses the existing MP4s as rendered. Saved post titles, captions, and hashtags go in Post copy.txt. Nothing is posted.")
    folder = export_folder_picker()
    if st.button("Save batch", type="primary", disabled=not chosen or not folder.is_dir()):
        try:
            with st.spinner("Saving the approved clips locally."):
                target, missing = save_approved_batch([options[key] for key in chosen], folder,
                                                      include_srt=include_srt)
        except ValueError as error:
            st.error(str(error))
        except OSError:
            st.error("Could not save the batch. Check your export folder and available space.")
        else:
            st.session_state["approved_batch_result"] = (target, missing, len(chosen))

    if saved := st.session_state.get("approved_batch_result"):
        target, missing, count = saved
        st.success(f"Saved {count} clips to {target}.")
        if missing:
            st.warning(f"{len(missing)} clips had no timed captions. Their MP4s are included.")
        if st.button("Open batch folder", icon=":material/folder_open:"):
            try:
                os.startfile(target)
            except OSError:
                st.error("Could not open the export folder.")


def clips_panel(projects, page):
    head = page_head({"Waiting": "Clips to review", "Approved": "Approved clips", "Rejected": "Rejected clips"}[page])
    view = page
    if page == "Rejected":
        view = st.radio("Show", ("Rejected", "Trash"), horizontal=True, label_visibility="collapsed")

    focus = st.session_state.get("waiting_source") if view == "Waiting" else None
    selected = next((metadata for project, metadata in projects.items() if project.name == focus), None)
    if selected is not None:
        st.caption(f"Showing clips from {source_name(selected)}")
        st.button("Show all videos", on_click=set_page, args=("Waiting",))
    else:
        focus = None
    rows = waiting_rows if view == "Waiting" and not focus else clip_rows(projects, view, focus)
    if not rows:
        if focus is not None:
            st.info("No clips from this video are waiting to be reviewed.")
            return
        empty_state(*{
            "Approved": ("No approved clips yet", "Clips you approve are ready to export from here."),
            "Waiting": ("You’re all caught up", "New clips appear here as soon as they finish rendering."),
            "Rejected": ("No rejected clips", "Clips you reject stay here in case you change your mind."),
            "Trash": ("Trash is empty",),
        }[view])
        if view == "Waiting":
            st.button("Open processing queue", key="empty-review-queue", on_click=set_page, args=("Queue",))
        elif view == "Approved":
            st.button("Review clips", key="empty-approved-review", on_click=set_page, args=("Waiting",))
        return
    if view != "Trash":
        st.caption({"Waiting": "Watch each clip and approve the ones you want to export.",
                    "Approved": "Export a single clip or a batch. Exporting does not post.",
                    "Rejected": "Rejected clips can be moved to Trash. Open Trash to restore them."}[view])
    if focus is None:
        sources = {project.name: source_name(metadata) for project, metadata, *_ in rows}
        if len(sources) > 1:
            selected_source = st.selectbox("Filter by video", ("", *sources),
                                           format_func=lambda key: sources.get(key, "All videos"),
                                           key=f"clip-source-filter-{view}")
            if selected_source:
                rows = [row for row in rows if row[0].name == selected_source]
        else:
            selected_source = ""
    else:
        selected_source = focus
    st.caption(f"{len(rows)} {'clip' if len(rows) == 1 else 'clips'}")
    head.html(VOLUME_CONTROL, width="content")
    if view == "Approved" and local_mode():
        batch_open = st.session_state.get("approved_batch_open", False)
        head.button("Close batch export" if batch_open else "Export batch",
                    key="toggle-approved-batch", icon=":material/download:", on_click=toggle_approved_batch)
        if batch_open:
            with st.container(border=True):
                approved_batch_panel(rows)
    page_size = 12
    if len(rows) > page_size:
        last = (len(rows) - 1) // page_size + 1
        batch = st.selectbox("Page", range(1, last + 1), key=f"clip-page-{view}-{selected_source or 'all'}", width=140) - 1
        rows = rows[batch * page_size:(batch + 1) * page_size]
    trends = local_cache() if view == "Waiting" else {}
    with st.container(key="clip-grid"):
        for row in rows:
            review_card(*row, view, allow_export=view == "Approved", trends=trends)


def queue_panel(project, picks):
    rows = queue(project, picks)
    buffer = Buffer.configured() if local_mode() else None
    draft_mode = bool(buffer) and st.toggle("Enable Buffer test drafts", value=False)
    st.caption("Buffer drafts only" if draft_mode else "Dry run · local queue preview")
    if not rows:
        st.info("Approve a clip and select at least one destination to add it to the queue.")
        return
    table = []
    for row in rows:
        draft = row["draft"]
        status = draft["status"] if draft_mode else "Dry run · queued"
        table.append({
            "Clip": f"{row['label']} · {row['file'].name}",
            "Destination": DESTINATIONS[row["destination"]],
            "Caption": draft.get("copy", row["copy"]) if draft_mode else row["copy"],
            "Status": f"{status} · {draft['id']}" if draft_mode and draft.get("id") else status,
        })
    st.table(table)
    if not draft_mode:
        return
    for row in rows:
        draft = row["draft"]
        if draft.get("message") or draft["status"] == "Submitting":
            message = draft.get("message", "Check the test channel for an interrupted attempt.")
            st.caption(f"{row['label']} · {DESTINATIONS[row['destination']]} · {message}")
    can_submit = any(row["draft"]["status"] in RETRYABLE for row in rows)
    if st.button("Create or retry Buffer drafts", type="primary", disabled=not can_submit):
        with st.status("Checking connected test channels") as status:
            try:
                submit_drafts(project, picks, buffer, lambda message: status.update(label=message))
            except Exception as error:
                status.update(label="Buffer request failed", state="error")
                st.error(str(error))
            else:
                st.rerun()


def review_exports(project, job):
    picks = saved_picks(project)
    _, export = project_settings(project)
    if job and (queued_export := json.loads(job["payload"]).get("export")) is not None:
        export = ExportSettings.from_saved(queued_export)
    ready = frozenset(clip["id"] for clip in picks or [] if render_is_current(project, clip["id"], export))
    return picks, export, ready


@st.fragment(run_every=2)
def active_source_status(owner, project, job_id, ready):
    if current_owner() != owner:
        st.rerun()
    job = active_job(owner, project.name)
    if job is None or job["id"] != job_id or review_exports(project, job)[2] != ready:
        st.rerun()
    st.info(job_status(job))


if os.getenv("EZPROP_SERVER") != "1":
    st.title(APP_NAME)
    st.error("Start EZProp with python server.py to use accounts and background jobs.")
    st.stop()
owner = current_owner()
if owner is None:
    st.title("Sign in to EZProp")
    st.link_button("Sign in to EZProp", "/account/login", type="primary")
    st.stop()
DATA = project_root(owner)
DATA.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
DEFAULTS_PATH = DATA.parent / "settings.json"
defaults = read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
projects = {
    path.parent: read_json(path)
    for path in sorted(
        DATA.glob("*/source.json"),
        key=lambda path: path.with_name("source.mp4").stat().st_mtime
        if path.with_name("source.mp4").exists() else 0,
        reverse=True,
    )
}


def review_page(project, metadata):
    st.button("Saved videos", key="review-back", type="tertiary", icon=":material/arrow_back:", on_click=set_page, args=("Saved",))
    job = active_job(owner, project.name)
    picks, export, ready = review_exports(project, job)
    decisions = clip_decisions(project, picks)
    incomplete = picks is None or len(ready) < len(picks)

    details = [f"{format_time(metadata['duration'])} source"]
    if ideology := metadata.get("ideology"):
        details.append(ideology)
    if metadata.get("url") and not metadata.get("link_host") and not metadata.get("youtube_id"):
        details.append(metadata["url"])
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        with st.container(width="stretch"):
            st.html(f'<h1 class="source-title">{escape(source_name(metadata))}</h1>'
                    f'<p class="clip-meta">{escape(" · ".join(details))}</p>')
        if metadata.get("youtube_id"):
            st.link_button("Watch on YouTube", youtube_url(metadata["youtube_id"]), type="tertiary", icon=":material/open_in_new:")
        elif metadata.get("link_host") and metadata.get("url"):
            st.link_button("Open original link", metadata["url"], type="tertiary", icon=":material/open_in_new:")
        rename_source(project, metadata)
    if decisions:
        st.html(cut_map(metadata, picks, decisions, key=True))

    if job:
        active_source_status(owner, project, job["id"], ready)
        st.button("Open processing queue", on_click=set_page, args=("Queue",))
    elif incomplete:
        st.info("This video is only partly processed.")
        action = "Resume processing" if picks is None else "Render remaining clips" if ready else "Render clips"
        if st.button(action, type="primary"):
            queue_render(project, metadata)
    else:
        if not picks:
            empty_state("No clips stood out", "Nothing in this recording met the selection criteria. A new pass may find something.")
            with st.container(horizontal=True, horizontal_alignment="center"):
                if st.button("Retry clip selection", type="primary", icon=":material/replay:"):
                    queue_render(project, metadata, kind="retry_selection")
        default_export = ExportSettings.from_saved(defaults.get("export", {}))
        with st.container(horizontal=True):
            if picks and default_export != export and st.button("Re-render with saved export defaults"):
                queue_render(project, metadata, export=default_export)
            if not any(clip.get("speaker_exchange") for clip in picks) and st.button(
                "Find a speaker exchange", icon=":material/forum:",
            ):
                queue_render(project, metadata, kind="exchange")
        if not picks:
            return

    if not ready:
        return
    review = read_review(project)
    with st.container(key="section-review", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.subheader("Clips", anchor=False)
        if incomplete:
            st.caption(f"{len(ready)} of {len(picks)} clips ready")
        st.html(VOLUME_CONTROL, width="content")
    trends = local_cache()
    with st.container(key="clip-grid"):
        for clip, label in labeled_clips(picks):
            if clip["id"] in ready and clip["id"] in decisions:
                review_card(project, metadata, clip, label, review["clips"].get(str(clip["id"]), {}), decisions[clip["id"]],
                            within_source=True, trends=trends)
    if job or incomplete:
        return

    destination_key = f"destinations-{project.name}"

    def destinations_changed():
        if current_owner() == owner:
            save_destinations(project, st.session_state[destination_key])

    with st.expander("Publishing queue", icon=":material/schedule_send:"):
        st.multiselect(
            "Destinations", list(DESTINATIONS), default=review["destinations"],
            format_func=DESTINATIONS.get, key=destination_key, on_change=destinations_changed,
            placeholder="Choose channels for approved clips",
        )
        queue_panel(project, picks)


project = DATA / st.session_state.get("source_selection", "")
page = st.session_state.get("page", "Home")
if page == "Review" and project not in projects:
    page = "Saved"
with st.sidebar, st.container(key="studio-navigation"):
    st.html(f'<div class="sidebar-brand"><img src="/studio/mark.svg" alt="">{APP_NAME}</div>')
    active = st.session_state["active_jobs"] = active_job_ids(list_jobs(owner, include_completed=False))
    waiting_rows = clip_rows(projects, "Waiting")
    st.session_state["waiting_clip_count"] = len(waiting_rows)
    counts = {"Queue": len(active), "Waiting": len(waiting_rows)}
    for group, links in (
        ("Start here", (
            ("Home", ":material/home:", "Home"),
            ("Discover", ":material/explore:", "Find Content"),
            ("Add video", ":material/add_circle:", "Add Source"),
            ("Create video", ":material/movie:", "Create video"),
        )),
        ("Videos", (
            ("Saved videos", ":material/video_library:", "Saved"),
            ("Processing queue", ":material/pending_actions:", "Queue"),
        )),
        ("Clips", (
            ("Needs review", ":material/rate_review:", "Waiting"),
            ("Approved", ":material/check_circle:", "Approved"),
            ("Rejected", ":material/block:", "Rejected"),
        )),
        ("", (
            ("How it works", ":material/help_outline:", "How it works"),
            ("Settings", ":material/settings:", "Settings"),
        )),
    ):
        if group:
            st.html(f'<div class="nav-heading">{group}</div>')
        for label, icon, target in links:
            if target == "Create video" and (not local_mode() or os.name != "nt"):
                continue
            selected = page == target or (page == "Review" and target == "Saved")
            st.button(label, key=f"nav-{target}", icon=icon, width="stretch",
                      type="primary" if selected else "tertiary",
                      disabled=selected and page != "Review", on_click=set_page, args=(target,))
            if target in counts:
                # Always present, so a count coming or going never rebuilds the buttons after it.
                st.html(f'<span class="nav-count">{counts[target] or ""}</span>')

    if not local_mode() and st.button("Sign out", key="sign-out", type="tertiary", icon=":material/logout:", width="stretch"):
        sign_out(st.context.cookies.get(COOKIE))
        st.session_state.clear()
        st.rerun()

with st.container(key=f"page-{PAGES[page][0]}"):
    if page == "Home":
        home_panel(projects)
    elif page == "Find Content":
        find_content_panel()
    elif page == "Add Source":
        source_panel(defaults)
    elif page == "Create video":
        if local_mode() and os.name == "nt":
            from video_creator_panel import creator_panel
            page_head("Create video")
            creator_panel()
        else:
            empty_state("Create video is local only", "Open EZProp on a Windows PC to try it.")
    elif page == "Saved":
        source_library(projects)
    elif page == "Queue":
        jobs_panel()
    elif page == "Review":
        review_page(project, projects[project])
    elif page == "Settings":
        settings_panel(projects, defaults)
    elif page == "How it works":
        how_it_works_panel()
    else:
        clips_panel(projects, page)
