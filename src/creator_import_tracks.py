"""Local imported caption and voice timing for Create video."""
import re
from html import unescape

MAX_SRT = 100 * 1024
_MAX_CUES = 250
_TIMESTAMP = r"(\d{2}):([0-5]\d):([0-5]\d)[,.](\d{3})"
_TIMING = re.compile(rf"{_TIMESTAMP}\s+-->\s+{_TIMESTAMP}")


def read_srt(data):
    if type(data) is not bytes or not data or len(data)>MAX_SRT:
        raise ValueError("Choose a nonempty SRT file under 100 KB.")
    try:
        body=data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ValueError("Save your SRT captions as UTF-8 and try again.") from exc
    blocks=re.split(r"\n[ \t]*\n",body.replace("\r\n","\n").replace("\r","\n").strip())
    if len(blocks)>_MAX_CUES:
        raise ValueError("Use an SRT with at most 250 caption cues.")
    cues=[]
    for block in blocks:
        lines=block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines=lines[1:]
        match=_TIMING.fullmatch(lines[0].strip()) if lines else None
        if not match or len(lines)<2:
            raise ValueError("The SRT contains an invalid caption cue.")
        def seconds(values):
            h,m,s,ms=map(int,values)
            return h*3600+m*60+s+ms/1000
        start,end=seconds(match.groups()[:4]),seconds(match.groups()[4:])
        words=unescape(re.sub(r"</?(?:i|b|u|font)(?:\s[^>]{0,200})?>","", " ".join(lines[1:]),flags=re.I))
        words=" ".join("".join(c for c in words if c.isprintable() or c.isspace()).split())
        if start>=end or not words or len(words)>240:
            raise ValueError("Check cue timing and keep each caption under 240 characters.")
        cues.append((start,end,words))
    return sorted(cues)


def offset_cues(cues, offset, duration):
    return [(round(left+offset,3),min(round(right+offset,3),duration),text)
            for left,right,text in cues if round(left+offset,3)<duration]


def combine_cues(generated, imported):
    """When tracks overlap, show both; do not slide or discard generated text."""
    if not imported:
        return generated
    boundaries=sorted({x for cue in [*generated,*imported] for x in cue[:2]})
    output=[]
    for start,end in zip(boundaries,boundaries[1:]):
        active=list(dict.fromkeys(text for a,b,text in [*generated,*imported] if a<=start<b))
        if active:
            line=" / ".join(active)
            if output and output[-1][1]==start and output[-1][2]==line:
                output[-1]=(output[-1][0],end,line)
            else:
                output.append((start,end,line))
    return output


def caption_words(words):
    """Break timed words into readable captions without altering their anchors."""
    cues=[]
    group=[]
    for left,right,word in words:
        if not word or not 0 <= left < right:
            continue
        if group and (left-group[-1][1] > .55 or right-group[0][0] > 3.2 or
                      len(" ".join(w[2] for w in group))+len(word)>48):
            cues.append((group[0][0],group[-1][1]," ".join(w[2] for w in group)))
            group=[]
        group.append((left,right,word))
    if group:
        cues.append((group[0][0],group[-1][1]," ".join(w[2] for w in group)))
    return cues
