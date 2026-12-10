import json
import math
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

_timeline = components.declare_component(
    "creator_timeline", path=str(Path(__file__).resolve().parents[1] / "assets" / "creator_timeline")
)


def track_data(rows, specs, timings, *, captions, music, music_start, music_end, credits_seconds=0,
               imports=None, track_labels=None):
    """Use measured frame and cue timings whenever the scene's words and hold match."""
    tracks = []
    offset = 0.0
    exact = True
    for key, spec in zip(rows, specs):
        title,words,media,_fit,_start,_end,transition,*rest=spec
        hold=rest[0]
        outgoing=specs[len(tracks)-1][8] if tracks and len(specs[len(tracks)-1])>8 else None
        if outgoing and outgoing!="Use next scene's transition":
            transition=outgoing
        signature = (words, hold)
        saved = timings.get(key)
        if saved and saved[0] == signature:
            span, cues = saved[1:]
        else:
            exact = False
            span = max(hold, .35 + len(words.split()) / 2.5) if words.strip() else (hold or 3.0)
            cues = [(0, span, words)] if words.strip() else []
        tracks.append({"id": key, "title": title or "Untitled scene", "start": offset, "end": offset + span,
                       "visual": media.name if media else "Title card", "transition": transition,
                       "voice": bool(words.strip()), "cues": cues})
        offset += span
    bed = [music_start, min(offset, music_end or offset)] if music else []
    imported=[]
    for name,value in (imports or {}).items():
        if value is None:
            continue
        start,length=value
        # Keep a late track visible at the right edge so it can be dragged back in.
        left=min(start,max(0,offset-.04))
        end=max(left+.04,min(offset,start+length if length is not None else offset))
        imported.append({"track":name,"label":(track_labels or {}).get(name),
                         "offset":start,"start":left,"end":end,
                         "estimated":length is None,"outside":start>=offset})
    return {"imports":imported,"story_duration":offset,"scenes": tracks, "duration": offset + credits_seconds, "credits": [offset,offset + credits_seconds] if credits_seconds else [], "exact": exact,
            "captions": captions != "Off", "music": bed if bed and bed[1] > bed[0] else []}


def split_spec(spec, span, seconds, cues=(), *, video_duration=None):
    """Split storyboard settings and keep generated narration attached to a scene."""
    from creator_editing import EXIT_TRANSITIONS

    title, words, media, fit, trim_in, trim_out, entrance, _hold, exit_effect = spec
    cut = round(seconds * 24) / 24
    if not .5 <= cut <= span - .5 or max(cut, span - cut) > 30:
        raise ValueError("Leave at least half a second on both sides of the split.")
    parts = words.split()
    count = 0
    if parts:
        if cues:
            count = sum(sum(1 for i in range(len(cue_words))
                            if left + (right - left) * (i + .5) / len(cue_words) < cut)
                        for left, right, line in cues if (cue_words := line.split()))
        else:
            count = round(len(parts) * cut / span)
    left_out, right_in = trim_out, trim_in
    if video_duration is not None:
        end = min(trim_out or video_duration, video_duration)
        if end <= trim_in:
            raise ValueError("The scene's clip starts beyond its video. Adjust Clip in first.")
        left_out = min(end, trim_in + cut)
        # When the existing scene is holding a short clip's final frame, the new
        # scene starts just before that frame rather than seeking beyond the file.
        right_in = min(left_out, max(trim_in, end - min(.1, (end - trim_in) / 2)))
    return (
        (title, " ".join(parts[:count]), media, fit, trim_in, left_out, entrance, cut, EXIT_TRANSITIONS[0]),
        (title, " ".join(parts[count:]), media, fit, right_in, trim_out, "Cut", round(span - cut, 6), exit_effect),
    )


def preview_timings(folder, rows, specs):
    path = folder / "timeline.json"
    if not path.is_file():
        return {}  # Older fixtures or previews without measured timing.
    values = json.loads(path.read_text(encoding="utf-8"))
    return {key: ((spec[1], spec[7]), item["seconds"], item["cues"])
            for key, spec, item in zip(rows, specs, values)}


def set_order(order):
    state = st.session_state
    rows = state["create-scenes"]
    if valid_order(rows, order) and order != rows:
        state["create-undo-order"] = [*state.get("create-undo-order", []), rows.copy()][-20:]
        state["create-redo-order"] = []
        state["create-scenes"] = order


def valid_order(rows, proposed):
    return (isinstance(proposed, list) and len(proposed) == len(rows)
            and all(isinstance(key, str) for key in proposed) and set(proposed) == set(rows))


def undo_order(reverse=False):
    state = st.session_state
    src, dst = ("create-redo-order", "create-undo-order") if reverse else ("create-undo-order", "create-redo-order")
    pending = state.get(src, [])
    if pending:
        state[dst] = [*state.get(dst, []), state["create-scenes"].copy()]
        state["create-scenes"] = pending[-1]
        state[src] = pending[:-1]


def clear_history():
    for key in ("create-undo-order", "create-redo-order"):
        st.session_state.pop(key, None)


def native_timeline(rows, tracks, generation, snap, can_split):
    """Keep core timeline operations available when the drag widget cannot load."""
    from uuid import uuid4

    state = st.session_state
    st.info("The drag-and-drop timeline couldn’t load on this PC. You can still edit and split scenes using these controls.")
    scenes = {scene["id"]: scene for scene in tracks["scenes"]}
    current = state.get("create-selected", rows[0])
    key = f"creator-native-{generation}"
    selected = st.selectbox("Timeline scene", rows, index=rows.index(current) if current in rows else 0,
                            format_func=lambda item: scenes[item]["title"], key=key+"-scene")
    if selected != current:
        chosen = scenes[selected]
        state[key+"-playhead"] = chosen["start"]
        return {"id": uuid4().hex, "type": "seek", "scene": selected, "seconds": chosen["start"]}
    maximum = float(tracks["duration"])
    if maximum <= 0:
        return None
    shown = min(maximum, max(0., float(state.get("create-playhead", 0.))))
    playhead_key = key + "-playhead"
    if playhead_key not in state or state[playhead_key] > maximum:
        state[playhead_key] = shown
    seconds = st.number_input("Playhead (seconds)", min_value=0., max_value=maximum,
                              step=.1, key=playhead_key)
    if snap:
        boundaries = [scene["start"] for scene in scenes.values()] + [tracks["story_duration"]]
        near = min(boundaries, key=lambda item: abs(item - seconds))
        if abs(near - seconds) <= .15:
            seconds = near
    jump, split = st.columns(2)
    if jump.button("Set playhead", key=key+"-seek"):
        scene = next((scene["id"] for scene in scenes.values() if scene["start"] <= seconds < scene["end"]), selected)
        return {"id": uuid4().hex, "type": "seek", "seconds": seconds, "scene": scene}
    can_cut = can_split and any(scene["start"]+.5 <= seconds <= scene["end"]-.5 for scene in scenes.values())
    if split.button("Split at playhead", disabled=not can_cut, key=key+"-split"):
        return {"id": uuid4().hex, "type": "split", "seconds": seconds}
    st.caption("Reorder scenes with Move up or Move down. Set track offsets in Audio or Voice & captions.")
    return None


def show_timeline(rows, tracks, *, generation, preview, snap=False, can_split=False):
    state = st.session_state
    result = None
    if not state.get("creator-timeline-native"):
        try:
            result = _timeline(**tracks, preview=preview, snap=snap, can_split=can_split,
                               selected=state.get("create-selected", rows[0]),
                               playhead=min(state.get("create-playhead", 0.), tracks["duration"]),
                               key=f"creator-timeline-{generation}", default=None)
        except ImportError as error:
            # Windows may block the optional compiled dataframe dependency used
            # by the drag-and-drop widget. Do not modify policy or try to load it
            # another way. Use native controls in this browser session instead.
            if "Application Control policy" not in str(error):
                raise
            state["creator-timeline-native"] = True
    if state.get("creator-timeline-native"):
        result = native_timeline(rows, tracks, generation, snap, can_split)
    if not isinstance(result, dict):
        return
    nonce = result.get("id")
    if not isinstance(nonce, str) or not nonce or len(nonce) > 80 or nonce == state.get("create-timeline-event"):
        return
    state["create-timeline-event"] = nonce
    if result.get("type") == "split" and can_split:
        seconds = result.get("seconds")
        if type(seconds) in (int, float) and math.isfinite(seconds):
            for scene in tracks["scenes"]:
                if scene["start"] + .5 <= seconds <= scene["end"] - .5:
                    state["create-split-request"] = (scene["id"], scene["end"] - scene["start"],
                                                     seconds - scene["start"],
                                                     scene["cues"] if tracks["exact"] else ())
                    state["create-playhead"] = seconds
                    st.rerun()
    if result.get("type") == "move-track":
        track,seconds=result.get("track"),result.get("seconds")
        allowed={entry["track"] for entry in tracks["imports"]}
        limit=min(75,max(0,tracks["story_duration"]-.01))
        if isinstance(track,str) and track in allowed and type(seconds) in (float,int) and math.isfinite(seconds) and 0<=seconds<=limit+.001:
            state["create-import-move"]=(track,min(round(limit,2),round(seconds,2)))
            st.rerun()
    if result.get("type") == "order":
        if valid_order(rows, result.get("order")) and result["order"] != rows:
            if result.get("scene") in rows:
                state["create-selected"] = result["scene"]
            set_order(result["order"])
            st.rerun()
    if result.get("type") == "seek":
        sec = result.get("seconds")
        if type(sec) in (int, float) and math.isfinite(sec) and 0 <= sec <= tracks["duration"] + .001:
            state["create-playhead"] = min(tracks["duration"], sec)
    if result.get("type") in ("select", "seek") and result.get("scene") in rows:
        state["create-selected"] = result["scene"]
    if result.get("type") in ("select", "seek"):
        st.rerun()
