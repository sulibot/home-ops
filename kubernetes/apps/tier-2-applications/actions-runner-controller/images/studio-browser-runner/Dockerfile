# Keep this base pin and runners/onward/helmrelease.yaml's image pin together.
FROM ghcr.io/home-operations/actions-runner:2.338.2@sha256:2dd7caa094a425c041539447cb0e6ae63cda10b5242773764683b695b8fa5613

USER root
ARG CHROME_VERSION=159.0.8154.112
ARG CHROME_SHA256=41145cd1d7b45a1e6138cb5dd57af3ceadd500693c011638c9befc8be8cede84
RUN set -eu; \
    export DEBIAN_FRONTEND=noninteractive; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    cd /tmp; \
    curl --fail --show-error --location --retry 3 \
      "https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/google-chrome-stable_${CHROME_VERSION}-1_amd64.deb" \
      -o google-chrome.deb; \
    echo "$CHROME_SHA256  google-chrome.deb" | sha256sum -c -; \
    apt-get install -y --no-install-recommends ./google-chrome.deb \
      fonts-liberation fonts-noto-color-emoji; \
    /opt/google/chrome/chrome --version; \
    ldd /opt/google/chrome/chrome > /tmp/chrome-libraries; \
    if grep 'not found' /tmp/chrome-libraries; then \
      echo 'Chrome has unresolved libraries' >&2; exit 1; \
    fi; \
    rm -f /tmp/google-chrome.deb /tmp/chrome-libraries; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

LABEL org.opencontainers.image.source="https://github.com/sulibot/home-ops" \
      org.opencontainers.image.description="Onward browser check runner with Google Chrome Stable and fonts" \
      org.opencontainers.image.base.name="ghcr.io/home-operations/actions-runner:2.338.2@sha256:2dd7caa094a425c041539447cb0e6ae63cda10b5242773764683b695b8fa5613" \
      com.google.chrome.version="${CHROME_VERSION}"

USER runner
