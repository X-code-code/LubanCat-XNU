SHELL := /bin/bash

CAT_ROOT ?= $(HOME)/workspace/LubanCat-XNU
OUT ?= $(CURDIR)/build/check
export CAT_ROOT OUT
export PATH := $(CAT_ROOT)/toolchain/local/usr/lib/llvm-18/bin:$(CAT_ROOT)/toolchain/local/usr/bin:$(CAT_ROOT)/toolchain/local-extra/usr/bin:$(PATH)
export LD_LIBRARY_PATH := $(CAT_ROOT)/toolchain/local/usr/lib/x86_64-linux-gnu:$(CAT_ROOT)/toolchain/local-extra/usr/lib/x86_64-linux-gnu$(if $(LD_LIBRARY_PATH),:$(LD_LIBRARY_PATH))

.PHONY: check
check:
	@mkdir -p "$$OUT"
	@bash scripts/remote/check-resources.sh
	@bash scripts/remote/check-env.sh
	@bash scripts/remote/prepare-tools.sh --check
	@bash scripts/remote/check-vendor.sh
	@bash scripts/remote/fetch-upstream.sh --check
	@for f in scripts/remote/*.sh scripts/board/*.sh; do bash -n "$$f" || exit 1; done
	@python3 -B -m unittest discover -s tests -v
	@python3 -B scripts/remote/check-profile.py
	@python3 -B board/lubancat4/scripts/check-board.py
	@bash scripts/remote/test-storage.sh
	@bash scripts/remote/test-arm64.sh
	@echo 'PASS Catintosh host checks'
