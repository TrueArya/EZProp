"""Attribution output for creator stock media. No downloads or publishing."""
from io import BytesIO
import re

CARD_SECONDS = 8


def visual_credits(scenes):
    """Group repeated sources and describe edits applied by the creator."""
    entries = {}
    for i, scene in enumerate(scenes):
        asset = scene.visual
        if not asset or not asset.credit:
            continue
        changes = entries.setdefault(asset.credit, set())
        changes.add("resized for video")
        if scene.fit == "Fill frame":
            changes.add("cropped to fill frame")
        if asset.name.lower().endswith((".mp4", ".webm", ".ogv")):
            changes.add("excerpted and source audio omitted")
            if scene.trim_start or scene.trim_end:
                changes.add("trim points applied")
        if (i and scene.transition != "Cut") or (i+1 < len(scenes) and scenes[i+1].transition != "Cut") or (
                scene.exit_transition not in ("Cut", "Use next scene's transition")) or (
                i and scenes[i-1].exit_transition not in ("Cut", "Use next scene's transition")):
            changes.add("transition added")
    return [f"{entry}\nChanges in this video: {', '.join(sorted(changes))}."
            for entry,changes in entries.items()]


def card_image(entry, size, number, total):
    """Create a readable credit card; the companion text retains all details."""
    from PIL import Image, ImageDraw, ImageFont

    w,h = size
    image = Image.new("RGB", size, (17,23,36))
    draw = ImageDraw.Draw(image)
    margin = round(min(size)*.09)
    max_width = w - 2*margin
    heading = ImageFont.load_default(size=round(min(size)*.061))
    body = ImageFont.load_default(size=round(min(size)*.037))
    small = ImageFont.load_default(size=round(min(size)*.028))
    draw.rectangle((margin, margin, margin+min(w//6,130), margin+5), fill=(255,185,108))
    draw.text((margin,margin+28),f"Media credits  {number}/{total}",font=heading,fill=(255,244,231))
    y=margin+97
    def wrap(text):
        line=""
        for char in text:
            if draw.textlength(line+char,font=body)>max_width:
                cut=line.rfind(" ")
                if cut>len(line)//2:
                    yield line[:cut]
                    line=line[cut+1:]+char
                else:
                    yield line
                    line=char
            else:
                line+=char
        if line.strip():
            yield line
    parts=entry.splitlines()
    core=[*parts[:2], *(line for line in parts[2:] if line.startswith("Source: "))]
    for item in core:
        # Avoid unnecessary clutter while preserving a readable reference and license.
        item=re.sub(r"https://(commons\.wikimedia\.org|creativecommons\.org)/",r"\1/",item)
        for line in wrap(item):
            if y>h-2*margin-42:
                break
            draw.text((margin,y),line,font=body,fill=(221,228,245))
            y+=round(min(size)*.049)
        y+=15
    draw.text((margin,h-margin-22),"Full links and reuse details are in the accompanying credits.",
              font=small,fill=(174,190,215))
    out=BytesIO()
    image.save(out,format="PNG")
    return out.getvalue()
