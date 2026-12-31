prefix ?= /usr
data_dir ?= $(prefix)/share
WEBROOT ?= $(DESTDIR)$(data_dir)/allmon3
TSC ?= tsc
NODE ?= node
APP_DIR = js/app
ROOT_FILES = index.html voter.html
STATIC_FILES = $(filter-out css/custom.css,$(wildcard css/*.css)) \
	$(wildcard js/*.js fonts/*.woff2 licenses/*.txt licenses/README.md licenses/SHA256SUMS)

.PHONY: all check install clean
all:
	rm -rf $(APP_DIR)
	$(TSC) --project ../tsconfig.json
	$(NODE) ../frontend/stamp-modules.cjs "$$(command -v "$(TSC)")" $(APP_DIR)

check: all
	sha256sum --check licenses/SHA256SUMS
	find $(APP_DIR) -type f -name '*.js' -exec sh -ec 'for file do "$$0" --input-type=module --check < "$$file"; done' "$(NODE)" {} +

install: all
	set -e; for file in $(STATIC_FILES); do install -D -m 0644 "$$file" "$(WEBROOT)/$$file"; done
	find img plugins $(APP_DIR) -type f ! -path '*/.*' \
		\( -name '*.html' -o -name '*.png' -o -name '*.ico' -o -name '*.svg' -o -name '*.js' \) \
		-exec sh -ec 'dest=$$1; shift; for file do install -D -m 0644 "$$file" "$$dest/$$file"; done' sh "$(WEBROOT)" {} +
	set -e; version=$$(cat $(APP_DIR)/.build-id); \
	for page in $(ROOT_FILES); do \
		sed "s/@@FRONTEND-BUILD@@/$$version/g" "$$page" > "$(WEBROOT)/$$page"; \
		chmod 0644 "$(WEBROOT)/$$page"; \
	done

clean:
	rm -rf $(APP_DIR)
