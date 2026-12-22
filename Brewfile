# Installed by `just setup`. The README says what each one is for.
brew "ffmpeg-full"
# Skipped if it is there, since `brew bundle` would unlink one that the person has linked.
brew "node@24" unless File.exist?("/opt/homebrew/opt/node@24/bin/node")
brew "whisper.cpp"
brew "exiftool" unless which("exiftool", ORIGINAL_PATHS)
brew "tmux" unless which("tmux", ORIGINAL_PATHS)
brew "uv" unless which("uv", ORIGINAL_PATHS)
# Shows the app. Skipped if Chrome is there but was not installed by Homebrew.
cask "google-chrome" unless File.exist?("/Applications/Google Chrome.app")
