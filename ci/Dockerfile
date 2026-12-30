# Build environments for tools/lantern. They hold the toolchain only: mount the repository, a
# cache directory and, for source builds, a work directory. See docs/BUILDING.md.
#
#   docker build --target repack -t lantern-repack ci     # SDK and JDK, about 1.5 GB
#   docker build --target source -t lantern-source ci     # plus the NDK and host compilers
#
# Behind a TLS intercepting proxy add: --secret id=ca,src=/path/to/ca-bundle.crt
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09 AS repack

# Packages come from a dated snapshot of the Ubuntu archive, so a rebuild gives the same versions.
ARG SNAPSHOT=20261215T000000Z
ARG BUILD_TOOLS=37.0.0
ARG BUILD_TOOLS_ZIP=build-tools_r37_linux.zip
ARG BUILD_TOOLS_SHA256=01af179347cbcd9c208b7f8171f7b21f6dd1d2f85bcd15e88caa51d5d7b86060
ARG PLATFORM=android-37.0
ARG PLATFORM_ZIP=platform-37.0_r02.zip
ARG PLATFORM_SHA256=840b23e827f96e64aea4c89a1194aac3dc5f6bad37edb231c5c795d890330e8d

ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 TZ=UTC ANDROID_HOME=/opt/android-sdk

# The base image has no CA certificates. Packages are signed, so plain HTTP is enough for this
# first step when no CA file is supplied.
RUN --mount=type=secret,id=ca,target=/run/ca.crt,mode=0444 set -eu; \
    rm -f /etc/apt/sources.list.d/*; scheme=http; \
    if [ -s /run/ca.crt ]; then \
      scheme=https; echo 'Acquire::https::CaInfo "/run/ca.crt";' > /etc/apt/apt.conf.d/99ca; \
    fi; \
    for suite in noble noble-updates noble-security; do \
      echo "deb [check-valid-until=no] $scheme://snapshot.ubuntu.com/ubuntu/$SNAPSHOT $suite main universe"; \
    done > /etc/apt/sources.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl git \
      junit4 openjdk-21-jdk-headless python3 python3-pytest unzip; \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99ca

RUN --mount=type=secret,id=ca,target=/run/ca.crt,mode=0444 set -eu; \
    if [ -s /run/ca.crt ]; then export CURL_CA_BUNDLE=/run/ca.crt; fi; \
    get() { \
      curl -fsSL --retry 5 -o /tmp/x.zip "https://dl.google.com/android/repository/$1"; \
      echo "$2  /tmp/x.zip" | sha256sum -c -; mkdir -p "$3" /tmp/x; unzip -q /tmp/x.zip -d /tmp/x; \
      mv /tmp/x/*/* "$3/"; rm -rf /tmp/x /tmp/x.zip; \
    }; \
    get "$BUILD_TOOLS_ZIP" "$BUILD_TOOLS_SHA256" "$ANDROID_HOME/build-tools/$BUILD_TOOLS"; \
    get "$PLATFORM_ZIP" "$PLATFORM_SHA256" "$ANDROID_HOME/platforms/$PLATFORM"

# Mounted directories belong to the host user. Kodi's build asks git for the commit it is built from.
RUN git config --system --add safe.directory '*'

# For android/check.sh.
ENV JUNIT_CP=/usr/share/java/junit4.jar:/usr/share/java/hamcrest-core.jar
ENV LANTERN_CACHE=/cache
VOLUME /cache
WORKDIR /repo
ENTRYPOINT ["/repo/tools/lantern"]

FROM repack AS source

ARG SNAPSHOT=20261215T000000Z
ARG NDK=28.2.13676358
ARG NDK_ZIP=android-ndk-r28c-linux.zip
ARG NDK_SHA256=dfb20d396df28ca02a8c708314b814a4d961dc9074f9a161932746f815aa552f

# What docs/README.Android.md of the tag asks for, plus what tools/depends finds missing.
RUN --mount=type=secret,id=ca,target=/run/ca.crt,mode=0444 set -eu; \
    if [ -s /run/ca.crt ]; then \
      echo 'Acquire::https::CaInfo "/run/ca.crt";' > /etc/apt/apt.conf.d/99ca; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends autoconf automake autopoint bison build-essential \
      ccache clang cmake flex gawk gettext gperf lib32stdc++6 lib32z1 lib32z1-dev \
      libcurl4-openssl-dev libtool m4 nasm ninja-build pkg-config python3-dev swig xz-utils zip \
      zlib1g-dev; \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99ca

RUN --mount=type=secret,id=ca,target=/run/ca.crt,mode=0444 set -eu; \
    if [ -s /run/ca.crt ]; then export CURL_CA_BUNDLE=/run/ca.crt; fi; \
    curl -fsSL --retry 5 -o /tmp/ndk.zip "https://dl.google.com/android/repository/$NDK_ZIP"; \
    echo "$NDK_SHA256  /tmp/ndk.zip" | sha256sum -c -; \
    mkdir -p "$ANDROID_HOME/ndk"; unzip -q /tmp/ndk.zip -d "$ANDROID_HOME/ndk"; \
    mv "$ANDROID_HOME/ndk/android-ndk-r28c" "$ANDROID_HOME/ndk/$NDK"; rm /tmp/ndk.zip

ENV CCACHE_DIR=/cache/ccache
