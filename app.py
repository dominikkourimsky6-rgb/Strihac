import re
import subprocess
import tempfile
import threading
from pathlib import Path

import imageio_ffmpeg
import streamlit as st

import paywall

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
FPS = 30
MAX_SECONDS = 180
SR = 48000
AUDIO_BASE = f"aresample={SR}:async=1:first_pts=0"


@st.cache_resource
def job_lock():
    return threading.Lock()


def run(args):
    result = subprocess.run(
        [FFMPEG, "-hide_banner", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1500:])
    return result.stderr


def detect_silence(path, threshold_db, min_silence):
    log = run([
        "-i", str(path), "-vn",
        "-af", f"{AUDIO_BASE},silencedetect=noise={threshold_db}dB:d={min_silence}",
        "-f", "null", "-",
    ])
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", log)
    if not match:
        raise RuntimeError("Nepodarilo sa zistiť dĺžku videa.")
    h, m, s = match.groups()
    duration = int(h) * 3600 + int(m) * 60 + float(s)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", log)]
    if len(ends) < len(starts):
        ends.append(duration)
    return duration, list(zip(starts, ends))


def speech_segments(duration, silences, padding):
    segments, cursor = [], 0.0
    for start, end in silences:
        cut_from = start + padding if start > 0.05 else 0.0
        cut_to = end - padding if end < duration - 0.05 else duration
        if cut_to <= cut_from:
            continue
        if cut_from - cursor > 0.1:
            segments.append((cursor, cut_from))
        cursor = cut_to
    if duration - cursor > 0.1:
        segments.append((cursor, duration))
    return segments


def balanced_sum(terms):
    if len(terms) == 1:
        return terms[0]
    mid = len(terms) // 2
    return f"({balanced_sum(terms[:mid])}+{balanced_sum(terms[mid:])})"


def cut_video(source, target, segments, workdir):
    keep = balanced_sum([
        f"between(n,{round(a * FPS)},{round(b * FPS) - 1})" for a, b in segments
    ])
    graph = (
        f"[0:v:0]fps={FPS}:start_time=0,select='{keep}',setpts=N/{FPS}/TB,"
        f"scale=trunc(iw/2)*2:trunc(ih/2)*2[v];"
        f"[0:a:0]{AUDIO_BASE},asetnsamples=n={SR // FPS},"
        f"aselect='{keep}',asetpts=N/SR/TB[a]"
    )
    script = workdir / "filter.txt"
    script.write_text(graph, encoding="utf-8")
    run([
        "-y", "-i", str(source),
        "-/filter_complex", str(script),
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(target),
    ])


LOGO = str(next(p for p in Path(__file__).parent.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg") and not p.name.startswith("Gemini")))
st.set_page_config(page_title="Davis Clips", page_icon=LOGO)
st.image(LOGO, width=160)

paywall.require_access()
st.caption("Video max. 3 minúty.")

uploaded = st.file_uploader("Nahraj surové video", type=["mp4", "mov"])

with st.sidebar:
    st.header("Nastavenia")
    threshold = st.slider("Hranica ticha (dB)", -60, -20, -35)
    min_silence = st.slider("Minimálna dĺžka pauzy (s)", 0.2, 2.0, 0.5, 0.1)
    padding = st.slider("Rezerva okolo reči (s)", 0.0, 0.5, 0.15, 0.05)

start = uploaded and st.button("Zostrihať", type="primary")
if start and not job_lock().acquire(blocking=False):
    st.warning("Práve sa strihá iné video, skús to o minútu.")
elif start:
    st.session_state.pop("result", None)
    try:
        with tempfile.TemporaryDirectory() as tmp, st.spinner("Spracúvam video..."):
            workdir = Path(tmp)
            source = workdir / ("input" + Path(uploaded.name).suffix.lower())
            source.write_bytes(uploaded.getbuffer())
            target = workdir / "output.mp4"
            duration, silences = detect_silence(source, threshold, min_silence)
            segments = speech_segments(duration, silences, padding)
            if duration > MAX_SECONDS:
                st.warning("Video je dlhšie ako 3 minúty.")
            elif not segments:
                st.warning("Celé video vyšlo ako ticho. Zníž hranicu.")
            else:
                cut_video(source, target, segments, workdir)
                st.session_state.result = {
                    "file_id": uploaded.file_id,
                    "video": target.read_bytes(),
                    "name": Path(uploaded.name).stem + "_zostrihane.mp4",
                    "before": duration,
                    "after": sum(b - a for a, b in segments),
                }
    except RuntimeError as error:
        st.error("Spracovanie zlyhalo. Má video zvuk?")
        st.code(str(error))
    finally:
        job_lock().release()

result = st.session_state.get("result")
if result and uploaded and result["file_id"] == uploaded.file_id:
    st.success(f"Z {result['before']:.1f} s na {result['after']:.1f} s")
    st.video(result["video"])
    st.download_button("⬇️ Stiahnuť video", result["video"],
                       file_name=result["name"], mime="video/mp4")
