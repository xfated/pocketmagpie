# The first ffmpeg-full that reads an iPhone HEIC whole is 8.1, which Ubuntu 24.04 doesn't
# have, so the tools come from Homebrew, as on a Mac.
FROM ghcr.io/homebrew/brew:7.0.22@sha256:6fb5080f2b2c3f335b32713c93db6a0824de6664f9145ef14350c34e61671920

# The headless Chrome that draws text is downloaded without the system libraries it loads.
USER root
RUN apt-get update -q \
    && apt-get install -qy --no-install-recommends \
        libasound2t64 libatk-bridge2.0-0t64 libatk1.0-0t64 libcairo2 libcups2t64 libdrm2 \
        libgbm1 libnss3 libpango-1.0-0 libxcomposite1 libxdamage1 libxfixes3 \
        libxkbcommon0 libxrandr2 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o linuxbrew /pocketmagpie /clips
USER linuxbrew

ENV HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1
WORKDIR /pocketmagpie
COPY --chown=linuxbrew Brewfile .
RUN brew install just && brew bundle install --file=Brewfile && rm -rf "$(brew --cache)"

COPY --chown=linuxbrew . .
RUN just setup && uv run --no-sync pmag models fetch voice && uv cache clean

ENV PATH="/pocketmagpie/.venv/bin:${PATH}"
WORKDIR /clips
CMD ["bash"]
