PY ?= $(shell command -v python3 >/dev/null 2>&1 && python3 -c "" >/dev/null 2>&1 && echo python3 || echo python)

.PHONY: setup run mock test eval package

setup:
	$(PY) tasks.py setup
run:
	$(PY) tasks.py run
mock:
	$(PY) tasks.py mock
test:
	$(PY) tasks.py test
eval:
	$(PY) tasks.py eval
package:
	$(PY) tasks.py package $(NAME)
