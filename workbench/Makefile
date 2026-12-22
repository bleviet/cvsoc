# The workbench: the documentation with a Run button at each command step.
#
#   make -C workbench              build the site if needed, start, open the browser
#   make -C workbench PORT=9000    use another port
#   make -C workbench test         runner tests and step checks (no board, no Quartus)

PORT ?= 8420
NODE_IMAGE ?= node:22-slim

ROOT := $(realpath $(CURDIR)/..)

# Rebuild the site when a page, a step file or the site itself changes.
SITE_SRC := $(shell find $(ROOT)/docs $(ROOT)/docs-site $(CURDIR)/steps $(wildcard $(ROOT)/[0-9]*/doc) \
              \( -name node_modules -o -name dist -o -name .astro -o -path '$(ROOT)/docs-site/src/content/docs' \) -prune \
              -o -type f -print)

# Node.js 22.12 or newer from the host, otherwise from Docker.
NODE_OK := $(shell node -e 'const [a,b]=process.versions.node.split(".").map(Number);console.log(a>22||(a==22&&b>=12)?1:0)' 2>/dev/null)
ifeq ($(NODE_OK),1)
  NODE_RUN = cd $(ROOT)/docs-site && $(1)
else
  NODE_RUN = docker run --rm --user $$(id -u):$$(id -g) -e HOME=/tmp \
             -e WORKBENCH -v $(ROOT):$(ROOT) -w $(ROOT)/docs-site $(NODE_IMAGE) sh -c '$(1)'
endif

# Only Docker's newer builder has this option.
BUILD_PROGRESS := $(shell docker buildx version >/dev/null 2>&1 && echo --progress=plain)

# The name the Makefiles of the projects use
QUARTUS_IMAGE ?= cvsoc/quartus:23.1

.PHONY: run site quartus-image tools-image test clean

run: site
	@python3 server.py --port $(PORT) --open

site: .site/index.html

.site/index.html: $(SITE_SRC)
	@echo "Building the documentation site (only when it changed)..."
	@export WORKBENCH=1; $(call NODE_RUN,(npm ls --depth=0 >/dev/null 2>&1 || npm ci --no-audit --no-fund) && npm run build)
	@touch $@

# raetro/quartus:23.1 was removed from Docker Hub. If it is neither there nor on
# this computer, use the last version that is: Quartus 21.1 has the same Nios II
# tools and builds all projects of the tutorials.
quartus-image:
	@base=raetro/quartus:23.1; \
	if ! docker image inspect $$base >/dev/null 2>&1 && ! docker manifest inspect $$base >/dev/null 2>&1 \
	   && docker manifest inspect raetro/quartus:21.1 >/dev/null 2>&1; then \
	  base=raetro/quartus:21.1; \
	  echo "raetro/quartus:23.1 is no longer on Docker Hub. Using $$base instead."; \
	fi; \
	set -x; docker build $(BUILD_PROGRESS) --build-arg BASE_IMAGE=$$base -t $(QUARTUS_IMAGE) $(ROOT)/common/docker/

tools-image:
	docker build $(BUILD_PROGRESS) -t cvsoc/tools:1.0 -f $(ROOT)/common/docker/Dockerfile.tools $(ROOT)/common/docker/

test:
	python3 -m unittest -v test_server
	python3 check_steps.py

# Keeps .state (progress and logs).
clean:
	rm -rf .site
