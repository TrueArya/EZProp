"""Streamlit surface for the local Create video prototype."""
import json
import logging
import re
import shutil
import sqlite3
from time import monotonic
from pathlib import Path

import streamlit as st

from creator_credits import CARD_SECONDS
from creator_import_tracks import MAX_SRT, read_srt
from creator_stock import fetch_asset, search
from health_media import fetch_health_visual, health_download
from pipeline import ASPECT_RATIOS, ASPECT_RATIO_HELP, DEFAULT_RESOLUTION, RESOLUTIONS, RESOLUTION_HELP, resolution_label
from publishing import CREATOR_DESTINATIONS, DESTINATIONS, submit_creator_draft
from creator_editing import CaptionStyle, EXIT_TRANSITIONS, FIT, FONTS, PLACEMENT, TRANSITIONS
from creator_timeline import clear_history, preview_timings, set_order, show_timeline, split_spec, track_data, undo_order
from creator_voices import DELIVERY, VOICES, WINDOWS, ready as voices_ready, sample as voice_sample
from video_creator import (
    CAPTIONS, MAX_AUDIO_TRACKS, MAX_DURATION, MAX_MEDIA, MAX_MUSIC, MAX_SCENES,
    AudioTrack, Media, Scene, build, new_creator_workspace, speak, split_script, visual_duration,
)

EXAMPLE = [
    ("Start with a question", "What makes a short video easy to follow? One clear idea."),
    ("Show the detail", "Show one example at a time, and give each detail room to breathe."),
    ("End with the takeaway", "Keep the sequence simple. A clear beginning, middle, and end are enough."),
]


def _close_preview():
    engine = st.session_state.pop("create-work", None)
    if engine:
        engine.cleanup()
    for key in ("create-preview", "create-preview-pending", "create-preview-error"):
        st.session_state.pop(key, None)


def _set_rows(rows):
    _close_preview()
    clear_history()
    for key in ("create-selected","create-playhead","create-timings","create-timeline-event"):
        st.session_state.pop(key,None)
    st.session_state["create-stock-assets"]={}
    st.session_state["create-split-visuals"]={}
    generation = st.session_state.get("create-generation",0)+1
    st.session_state["create-generation"] = generation
    ids = []
    for i,(title,script) in enumerate(rows,1):
        key=f"{generation}-{i}"
        ids.append(key)
        st.session_state[f"create-title-{key}"] = title
        st.session_state[f"create-words-{key}"] = script
    st.session_state["create-scenes"] = ids
    st.session_state["create-next"] = len(ids)+1


def _add():
    rows=st.session_state["create-scenes"]
    if len(rows)<MAX_SCENES:
        clear_history()
        i=st.session_state["create-next"]
        key=f"{st.session_state['create-generation']}-{i}"
        st.session_state["create-next"]=i+1
        st.session_state[f"create-title-{key}"]=f"Scene {len(rows)+1}"
        st.session_state[f"create-words-{key}"]=""
        st.session_state["create-scenes"]=[*rows,key]


def _move(key,by):
    rows=st.session_state["create-scenes"].copy()
    i=rows.index(key)
    if 0<=i+by<len(rows):
        rows[i],rows[i+by]=rows[i+by],rows[i]
        set_order(rows)


def _remove(key):
    rows=st.session_state["create-scenes"]
    if len(rows)>1:
        clear_history()
        st.session_state.get("create-timings",{}).pop(key,None)
        if st.session_state.get("create-selected")==key:
            st.session_state.pop("create-selected",None)
        st.session_state["create-scenes"]=[row for row in rows if row!=key]
        st.session_state.get("create-stock-assets",{}).pop(key,None)
        st.session_state.get("create-split-visuals", {}).pop(key, None)
        for name in ("title","words","media"):
            st.session_state.pop(f"create-{name}-{key}",None)


def _split_scene(request):
    state = st.session_state
    key, span, seconds, cues = request
    specs = state.get("create-split-specs", {})
    rows = state["create-scenes"]
    if key not in rows or key not in specs or len(rows) >= MAX_SCENES:
        return
    spec = specs[key]
    media = _media(spec[2])
    duration = None
    if media and Path(media.name).suffix.lower() in (".mp4", ".webm", ".ogv"):
        duration = visual_duration(media)
    left, right = split_spec(spec, span, seconds, cues, video_duration=duration)
    count = state["create-next"]
    new_key = f"{state['create-generation']}-{count}"
    state["create-next"] = count + 1
    for scene_key, parts in ((key, left), (new_key, right)):
        names = ("title", "words", None, "fit", "in", "out", "transition", "hold", "exit")
        for name, value in zip(names, parts):
            if name is not None:
                state[f"create-{name}-{scene_key}"] = value
    if media:
        state.setdefault("create-split-visuals", {})[new_key] = media
    at = rows.index(key) + 1
    state["create-scenes"] = [*rows[:at], new_key, *rows[at:]]
    state["create-selected"] = new_key
    state.get("create-timings", {}).pop(key, None)
    clear_history()


def _stamp(upload):
    if isinstance(upload,Media):
        return (upload.name,len(upload.data),upload.credit)
    return (upload.file_id,upload.name,upload.size) if upload else None


def _size(upload):
    return len(upload.data) if isinstance(upload,Media) else upload.size


def health_visual_panel(rows):
    if not (item := health_download(st.session_state.get("create-health-visual"))):
        return
    with st.container(border=True):
        st.markdown("**Import a health visual**")
        st.text(item.title)
        st.caption("Silent FDA visual. Keep its health message in context and don't imply FDA endorsement. "
                   "EZProp includes the source and credits in the export.")
        st.link_button("Original FDA toolkit", item.page, type="tertiary")
        st.link_button("FDA reuse policy", item.terms, type="tertiary")
        target = st.selectbox("Add health visual to", rows, key="create-health-target",
                              format_func=lambda key: f"Scene {rows.index(key) + 1}")
        add, cancel = st.columns(2)
        if cancel.button("Cancel import", key="create-cancel-health"):
            st.session_state.pop("create-health-visual", None)
            st.rerun()
        if add.button("Add visual to scene", key="create-use-health"):
            if (st.session_state.get(f"create-media-{target}") or
                    st.session_state.get("create-stock-assets", {}).get(target)):
                st.error("Remove the existing visual or choose an empty scene.")
                return
            try:
                with st.spinner("Downloading the official FDA file..."):
                    asset = fetch_health_visual(item.url)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.setdefault("create-stock-assets", {})[target] = asset
                hold = f"create-hold-{target}"
                st.session_state[hold] = max(item.seconds, st.session_state.get(hold, 0.0))
                st.session_state[f"create-fit-{target}"] = FIT[0]
                st.session_state[f"create-in-{target}"] = st.session_state[f"create-out-{target}"] = 0.0
                st.session_state["create-health-imported"] = f"Added to Scene {rows.index(target) + 1}. Credits will be exported."
                st.session_state.pop("create-health-visual", None)
                st.rerun()


def stock_panel(rows):
    with st.expander("Find free-to-use images or videos"):
        st.caption("Images: Wikimedia Commons and The Met Open Access. Videos: Wikimedia Commons. Only search terms are sent; check each source's rights before using it.")
        with st.form("create-stock-search"):
            kind=st.selectbox("Media type",("Images","Videos"),key="create-stock-kind")
            query=st.text_input("Search reusable media",max_chars=100,key="create-stock-query")
            submitted=st.form_submit_button("Search reusable media")
        if submitted:
            st.session_state.pop("create-stock-results",None)
            try:
                with st.spinner("Checking files and reuse terms..."):
                    hits=search(query,kind)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["create-stock-results"]=hits
                if not hits:
                    st.info("No supported files with clear reuse metadata in these results. Try a broader search or upload your own.")
        hits=st.session_state.get("create-stock-results",())
        if not hits:
            return
        labels={key:f"Scene {index+1}: "+str(st.session_state.get(f"create-title-{key}",""))
                for index,key in enumerate(rows)}
        target=st.selectbox("Add to scene",rows,format_func=labels.__getitem__,key="create-stock-target")
        # Result indexes keep the widget bounded and avoid making untrusted file names into HTML.
        i=st.selectbox("Reusable result",range(len(hits)),
                       format_func=lambda n:f"{hits[n].title} ({hits[n].license})",
                       key=f"create-stock-result-{hash(tuple(hits))}")
        item=hits[i]
        st.text(f"{item.license} | {item.author}")
        st.link_button("View file and reuse terms",item.source)
        if item.license_url:
            st.link_button("View license",item.license_url)
        if st.button("Use in selected scene",key="create-use-stock"):
            if st.session_state.get(f"create-media-{target}"):
                st.error("Remove the local upload from that scene first.")
            else:
                try:
                    with st.spinner("Loading the selected media..."):
                        asset=fetch_asset(item)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.setdefault("create-stock-assets",{})[target]=asset
                    st.success(f"Added to Scene {rows.index(target)+1}. Credits will be exported.")



def _media(upload):
    return upload if isinstance(upload,Media) else Media(upload.name,upload.getvalue()) if upload else None


def _transition_samples():
    # Fixed strings only. Each word performs its own entrance/exit effect.
    chips="".join(f'<span tabindex="0" class="creator-fx-chip" data-fx="{effect or "cut"}"><b>{name}</b></span>'
                  for name,effect in TRANSITIONS.items())
    st.caption("Hover over or tab to an effect to preview it.")
    st.html(f'<div class="creator-fx-grid" aria-label="Transition previews">{chips}</div>')


def _audio_panel():
    with st.expander("Find music & sounds"):
        st.caption("Searches Wikimedia Commons. Only your search terms are sent. Review each file's rights before using it.")
        with st.form("create-audio-search"):
            query=st.text_input("Search music and sounds",max_chars=100,key="create-audio-query",
                                placeholder="Ambient piano, waves, footsteps...")
            submitted=st.form_submit_button("Find music and sounds")
        if submitted:
            st.session_state.pop("create-audio-results",None)
            try:
                with st.spinner("Finding reusable audio..."):
                    results=search(query,"Audio")
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["create-audio-results"]=results
                if not results:
                    st.info("No supported audio with clear reuse terms. Try a broader search.")
        hits=st.session_state.get("create-audio-results",())
        if hits:
            selected=st.selectbox("Reusable audio",range(len(hits)),
                                  format_func=lambda i:f"{hits[i].title} ({hits[i].license})",
                                  key=f"create-audio-result-{hash(tuple(hits))}")
            item=hits[selected]
            st.text(f"{item.license} | {item.author}")
            st.link_button("Listen and check reuse terms",item.source)
            if item.license_url:
                st.link_button("View audio license",item.license_url)
            if st.button("Use this sound",key="create-use-audio"):
                try:
                    with st.spinner("Loading audio..."):
                        st.session_state["create-stock-audio"]=fetch_asset(item,kind="music")
                        st.session_state["create-audio-choice"]="Commons"
                except ValueError as exc:
                    st.error(str(exc))
    stock=st.session_state.get("create-stock-audio")
    choices=["Upload","Record"]+(["Commons"] if stock else [])
    source=st.radio("Background audio source",choices,horizontal=True,key="create-audio-choice")
    # Keep both widgets mounted so switching sources does not discard an upload.
    with st.expander("Import your own audio",expanded=source=="Upload"):
        local=st.file_uploader("Local audio (MP3, WAV or Ogg)",type=["mp3","wav","ogg"],
                               key="create-music",max_upload_size=10)
    with st.expander("Record audio",expanded=source=="Record"):
        st.caption("Recording starts only when you press the microphone. Your recording stays on this PC.")
        recorded=st.audio_input("Record a sound",key="create-record-audio",sample_rate=24000)
    music={"Upload":local,"Record":recorded,"Commons":stock}[source]
    if stock and source=="Commons":
        st.text(stock.credit.splitlines()[0])
        st.audio(stock.data,format={".wav":"audio/wav",".mp3":"audio/mpeg",".ogg":"audio/ogg"}[Path(stock.name).suffix])
        if st.button("Remove Commons audio",key="create-remove-stock-audio"):
            st.session_state.pop("create-stock-audio",None)
            st.rerun()
    st.markdown("**Mix and timing**")
    volume=st.slider("Music volume (%)",0,30,12,key="create-music-level",disabled=music is None)
    fade=st.checkbox("Fade audio in and out",value=False,key="create-music-fade",disabled=music is None)
    a,b=st.columns(2)
    start=a.number_input("Audio starts at (seconds)",0.,float(MAX_DURATION),step=.25,key="create-music-start",
                         disabled=music is None)
    end=b.number_input("Audio ends at (seconds)",0.,float(MAX_DURATION),step=.25,key="create-music-end",
                       disabled=music is None,help="0 = play until the file or video ends.")
    if music and _size(music)>MAX_MUSIC:
        st.error("Choose audio up to 10 MB.")
    return music,volume,fade,start if music else 0.,end if music else 0.


def _additional_audio_panel():
    state = st.session_state
    count = state.get("create-extra-audio-count", 0)
    st.caption("Layer sound effects or music under your narration. Each track has its own volume and timing.")
    result = []
    for index in range(1, count + 1):
        key = f"audio-{index}"
        with st.expander(f"Audio track {index + 1}", expanded=True):
            upload = st.file_uploader("Audio file (MP3, WAV or Ogg)", type=["mp3", "wav", "ogg"],
                                      key=f"create-{key}-file", max_upload_size=10)
            level = st.slider("Volume (%)", 0, 30, 12, key=f"create-{key}-volume")
            fade = st.checkbox("Fade in and out", key=f"create-{key}-fade")
            a, b = st.columns(2)
            start = a.number_input("Starts at (seconds)", 0., float(MAX_DURATION), step=.05,
                                   key=f"create-{key}-start")
            end = b.number_input("Ends at (seconds)", 0., float(MAX_DURATION), step=.05,
                                 key=f"create-{key}-end", help="0 = play until the file or video ends.")
            if upload:
                result.append((key, AudioTrack(_media(upload), level / 100, start, end, fade), _stamp(upload)))
    a, b = st.columns(2)
    if a.button("Add audio track", key="create-audio-add", disabled=count >= MAX_AUDIO_TRACKS - 1):
        state["create-extra-audio-count"] = count + 1
        st.rerun()
    if b.button("Remove last audio track", key="create-audio-remove", disabled=count == 0):
        state["create-extra-audio-count"] = count - 1
        st.rerun()
    return result


def _import_panel(cap):
    with st.expander("Import voice or captions"):
        st.caption("Move your imported tracks on the timeline or enter a start time. EZProp-generated voice and captions are locked to their scene. Imported tracks end at the last scene.")
        local_voice = st.file_uploader("Imported voice (MP3 or WAV)",type=["mp3","wav"],key="create-local-voice",max_upload_size=10)
        local_srt = st.file_uploader("Imported captions (UTF-8 SRT)",type=["srt"],key="create-local-srt")
        voice_start=captions_start=0.
        voice_length=None
        captions_blob=None
        subtitle_cues=[]
        import_error=False
        auto_voice=False
        if local_voice:
            auto_voice=st.checkbox("Auto-generate captions from imported voice",key="create-auto-voice-captions",
                                    disabled=cap=="Off",help="Uses the installed speech-to-text model on this PC. Captions follow your imported voice when you move it.")
            auto_voice=auto_voice and cap!="Off"
            if auto_voice:
                st.caption("Captions are generated when you render. Imported SRT captions can still be used.")
            voice_start=st.number_input("Imported voice starts at (seconds)",0.,75.,step=.05,
                                        key="create-voice-start")
            remembered=st.session_state.get("create-voice-duration")
            if remembered and remembered[0]==_stamp(local_voice):
                voice_length=remembered[1]
            if local_voice.size>MAX_MUSIC:
                st.error("Choose a voice file under 10 MB.")
                import_error=True
        if local_srt:
            enabled=cap!="Off"
            selected_start=st.number_input("Imported captions start at (seconds)",0.,75.,step=.05,
                                           key="create-captions-start",disabled=not enabled)
            if enabled:
                captions_start=selected_start
                try:
                    if local_srt.size>MAX_SRT:
                        raise ValueError("Choose an SRT file under 100 KB.")
                    captions_blob=local_srt.getvalue()
                    subtitle_cues=read_srt(captions_blob)
                except ValueError as exc:
                    st.error(str(exc))
                    import_error=True
            else:
                st.caption("Caption output is Off. Choose Burned in or Separate SRT to export imported captions.")
    return (local_voice,voice_start,voice_length,local_srt if cap!="Off" else None,
            captions_start,captions_blob,subtitle_cues,import_error,auto_voice)


def _narration_panel():
    with st.expander("Narration voice", expanded=True):
        installed=voices_ready()
        options=list(VOICES)[1:]+[WINDOWS] if installed else [WINDOWS]
        if st.session_state.get("create-narrator") not in options:
            st.session_state["create-narrator"]=options[0]
        a,b=st.columns(2)
        narrator=a.selectbox("Narrator", options, format_func=VOICES.__getitem__, key="create-narrator")
        if narrator==WINDOWS:
            st.session_state["create-delivery"]="Natural"
        delivery=b.selectbox("Delivery", DELIVERY, key="create-delivery", disabled=narrator==WINDOWS,
                           help="Calm slows the read slightly. Upbeat picks up the pace.")
        if installed:
            st.caption("English voices run on this PC. Your script isn't sent anywhere.")
        else:
            st.caption("This beta uses the Windows voice. It does not download a voice pack.")
        if st.button("Hear sample", key="create-hear-narrator"):
            try:
                with st.spinner("Generating the voice sample..."):
                    data=voice_sample(narrator, delivery, speak)
                st.session_state["create-voice-sample"]=(narrator,delivery,data)
            except (ValueError,OSError) as exc:
                st.error(str(exc))
        sample=st.session_state.get("create-voice-sample")
        if sample and sample[:2]==(narrator,delivery):
            st.audio(sample[2],format="audio/wav")
    return narrator,delivery


def _creator_buffer_panel(folder, name, credits_required, credits_ok, buffer, open_settings, separate_captions):
    with st.expander("Buffer draft export"):
        if not buffer:
            st.caption("Connect Buffer in Settings to send a draft, or download the MP4 to share it yourself.")
            if open_settings:
                st.button("Open Buffer settings", key="create-buffer-settings", on_click=open_settings)
            return
        choices = [key for key in CREATOR_DESTINATIONS if buffer.channels.get(key)]
        if not choices:
            st.info("Choose a supported channel in Buffer settings first.")
            if open_settings:
                st.button("Open Buffer settings", key="create-buffer-settings", on_click=open_settings)
            return
        st.caption("Sends only the current MP4 and your post text. EZProp includes any media credits. Nothing is scheduled or posted.")
        if separate_captions:
            st.caption("Separate SRT files are not sent. Download the SRT or render with burned-in captions.")
        key = f"create-buffer-{folder.name}"
        with st.form(key):
            destination = st.selectbox("Buffer destination", choices, format_func=DESTINATIONS.__getitem__)
            title = st.text_input("Video title", value=name, max_chars=100)
            caption = st.text_area("Post text (optional)", max_chars=2000)
            approved = st.checkbox("I have permission to send this video and its media to Buffer.")
            clicked = st.form_submit_button("Send one draft to Buffer", disabled=not credits_ok)
        if clicked:
            if not approved:
                st.warning("Confirm you have permission to send this video first.")
                return
            try:
                with st.spinner("Sending the selected draft to Buffer..."):
                    work = Path(st.session_state["create-work"].name)
                    status, value = submit_creator_draft(
                        folder, work.parent / "buffer-drafts.sqlite3", buffer,
                        destination, title, caption, credits_required=credits_required, approved=approved and credits_ok,
                    )
            except sqlite3.Error:
                status, value = "Check Buffer", "The local status could not be saved. Check Buffer Drafts before retrying."
            st.session_state["create-buffer-result"] = key, status, value
        result = st.session_state.get("create-buffer-result")
        if result and result[0] == key:
            _, status, value = result
            if status == "Draft created":
                st.success(f"Unscheduled draft in Buffer. Draft ID: {value}")
            elif status == "Check Buffer":
                st.warning(value)
            else:
                st.error(value)


def _storyboard_toolbar(studio):
    toolbar = studio.container(key="creator-toolbar", horizontal=True,
                               horizontal_alignment="distribute", vertical_alignment="center", wrap=True)
    with toolbar:
        st.caption("Build scenes, preview the cut, then export.")
        st.markdown("[Jump to preview](#video-export)")
        with st.popover("New storyboard", icon=":material/add_box:"):
            topic=st.text_input("Video idea",max_chars=90,placeholder="A short introduction to an idea",key="create-idea")
            script=st.text_area("Script (one scene per line)",max_chars=1900,
                                placeholder="Write one short paragraph per scene, or start with just an idea.",key="create-script")
            choices=st.columns(2)
            if choices[0].button("Set up storyboard",key="create-storyboard"):
                try:
                    storyboard=split_script(script,topic)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    _set_rows(storyboard)
                    st.rerun()
            choices[1].button("Try an example",key="create-example",on_click=_set_rows,args=(EXAMPLE,))
            st.caption("Setting up a new storyboard replaces the draft. An idea creates three editable prompts, not AI-written facts. Paste a script to fill the scenes automatically.")


def _timeline_controls(studio, split_error):
    with studio.container(key="creator-timeline", border=True):
        with st.container(key="create-timeline-actions", horizontal=True, wrap=True,
                          horizontal_alignment="distribute", vertical_alignment="center"):
            st.subheader("Timeline", anchor=False)
            from pipeline import DATA
            from picker_learning import learning_enabled
            if learning_enabled(DATA):
                from research_brain import active_rows, creation_tip
                if tip := creation_tip(active_rows(DATA)):
                    st.caption(tip)
            with st.container(horizontal=True, width="content", gap="small"):
                if st.button("Undo", key="create-order-undo",
                             disabled=not st.session_state.get("create-undo-order")):
                    undo_order()
                    st.rerun()
                if st.button("Redo", key="create-order-redo",
                             disabled=not st.session_state.get("create-redo-order")):
                    undo_order(True)
                    st.rerun()
        snap = st.checkbox("Snap to scene edges", value=True, key="create-snap",
                           help="Snaps the playhead and imported tracks to nearby scene boundaries when dragged.")
        timeline_box = st.container(key="create-timeline-host")
        st.caption("Drag scenes to reorder. Move the playhead inside a scene and choose Split. "
                   "Generated narration and captions stay with the scene; render again after editing.")
        if split_error:
            st.warning(split_error)
    return snap, timeline_box


def _scene_picker(rows):
    state = st.session_state
    selected = state.get("create-selected")
    if selected not in rows:
        selected = rows[0]
    state["create-selected"] = selected
    picker_key = "create-scene-picker"
    state[picker_key] = selected
    labels = {
        row: f"{index}. " + (state.get(f"create-title-{row}", "").strip() or "Untitled scene")
        for index, row in enumerate(rows, 1)
    }

    def select_scene():
        state["create-selected"] = state[picker_key]

    st.selectbox("Jump to scene", rows, format_func=labels.__getitem__, key=picker_key,
                 on_change=select_scene, help="Open a scene to edit its visual, narration, and timing.")
    return selected


def _scene_editor(rows):
    specs=[]
    selected = _scene_picker(rows)
    show_all = st.checkbox("Show all scenes", key="create-show-all-scenes",
                           help="Show each scene card instead of focusing on the selected scene.")
    if not show_all:
        # Keep inactive widgets mounted so their uploads and edits survive scene switches.
        hidden = ", ".join(f".st-key-creator-scene-{key}" for key in rows if key != selected)
        if hidden:
            st.html(f"<style>{hidden} {{ display: none; }}</style>")
    for n,key in enumerate(rows,1):
        scene_title = st.session_state.get(f"create-title-{key}", "").strip() or "Untitled scene"
        heading = f"{n:02d}  {scene_title[:36]}"
        with st.container(key=f"creator-scene-{key}"), st.expander(heading, expanded=selected == key):
            name=st.text_input("Scene title",max_chars=72,key=f"create-title-{key}")
            narration=st.text_area("Narration",max_chars=340,key=f"create-words-{key}")
            media=st.file_uploader("Scene visual",type=["png","jpg","jpeg","mp4","webm","ogv"],key=f"create-media-{key}", max_upload_size=20,
                                  help="Up to 20 MB. Short clips hold the last frame if narration is longer.")
            stock=st.session_state.get("create-stock-assets",{}).get(key)
            if stock:
                st.text("Imported visual: "+stock.credit.splitlines()[0])
                if media:
                    st.caption("Your uploaded file takes priority over the imported visual.")
                if st.button("Remove imported visual",key=f"create-remove-stock-{key}"):
                    st.session_state["create-stock-assets"].pop(key,None)
                    st.rerun()
            inherited = st.session_state.get("create-split-visuals", {}).get(key)
            if inherited and not (media or stock):
                st.caption(f"Split visual: {inherited.name}")
                if st.button("Clear split visual", key=f"create-clear-split-{key}"):
                    st.session_state["create-split-visuals"].pop(key, None)
                    st.rerun()
            media=media or stock or inherited
            if media and _size(media)>MAX_MEDIA:
                st.error("Choose a scene visual under 20 MB.")
            trim_in=trim_out=0.0
            if media and Path(media.name).suffix.lower() in (".mp4",".webm",".ogv"):
                times=st.columns(2)
                trim_in=times[0].number_input("Trim start (seconds)",0.0,600.0,step=.1,key=f"create-in-{key}")
                trim_out=times[1].number_input("Trim end (seconds)",0.0,600.0,step=.1,key=f"create-out-{key}",
                                                  help="Time from the start of the source. Leave at 0 to use the rest of the clip.")
            hold=st.number_input("Minimum scene duration (seconds)",0.0,30.0,step=.5,key=f"create-hold-{key}",
                                 help="0 = match narration. For a silent scene, leave narration blank and set at least 0.5 seconds.")
            with st.popover("Framing & transitions"):
                tools=st.columns(2)
                fit=tools[0].selectbox("Framing",FIT,key=f"create-fit-{key}",disabled=media is None)
                transition=tools[1].selectbox("Transition into this scene",TRANSITIONS,
                                              format_func=lambda name: "None" if name=="Cut" else name,
                                              key=f"create-transition-{key}",disabled=n==1,
                                              help="None uses an instant cut unless the previous scene has an exit effect.")
                exit_transition=st.selectbox("Transition out of this scene",EXIT_TRANSITIONS,key=f"create-exit-{key}",
                                             help="Overrides the next scene's entrance. A final scene transitions to black.")
                _transition_samples()
            buttons=st.columns(3)
            if buttons[0].button("Move up", key=f"create-up-{key}", type="tertiary", disabled=n == 1):
                _move(key, -1)
                st.rerun()
            if buttons[1].button("Move down", key=f"create-down-{key}", type="tertiary", disabled=n == len(rows)):
                _move(key, 1)
                st.rerun()
            if buttons[2].button("Remove scene", key=f"create-remove-{key}", type="tertiary", disabled=len(rows) == 1):
                _remove(key)
                st.rerun()
            specs.append((name,narration,media,fit if media else FIT[0],trim_in,trim_out,
                          transition if n>1 else "Cut",hold,exit_transition))
    return specs


def _preview_fingerprint(specs, *, aspect, resolution, cap, end_credits, narrator, delivery,
                         music, volume, style, transition_ms, has_transitions, music_fade,
                         music_start, music_end, local_voice, voice_start, local_srt,
                         captions_start, auto_voice, audio_fingerprint):
    """Identify a render by its inputs, not by which editor controls are open."""
    return (aspect,resolution,cap,end_credits,narrator,delivery,tuple((name,narration,_stamp(media),*settings)
                                  for name,narration,media,*settings in specs),
                 _stamp(music),volume if music else 0, style,transition_ms if has_transitions else 500,
                 music_fade if music else False,music_start,music_end,
                 _stamp(local_voice),voice_start,_stamp(local_srt),captions_start,auto_voice,audio_fingerprint)


PREVIEW_IDLE_SECONDS = 1.25


@st.fragment(run_every=0.5)
def _wait_for_preview():
    pending = st.session_state.get("create-preview-pending")
    if pending and monotonic() >= pending[1]:
        st.rerun()


def _preview_schedule(fingerprint, eligible):
    """Wait for committed inputs to settle; never retry a failed render automatically."""
    if not eligible:
        st.session_state.pop("create-preview-pending", None)
        return False
    pending = st.session_state.get("create-preview-pending")
    if not pending or pending[0] != fingerprint:
        st.session_state["create-preview-pending"] = (fingerprint, monotonic() + PREVIEW_IDLE_SECONDS)
        return False
    return monotonic() >= pending[1]


def creator_panel(*, buffer=None, open_buffer_settings=None):
    move=st.session_state.pop("create-import-move",None)
    if move:
        track, seconds = move
        start_key, end_key = f"create-{track}-start", f"create-{track}-end"
        old_start = st.session_state.get(start_key, 0.)
        old_end = st.session_state.get(end_key, 0.)
        if old_end > old_start:
            st.session_state[end_key] = min(float(MAX_DURATION), round(seconds + old_end - old_start, 2))
        st.session_state[start_key] = seconds
    split_error = None
    if request := st.session_state.pop("create-split-request", None):
        try:
            _split_scene(request)
        except ValueError as exc:
            split_error = str(exc)
    if "create-scenes" not in st.session_state:
        _set_rows([("Opening",""),("Takeaway","")])
    rows = st.session_state["create-scenes"]
    studio = st.container(key="creator-studio")
    _storyboard_toolbar(studio)
    snap, timeline_box = _timeline_controls(studio, split_error)
    with studio.container(key="creator-workspace"):
        editor, monitor = st.columns([1.18, 1], gap="medium")
    with editor:
        controls = st.container(key="creator-editor", border=True)
        with controls:
            scenes_tab, audio_tab, voice_tab, export_tab = st.tabs(("Scenes", "Audio", "Voice & captions", "Export settings"))
    with monitor:
        preview_panel = st.container(key="creator-monitor", border=True)
        with preview_panel:
            st.subheader("Preview", anchor="video-export")
    with scenes_tab:
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.caption(f"{len(rows)} scene{'s' if len(rows) != 1 else ''}")
            st.button("Add scene", key="create-add", icon=":material/add:", on_click=_add,
                      disabled=len(rows) >= MAX_SCENES)
        if linked_source := st.session_state.get("create-linked-source"):
            with st.container(border=True):
                st.markdown("**Video without an audio track**")
                st.caption("Use the publisher's authorized download, then upload that file to a Scene visual. "
                           "Routing a link does not grant reuse rights or download the video.")
                st.link_button("Open original source", linked_source, type="tertiary")
                if st.button("Dismiss source link", key="create-dismiss-linked-source"):
                    st.session_state.pop("create-linked-source", None)
                    st.rerun()
        if notice := st.session_state.pop("create-health-imported", None):
            st.success(notice)
        health_visual_panel(rows)
        stock_panel(rows)
        specs = _scene_editor(rows)

    with audio_tab:
        music,volume,music_fade,music_start,music_end=_audio_panel()
        extra_audio = _additional_audio_panel()
    audio_fingerprint = tuple((key, stamp, track.level, track.start, track.end, track.fade)
                              for key, track, stamp in extra_audio)
    sound_lanes = ([("music", AudioTrack(_media(music), volume / 100, music_start, music_end, music_fade))]
                   if music else []) + [(key, track) for key, track, _ in extra_audio]
    with voice_tab:
        narrator, delivery = _narration_panel()
        cap=st.selectbox("Caption output",CAPTIONS,key="create-captions")
        style=None
        if cap=="Burned in":
            with st.expander("Caption style",expanded=False):
                c,d=st.columns(2)
                font=c.selectbox("Caption font",FONTS,key="create-caption-font")
                size=d.slider("Caption size",18,72,36,key="create-caption-size",help="Scaled to the chosen video format.")
                position=c.selectbox("Caption position",PLACEMENT,key="create-caption-position")
                width=d.slider("Caption outline width",0,8,3,key="create-caption-outline-width")
                color=c.color_picker("Caption text color","#FFFFFF",key="create-caption-color")
                outline=d.color_picker("Caption outline color","#101010",key="create-caption-outline")
                style=CaptionStyle(font,size,color,position,outline,width)
                st.html(f'<div style="background:#333348;padding:1rem;text-align:center;color:{style.color};'
                        f'font-family:{style.font},sans-serif;font-size:{style.size*.62:g}px;'
                        f'paint-order:stroke fill;-webkit-text-stroke:{style.outline_width}px {style.outline}">'
                        'Your captions look like this</div>')
        elif cap=="Separate SRT":
            st.caption("SRT carries the text and timing. Choose Burned in to put your colors and font into the MP4.")
        (local_voice,voice_start,voice_length,local_srt,captions_start,
         captions_blob,subtitle_cues,import_error,auto_voice)=_import_panel(cap)
    with export_tab:
        title=st.text_input("Export name",value="My EZProp video",max_chars=60,key="create-name")
        shape,detail=st.columns(2)
        aspect=shape.selectbox("Aspect ratio",tuple(ASPECT_RATIOS),key="create-aspect",help=ASPECT_RATIO_HELP)
        resolution=detail.selectbox("Resolution",tuple(RESOLUTIONS),index=tuple(RESOLUTIONS).index(DEFAULT_RESOLUTION),
                                    key="create-resolution",format_func=lambda value:resolution_label(aspect,value),
                                    help=RESOLUTION_HELP)
        has_transitions=any(row[6]!="Cut" or row[8] not in ("Cut",EXIT_TRANSITIONS[0]) for row in specs)
        transition_ms=st.selectbox("Transition duration",[250,500,750],index=1,
                                   format_func=lambda v:f"{v/1000:g} sec",key="create-transition-length",
                                   disabled=not has_transitions)
        credited={media.credit for _,_,media,*_ in specs if isinstance(media,Media) and media.credit}
        needs_credit=any(isinstance(media,Media) and media.credit_required for _,_,media,*_ in specs)
        for _, track in sound_lanes:
            if track.media.credit:
                credited.add(track.media.credit)
                needs_credit = needs_credit or track.media.credit_required
        end_credits=False
        if credited:
            with st.expander("Media credits"):
                end_credits=st.checkbox("Add media credits at the end",key="create-end-credits",
                                        help="Optional. Adds one 8-second card per source. Full clickable links stay in the copyable credits.")
                st.caption("Review each source’s reuse terms. A copyright license does not clear trademarks, privacy, likeness, or endorsement.")
    fingerprint = _preview_fingerprint(
        specs, aspect=aspect, resolution=resolution, cap=cap, end_credits=end_credits,
        narrator=narrator, delivery=delivery, music=music, volume=volume, style=style,
        transition_ms=transition_ms, has_transitions=has_transitions, music_fade=music_fade,
        music_start=music_start, music_end=music_end, local_voice=local_voice, voice_start=voice_start,
        local_srt=local_srt, captions_start=captions_start, auto_voice=auto_voice,
        audio_fingerprint=audio_fingerprint,
    )
    previous=st.session_state.get("create-preview")
    preview_current=previous and previous[0]==fingerprint
    too_big = (any(m and _size(m)>MAX_MEDIA for _,_,m,*_ in specs)
               or any(_size(track.media)>MAX_MUSIC for _, track in sound_lanes))
    render_column=preview_panel.container(horizontal=True, vertical_alignment="center")
    auto_preview = render_column.toggle("Auto-preview", value=True, key="create-auto-preview",
                                        help="Updates after you pause. Turn off for heavier edits.")
    incomplete = any(not script.strip() and options[-2] < .5 for _, script, *options in specs)
    can_render = not (preview_current or too_big or import_error or incomplete)
    failure = st.session_state.get("create-preview-error")
    if failure and failure[0] != fingerprint:
        st.session_state.pop("create-preview-error", None)
        failure = None
    clicked = render_column.button("Render preview", key="create-render", type="primary", disabled=not can_render)
    auto_ready = _preview_schedule(fingerprint, auto_preview and can_render and not failure)
    preview_box = preview_panel.container()
    if (clicked or auto_ready) and can_render:
        st.session_state.pop("create-preview-pending", None)
        st.session_state.pop("create-preview-error", None)
        work=st.session_state.get("create-work")
        try:
            if work is None:
                work=new_creator_workspace()
                st.session_state["create-work"]=work
            scenes=[Scene(name,script,_media(media),*options) for name,script,media,*options in specs]
            with preview_box, st.spinner("Generating narration and rendering your video..."):
                folder,duration=build(scenes,Path(work.name),aspect,cap,_media(music),volume/100,
                                      resolution=resolution,style=style,transition_ms=transition_ms,music_fade=bool(music and music_fade),
                                      music_start=music_start,music_end=music_end,end_credits=end_credits,
                                      imported_voice=_media(local_voice),voice_start=voice_start,
                                      imported_captions=captions_blob,captions_start=captions_start,
                                      narrator=narrator,delivery=delivery,auto_voice_captions=auto_voice,
                                      audio_tracks=[track for _, track, _ in extra_audio])
        except ValueError as exc:
            st.session_state["create-preview-error"] = (fingerprint, str(exc))
        except (RuntimeError,OSError):
            logging.exception("Create video could not render")
            st.session_state["create-preview-error"] = (fingerprint,
                "Could not render this video. Check the media files and EZProp setup.")
        else:
            if previous:
                shutil.rmtree(previous[1],ignore_errors=True)
            previous=(fingerprint,folder,duration)
            st.session_state["create-preview"]=previous
            st.session_state["create-timings"]=preview_timings(folder,rows,specs)
            measured=folder/"imported-voice.json"
            if local_voice and measured.is_file():
                voice_length=json.loads(measured.read_text(encoding="utf-8"))
                st.session_state["create-voice-duration"]=(_stamp(local_voice),voice_length)
            preview_current=True
    with timeline_box:
        st.session_state["create-split-specs"] = dict(zip(rows, specs))
        durations = {}
        if preview_current:
            measurement = previous[1] / "audio-durations.json"
            if measurement.is_file():
                durations = dict(zip((key for key, _ in sound_lanes),
                                     json.loads(measurement.read_text(encoding="utf-8"))))
        audio_imports = {}
        for key, track in sound_lanes:
            length = durations.get(key)
            if track.end > track.start:
                trim = track.end - track.start
                length = min(trim, length) if length is not None else trim
            audio_imports[key] = (track.start, length)
        tracks=track_data(rows,specs,st.session_state.get("create-timings",{}),captions=cap,
                          music=music,music_start=music_start,music_end=music_end,
                          credits_seconds=CARD_SECONDS*len(credited) if end_credits else 0,
                          imports={
                              **audio_imports,
                              "voice":(voice_start,voice_length) if local_voice else None,
                              "captions":(captions_start,max(cue[1] for cue in subtitle_cues))
                              if subtitle_cues and cap!="Off" else None,
                          }, track_labels={key: ("Music" if key == "music" else
                                                f"Audio {int(key.rsplit('-', 1)[-1]) + 1}")
                                           for key, _ in sound_lanes})
        show_timeline(rows, tracks, generation=st.session_state["create-generation"],
                      preview=bool(preview_current), snap=snap, can_split=len(rows)<MAX_SCENES)
    with preview_box:
        failure = st.session_state.get("create-preview-error")
        pending = st.session_state.get("create-preview-pending")
        if failure:
            st.error(failure[1])
        elif pending:
            st.caption("Preview will update automatically.")
            _wait_for_preview()
        elif previous and not preview_current:
            st.info("The video or export settings changed. Render a new preview before downloading.")
        if preview_current:
            _,folder,duration=previous
            x,y=ASPECT_RATIOS[aspect]
            width=min(420,round(335*x/y))
            st.html(f"<style>.st-key-create-video-preview .ez-player{{aspect-ratio:{x}/{y};}}</style>")
            with st.container(key="create-video-preview"):
                seek=max(0,min(int(st.session_state.get("create-playhead",0)),int(duration-.001)))
                auto_cues=folder/"voice-captions.json"
                auto_found=auto_voice and auto_cues.is_file() and bool(json.loads(auto_cues.read_text(encoding="utf-8")))
                has_captions=auto_found or bool(subtitle_cues) or any(script.strip() for _,script,*_ in specs)
                if auto_voice and not auto_found:
                    st.warning("No speech was detected in the imported voice within the video timeline.")
                st.video(str(folder/"video.mp4"),start_time=seek,
                         subtitles={"Narration":folder/"video.srt"} if cap=="Separate SRT" and has_captions else None,
                         width=width,alt="Create video preview")
            st.caption(f"{duration:.1f}s • Preview your video and audio before downloading.")
            name=(re.sub(r'[<>:"/\\|?*\x00-\x1f]'," ",title).strip(" .") or "EZProp video")[:60].rstrip(" .")
            credits=folder/"credits.txt"
            ack=not needs_credit
            if credits.is_file():
                with st.expander("Credits to paste in your post",expanded=needs_credit):
                    st.caption("Copy these credits into the post description or include them with the video. MP4 metadata may be lost when posted.")
                    st.code(credits.read_text(encoding="utf-8").strip(),language=None,wrap_lines=True)
                    st.download_button("Download media credits",data=credits.read_bytes(),file_name=f"{name} credits.txt",
                                       mime="text/plain",key="create-credit-download",on_click="ignore")
                if needs_credit:
                    ack=st.checkbox("I’ll include these credits when I share this video.",key=f"create-credit-verified-{folder.name}")
            elif needs_credit:
                st.error("Credits are missing from this export. Remove and re-add the stock asset, then render again.")
            st.download_button("Download MP4",data=(folder/"video.mp4").read_bytes(),file_name=f"{name}.mp4",
                               mime="video/mp4",key="create-download",on_click="ignore",disabled=not ack,
                               type="primary")
            if cap=="Separate SRT" and has_captions:
                st.download_button("Download SRT",data=(folder/"video.srt").read_bytes(),file_name=f"{name}.srt",
                                   mime="application/x-subrip",key="create-srt",on_click="ignore")
            _creator_buffer_panel(folder, name, needs_credit, ack, buffer, open_buffer_settings,
                                  cap == "Separate SRT" and has_captions)
        else:
            st.html(
                '<div class="creator-preview-empty">'
                '<span class="creator-preview-icon" aria-hidden="true">&#9654;</span>'
                + ("<strong>Preview needs an update</strong>" if previous else "<strong>No preview yet</strong>")
                + ("<span>Add narration or give each silent scene a duration.</span>" if incomplete else
                   "<span>Use Render preview to retry.</span>" if failure else
                   "<span>Waiting for your changes to settle.</span>" if pending else
                   "<span>Use Render preview to check your edits.</span>")
                + "</div>"
            )
