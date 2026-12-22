import subprocess

import numpy as np

M = "'174 417 174 417 1000 417 174 417 174'"
C0 = "noise=c0s=100:c0f=t+u:all_seed=0"
ALL = "noise=alls=100:allf=t+u:all_seed=0"
CONV = f"convolution=0m={M}"
LUT = "lut=y='clip((val-128)*1.1729+128,0,255)'"
YUV = "format=yuvj444p"
GRAY = f"{YUV},{ALL},extractplanes=y"
SCALE = "scale={w}:{h}:flags=bilinear"
TIME = "settb=AVTB,setpts=(N+0)/30/TB,setpts=PTS-0.000333333/TB"
BLEND = "blend=all_mode=overlay:all_opacity=0.9:shortest=1:eof_action=pass"
WHEN = ":enable='gte(t,-0.016667)*lt(t,1.016667)'"
NOW = f"{YUV},{C0},{CONV},{LUT},format=gbrp"
CASES = {
    "as_is": (f"{NOW},{TIME}", BLEND + WHEN, ()),
    "as_is_again": (f"{NOW},{TIME}", BLEND + WHEN, ()),
    "no_enable": (f"{NOW},{TIME}", BLEND, ()),
    "one_thread": (f"{NOW},{TIME}", BLEND + WHEN, ("-filter_threads", "1")),
    "no_simd": (f"{NOW},{TIME}", BLEND + WHEN, ("-cpuflags", "0")),
    "no_time": (NOW, BLEND, ()),
    "no_conv": (f"{YUV},{C0},{LUT},format=gbrp,{TIME}", BLEND + WHEN, ()),
    "no_lut": (f"{YUV},{C0},{CONV},format=gbrp,{TIME}", BLEND + WHEN, ()),
    "noise_only": (f"{YUV},{C0},format=gbrp,{TIME}", BLEND + WHEN, ()),
    "noise_all": (f"{YUV},{ALL},{CONV},{LUT},format=gbrp,{TIME}", BLEND + WHEN, ()),
    "scaled": (f"{NOW},{SCALE},{TIME}", BLEND + WHEN, ()),
    "scale_first": (f"{YUV},{C0},{CONV},{LUT},{SCALE},format=gbrp,{TIME}", BLEND, ()),
    "gray": (f"{GRAY},{CONV},{LUT},format=gbrp,{TIME}", BLEND + WHEN, ()),
    "gray_scaled": (f"{GRAY},{CONV},{LUT},format=gbrp,{SCALE},{TIME}", BLEND, ()),
    "gray_normal": (f"{GRAY},{CONV},{LUT},format=gbrp,{TIME}", "NORMAL", ()),
    "normal": (f"{NOW},{TIME}", "NORMAL", ()),
    "copied": (f"{NOW},copy,{TIME}", BLEND + WHEN, ()),
    "yuv_tv": (f"format=yuv444p,{C0},{CONV},{LUT},format=gbrp,{TIME}", BLEND, ()),
}


def measured(layer, mix, flags, width, height):
    mix = mix.replace("NORMAL", "blend=all_mode=normal:all_opacity=0:shortest=1")
    layer = layer.replace("{w}", str(width)).replace("{h}", str(height))
    size = f"s={width}x{height}:r=30"
    graph = (
        f"format=gbrp,null,setpts=PTS+0/30/TB,null[shot];color=c=gray:{size},{layer}[g]"
        f";[shot][g]{mix}"
    )
    made = subprocess.run(
        ["ffmpeg", "-v", "error", *flags, "-f", "lavfi", "-i", f"color=gray:{size}:d=1"]
        + ["-vf", graph, "-frames:v", "2", "-f", "rawvideo", "-pix_fmt", "gbrp", "-"],
        check=False,
        capture_output=True,
    )
    if made.returncode or made.stderr:
        return made.stderr.decode()[-200:]
    pictures = np.frombuffer(made.stdout, np.uint8).reshape(-1, 3, height, width)
    said = []
    for picture in pictures:
        plane = picture[0].astype(float)
        rows = np.flatnonzero(plane.max(axis=1) < 5)
        columns = np.flatnonzero(plane.max(axis=0) < 5)
        said.append(
            f"mean={plane.mean():.0f} sd={plane.std():.1f} black rows {len(rows)}"
            f" {rows[:1]}-{rows[-1:]} columns {len(columns)}"
        )
    return " | ".join(said)


def test_probe():
    lines = [
        f"{name} {size} {measured(*case, *size)}"
        for name, case in CASES.items()
        for size in [(1080, 1080), (400, 100)]
    ]
    raise AssertionError("\n".join(["PROBE", *lines]))
