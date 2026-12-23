brew "ffmpeg-full"
# Skipped if it is there, since `brew bundle` would unlink one that the person has linked.
brew "node@24" unless File.exist?("#{HOMEBREW_PREFIX}/opt/node@24/bin/node")
brew "whisper.cpp"
# Watches clips where there is no Mac to run MLX.
brew "llama.cpp" if OS.linux?
brew "exiftool" unless which("exiftool", ORIGINAL_PATHS)
brew "tmux" unless which("tmux", ORIGINAL_PATHS)
brew "uv" unless which("uv", ORIGINAL_PATHS)
brew "lsof" if OS.linux? && !which("lsof", ORIGINAL_PATHS)
# Shows the app. Skipped if Chrome is there but was not installed by Homebrew.
cask "google-chrome" if OS.mac? && !File.exist?("/Applications/Google Chrome.app")
