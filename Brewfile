brew "ffmpeg-full"
brew "exiftool" unless which("exiftool", ORIGINAL_PATHS)
brew "uv" unless which("uv", ORIGINAL_PATHS)
# Shows the app. Skipped if Chrome is there but was not installed by Homebrew.
cask "google-chrome" unless File.exist?("/Applications/Google Chrome.app")
