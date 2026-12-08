"""Streamlit surface for the local Create video prototype."""
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path

import streamlit as st

from creator_credits import CARD_SECONDS
from creator_import_tracks import MAX_SRT, read_srt
from creator_stock import fetch_asset, search
from creator_editing import CaptionStyle, FIT, FONTS, PLACEMENT, TRANSITIONS
from creator_timeline import clear_history, preview_timings, set_order, show_timeline, track_data, undo_order
from creator_voices import DELIVERY, VOICES, WINDOWS, ready as voices_ready, sample as voice_sample
from video_creator import CAPTIONS, FORMATS, MAX_MEDIA, MAX_MUSIC, MAX_SCENES, Media, Scene, build, speak, split_script

EXAMPLE = [
    ("Start with a question", "What makes a short video easy to follow? One clear idea."),
    ("Show the detail", "Show one example at a time, and give each detail room to breathe."),
    ("End with the takeaway", "Keep the sequence simple. A clear beginning, middle, and end are enough."),
]


def _close_preview():
    engine = st.session_state.pop("create-work", None)
    if engine:
        engine.cleanup()
    st.session_state.pop("create-preview", None)


def _set_rows(rows):
    _close_preview()
    clear_history()
    for key in ("create-selected","create-playhead","create-timings","create-timeline-event"):
        st.session_state.pop(key,None)
    st.session_state["create-stock-assets"]={}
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
        for name in ("title","words","media"):
            st.session_state.pop(f"create-{name}-{key}",None)


def _stamp(upload):
    if isinstance(upload,Media):
        return (upload.name,len(upload.data),upload.credit)
    return (upload.file_id,upload.name,upload.size) if upload else None


def _size(upload):
    return len(upload.data) if isinstance(upload,Media) else upload.size


def stock_panel(rows):
    with st.expander("Find free-to-use images or videos"):
        st.caption("Search Wikimedia Commons. Only your search terms are sent. Review the source page for reuse terms and any rights beyond copyright.")
        with st.form("create-stock-search"):
            kind=st.selectbox("Media type",("Images","Videos"),key="create-stock-kind")
            query=st.text_input("Search reusable media",max_chars=100,key="create-stock-query")
            submitted=st.form_submit_button("Search Commons")
        if submitted:
            st.session_state.pop("create-stock-results",None)
            try:
                with st.spinner("Checking Commons files and reuse metadata..."):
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


def _import_panel(cap):
    with st.expander("Import voice or captions"):
        st.caption("Move your imported tracks on the timeline or enter a start time. EZProp-generated voice and captions are locked to their scene. Imported tracks end at the last scene.")
        local_voice = st.file_uploader("Imported voice (MP3 or WAV)",type=["mp3","wav"],key="create-local-voice")
        local_srt = st.file_uploader("Imported captions (UTF-8 SRT)",type=["srt"],key="create-local-srt")
        voice_start=captions_start=0.
        voice_length=None
        captions_blob=None
        subtitle_cues=[]
        import_error=False
        if local_voice:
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
            captions_start,captions_blob,subtitle_cues,import_error)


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
            st.caption("For more natural voices, open EZProp Optional Tools and choose 5, Natural narration.")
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


def creator_panel():
    move=st.session_state.pop("create-import-move",None)
    if move:
        track,seconds=move
        st.session_state[f"create-{track}-start"]=seconds
    if "create-scenes" not in st.session_state:
        _set_rows([("Opening",""),("Takeaway","")])
    st.caption("Make a narrated video from a script and visuals. Your draft stays on this PC.")
    st.subheader("1. Start a storyboard", anchor=False)
    with st.expander("Start with an idea or a script",expanded=True):
        topic=st.text_input("Video idea",max_chars=90,placeholder="A short introduction to an idea",key="create-idea")
        script=st.text_area("Script (one scene per line)",max_chars=1900,
                            placeholder="Write one short paragraph per scene, or start with just an idea.",key="create-script")
        choices=st.columns(2)
        if choices[0].button("Set up storyboard",key="create-storyboard"):
            try:
                rows=split_script(script,topic)
            except ValueError as exc:
                st.error(str(exc))
            else:
                _set_rows(rows)
                st.rerun()
        choices[1].button("Try an example",key="create-example",on_click=_set_rows,args=(EXAMPLE,))
        st.caption("Setting up a new storyboard replaces the draft. An idea creates three editable prompts, not AI-written facts. Paste a script to fill the scenes automatically.")

    st.subheader("2. Edit scenes and narration", anchor=False)
    _preview_link = "[Jump to preview and download](#video-export)"
    with st.container(key="create-timeline-actions", horizontal=True, wrap=True, vertical_alignment="center"):
        st.button("Undo reorder",key="create-order-undo",on_click=undo_order,
                  disabled=not st.session_state.get("create-undo-order"))
        st.button("Redo reorder",key="create-order-redo",on_click=undo_order,args=(True,),
                  disabled=not st.session_state.get("create-redo-order"))
        st.markdown(_preview_link)
    st.caption("Drag to reorder scenes. Use the ruler to seek in your preview.")
    timeline_box=st.container(key="create-timeline-host")
    narrator,delivery=_narration_panel()
    st.markdown("#### Scenes")
    st.caption("Add a visual or use a title card. Scene audio is muted; you can add your own music below.")
    rows=st.session_state["create-scenes"]
    stock_panel(rows)
    specs=[]
    selected=st.session_state.get("create-selected")
    for n,key in enumerate(rows,1):
        heading=f"Scene {n}" + (" (selected)" if selected==key else "")
        with st.expander(heading,expanded=selected==key if selected else n==1):
            name=st.text_input("Scene title",max_chars=72,key=f"create-title-{key}")
            narration=st.text_area("Narration",max_chars=340,key=f"create-words-{key}")
            media=st.file_uploader("Scene visual",type=["png","jpg","jpeg","mp4","webm","ogv"],key=f"create-media-{key}",
                                  help="Up to 20 MB. Short clips hold the last frame if narration is longer.")
            stock=st.session_state.get("create-stock-assets",{}).get(key)
            if stock:
                st.text("Commons visual: "+stock.credit.splitlines()[0])
                if media:
                    st.caption("Your uploaded file takes priority over the Commons visual.")
                if st.button("Remove Commons visual",key=f"create-remove-stock-{key}"):
                    st.session_state["create-stock-assets"].pop(key,None)
                    st.rerun()
            media=media or stock
            if media and _size(media)>MAX_MEDIA:
                st.error("Choose a scene visual under 20 MB.")
            tools=st.columns(2)
            fit=tools[0].selectbox("Framing",FIT,key=f"create-fit-{key}",disabled=media is None)
            transition=tools[1].selectbox("Transition into this scene",TRANSITIONS,key=f"create-transition-{key}",disabled=n==1)
            trim_in=trim_out=0.0
            if media and Path(media.name).suffix.lower() in (".mp4",".webm",".ogv"):
                times=st.columns(2)
                trim_in=times[0].number_input("Clip in (seconds)",0.0,600.0,step=.1,key=f"create-in-{key}")
                trim_out=times[1].number_input("Clip out (seconds)",0.0,600.0,step=.1,key=f"create-out-{key}",
                                                  help="0 means use the rest. The picture holds if narration runs longer.")
            hold=st.number_input("Minimum scene duration (seconds)",0.0,30.0,step=.5,key=f"create-hold-{key}",
                                 help="0 = match narration. For a silent scene, leave narration blank and set at least 0.5 seconds.")
            buttons=st.columns(3)
            buttons[0].button("Move up",key=f"create-up-{key}",on_click=_move,args=(key,-1),disabled=n==1)
            buttons[1].button("Move down",key=f"create-down-{key}",on_click=_move,args=(key,1),disabled=n==len(rows))
            buttons[2].button("Remove scene",key=f"create-remove-{key}",on_click=_remove,args=(key,),disabled=len(rows)==1)
            specs.append((name,narration,media,fit if media else FIT[0],trim_in,trim_out,
                          transition if n>1 else "Cut",hold))
    st.button("Add scene",key="create-add",on_click=_add,disabled=len(rows)>=MAX_SCENES)

    st.subheader("3. Preview and download", anchor="video-export")
    title=st.text_input("Export name",value="My EZProp video",max_chars=60,key="create-name")
    a,b=st.columns(2)
    aspect=a.selectbox("Video format",FORMATS,key="create-aspect")
    cap=b.selectbox("Caption output",CAPTIONS,key="create-captions")
    has_transitions=any(row[-2]!="Cut" for row in specs)
    transition_ms=st.selectbox("Transition duration",[250,500,750],index=1,
                               format_func=lambda v:f"{v/1000:g} sec",key="create-transition-length",
                               disabled=not has_transitions)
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
    with st.expander("Optional background music"):
        music=st.file_uploader("Local MP3 or WAV",type=["mp3","wav"],key="create-music")
        volume=st.slider("Music volume (%)",0,30,12,key="create-music-level",disabled=music is None)
        music_fade=st.checkbox("Fade music in and out",value=False,key="create-music-fade",disabled=music is None)
        music_start=music_end=0.
        if music:
            m1,m2=st.columns(2)
            music_start=m1.number_input("Music starts at (seconds)",0.,75.,step=.25,key="create-music-start")
            music_end=m2.number_input("Music ends at (seconds)",0.,75.,step=.25,key="create-music-end",
                                      help="0 = play until the video ends, or until the music runs out.")
        if music and music.size>MAX_MUSIC:
            st.error("Choose a music file under 10 MB.")
    (local_voice,voice_start,voice_length,local_srt,captions_start,
     captions_blob,subtitle_cues,import_error)=_import_panel(cap)
    credited={media.credit for _,_,media,*_ in specs if isinstance(media,Media) and media.credit}
    needs_credit=any(isinstance(media,Media) and media.credit_required for _,_,media,*_ in specs)
    end_credits=False
    if credited:
        with st.expander("Visual credits"):
            end_credits=st.checkbox("Add visual credits at the end",key="create-end-credits",
                                    help="Optional. Adds one 8-second card per source. Full clickable links stay in the copyable credits.")
            st.caption("Review each source’s reuse terms. A copyright license does not clear trademarks, privacy, likeness, or endorsement.")
    fingerprint=(aspect,cap,end_credits,narrator,delivery,tuple((name,narration,_stamp(media),*settings)
                                  for name,narration,media,*settings in specs),
                 _stamp(music),volume if music else 0, style,transition_ms if has_transitions else 500,
                 music_fade if music else False,music_start,music_end,
                 _stamp(local_voice),voice_start,_stamp(local_srt),captions_start)
    previous=st.session_state.get("create-preview")
    preview_current=previous and previous[0]==fingerprint
    too_big=any(m and _size(m)>MAX_MEDIA for _,_,m,*_ in specs) or bool(music and music.size>MAX_MUSIC)
    render_column=st.container(horizontal=True, vertical_alignment="center")
    clicked=render_column.button("Render preview",key="create-render",type="primary",
                                 disabled=bool(preview_current) or too_big or import_error)
    preview_box=st.container()
    if clicked:
        if any(not script.strip() and options[-1]<.5 for _,script,*options in specs):
            preview_box.error("Add narration or set a duration of at least 0.5 seconds for each silent scene.")
        else:
            work=st.session_state.get("create-work")
            if work is None:
                work=tempfile.TemporaryDirectory(prefix="ezprop-creator-")
                st.session_state["create-work"]=work
            try:
                scenes=[Scene(name,script,_media(media),*options) for name,script,media,*options in specs]
                with preview_box, st.spinner("Generating narration and rendering your video..."):
                    folder,duration=build(scenes,Path(work.name),aspect,cap,_media(music),volume/100,
                                          style=style,transition_ms=transition_ms,music_fade=bool(music and music_fade),
                                          music_start=music_start,music_end=music_end,end_credits=end_credits,
                                          imported_voice=_media(local_voice),voice_start=voice_start,
                                          imported_captions=captions_blob,captions_start=captions_start,
                                          narrator=narrator,delivery=delivery)
            except ValueError as exc:
                preview_box.error(str(exc))
            except (RuntimeError,OSError):
                logging.exception("Create video could not render")
                preview_box.error("Could not render this video. Check the media files and EZProp setup.")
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
        tracks=track_data(rows,specs,st.session_state.get("create-timings",{}),captions=cap,
                          music=music,music_start=music_start,music_end=music_end,
                          credits_seconds=CARD_SECONDS*len(credited) if end_credits else 0,
                          imports={
                              "voice":(voice_start,voice_length) if local_voice else None,
                              "captions":(captions_start,max(cue[1] for cue in subtitle_cues))
                              if subtitle_cues and cap!="Off" else None,
                          })
        show_timeline(rows,tracks,generation=st.session_state["create-generation"],preview=bool(preview_current))
    with preview_box:
        if previous and not preview_current:
            st.info("The storyboard changed. Render a new preview before downloading.")
        if preview_current:
            _,folder,duration=previous
            width={"Vertical (9:16)":204,"Landscape (16:9)":560,"Square (1:1)":320}[aspect]
            x,y=FORMATS[aspect]
            st.html(f"<style>.st-key-create-video-preview .ez-player{{aspect-ratio:{x}/{y};}}</style>")
            with st.container(key="create-video-preview"):
                seek=max(0,min(int(st.session_state.get("create-playhead",0)),int(duration-.001)))
                has_captions=bool(subtitle_cues) or any(script.strip() for _,script,*_ in specs)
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
                    st.download_button("Download visual credits",data=credits.read_bytes(),file_name=f"{name} credits.txt",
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
