PREFIX ?= /usr/local
PYTHON ?= python3

.PHONY: install install-fallback uninstall gui cli test dist clean

install:
	./install.sh

install-fallback:
	./install.sh --fallback --prefix $(PREFIX)

uninstall:
	./uninstall.sh

gui:
	$(PYTHON) -m usbipmgr gui

cli:
	$(PYTHON) -m usbipmgr --help

test:
	$(PYTHON) -m unittest discover -s tests -v

dist:
	$(PYTHON) -m build --wheel --sdist

clean:
	rm -rf build dist *.egg-info
