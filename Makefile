SHELL := /bin/bash
.PHONY: check
check:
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
