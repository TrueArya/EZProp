"""Local-only short video creation. No model downloads, network media, or publishing."""
from functools import partial
import hashlib
import json
import math
import os
import re
import subprocess
import textwrap
import wave
from dataclasses import dataclass
from pathlib import Path

from clip_export import render_srt
from pipeline import ASPECT_RATIOS, DEFAULT_ASPECT, DEFAULT_RESOLUTION, output_size, write_json
from update_control import protect_work
from creator_import_tracks import combine_cues, offset_cues, read_srt
from creator_credits import CARD_SECONDS, card_image, visual_credits
from creator_voices import WINDOWS, neural_speak, validate as validate_voice
from creator_editing import CaptionStyle, EXIT_TRANSITIONS, FIT, TRANSITIONS, captions_ass, transition_graph

ROOT = Path(__file__).resolve().parents[1]
MAX_SCENES = 6
MAX_MEDIA = 20 * 1024 * 1024
MAX_MUSIC = 10 * 1024 * 1024
MAX_AUDIO_TRACKS = 3  # Includes the primary music lane.
MAX_DURATION = 75
FPS = 24
RATE = 24000
FORMATS = {aspect: output_size(aspect, DEFAULT_RESOLUTION) for aspect in ASPECT_RATIOS}
CAPTIONS = ("Burned in", "Separate SRT", "Off")
PALETTES = ((22, 17, 35), (18, 39, 43), (49, 26, 41), (26, 33, 52))

_SPEAK = r"""
$RequestPath = Join-Path (Get-Location) "speech.json"
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$data=ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($RequestPath))
$synth=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice=@($synth.GetInstalledVoices() | Where-Object { $_.Enabled }) | Select-Object -First 1
    if ($null -eq $voice) { throw 'No Windows speech voice is installed.' }
    $synth.SelectVoice($voice.VoiceInfo.Name)
    $format=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(24000,16,1)
    for($i=0;$i -lt $data.lines.Count;$i++){
        $name='spoken-'+$i+'.wav'
        $synth.SetOutputToWaveFile((Join-Path (Split-Path $RequestPath) $name),$format)
        $synth.Speak([string]$data.lines[$i])
        $synth.SetOutputToNull()
    }
} finally { $synth.Dispose() }
"""


@dataclass(frozen=True)
class Media:
    name: str
    data: bytes
    credit: str = ''
    credit_required: bool = False


@dataclass(frozen=True)
class AudioTrack:
    media: Media
    level: float = .12
    start: float = 0
    end: float = 0  # Zero uses the file or project end.
    fade: bool = False

    def validate(self):
        _validate_media(self.media, "music")
        if self.media is None:
            raise ValueError("Choose an audio file for each added track.")
        if not 0 <= self.level <= .3:
            raise ValueError("Music volume must be between 0% and 30%.")
        if (any(type(value) not in (float, int) or not 0 <= value <= MAX_DURATION
                for value in (self.start, self.end)) or self.end and self.end <= self.start):
            raise ValueError("Music end must be after its start. Set end to 0 to play to the end.")


@dataclass(frozen=True)
class Scene:
    title: str
    narration: str
    visual: Media | None = None
    fit: str = "Fit inside"
    trim_start: float = 0
    trim_end: float = 0
    transition: str = "Cut"
    hold: float = 0  # Minimum scene length; unused trailing audio is silence.

    exit_transition: str = EXIT_TRANSITIONS[0]

    def __post_init__(self):
        if self.fit not in FIT or self.transition not in TRANSITIONS or self.exit_transition not in EXIT_TRANSITIONS:
            raise ValueError("Choose valid scene framing and transitions.")
        if type(self.hold) not in (float,int) or not 0<=self.hold<=30:
            raise ValueError("Scene duration must be between 0 and 30 seconds.")
        if (any(type(value) not in (int,float) or not 0<=value<=600 for value in (self.trim_start,self.trim_end))
                or self.trim_end and self.trim_end<=self.trim_start):
            raise ValueError("Clip out must be after clip in. Set clip out to 0 to use the rest.")


def _clean(text):
    return " ".join(text.split())


def split_script(script, topic):
    entries = [_clean(line) for line in script.splitlines() if _clean(line)]
    if not entries:
        if not _clean(topic):
            raise ValueError("Enter an idea or a script first.")
        return [(f"Introduce: {_clean(topic)[:58]}", ""), ("Show the key detail", ""), ("End with the takeaway", "")]
    if len(entries) > MAX_SCENES:
        raise ValueError(f"Use one scene per line and at most {MAX_SCENES} lines.")
    return [(f"Scene {i}", value) for i, value in enumerate(entries, 1)]


def phrase_chunks(text):
    words = _clean(text).split()
    if not words or len(words) > 32 or len(text) > 340 or max(map(len, words), default=0) > 36:
        raise ValueError("Each scene needs 1 to 32 words (up to 340 characters) of narration.")
    phrases, pending = [], []
    for word in words:
        if pending and (len(pending) >= 9 or len(" ".join(pending)) + len(word) > 49):
            phrases.append(" ".join(pending))
            pending = []
        pending.append(word)
        if re.search(r"[.!?][\"']?$", word):
            phrases.append(" ".join(pending))
            pending = []
    if pending:
        phrases.append(" ".join(pending))
    return phrases


def _tool(executable, args, work, timeout):
    try:
        proc = subprocess.run([str(executable), *map(str,args)], cwd=work, capture_output=True,
                              timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ValueError("A local media tool is missing or took too long. Check EZProp setup and retry.") from exc
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8",errors="replace")[-1600:])
    return proc.stdout


def ff(args, work, timeout=75):
    return _tool(os.getenv("FFMPEG","ffmpeg"), ["-hide_banner","-nostdin","-loglevel","error","-y",*args],work,timeout)


def speak(lines, work):
    if os.name != "nt":
        raise ValueError("Create video uses installed Windows voices.")
    req = work/"speech.json"
    req.write_text(json.dumps({"lines":lines}),encoding="utf-8")
    system=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    # Pass only fixed commands; narration is read as data. No changes to execution policy.
    try:
        _tool(system,["-NoProfile","-NonInteractive","-Command",_SPEAK],work,45)
    except RuntimeError as exc:
        raise ValueError("Windows could not generate narration. Check your installed voices or local script policy.") from exc


def _pcm(path):
    with wave.open(str(path),"rb") as r:
        if (r.getframerate(),r.getnchannels(),r.getsampwidth()) != (RATE,1,2) or not 0<r.getnframes()<=RATE*MAX_DURATION:
            raise ValueError("The narration engine produced unsupported audio.")
        return r.readframes(r.getnframes())


def _wav(path,data):
    with wave.open(str(path),"wb") as w:
        w.setparams((1,2,RATE,0,"NONE","not compressed"))
        w.writeframes(data)


def _silence(seconds):
    return b"\0"*(2*round(seconds*RATE))


def _scene_voice(narration, work, speech, hold=0):
    lines = phrase_chunks(narration) if narration.strip() else []
    if lines:
        speech(lines,work)
    audio=bytearray(_silence(.12))
    cues=[]
    for i,line in enumerate(lines):
        start=len(audio)/(RATE*2)
        audio.extend(_pcm(work/f"spoken-{i}.wav"))
        cues.append((start,len(audio)/(RATE*2),line))
        audio.extend(_silence(.06))
    audio.extend(_silence(.16))
    frames=max(math.ceil(len(audio)*FPS/(RATE*2)),math.ceil(hold*FPS))
    if frames>FPS*30:
        raise ValueError("One scene exceeded 30 seconds. Split or shorten its narration.")
    audio.extend(b"\0"*(frames*(RATE//FPS)*2-len(audio)))
    _wav(work/"scene.wav",audio)
    return frames,cues


def _pillow_image(media):
    from PIL import Image, ImageOps, UnidentifiedImageError
    from io import BytesIO
    try:
        with Image.open(BytesIO(media.data),formats=["PNG","JPEG"]) as pic:
            if pic.width*pic.height>12_000_000 or getattr(pic,"is_animated",False):
                raise ValueError("Use a still JPG or PNG smaller than 12 megapixels.")
            return ImageOps.exif_transpose(pic).convert("RGB")
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as exc:
        raise ValueError("A scene image could not be read as JPG or PNG.") from exc


def _card(scene,size,path):
    from PIL import Image, ImageDraw, ImageFont
    width,height=size
    theme=PALETTES[sum(ord(c) for c in scene.title)%len(PALETTES)]
    pic=Image.new("RGB",size,theme)
    draw=ImageDraw.Draw(pic)
    font_size=round(min(size)*.085)
    font=ImageFont.load_default(size=font_size)
    title=_clean(scene.title) or "EZProp"
    lines=textwrap.wrap(title,width=max(10,int(width/(font_size*.64)*.78)))[:4]
    draw.rounded_rectangle((width*.13,height*.23,width*.87,height*.65),radius=26,outline=(165,150,190),width=2)
    draw.multiline_text((width*.5,height*.44),"\n".join(lines),anchor="mm",font=font,align="center",
                        fill=(249,239,255),spacing=font_size//4)
    pic.save(path)


def _validate_media(media,kind):
    if media is None:
        return
    if not isinstance(media,Media) or type(media.data) is not bytes or not media.data:
        raise ValueError("Choose a readable local file.")
    suffix=Path(media.name).suffix.lower()
    data=media.data
    if kind=="visual":
        if len(data)>MAX_MEDIA or suffix not in (".png",".jpg",".jpeg",".mp4",".webm",".ogv"):
            raise ValueError("Scenes accept JPG, PNG, MP4, WebM, or Ogg video up to 20 MB each.")
        if suffix==".mp4" and (len(data)<12 or data[4:8]!=b"ftyp"):
            raise ValueError("A scene clip is not a supported MP4 file.")
        if suffix==".webm" and not data.startswith(b"\x1a\x45\xdf\xa3"):
            raise ValueError("A scene clip is not a supported WebM file.")
        if suffix==".ogv" and not data.startswith(b"OggS"):
            raise ValueError("A scene clip is not a supported Ogg video file.")
    elif len(data)>MAX_MUSIC or not (
            suffix==".wav" and data[:4]==b"RIFF" and data[8:12]==b"WAVE"
            or suffix==".ogg" and kind=="music" and data.startswith(b"OggS")
            or suffix==".mp3" and (data[:3]==b"ID3" or len(data)>=2 and data[0]==255 and data[1]&224==224)):
        formats="MP3, WAV, or Ogg" if kind=="music" else "MP3 or WAV"
        raise ValueError(f"{kind.capitalize()} must be a {formats} file up to 10 MB.")


def _scene_video(scene,size,frames,work):
    suffix=Path(scene.visual.name).suffix.lower() if scene.visual else ""
    video_formats={".mp4":"mov",".webm":"matroska",".ogv":"ogg"}
    image=suffix not in video_formats
    if image:
        asset=work/"visual.png"
        if not scene.visual:
            _card(scene,size,asset)
        else:
            pic=_pillow_image(scene.visual)
            pic.thumbnail(size)
            pic.save(asset)
        args=["-protocol_whitelist","file","-loop","1","-framerate",FPS,"-i",asset.name]
    else:
        asset=work/("visual"+suffix)
        asset.write_bytes(scene.visual.data)
        args=["-protocol_whitelist","file","-f",video_formats[suffix]]
        if suffix==".mp4":
            args += ["-enable_drefs","0"]
        if scene.trim_start:
            args += ["-ss",f"{scene.trim_start:.3f}"]
        args += ["-i",asset.name]
    w,h=size
    # Hold the final frame of short uploads. Imported audio is intentionally not copied.
    if scene.fit=="Fill frame" and scene.visual:
        layout=f"scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2:reset_sar=1,crop={w}:{h}"
    else:
        layout=f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    trim=f"trim=duration={scene.trim_end-scene.trim_start:.3f},setpts=PTS-STARTPTS," if not image and scene.trim_end else ""
    v=f"{trim}{layout},setsar=1,fps={FPS},tpad=stop_mode=clone:stop_duration=30"
    ff([*args,"-abort_on","empty_output","-map","0:v:0","-an","-sn","-dn","-vf",v,"-frames:v",frames,
        "-c:v","libx264","-preset","veryfast","-crf","23","-pix_fmt","yuv420p","scene.mp4"],work,
       timeout=240 if min(size) >= 1440 else 75)


def _key(scene,size,voice_signature=()):
    digest=hashlib.sha256()
    digest.update(json.dumps([size,scene.title,scene.narration,scene.fit,scene.trim_start,scene.trim_end,scene.hold,
                              Path(scene.visual.name).suffix.lower() if scene.visual else ""]).encode())
    if scene.narration.strip(): digest.update(json.dumps(voice_signature).encode())
    if scene.visual: digest.update(scene.visual.data)
    return digest.hexdigest()


def _scene(scene,size,root,speech,voice_signature):
    path=root/_key(scene,size,voice_signature)
    marker=path/"result.json"
    if marker.is_file() and (path/"scene.wav").is_file() and (path/"scene.mp4").is_file():
        try:
            value = json.loads(marker.read_text(encoding="utf-8"))
        except (ValueError, OSError, RecursionError):
            value = None
        if (isinstance(value, dict) and type(value.get("frames")) is int
                and 0 < value["frames"] <= MAX_DURATION * FPS
                and isinstance(value.get("cues"), list)
                and all(isinstance(cue, list) and len(cue) == 3
                        and all(type(t) in (int, float) and 0 <= t <= MAX_DURATION for t in cue[:2])
                        and cue[0] < cue[1] and isinstance(cue[2], str)
                        for cue in value["cues"])):
            os.utime(marker, None)
            return path, value
        marker.unlink(missing_ok=True)
    path.mkdir(exist_ok=True)
    frames,cues=_scene_voice(scene.narration,path,speech,scene.hold)
    _scene_video(scene,size,frames,path)
    value={"frames":frames,"cues":cues}
    write_json(marker, value)
    return path,value


def _audio_input(args, work, stem, asset):
    fmt=Path(asset.name).suffix.lower()[1:]
    name=f"{stem}.{fmt}"
    (work/name).write_bytes(asset.data)
    args.extend(("-protocol_whitelist","file","-f",fmt,"-i",name))
    return name,fmt


def _voice_duration(work, name, fmt, *, label="voice"):
    try:
        raw=_tool(os.getenv("FFPROBE","ffprobe"),
                  ["-v","error","-protocol_whitelist","file","-f",fmt,
                   "-show_entries","format=duration","-of","json",name],work,10)
        seconds=float(json.loads(raw)["format"]["duration"])
        if not math.isfinite(seconds) or seconds<=0:
            raise ValueError
        return seconds
    except (RuntimeError,OSError,ValueError,KeyError,TypeError) as exc:
        raise ValueError(f"The imported {label} file could not be read.") from exc


def visual_duration(asset):
    """Read the local video duration before splitting its source trims."""
    from tempfile import TemporaryDirectory

    _validate_media(asset, "visual")
    suffix = Path(asset.name).suffix.lower()
    fmt = {".mp4": "mov", ".webm": "matroska", ".ogv": "ogg"}[suffix]
    with TemporaryDirectory(prefix="ezprop-visual-probe-") as tmp:
        folder = Path(tmp)
        name = "visual" + suffix
        (folder / name).write_bytes(asset.data)
        args = ["-v", "error", "-protocol_whitelist", "file", "-f", fmt]
        if fmt == "mov":
            args += ["-enable_drefs", "0"]
        try:
            raw = _tool(os.getenv("FFPROBE", "ffprobe"),
                        [*args, "-select_streams", "v:0", "-show_entries",
                         "stream=duration:format=duration", "-of", "json", name], folder, 10)
            info = json.loads(raw)
            stream = info["streams"][0]
            seconds = float(stream.get("duration") or info["format"]["duration"])
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError
            return seconds
        except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise ValueError("Couldn't read this scene visual's duration to split it.") from exc


def _mix_track(filters, base, index, *, offset, span, output, processing="", fade=""):
    """Trim then delay a secondary track without extending the narration timeline."""
    new=f"{output}_track"
    filters.append(f"[{index}:a]{processing}atrim=duration={span:.6f},asetpts=PTS-STARTPTS"
                   f"{fade},adelay={round(offset*1000)}:all=1[{new}]")
    base_ref=base if base.startswith("[") else f"[{base}]"
    filters.append(f"{base_ref}[{new}]amix=inputs=2:duration=first:normalize=0,"
                   f"alimiter=limit=0.95:level=0[{output}]")
    return f"[{output}]"


@dataclass(frozen=True)
class _VideoSegment:
    # Paths are generated internally, relative to the preview folder.
    file: str
    frames: int
    transition: str = "Cut"


def _video_inputs(segments, output, transition_ms, story_count, final):
    """Use the same segment order for both FFmpeg assembly paths."""
    (output/"scenes.txt").write_text(
        "".join(f"file '{segment.file}'\n" for segment in segments),encoding="ascii")
    # Credit cards always follow the completed scene transition.
    cuts,video_out=transition_graph([segment.frames for segment in segments[:story_count]],
                                   [segment.transition for segment in segments[:story_count]],
                                   transition_ms,FPS,final=final)
    filters=list(cuts)
    if video_out and story_count < len(segments):
        for index in range(story_count,len(segments)):
            filters.append(f"[{index}:v:0]fps={FPS},settb=1/{FPS},setpts=PTS-STARTPTS,format=yuv444p[credit{index}]")
        refs="".join(f"[credit{index}]" for index in range(story_count,len(segments)))
        filters.append(f"[{video_out}]{refs}concat=n={len(segments)-story_count+1}:v=1:a=0[withcredits]")
        video_out="withcredits"
    if video_out is None:
        return ["-protocol_whitelist","file","-safe","0","-f","concat","-i","scenes.txt"],filters,"0:v",1
    inputs=[value for segment in segments
            for value in ("-protocol_whitelist","file","-i",output/segment.file)]
    return inputs,filters,f"[{video_out}]",len(segments)


def new_creator_workspace():
    """Keep desktop creator inputs and render artifacts in per-user local scratch."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    parent = Path(local_app_data) if local_app_data else None
    if parent is None or not parent.is_absolute() or str(parent).startswith(("\\\\", "//")):
        raise OSError("A local Windows AppData folder is required for Create video.")
    scratch = parent / "EZProp" / "CreatorScratch"
    scratch.mkdir(parents=True, exist_ok=True)
    return __import__("tempfile").TemporaryDirectory(prefix="session-", dir=scratch)


@protect_work
def build(scenes,root,aspect=DEFAULT_ASPECT,caption_mode="Burned in",music=None,music_level=.12,*,
          resolution=DEFAULT_RESOLUTION, speech=speak, style=None, transition_ms=500, music_fade=False, music_start=0, music_end=0, end_credits=False,
          imported_voice=None, voice_start=0, imported_captions=None, captions_start=0,
          narrator=WINDOWS, delivery="Natural", auto_voice_captions=False,
          voice_transcriber=None, audio_tracks=()):
    validate_voice(narrator, delivery)
    if narrator != WINDOWS:
        speech = partial(neural_speak, profile=narrator, delivery=delivery)
    style=CaptionStyle() if style is None else style
    if not isinstance(style,CaptionStyle):
        raise ValueError("Choose valid caption style settings.")
    if caption_mode not in CAPTIONS or not 1<=len(scenes)<=MAX_SCENES:
        raise ValueError("Choose captions and 1 to 6 scenes.")
    size = output_size(aspect, resolution)
    if not 0<=music_level<=.3:
        raise ValueError("Music volume must be between 0% and 30%.")
    if (any(type(value) not in (float,int) or not 0<=value<=MAX_DURATION for value in (music_start,music_end))
            or music_end and music_end<=music_start):
        raise ValueError("Music end must be after its start. Set end to 0 to play to the end.")
    for scene in scenes:
        if scene.narration.strip() or scene.hold < .5:
            phrase_chunks(scene.narration)
        _validate_media(scene.visual,"visual")
    tracks = ([AudioTrack(music, music_level, music_start, music_end, music_fade)] if music else [])
    tracks.extend(audio_tracks)
    if len(tracks) > MAX_AUDIO_TRACKS or any(not isinstance(track, AudioTrack) for track in tracks):
        raise ValueError(f"Add up to {MAX_AUDIO_TRACKS} audio tracks.")
    for track in tracks:
        track.validate()
    _validate_media(imported_voice,"imported voice")
    if any(type(v) not in (float,int) or not 0<=v<=MAX_DURATION for v in (voice_start,captions_start)):
        raise ValueError("Imported track starts must be between 0 and 75 seconds.")
    imported_cues=read_srt(imported_captions) if imported_captions is not None else []
    if type(end_credits) is not bool:
        raise ValueError("Choose whether to include an end card.")
    credit_entries=visual_credits(scenes)
    audio_credits = {}
    for track in tracks:
        if track.media.credit:
            audio_credits[track.media.credit] = track.fade or audio_credits.get(track.media.credit, False)
    for credit, faded in audio_credits.items():
        changes = "mixed with video, volume adjusted, trimmed to project"
        credit_entries.append(credit + "\nChanges in this video: " + changes +
                              (", fades applied." if faded else "."))
    if auto_voice_captions and (not imported_voice or caption_mode=="Off"):
        raise ValueError("Add an imported voice and enable caption output to transcribe it.")
    import shutil
    cache=root/"scenes"
    cache.mkdir(parents=True,exist_ok=True)
    # Keep at most 12 previous scenes before adding at most 6 new ones.
    def touched(directory):
        return (directory/"result.json").stat().st_mtime if (directory/"result.json").is_file() else directory.stat().st_mtime
    existing=sorted((entry for entry in cache.iterdir() if entry.is_dir() and re.fullmatch(r"[0-9a-f]{64}",entry.name)),
                    key=touched,reverse=True)
    for entry in existing[12:]:
        if not entry.is_symlink():
            shutil.rmtree(entry)
    import tempfile
    output=Path(tempfile.mkdtemp(prefix="preview-",dir=root))
    try:
        frames=0
        audio=bytearray()
        all_cues,segments,timeline=[],[],[]
        for i,scene in enumerate(scenes):
            path,value=_scene(scene,size,cache,speech,(narrator,delivery))
            outgoing=scenes[i-1].exit_transition if i else EXIT_TRANSITIONS[0]
            effect=scene.transition if outgoing==EXIT_TRANSITIONS[0] else outgoing
            segments.append(_VideoSegment(f"../scenes/{path.name}/scene.mp4",value["frames"],effect))
            timeline.append({"seconds":value["frames"]/FPS,"cues":value["cues"]})
            offset=frames/FPS
            all_cues.extend((offset+left,offset+right,line) for left,right,line in value["cues"])
            audio.extend(_pcm(path/"scene.wav"))
            frames+=value["frames"]
            if frames>MAX_DURATION*FPS:
                raise ValueError(f"Keep the finished video under {MAX_DURATION} seconds.")
        story_duration=frames/FPS
        extra_cues=offset_cues(imported_cues,captions_start,story_duration)
        if imported_cues and caption_mode!="Off" and not extra_cues:
            raise ValueError("Imported captions begin after the last scene. Move them left on the timeline.")
        if imported_voice and voice_start>=story_duration:
            raise ValueError("Imported voice starts after the last scene. Move it left on the timeline.")
        if end_credits and credit_entries:
            for index,entry in enumerate(credit_entries,1):
                directory=output/f"credit-{index}"
                directory.mkdir()
                visual=Media("credit.png",card_image(entry,size,index,len(credit_entries)))
                length=CARD_SECONDS*FPS
                _scene_video(Scene("Visual credits","",visual),size,length,directory)
                segments.append(_VideoSegment(f"{directory.name}/scene.mp4",length))
            audio.extend(_silence(CARD_SECONDS*len(credit_entries)))
        duration=sum(segment.frames for segment in segments)/FPS
        (output/"timeline.json").write_text(json.dumps(timeline),encoding="utf-8")
        if any(story_duration <= track.start for track in tracks):
            raise ValueError("An audio track starts after the video ends. Choose an earlier start.")
        _wav(output/"narration.wav",audio)
        final=scenes[-1].exit_transition
        inputs,filters,video_ref,narration_index=_video_inputs(segments,output.resolve(),transition_ms,len(scenes),
                                                               "Cut" if final==EXIT_TRANSITIONS[0] else final)
        inputs+=["-protocol_whitelist","file","-f","wav","-i","narration.wav"]
        audio_ref=f"{narration_index}:a"
        measured_audio = []
        for i, track in enumerate(tracks):
            name,fmt=_audio_input(inputs,output,f"audio-{i}",track.media)
            seconds=_voice_duration(output,name,fmt,label="audio")
            measured_audio.append(seconds)
            span=min(seconds,min(story_duration,track.end or story_duration)-track.start)
            tail=min(.8,span/2)
            fade=(f",afade=t=in:d={min(.2,span/2):.5f},"
                  f"afade=t=out:st={span-tail:.5f}:d={tail:.5f}") if track.fade else ""
            audio_ref=_mix_track(filters,audio_ref,narration_index+1+i,offset=track.start,span=span,
                                 output=f"audio_mix_{i}",processing=f"volume={track.level:.2f},",fade=fade)
        (output/"audio-durations.json").write_text(json.dumps(measured_audio),encoding="utf-8")
        if imported_voice:
            name,fmt=_audio_input(inputs,output,"voice",imported_voice)
            voice_index=narration_index+1+len(tracks)
            seconds=_voice_duration(output,name,fmt)
            (output/"imported-voice.json").write_text(json.dumps(seconds),encoding="utf-8")
            audio_ref=_mix_track(filters,audio_ref,voice_index,offset=voice_start,
                                 span=min(seconds,story_duration-voice_start),output="voice_mix")
            if auto_voice_captions:
                from creator_import_tracks import caption_words
                from speech_local import transcribe_samples
                span=min(seconds,story_duration-voice_start)
                raw=ff(["-protocol_whitelist","file","-f",fmt,"-i",name,"-t",f"{span:.6f}",
                        "-ac","1","-ar","16000","-f","f32le","pipe:1"],output)
                if voice_transcriber is None:
                    voice_transcriber=lambda samples: transcribe_samples(samples,span,lambda _: None,ROOT,
                                                                         local_only=True)
                relative=caption_words(voice_transcriber(raw))
                generated=offset_cues(relative,voice_start,story_duration)
                extra_cues=combine_cues(generated,extra_cues)
                (output/"voice-captions.json").write_text(json.dumps(relative),encoding="utf-8")
        all_cues=combine_cues(all_cues,extra_cues)
        (output/"video.srt").write_text(
            render_srt((round(a*1000), round(b*1000), line) for a,b,line in all_cues), encoding="utf-8")
        if caption_mode=="Burned in" and all_cues:
            (output/"video.ass").write_text(captions_ass(all_cues,style,size),encoding="utf-8")
            source_ref=video_ref if video_ref.startswith("[") else f"[{video_ref}]"
            filters.append(f"{source_ref}subtitles=video.ass[captioned]")
            video_ref="[captioned]"
        video_args= (["-c:v","libx264","-preset","veryfast","-crf","22","-pix_fmt","yuv420p"]
                    if video_ref.startswith("[") else ["-c:v","copy"])
        filter_args=["-filter_complex_threads","1","-filter_complex",";".join(filters)] if filters else []
        credits="\n\n".join(credit_entries)
        metadata=["-metadata",f"comment={credits}"] if credits else []
        if credits:
            (output/"credits.txt").write_text(("Media credits" if audio_credits else "Visual credits")
                                              +"\n\n"+credits+"\n",encoding="utf-8")
        ff([*inputs,*filter_args,"-map",video_ref,"-map",audio_ref,*video_args,"-c:a","aac","-b:a","160k","-t",f"{duration:.6f}",
            "-map_metadata","-1",*metadata,"-movflags","+faststart","video.mp4"],output,timeout=300 if min(size) >= 1440 else 100)
        return output,duration
    except BaseException:
        shutil.rmtree(output)
        raise
