#
# Build variables
#
SRCNAME = Allmon3
PKGNAME = allmon3
RELVER = 1.99.1
DEBVER = 1
PKGNAME = allmon3
RELPLAT ?= deb$(shell lsb_release -rs 2> /dev/null)

BUILDABLES = \
	doc \
	src \
	web

instconf ?= yes

ifeq ($(instconf),yes)
BUILDABLES += conf
endif

ifdef ${DESTDIR}
DESTDIR=${DESTDIR}
endif

ROOT_FILES = LICENSE README.md SECURITY.md
ROOT_INSTALLABLES = $(patsubst %, $(DESTDIR)$(docdir)/%, $(CONF_FILES))

.PHONY: default frontend test install clean verset deb docker-deb debprep debclean
default: frontend

frontend:
	$(MAKE) -C web all

test:
	$(MAKE) -C web check
	PYTHONPATH=src python3 -B -m unittest discover -s tests

install: $(ROOT_INSTALLABLES)
	@echo DESTDIR=$(DESTDIR)
	set -e; for dir in $(BUILDABLES); do $(MAKE) -C "$$dir" install; done

clean:
	$(MAKE) -C web clean

$(DESTDIR)$(docdir)/%: %
	install -D -m 0644  $< $@

verset:
	perl -pi -e 's/\@\@HEAD-DEVELOP\@\@/$(RELVER)/g' `grep -rl --exclude-dir=app @@HEAD-DEVELOP@@ src/ web/ frontend/` /dev/null
	perl -pi -e 's/\@\@COPYDATE\@\@/2023-$(shell date +%Y)/g' `grep -rl --exclude-dir=app @@COPYDATE@@ src/ web/ frontend/`

deb:	debprep
#	$(MAKE) verset
	debchange --distribution stable --package $(PKGNAME) \
		--newversion $(EPOCHVER)$(RELVER)-$(DEBVER).$(RELPLAT) \
		"Autobuild of $(EPOCHVER)$(RELVER)-$(DEBVER) for $(RELPLAT)"
	dpkg-buildpackage -b --no-sign
	git checkout debian/changelog

docker-deb:	debprep
	debchange --distribution unstable --package $(PKGNAME) \
		--newversion $(RELVER)-$(DEBVER).$(RELPLAT) \
		"Autobuild of $(RELVER)-$(DEBVER) for $(RELPLAT)"
	dpkg-buildpackage $(DPKG_BUILTOPTS)

debchange:
	debchange -v $(RELVER)-$(DEBVER)
	debchange -r


debprep:	debclean
	-find . -type d -name __pycache__ -exec rm -rf {} \;
	(cd .. && \
		rm -f $(PKGNAME)-$(RELVER) && \
		rm -f $(PKGNAME)-$(RELVER).tar.gz && \
		rm -f $(PKGNAME)_$(RELVER).orig.tar.gz && \
		ln -s $(SRCNAME) $(PKGNAME)-$(RELVER) && \
		tar --exclude=".git" -h -zvcf $(PKGNAME)-$(RELVER).tar.gz $(PKGNAME)-$(RELVER) && \
		ln -s $(PKGNAME)-$(RELVER).tar.gz $(PKGNAME)_$(RELVER).orig.tar.gz )


debclean: clean
	rm -f ../$(PKGNAME)_$(RELVER)*
	rm -f ../$(PKGNAME)-$(RELVER)*
	rm -rf debian/$(PKGNAME)
	rm -f debian/files
	rm -rf debian/.debhelper/
	rm -f debian/debhelper-build-stamp
	rm -f debian/*.substvars
	rm -rf debian/$(SRCNAME)/ debian/.debhelper/
	rm -f debian/debhelper-build-stamp debian/files debian/$(SRCNAME).substvars
	rm -f debian/*.debhelper
