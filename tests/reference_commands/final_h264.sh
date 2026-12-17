ffmpeg -hwaccel auto -ss "$start" -i "$clip" -frames:v 30 -an -vf "
  setpts=PTS-STARTPTS, fps=30,
  crop=ih*9/16:ih,
  zscale=w=1080:h=1920:filter=lanczos:
    pin=709:tin=709:min=709:rin=limited:p=709:t=709:m=gbr:r=full,
  format=gbrpf32le, lut3d=$conversion_lut,
  split[plain][l]; [l]lut3d=$look_lut[look];
  [look][plain]blend=all_mode=normal:all_opacity=0.6,
  zscale=m=709:r=limited,
  setsar=1, format=yuv420p" \
  -c:v h264_videotoolbox -b:v 16M "$out"
