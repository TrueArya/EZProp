"""Formatting and optional evidence import inside existing research sharing."""
import sqlite3

import streamlit as st

import research_patterns as patterns


def show(rows):
    for key, high, nh, low, nl, creators in sorted(rows, key=lambda r:r[0]):
        label, evidence = patterns.SPECS[key]
        st.write(f"**{label}:** {high:,} of {nh:,} higher-view clips vs. "
                 f"{low:,} of {nl:,} lower-view clips.")
        st.caption(f"{evidence}. Matched across {creators:,} platform/creator groups.")


def measure_examples():
    st.markdown("**Analyze authorized example clips with known views**")
    st.caption("Import up to eight clips and record their view counts and age at measurement in the CSV. "
               "An optional public clip ID links a measurement to matching public stats. No media or transcript is shared.")
    st.download_button("Download CSV template", b"filename,platform,creator,age_days,views,public_id\n",
                       "comparison-template.csv", "text/csv", key="pattern-template")
    with st.form("pattern-measure"):
        manifest = st.file_uploader("Matching view-count CSV", type=["csv"])
        files = st.file_uploader("Matching video files", type=["mp4","webm","ogv"], accept_multiple_files=True)
        confirm = st.checkbox("I have permission to analyze these clips; the CSV records observed views, not estimates.")
        if st.form_submit_button("Analyze on this PC"):
            if not (confirm and manifest and files):
                st.warning("Choose the CSV and videos, then confirm permission.")
            else:
                try:
                    if (len(files)>8 or len({f.name for f in files}) != len(files)
                            or any(f.size > 32*1024*1024 for f in files)
                            or sum(f.size for f in files) > 96*1024*1024 or manifest.size > 64_000):
                        raise ValueError("Use up to eight unique files, each under 32 MB, with a 96 MB combined limit.")
                    with st.spinner("Measuring frames and sound locallyâ€¦"):
                        n = patterns.save_pairs({f.name:f.getvalue() for f in files}, patterns.read_manifest(manifest.getvalue()))
                    st.session_state["pattern-saved"] = n
                    st.success(f"Saved {n:,} measured clips on this PC.")
                except (OSError, sqlite3.Error, ValueError) as exc:
                    st.error(str(exc) if type(exc) is ValueError else "Could not save this comparison batch.")
