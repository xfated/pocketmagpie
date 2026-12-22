# Installed by `just setup`. The README says what each one is for.
brew "ffmpeg-full"
brew "node@24"
brew "whisper.cpp"
brew "exiftool" unless which("exiftool", ORIGINAL_PATHS)
brew "tmux" unless which("tmux", ORIGINAL_PATHS)
brew "uv" unless which("uv", ORIGINAL_PATHS)
# Shows the app. Skipped if Chrome is there but was not installed by Homebrew.
cask "google-chrome" unless File.exist?("/Applications/Google Chrome.app")
