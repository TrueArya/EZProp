"""Operator controls for the local and shared public research libraries."""
from datetime import datetime, timezone
import json
import os
import sqlite3
import time
from pathlib import Path

import streamlit as st
from readable_table import table

from research_counts import approved_count, label_counts, study_counts

from clip_research import report, research_slot
from social_suggestions import active, local_cache
from picker_learning import read_json_local

from research_library import (MAX_SHARED_BYTES, PLATFORMS, contribution_folder, encode, enabled,
                              load_bundle, local_rows, merge_rows, pack_path, read_bundle,
                              read_shared_enabled, save_contribution, shared_library, starter_hint,
                              approved_cloud_total, summary, write_bundle)


def library_panel(projects, open_settings):
    st.subheader("Research library", anchor=False)
    _research_progress()
    local_editing_findings()
    cloud_connection_panel()
    from research_curator_panel import curator_review_panel
    curator_review_panel()
    reading, contributing = read_shared_enabled(projects), enabled(projects)
    if not reading or not contributing:
        st.button("Open general settings", key="research-library-settings", on_click=open_settings)
    if not reading:
        st.info("Reading shared research is off. Turn it on in Settings Ã¢â€ â€™ General to use trusted bundles.")
    st.caption("Both summaries below are read-only. The full shared folder and incoming submissions stay private. "
               "Your projects, searches, reviews, and imported CSVs stay out.")
    with st.expander("How shared approval works"):
        st.write("If the curator has enabled scheduled approval, eligible opted-in submissions wait at least "
                 "48 hours after receipt and are checked at midnight UTC. Only the approved snapshot "
                 "is available to authorized readers. No one can edit it here.")
    local = local_rows() if contributing else ()
    shared, connection = shared_library() if reading else ((), "off")
    if connection == "connected":
        st.caption("Cross-device research: connected to the approved read-only snapshot.")
    elif connection == "unavailable":
        st.info("The configured approved snapshot is not available. EZProp is showing local or imported data only.")
    elif connection == "not configured":
        st.caption("Cross-device research is not configured. You can still import a trusted research bundle.")
    a, center, b = st.columns([2, 1, 2])
    a.metric("Public clips observed here", len(local))
    with center:
        share_open = share_controls(projects, contributing)
    total = None
    if reading and connection == "connected":
        try:
            total = approved_cloud_total()
        except (OSError, ValueError):
            pass
    b.metric("Total approved clips", total if total is not None else approved_count(shared))
    st.caption("Approved aggregate patterns travel with the shared total. Individual results stay private.")
    device_history_panel()
    own_contribution_results()

    if local:
        table([{"Your findings": label, "Count": n} for label, n in label_counts(local)])
    if share_open:
        contribution_panel(projects)
    if hint := starter_hint(shared)[0]:
        st.caption(f"Starter reference: about {hint:g} seconds. Used only as a weak hint when there isn't enough local research.")
    elif shared:
        st.caption("Not enough recent examples across two platforms to guide picking yet.")
    if local or shared:
        reference=st.radio("Reference", ("Local archive", "Shared library"), horizontal=True,
                           index=0 if local else 1, key="research-reference")
        results=summary(local if reference=="Local archive" else shared)
        if results:
            table(results)
        else:
            st.info("No observations in this library yet.")
    else:
        st.info("No observations available yet. Use a trusted shared bundle or opt in to collecting contributions.")
    if reading:
        published_benchmark()
        import_bundle()
    if not contributing:
        st.caption("Contributions are off. Reading shared research does not share anything from this PC.")


def cloud_connection_panel(location="discover"):
    from workspace import local_mode
    import research_cloud as cloud
    if os.name != "nt" or not local_mode():
        return
    opened = f"cloudflare-open-{location}"
    automatic = cloud.operator_setup_available()
    username_key = f"cloudflare-username-{location}"
    from research_device import enabled as device_history_enabled
    help_text = ("Pick a unique nickname for your linked research profile. Names ignore capitalization. "
                 "The device key, not the nickname, protects your history." if device_history_enabled() else
                 "Use a nickname to recognize this research connection on this PC. In local-only mode it is "
                 "not sent to Cloudflare and does not grant access.")
    username = st.text_input(
        "Research username (optional)", value=cloud.connection_username(), max_chars=24, key=username_key,
        help=help_text + " Avoid using your real name or email.",
    )
    if st.button("Connect Cloudflare", key=f"cloudflare-connect-{location}", icon=":material/cloud:",
                 help="Verify your private research connection. Sharing stays opt-in."):
        if automatic:
            try:
                cloud.connect_using_operator_setup(username=username)
                st.success("Connected to the approved research total. Sharing stays opt-in.")
            except ValueError as error:
                st.error(str(error))
            except OSError:
                st.error("The saved setup could not connect. Check your internet or open manual setup.")
        else:
            st.session_state[opened] = True
    if automatic:
        st.caption("This device is set up. No key to paste.")
    if st.button("Hide manual setup" if st.session_state.get(opened) else "Manual setup",
                 key=f"cloudflare-manual-{location}"):
        st.session_state[opened] = not st.session_state.get(opened, False)
        st.rerun()
    if not st.session_state.get(opened):
        return
    st.caption("Ask the research operator for the Worker URL and a reader key. The contributor key is optional. "
               "Keys are encrypted on this PC. Connecting does not turn on sharing.")
    current_url = cloud.origin()
    st.caption(f"Configured address: {current_url or 'Not connected'}")
    with st.form(f"private-research-connection-{location}", clear_on_submit=True):
        url = st.text_input("Cloudflare Worker URL", value=current_url or "",
                            placeholder="https://research.account.workers.dev", max_chars=253)
        reader = st.text_input("Reader key", type="password", max_chars=64)
        contributor = st.text_input("Contributor key (optional)", type="password", max_chars=64)
        if st.form_submit_button("Verify and connect"):
            try:
                cloud.connect(url, reader, contributor, username=username)
                st.success("Connected to the approved research total.")
            except (OSError, ValueError) as error:
                st.error(str(error))
    if cloud.origin() and st.button("Disconnect private research", key=f"disconnect-private-research-{location}"):
        try:
            cloud.disconnect()
            st.session_state.pop(username_key, None)
            st.rerun()
        except OSError:
            st.error("Could not save the disconnected setting.")


@st.fragment(run_every=15.0)
def _research_progress():
    if not active():
        st.caption("Background public research is off on this install.")
        return
    now = time.time()
    state = local_cache()
    progress = report(state, now)
    st.caption("Research runs in the background every two hours while EZProp is open. It samples public stats "
               "and studies up to 20 reusable Wikimedia Commons clips per batch. The video and audio measurements stay on this PC.")
    from clip_research import SLOT_SECONDS, WINDOW, manual_allowance, quota_reset_state, request_quota_reset
    import research_runs
    from social_suggestions import cache_path

    path = cache_path()
    requested, claimed = quota_reset_state(path)
    _,remaining,since = manual_allowance(path,state,now)
    manual = research_runs.state(path)
    busy = manual.get("status") in research_runs.LIVE
    meter, action = st.columns([3, 1], vertical_alignment="center")
    limitless = research_runs.limitless_active(manual)
    meter.metric("Public clips sampled", research_runs.coverage_count(
        progress["total"], progress["target"], manual, remaining=remaining))
    if action.button("Reset quota", key="research-reset-quota",
                     disabled=busy or bool(requested and now < requested + SLOT_SECONDS),
                     help="Keep past findings and start a fresh allowance. Queues one extra batch. Available once every two hours."):
        try:
            request_quota_reset(path, now)
        except OSError:
            st.error("Could not queue a reset. Try again shortly.")
        else:
            st.rerun()
    half, full, cancel = st.columns([2,2,1],vertical_alignment="center")
    if half.button("Research Clips",key="research-half",disabled=busy or remaining<2,
                   help="Start one batch of up to half the remaining allowance, rounded down."):
        try:
            if research_runs.request(path,"half",remaining,now):
                st.rerun()
        except OSError:
            st.error("Could not queue the research batch. Try again.")
    if full.button("Limitless research",key="research-limitless",disabled=busy,
                   help="Bypass the local quota only. Source limits still apply. Runs in paced batches until stopped."):
        try:
            if research_runs.request(path,"limitless",remaining,now):
                st.rerun()
        except OSError:
            st.error("Could not start limitless research. Try again.")
    if busy and cancel.button("Stop",key="research-manual-stop",disabled=manual.get("status")=="stopping"):
        try:
            if research_runs.stop(path):
                st.rerun()
        except OSError:
            st.error("Could not stop research. Try again.")
    if busy or manual.get("status") in {"done","stopped","failed"}:
        title="Limitless research" if manual["mode"]=="limitless" else "Half-quota research"
        status={"waiting":"waiting for the next paced batch","done":"finished"}.get(manual["status"],manual["status"])
        st.caption(f"{title}: {status} · {manual.get('added',0):,} new public clips saved.")
    if limitless:
        st.caption("Limitless is on. The local quota is paused for this run; source limits still apply.")
    elif not remaining:
        st.caption("Quota reached. Normal research is paused until there is room again.")
    elif since:
        st.caption("Counting from the last quota reset. Earlier findings are kept.")
    else:
        st.caption("Counting the last 12 hours.")
    if not limitless and claimed < requested and now < requested + WINDOW:
        st.caption("Reset queued. The next batch starts as soon as the researcher is free.")
    next_check = datetime.fromtimestamp(research_slot(now)[2], timezone.utc)
    st.caption(f"Next UTC batch: {next_check:%d %b, %H:%M} UTC. Counts depend on available clips.")
    if progress["platforms"]:
        table([{"Platform": name, "Clips sampled": count}
                  for name, count in sorted(progress["platforms"].items())])


def local_editing_findings():
    from clip_study import history

    try:
        rows = history()
    except (OSError, ValueError, sqlite3.Error):
        rows = []
    st.caption(f"Clips studied from video and audio on this PC: {len(rows)} (recent local history).")
    patterns = study_counts(rows)
    if patterns:
        table([{"Your editing findings": label, "Count": n} for label, n in patterns])
        st.caption("Observed editing choices, not proof of what held viewers.")


BENCHMARK_SOURCES = (
    ("TikTok", "https://github.com/luminati-io/tiktok-posts-dataset-samples"),
    ("Instagram Reels", "https://github.com/luminati-io/Instagram-Reels-dataset-samples"),
    ("Facebook Reels", "https://github.com/luminati-io/Facebook-dataset-samples"),
)


def benchmark_rows():
    """A separate, display-only aggregate reference, never a clip observation bundle."""
    location = os.getenv("EZPROP_RESEARCH_LIBRARY_FILE", "").strip()
    if not location or not Path(location).expanduser().is_absolute():
        return ()
    path = Path(location).expanduser().with_name("short-video-benchmark.json")
    payload = read_json_local(path, 8192)
    if not isinstance(payload, dict) or set(payload) != {"version", "platforms"}:
        return ()
    if type(payload["version"]) is not int or payload["version"] != 1:
        return ()
    rows = payload["platforms"]
    if not isinstance(rows, list) or len(rows) != 3:
        return ()
    keys = {"platform", "clips", "median_seconds", "caption_words", "median_plays", "hashtags"}
    for row, (platform, _) in zip(rows, BENCHMARK_SOURCES):
        if not isinstance(row, dict) or set(row) != keys or row["platform"] != platform:
            return ()
        n = row["clips"]
        if type(n) is not int or not 0 < n <= 10000:
            return ()
        for key, ceiling in (("median_seconds", 180), ("caption_words", 500),
                             ("median_plays", 10**12), ("hashtags", n)):
            value = row[key]
            if value is None and key == "median_seconds":
                continue
            if type(value) not in (int, float) or not 0 <= value <= ceiling:
                return ()
    return tuple(rows)


def published_benchmark():
    if not (rows := benchmark_rows()):
        return
    with st.expander("Published short-video benchmark", expanded=True):
        st.caption(f"{sum(row['clips'] for row in rows):,} clips from published samples. Reference only; "
                   "this does not affect ranking or count as live observations.")
        table([{"Platform": row["platform"], "Clips": row["clips"],
                   "Median seconds": row["median_seconds"], "Median post-caption words": row["caption_words"],
                   "Median plays or views": row["median_plays"], "With hashtags": row["hashtags"]}
                  for row in rows])
        st.caption("Facebook coverage is too small for a platform-wide conclusion; its records lack durations. "
                   "Metadata cannot show subtitle timing, framing, pacing, or transitions.")
        st.markdown("Sources: " + ", ".join(f"[{name}]({url})" for name, url in BENCHMARK_SOURCES))


def import_bundle():
    with st.expander("Import a shared research bundle"):
        st.caption("Only import a bundle from a curator or source you trust. Imports merge by clip and keep the newer observation.")
        upload = st.file_uploader("Research bundle (JSON)", type=["json"], key="research-bundle-file")
        if st.button("Import on this PC", key="research-bundle-import", disabled=upload is None):
            try:
                if upload.size > MAX_SHARED_BYTES:
                    raise ValueError("Use a research bundle under 12 MB.")
                new = read_bundle(upload.getvalue(), snapshot=True)
                if not new:
                    raise ValueError("This bundle has no current observations.")
                target = pack_path()
                # Only persist manually imported data; don't copy the managed feed into this file.
                write_bundle(target, merge_rows(load_bundle(target, snapshot=True), new, snapshot=True))
                st.toast("Research bundle merged.")
                st.rerun()
            except (OSError, ValueError) as error:
                st.error(str(error) if isinstance(error,ValueError) else "Could not save the shared bundle.")



def share_controls(projects, contributing):
    from research_library import auto_share_settings, configure_auto_share

    folder = contribution_folder()
    stored = auto_share_settings(projects)
    switch = "research-auto-share-switch"
    opened = "research-share-open"

    def toggle():
        if st.session_state[switch]:
            st.session_state[opened] = True
        else:
            try:
                configure_auto_share(projects=projects)
            except OSError:
                st.session_state["research-share-error"] = "Could not turn off auto-share. Please try again."

    if st.button("Share clip info", key="research-share-button", disabled=not contributing):
        st.session_state[opened] = True
    st.session_state[switch] = bool(stored)
    st.toggle("Auto-share", key=switch, on_change=toggle, disabled=not contributing or folder is None,
              help="Off by default. If you opt in, future eligible observations go to private curator review.")
    if error := st.session_state.pop("research-share-error", None):
        st.error(error)
    if not st.session_state.get(opened) or not contributing:
        return False
    return True


def contribution_panel(projects):
    from research_library import auto_share_settings, configure_auto_share

    with st.expander("Share public clip information", expanded=True):
        st.caption("Only platform, a public clip fingerprint, dates, length band and view-count band are shared. "
                   "With permission, eligible measurements add compact editing flags and a pseudonymous creator group. "
                   "No footage, transcripts, raw creator names, searches or reviews are shared.")
        folder = contribution_folder()
        active = auto_share_settings(projects)
        shown = str(folder) if folder is not None else None
        if st.session_state.get("research-share-destination") != shown:
            st.session_state["research-contribute-permission"] = False
            st.session_state["research-share-destination"] = shown
        if folder is not None:
            st.text(f"Private submissions: {folder}")
        if active:
            st.caption("Auto-share is on for: " + ", ".join(active["platforms"]) + ".")
        def reset_permission():
            st.session_state["research-contribute-permission"] = False
        selected = st.multiselect("Platforms to include", PLATFORMS, key="research-contribute-platforms",
                                  on_change=reset_permission)
        rows = tuple(row for row in local_rows() if row[0] in selected)
        st.caption(f"{len(rows)} archived clips can be shared once. Auto-share sends only future observations.")
        consent = st.checkbox("I have permission to share the selected public observations and compact learning metadata.",
                              key="research-contribute-permission")
        st.download_button("Download contribution", data=encode(rows), file_name="ezprop-research-contribution.json",
                           mime="application/json", key="research-contribute-download",
                           disabled=not rows or not consent, on_click="ignore")
        from research_patterns_panel import measure_examples
        if isinstance(folder, str):
            measure_examples()
        if folder is None:
            st.caption("Auto-share needs a configured private submissions folder. You can still download a bundle.")
            return
        if st.button("Send to shared submissions", key="research-contribute-send", disabled=not rows or not consent):
            try:
                save_contribution(selected, projects=projects, permission=consent, learning=True)
                st.success("Sent for curator review. The shared library was not changed.")
            except (OSError, ValueError) as error:
                st.error(str(error) if isinstance(error, ValueError) else "Could not save the contribution.")
        if st.button("Enable auto-share" if not active else "Update auto-share platforms",
                     key="research-auto-share-confirm", disabled=not selected or not consent):
            try:
                configure_auto_share(selected, projects=projects, permission=consent, destination=str(folder), learning=isinstance(folder,str))
            except (OSError, ValueError) as error:
                st.error(str(error) if isinstance(error, ValueError) else "Could not save auto-share.")
            else:
                st.toast("Auto-share is on for future observations only.")
                st.rerun()


def device_history_panel():
    from research_device import enabled, history
    import research_cloud as cloud
    if not enabled() or not cloud.connection_username() or not cloud.origin():
        return
    with st.expander("My Research Data"):
        st.caption(f"Research profile: {cloud.connection_username()}. Only this Windows profile can open its linked history.")
        if not st.button("Load my research data", key="device-research-history"):
            return
        try:
            rows, more = history(cloud.origin())
        except (OSError, ValueError):
            st.warning("Device history is not available. Your individual receipts are separate.")
            return
        if not rows:
            st.caption("No new submissions linked to this device.")
            return
        from research_receipts import format_time
        table([{"Received":format_time(row["received"]), "Status":row["status"].title(),
                "Clips":sum(count for _,count in row["platforms"])} for row in rows])
        if more:
            st.caption("Only the first page of linked submissions is shown.")
        st.download_button("Download my research summaries", json.dumps(rows, indent=2),
                           "my-research.json", "application/json")


def own_contribution_results():
    from workspace import local_mode
    from research_receipts import root, results, format_time
    from research_patterns import SPECS
    if os.name!="nt" or not local_mode() or not root().is_dir():
        return
    with st.expander("Your contribution results"):
        st.caption("Only this installation can open its receipts. Shared learning never displays individual submissions.")
        refresh=st.button("Check my contribution results", key="research-my-receipts")
        try:
            reports,failed=results(refresh)
        except (OSError,ValueError):
            st.warning("Could not open saved contribution results.")
            return
        if failed:
            st.caption("Some receipts are not available yet. Cached results are still shown.")
        if not reports:
            st.caption("No returned results yet.")
        for item in reports:
            platforms=", ".join(f"{n:,} {p}" for p,n in item["platforms"])
            st.write(f"**{item['status'].title()}** · {format_time(item['received'])}")
            st.caption(platforms)
            if item["accepted"] is not None:
                st.caption(f"{item['accepted']:,} accepted · {item['added']:,} new to shared research")
            for (label,_),(yes,total) in zip(SPECS.values(),item["traits"]):
                if total:
                    st.caption(f"{label}: {yes:,} of {total:,} measured clips in this submission")
