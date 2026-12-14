"""Cut the dead-time spans out of a recorded demo take.

record_demo.py writes demo-take/cuts.json — [start, end] spans in video
seconds spent blocked on LLM turns. This drops them with a single
ffmpeg trim+concat pass and re-encodes to mp4:

    python scripts/trim_demo.py [take_dir] [out.mp4]

Defaults: take dir demo-take/, newest .webm inside it, output
<take_dir>/demo.mp4. Playwright can't pause a recording mid-context,
so waiting is captured and cut here instead.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


def ffmpeg_exe():
    """PATH ffmpeg if present, else the imageio-ffmpeg bundled binary."""
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("no ffmpeg — pip install imageio-ffmpeg")


def duration_of(ff, src):
    """Parse 'Duration: HH:MM:SS.xx' from `ffmpeg -i` stderr."""
    out = subprocess.run(
        [ff, "-i", str(src)], capture_output=True, text=True
    ).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not m:
        sys.exit(f"can't read duration from {src}")
    h, mnt, s = int(m[1]), int(m[2]), float(m[3])
    return h * 3600 + mnt * 60 + s


FREEZE_KEEP = 3.0   # seconds of each freeze to keep before cutting
FREEZE_MIN = 5.0    # freezes shorter than this are normal pacing, keep
FREEZE_TAIL = 0.2   # resume just before motion restarts


def freeze_cuts(ff, src):
    """Run freezedetect over src; return cut spans for long frozen
    stretches: [freeze_start + KEEP, freeze_end - TAIL]."""
    out = subprocess.run(
        [
            ff, "-i", str(src),
            "-vf", f"freezedetect=n=0.001:d={FREEZE_KEEP}",
            "-an", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
    ).stderr
    # freezedetect logs start/end on separate lines — collect both
    # lists and zip (a trailing start without end just has no pair)
    starts = re.findall(r"freeze_start: ([\d.]+)", out)
    ends = re.findall(r"freeze_end: ([\d.]+)", out)
    cuts = []
    for a, b in zip(starts, ends):
        a, b = float(a), float(b)
        if b - a >= FREEZE_MIN:
            cuts.append(
                [a + FREEZE_KEEP, max(a + FREEZE_KEEP, b - FREEZE_TAIL)]
            )
    print(f"{len(cuts)} frozen span(s) >={FREEZE_MIN}s detected")
    return cuts


def main():
    take_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("demo-take")
    cuts_file = take_dir / "cuts.json"
    cuts = (
        json.loads(cuts_file.read_text()) if cuts_file.exists() else []
    )
    webms = sorted(
        take_dir.glob("*.webm"), key=lambda p: p.stat().st_mtime
    )
    if not webms:
        sys.exit(f"no .webm in {take_dir} — run record_demo.py first")
    src = webms[-1]
    ff = ffmpeg_exe()
    dur = duration_of(ff, src)

    # auto-detected frozen spans (nothing changes on screen) — keep the
    # first FREEZE_KEEP seconds so the new state/caption registers,
    # then cut to just before motion resumes
    cuts = list(cuts) + freeze_cuts(ff, src)

    # pad each cut a touch (video clock drifts a little vs wall clock),
    # clamp to the video, merge overlaps
    pad = 0.25
    spans = sorted(
        [max(0.0, a - pad), min(dur, b + pad)] for a, b in cuts
    )
    merged = []
    for s in spans:
        if merged and s[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], s[1])
        else:
            merged.append(s)

    keep, t = [], 0.0
    for a, b in merged:
        if a > t:
            keep.append((t, a))
        t = max(t, b)
    if t < dur:
        keep.append((t, dur))
    if not keep:
        sys.exit("cuts cover the whole video — nothing to keep")

    filt = [
        f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]"
        for i, (a, b) in enumerate(keep)
    ]
    filt.append(
        "".join(f"[v{i}]" for i in range(len(keep)))
        + f"concat=n={len(keep)}:v=1[v]"
    )

    out = Path(sys.argv[2]) if len(sys.argv) > 2 else take_dir / "demo.mp4"
    removed = sum(b - a for a, b in merged)
    print(f"{len(merged)} dead span(s), {removed:.0f}s removed")
    subprocess.run(
        [
            ff, "-y", "-i", str(src),
            "-filter_complex", ";".join(filt),
            "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out),
        ],
        check=True,
    )
    print("wrote", out)


if __name__ == "__main__":
    main()
