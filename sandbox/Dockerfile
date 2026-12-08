# codzo sandbox: go-judge (https://github.com/criyle/go-judge, MIT) + the language toolchains.
#
# go-judge runs every compile/run step in a fresh Linux container (namespaces, cgroups,
# seccomp, no network) and caches compiled artifacts so a submission is compiled once and
# executed once per test case.
ARG GOJUDGE_VERSION=v1.13.3

FROM criyle/go-judge:${GOJUDGE_VERSION} AS gojudge

FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive
# The JDK's postinst expects man directories that the slim image strips.
RUN mkdir -p /usr/share/man/man1 \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
        gcc g++ libc6-dev \
        openjdk-21-jdk-headless \
        python3 \
 && rm -rf /var/lib/apt/lists/*

# Precompile <bits/stdc++.h> with exactly the flags used for C++ submissions
# (keep in sync with codzo/languages.py). If the flags ever drift apart GCC silently
# falls back to the plain header, so this is purely a compile-time speed-up.
RUN set -eux; \
    hdr="$(find /usr/include -path '*/bits/stdc++.h' | head -n1)"; \
    g++ -O2 -std=gnu++20 -pipe -DONLINE_JUDGE -Werror=return-type -x c++-header "$hdr" -o "$hdr.gch"

COPY --from=gojudge /opt/go-judge /opt/go-judge
COPY mount.yaml /opt/mount.yaml
COPY entrypoint.sh /opt/entrypoint.sh
# tolerate a Windows checkout with CRLF line endings
RUN sed -i 's/\r$//' /opt/entrypoint.sh && chmod +x /opt/entrypoint.sh

WORKDIR /opt
EXPOSE 5050
ENTRYPOINT ["/opt/entrypoint.sh", "-mount-conf=/opt/mount.yaml", "-http-addr=:5050"]
