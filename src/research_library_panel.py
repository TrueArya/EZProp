"""Operator controls for the local and shared public research libraries."""
import streamlit as st

from research_library import (MAX_BYTES, PLATFORMS, encode, enabled, load_bundle, local_rows,
                              merge_rows, pack_path, read_bundle, shared_rows, starter_hint, summary,
                              write_bundle)


def library_panel(projects, open_settings):
    st.subheader("Research library", anchor=False)
    if not enabled(projects):
        st.info("Research library is off. Turn it on in Settings → General to collect public observations and use trusted bundles.")
        st.button("Open general settings", key="research-library-settings", on_click=open_settings)
        return
    st.caption("Public clip patterns are collected over time. Your projects, searches, reviews, and imported CSVs stay out.")
    local, shared = local_rows(), shared_rows()
    a, b = st.columns(2)
    a.metric("Public clips observed here", len(local))
    b.metric("Clips in shared research", len(shared))
    if hint := starter_hint(shared)[0]:
        st.caption(f"Starter reference: about {hint:g} seconds. Used only as a weak hint when there isn't enough local research.")
    elif shared:
        st.caption("Not enough recent examples across two platforms to guide picking yet.")
    if local or shared:
        reference=st.radio("Reference", ("Local archive", "Shared library"), horizontal=True,
                           index=0 if local else 1, key="research-reference")
        results=summary(local if reference=="Local archive" else shared)
        if results:
            st.table(results)
        else:
            st.info("No observations in this library yet.")
    else:
        st.info("The archive fills while EZProp researches public clips. You can also import a trusted bundle.")
    with st.expander("Import a shared research bundle"):
        st.caption("Only import a bundle from a curator or source you trust. Imports merge by clip and keep the newer observation.")
        upload = st.file_uploader("Research bundle (JSON)", type=["json"], key="research-bundle-file")
        if st.button("Merge into shared library", key="research-bundle-import", disabled=upload is None):
            try:
                if upload.size > MAX_BYTES:
                    raise ValueError("Use a research bundle under 4 MB.")
                new = read_bundle(upload.getvalue())
                if not new:
                    raise ValueError("This bundle has no current observations.")
                target = pack_path()
                # Only persist manually imported data; don't copy the managed feed into this file.
                write_bundle(target,merge_rows(load_bundle(target),new))
                st.toast("Research bundle merged.")
                st.rerun()
            except (OSError, ValueError) as error:
                st.error(str(error) if isinstance(error,ValueError) else "Could not save the shared bundle.")
    with st.expander("Prepare a contribution"):
        st.caption("Nothing is uploaded. Select only platforms whose observation data you have permission to redistribute. "
                   "The bundle includes platform, a public clip fingerprint, day, length band, and reach band.")
        def reset_permission():
            st.session_state["research-contribute-permission"] = False
        selected=st.multiselect("Platforms to include", PLATFORMS, key="research-contribute-platforms",
                                on_change=reset_permission)
        rows=tuple(row for row in local if row[0] in selected)
        st.caption(f"{len(rows)} unique clips would be included. Shared imports are never re-exported here.")
        consent=st.checkbox("I have permission to share the selected public observations.",
                            key="research-contribute-permission")
        st.download_button("Download contribution", data=encode(rows), file_name="ezprop-research-contribution.json",
                           mime="application/json", key="research-contribute-download",
                           disabled=not rows or not consent, on_click="ignore")
