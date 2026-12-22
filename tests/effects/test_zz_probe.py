import subprocess

import numpy as np

M = "'124 296 124 296 704 296 124 296 124'"
NOISE = "noise=c0s=100:c0f=t+u:all_seed=5"
ALL = "noise=alls=100:allf=t+u:all_seed=5"
LUT = "lut=y='clip((val-128)*1.18+128,0,255)'"
CONV = f"convolution=0m={M}"
START = "color=c=gray:s={w}x{h}:r=30,format=yuvj444p"
STAGES = {
    "noise": f"{START},{NOISE}",
    "noise_all": f"{START},{ALL}",
    "conv_flat": f"{START},{CONV}",
    "noise_conv": f"{START},{NOISE},{CONV}",
    "noise_lut": f"{START},{NOISE},{LUT}",
    "noise_conv_lut": f"{START},{NOISE},{CONV},{LUT}",
    "all_conv_lut": f"{START},{ALL},{CONV},{LUT}",
    "gbrp": f"{START},{NOISE},{CONV},{LUT},format=gbrp",
    "gbrp_noise_only": f"{START},{NOISE},format=gbrp",
    "gray_conv_lut_gbrp": f"{START},{ALL},extractplanes=y,{CONV},{LUT},format=gbrp",
    "gray_conv_rdiv": f"{START},{ALL},extractplanes=y,{CONV}:0rdiv=0.000439,{LUT}",
    "gblur": f"{START},{ALL},extractplanes=y,gblur=sigma=0.76,{LUT}",
}


def measured(chain, width, height, *flags):
    made = subprocess.run(
        ["ffmpeg", "-v", "error", *flags, "-f", "lavfi", "-i"]
        + [chain.format(w=width, h=height) + ",format=gray", "-frames:v", "1"]
        + ["-f", "rawvideo", "-"],
        check=False,
        capture_output=True,
    )
    if made.returncode or made.stderr:
        return made.stderr.decode()[-200:]
    picture = np.frombuffer(made.stdout, np.uint8).reshape(height, width).astype(float)
    black = np.flatnonzero(picture.max(axis=1) < 5)
    return f"mean={picture.mean():.1f} sd={picture.std():.1f} black={len(black)} first={black[:1]} last={black[-1:]}"


def test_probe():
    lines = [
        subprocess.run(
            ["ffmpeg", "-version"], check=False, capture_output=True
        ).stdout.decode()[:80]
    ]
    for name, chain in STAGES.items():
        for size in [(1080, 1080), (100, 400), (400, 100)]:
            lines.append(f"{name} {size} {measured(chain, *size)}")
    for flags in [
        ("-filter_threads", "1"),
        ("-cpuflags", "0"),
        ("-filter_threads", "2"),
    ]:
        for name in ("noise_conv_lut", "gray_conv_lut_gbrp"):
            lines.append(f"{name} {flags} {measured(STAGES[name], 1080, 1080, *flags)}")
    raise AssertionError("\n".join(["PROBE", *lines]))
