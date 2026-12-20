"""Lay a narrated voiceover over an existing PokerPilot demo take.

Parses the narration column out of docs/demo-script.md (start time +
spoken line per row), synthesizes each line with edge-tts (Microsoft
neural voice — GONNA_VOICE/PP_VOICE to pick another), delays each to
its timestamp and muxes onto the video:

    python scripts/narrate_demo.py [in.mp4] [out.mp4]

Defaults: docs/demo-v0.2.1.mp4 → docs/demo-narrated.mp4.
"""
import asyncio
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "docs" / "demo-script.md"
VOICE = __import__("os").environ.get("PP_VOICE", "en-US-AndrewNeural")


def ffmpeg_exe():
    import shutil
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def narration():
    """[(start_secs, spoken_text)] from the script table."""
    out = []
    for line in SCRIPT.read_text().splitlines():
        m = re.match(r"\|\s*(\d+):(\d+)\S*\s*\|[^|]*\|\s*\"(.*?)\"\s*\|",
                     line)
        if m:
            mm, ss, text = int(m.group(1)), int(m.group(2)), m.group(3)
            out.append((mm * 60 + ss, text))
    return out


async def synth(lines, wav_dir):
    import edge_tts
    wav_dir.mkdir(exist_ok=True)
    for i, (_, text) in enumerate(lines):
        await edge_tts.Communicate(text, VOICE).save(
            str(wav_dir / f"n{i}.mp3"))
    return [(t, wav_dir / f"n{i}.mp3") for i, (t, _) in enumerate(lines)]


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1
               else ROOT / "docs" / "demo-v0.2.1.mp4")
    out = Path(sys.argv[2] if len(sys.argv) > 2
               else ROOT / "docs" / "demo-narrated.mp4")
    tracks = asyncio.run(synth(narration(), ROOT / "demo-take" / "wav"))
    if not tracks:
        sys.exit("no narration lines found in demo-script.md")
    ff = ffmpeg_exe()
    cmd = [ff, "-y", "-i", str(src)]
    for _, w in tracks:
        cmd += ["-i", str(w)]
    fc = ";".join(
        f"[{i+1}:a]adelay={int(t*1000)}|{int(t*1000)}[a{i}]"
        for i, (t, _) in enumerate(tracks))
    fc += (";" + "".join(f"[a{i}]" for i in range(len(tracks)))
           + f"amix=inputs={len(tracks)}:normalize=0[a]")
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    print(out)


if __name__ == "__main__":
    main()
