#!/bin/sh
# Remake the test clips and song in this folder. They are committed, so run this only to
# change one. Needs an ffmpeg with libx264 and libx265.
set -eu
cd "$(dirname "$0")"

make() { ffmpeg -v error -y -bitexact "$@"; }
h264="-c:v libx264 -crf 28 -pix_fmt yuv420p -flags:v +bitexact"
bt709="setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"
tone="sine=f=440:r=48000"

# The picture moves 4 pixels to the left in each frame.
make -f lavfi -i "testsrc2=s=680x180:r=30:d=0.03,loop=-1:1,crop=320:180:4*n:0,$bt709" \
    -f lavfi -i "$tone" -t 3 $h264 -c:a aac landscape.mp4

# Like an iPhone: stored sideways with a rotation, 10-bit HLG.
make -noautorotate -display_rotation -90 \
    -f lavfi -i "testsrc2=s=320x180:r=30:d=2,format=yuv420p10le,setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc" \
    -c:v libx265 -crf 30 -tag:v hvc1 -x265-params log-level=error:info=0 portrait_hlg.mov

# Every fifth frame is missing from the second half, so the frame rate varies.
make -f lavfi -i "testsrc2=s=320x180:r=30:d=4,select='lt(t,2)+mod(n,5)',$bt709" \
    -fps_mode vfr $h264 variable_rate.mp4

# The sound starts at 0 and the picture half a second later.
make -itsoffset 0.5 -f lavfi -i "testsrc2=s=320x180:r=30:d=2,$bt709" \
    -f lavfi -i "$tone:d=2.5" $h264 -c:a aac late_start.mp4

make -f lavfi -i "testsrc2=s=320x180:r=120:d=1,$bt709" $h264 slow_motion.mp4

# Scaling this shape to a round width gives an odd height.
make -f lavfi -i "testsrc2=s=322x136:r=30:d=1,$bt709" $h264 wide.mp4

# A new picture after 3 s, like a cut to another scene.
make -f lavfi -i "testsrc2=s=320x180:r=30:d=3,$bt709" \
    -f lavfi -i "mandelbrot=s=320x180:r=30,trim=duration=3,setpts=PTS-STARTPTS,$bt709" \
    -filter_complex "[0][1]concat=n=2:v=1" $h264 two_scenes.mp4

# 120 beats a minute from 0.25 s, 4 beats a bar. Each bar starts with a low drum and
# changes the bass note. The other beats are clicks.
since="mod(t-0.25,0.5)"
first="lt(mod(t-0.25,2),0.5)"
drum="0.6*exp(-12*$since)*sin(2*PI*60*$since)"
click="0.3*exp(-60*$since)*sin(2*PI*1500*$since)"
bass="0.15*sin(2*PI*if(lt(mod(t-0.25,4),2),110,147)*t)"
make -f lavfi -i "aevalsrc='gte(t,0.25)*(if($first,$drum,$click)+$bass)':s=22050:d=16.25" \
    -c:a flac clicks.flac
