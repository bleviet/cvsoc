# common/make/buildroot-host.mk — host compiler for the Buildroot projects.
#
# Buildroot 2024.11.1 builds its own tools with the host's gcc, and some of them
# do not compile with gcc 15 or newer. If the default gcc is too new, use the
# newest older one that is installed together with its g++.
#
# Include, then add $(BUILDROOT_HOST) to every call of Buildroot's make.
# To choose the compiler yourself: make buildroot BUILDROOT_HOST="HOSTCC=gcc-12 HOSTCXX=g++-12"

BUILDROOT_HOST ?= $(shell \
  major=$$(gcc -dumpversion 2>/dev/null | cut -d. -f1); \
  if [ "$${major:-0}" -ge 15 ]; then \
    for v in 14 13 12 11; do \
      if command -v gcc-$$v >/dev/null && command -v g++-$$v >/dev/null; then \
        echo "HOSTCC=gcc-$$v HOSTCXX=g++-$$v"; exit; \
      fi; \
    done; \
    echo "gcc $$major is too new for Buildroot 2024.11.1. Install an older one: sudo apt install gcc-13 g++-13" >&2; \
  fi)
