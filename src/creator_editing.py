"""Deterministic transitions and rendered caption styling for Create video."""
from dataclasses import dataclass
import re

TRANSITIONS = {"Cut": None, "Crossfade": "fade", "Dip to black": "fadeblack", "Slide left": "slideleft",
               "Slide right": "slideright", "Slide up": "slideup", "Slide down": "slidedown",
               "Wipe left": "wipeleft", "Wipe right": "wiperight", "Circle close": "circleclose"}
EXIT_TRANSITIONS = ("Use next scene's transition", *TRANSITIONS)
FONTS = ("Arial", "Georgia", "Trebuchet MS", "Consolas")
PLACEMENT = {"Bottom":2,"Middle":5,"Top":8}
FIT = ("Fit inside", "Fill frame")


@dataclass(frozen=True)
class CaptionStyle:
    font: str = "Arial"
    size: int = 36
    color: str = "#FFFFFF"
    position: str = "Bottom"
    outline: str = "#101010"
    outline_width: int = 3

    def __post_init__(self):
        if (self.font not in FONTS or self.position not in PLACEMENT or type(self.size) is not int
                or not 18<=self.size<=72 or type(self.outline_width) is not int or not 0<=self.outline_width<=8
                or any(not isinstance(c,str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}",c) for c in (self.color,self.outline))):
            raise ValueError("Choose valid caption style settings.")


def _ass_color(rgb):
    r,g,b=rgb[1:3],rgb[3:5],rgb[5:7]
    return f"&H00{b}{g}{r}".upper()


def _ass_time(seconds):
    whole=max(0,round(seconds*100))
    h,r=divmod(whole,360000)
    m,r=divmod(r,6000)
    s,f=divmod(r,100)
    return f"{h}:{m:02d}:{s:02d}.{f:02d}"


def _ass_text(text):
    # ASS uses braces and backslashes for formatting commands. Display them as literal lookalikes.
    return " ".join(text.split()).translate(str.maketrans({"\\":"＼","{":"｛","}":"｝"}))


def captions_ass(cues,style,size):
    width,height=size
    margin=round(height*.085)
    line=f"Style: Caption,{style.font},{round(style.size*min(size)/720)},{_ass_color(style.color)},&H00000000,{_ass_color(style.outline)},&H80000000,0,0,0,0,100,100,0,0,1,{style.outline_width},0,{PLACEMENT[style.position]},{round(width*.075)},{round(width*.075)},{margin},1"
    events="\n".join(f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Caption,,0,0,0,,{_ass_text(text)}" for a,b,text in cues)
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
{line}

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
{events}
"""


def transition_graph(frames,kinds,length_ms,fps, *, final="Cut"):
    """Extend the outgoing visual only; don't overlap or shorten either narrator segment."""
    if len(frames)!=len(kinds) or not frames or any(k not in TRANSITIONS for k in kinds):
        raise ValueError("Choose a valid transition for every scene.")
    if type(length_ms) is not int or length_ms not in (250,500,750):
        raise ValueError("Transition length must be 0.25, 0.5, or 0.75 seconds.")
    if final not in TRANSITIONS:
        raise ValueError("Choose a valid final transition.")
    if final == "Cut" and all(k=="Cut" for k in kinds[1:]):
        return [],None
    norm=f"fps={fps},settb=1/{fps},setpts=PTS-STARTPTS,format=yuv444p"
    filters=[f"[{i}:v:0]{norm}[v{i}]" for i in range(len(frames))]
    tail="v0"
    elapsed=frames[0]
    for i in range(1,len(frames)):
        effect=TRANSITIONS[kinds[i]]
        if effect:
            actual=min(length_ms/1000,max(1,frames[i]-1)/fps)
            # The old scene holds its last frame for the transition while the next begins.
            filters.append(f"[{tail}]tpad=stop_mode=clone:stop_duration={actual:.6f}[hold{i}]")
            filters.append(f"[hold{i}][v{i}]xfade=transition={effect}:duration={actual:.6f}:offset={elapsed/fps:.6f}[mix{i}]")
        else:
            filters.append(f"[{tail}][v{i}]concat=n=2:v=1:a=0[mix{i}]")
        filters.append(f"[mix{i}]{norm}[out{i}]")
        tail=f"out{i}"
        elapsed+=frames[i]
    if effect:=TRANSITIONS[final]:
        count=min(round(length_ms*fps/1000), max(1,frames[-1]-1))
        # The last scene transitions to black without adding time or moving audio.
        filters.append(f"[{tail}]split[last][blank]")
        filters.append(f"[blank]trim=end_frame={count+1},setpts=PTS-STARTPTS,drawbox=c=black:t=fill[black]")
        filters.append(f"[last][black]xfade=transition={effect}:duration={count/fps:.6f}:"
                       f"offset={(elapsed-count-1)/fps:.6f},trim=end_frame={elapsed}[ending]")
        tail="ending"
    return filters,tail
