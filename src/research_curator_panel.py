"""Owner-only review controls for the existing Cloudflare inbox."""
import hashlib
import sqlite3

from filelock import Timeout
import streamlit as st
from readable_table import table

import research_cloud as cloud
import research_brain as brain
from research_curator_review import Curator, enrollment, vault


def curator_review_panel():
    enrolled = enrollment()
    if not enrolled:
        return
    curator = Curator(*enrolled, vault())
    state = st.session_state
    with st.expander("Curator Review (owner only)"):
        st.caption("Review submissions in plain English. Approval and rejection stay on this PC. "
                   "Only Publish shares the approved total and aggregate patterns. Use one curator PC.")
        try:
            total, last = curator.totals()
            st.metric("Approved unique clips on this PC", f"{total:,}")
            st.caption(f"Last published from this PC: {last:,}. No clips or contributor details are published.")
            if st.button("Refresh private inbox", key="curator-refresh"):
                state["curator-inbox"] = curator.inbox()
                state.pop("curator-preview", None)
            if "curator-inbox" in state:
                names = state["curator-inbox"]
                if not names:
                    st.info("No unreviewed submissions.")
                else:
                    st.caption(f"{len(names)} unreviewed submissions. After reviewing, archive files in Cloudflare if the inbox fills.")
                    name = st.selectbox("Choose a submission", names,
                        format_func=lambda n: "Submission " + n[20:28].upper(), key="curator-selection")
                    if st.button("Summarize submission", key="curator-preview-button"):
                        item = curator.preview(name)
                        # Retain only summaries and the digest between reruns.
                        state["curator-preview"] = (item.name, item.digest, item.observed, item.platforms,
                                                    item.eligible, item.new, item.valid)
                    cached = state.get("curator-preview")
                    if cached and cached[0] == name:
                        _, digest, observed, platforms, eligible, new, valid = cached
                        if eligible:
                            st.write(f"{eligible:,} eligible unique clips in this submission; "
                                     f"{new:,} would be new if all listed platforms are approved.")
                            st.caption(f"Most recent observation: {observed} (UTC).")
                            table([{"Platform": p, "Clips": count} for p, count in platforms])
                        elif valid:
                            st.warning("There are no current eligible clips in this submission.")
                        else:
                            st.warning("This file is not a valid EZProp research submission.")
                        with st.form("curator-decision-" + digest, clear_on_submit=True):
                            chosen = st.multiselect("Platforms with permission to contribute", [p for p, _ in platforms])
                            confirm = st.checkbox("I verified permission to share aggregate metadata from the selected platforms.")
                            approve = st.form_submit_button("Approve selected platforms", disabled=not eligible)
                            reject = st.form_submit_button("Reject submission")
                            if approve or reject:
                                if approve and not (chosen and confirm):
                                    st.warning("Select the eligible platforms and confirm permission first.")
                                else:
                                    added = curator.decide(name, digest, chosen if approve else None)
                                    returned=curator.send_receipts(only=name) if cloud.learning_ready(curator.origin) else 0

                                    state["curator-inbox"] = tuple(n for n in names if n != name)
                                    state.pop("curator-preview", None)
                                    state.pop("curator-learning-preview-data", None)
                                    state["curator-result"] = (f"Approved locally. {added:,} new clips. Nothing published."
                                                               if approve else "Rejected locally. Nothing published.")
                                    if returned:
                                        state["curator-result"] += " The private result is available to the contributor."

                                    st.rerun()
            if pending := curator.pending_receipts():
                st.caption(f"{pending:,} review results are waiting to be returned privately.")
                if st.button("Send private review results", key="curator-send-receipts"):
                    if not cloud.learning_ready(curator.origin):
                        st.info("The upgraded research gateway is not available yet. The results were kept locally.")
                    else:
                        n=curator.send_receipts()
                        remain=curator.pending_receipts()
                        st.success(f"Returned {n:,} private review results. {remain:,} still waiting.")
            if result := state.pop("curator-result", None):
                st.success(result)
            if total > 0 and st.button("Preview approved research", key="curator-learning-preview"):
                state["curator-learning-preview-data"] = curator.learning_metadata()
            metadata = state.get("curator-learning-preview-data")
            if metadata:
                combined_total, rows = brain.unpack(metadata)
                from research_patterns_panel import show
                if rows:
                    show(rows)
                with st.form("curator-publish-learning-" + hashlib.sha256(metadata).hexdigest(), clear_on_submit=True):
                    confirm = st.checkbox(f"Publish {combined_total:,} approved clips and {len(rows)} aggregate patterns.")
                    if st.form_submit_button("Publish approved research"):
                        if not confirm:
                            st.warning("Confirm before publishing.")
                        elif cloud.origin() != curator.origin:
                            st.error("Connect this device to the same private research gateway as the curator.")
                        elif not cloud.learning_ready(curator.origin):
                            st.warning("The learning gateway has not been deployed. Nothing was published.")
                        else:
                            curator.publish_learning(cloud.role_key("READER"),metadata)
                            state.pop("curator-learning-preview-data", None)
                            state["curator-result"] = f"Published and verified: {combined_total:,} clips and {len(rows)} patterns."
                            st.rerun()
        except (OSError, ValueError, sqlite3.Error, Timeout) as exc:
            message = str(exc) if isinstance(exc, (ValueError, OSError)) and not isinstance(exc, Timeout) else ""
            st.error(message if message and type(exc) in (OSError, ValueError)
                     else "Could not complete curator review. Refresh and try again.")
