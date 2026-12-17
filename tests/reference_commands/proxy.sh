ffmpeg -hwaccel auto -i "$clip" -an -vf "
  setpts=PTS-STARTPTS, fps=30,
  zscale=w='if(gt(iw,ih),1280,-2)':h='if(gt(iw,ih),-2,1280)':filter=lanczos,
  zscale=t=linear:npl=203:p=709, format=gbrpf32le,
  tonemap=hable:desat=0,
  zscale=t=709:m=709:r=limited,
  setsar=1, format=yuv420p" \
  -c:v h264_videotoolbox -b:v 6M -g 15 "$out"
