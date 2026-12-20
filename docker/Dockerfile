# The image agent shell commands run inside. Built once by setup.sh.
#
# Deliberately minimal: just enough to satisfy the example policy's
# allowed_commands (ls, cat, grep, python3) plus a plain shell and
# coreutils. No network tools (curl/wget/nc/ssh) are installed, so even if
# container isolation were ever bypassed, there is nothing here that makes
# reaching the network easier -- the real defense is `--network none`
# (see core/sandbox.py), this is only defense in depth.
FROM ubuntu:24.04

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        coreutils \
        grep \
        findutils \
        python3 \
        bash \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --no-create-home --uid 10001 --shell /usr/sbin/nologin sandboxuser
WORKDIR /workspace
USER sandboxuser
