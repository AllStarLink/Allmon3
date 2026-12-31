BINS = \
	allmon3 \
	allmon3-passwd \
	allmon3-revoke \
	allmon3-status-client \
	allmon3-voter-client

#SYSDS = \
#	allmon3.service \

MANS_SRC = $(wildcard *.1.md)

PY_SRC = $(wildcard asl_allmon/*.py asl_allmon/*/*.py)

prefix ?= /usr
exec_prefix ?= $(prefix)
bin_prefix ?= $(exec_prefix)/bin
libexecdir ?= $(exec_prefix)/libexec/allmon3
pylibdir ?= $(exec_prefix)/lib/python3/dist-packages
mandir ?= $(prefix)/share/man
#sysd_service ?= /lib/systemd/system

BINS_EXP = $(patsubst %, $(DESTDIR)$(bin_prefix)/%, $(BINS))
#SYSDS_EXP = $(patsubst %, $(DESTDIR)$(sysd_service)/%, $(SYSDS))
MANS_EXP = $(patsubst %.md, $(DESTDIR)$(mandir)/man1/%, $(MANS_SRC))
PY_EXP = $(patsubst %, $(DESTDIR)$(pylibdir)/%, $(PY_SRC))

showpy:
	echo $(PY_EXP)

install: $(BINS_EXP) $(MANS_EXP) $(PY_EXP) $(DESTDIR)$(libexecdir)/allmon3-pam-helper

$(DESTDIR)$(libexecdir)/allmon3-pam-helper: allmon3-pam-helper
	install -D -m 0755 $< $@

mans:	$(MANS_EXP)

$(DESTDIR)$(bin_prefix)/%:	%
	install -D -m 0755 $< $@

$(DESTDIR)$(sysd_service)/%:	%
	install -D -m 0644 $< $@

$(DESTDIR)$(mandir)/man1/%:	%.md
	mkdir -p $(DESTDIR)$(mandir)/man1
	pandoc $< -s -t man > $@

$(DESTDIR)$(pylibdir)/%:	%
	install -D -m 0644 $< $@
