PY = .isolated/bin/python
SRC = .source/bin/python
.PHONY: setup setup-source check test demo app probe
setup:
	python3 -m venv .isolated
	$(PY) -m pip install -i https://pypi.org/simple -r requirements.lock.txt
setup-source:
	python3 -m venv .source
	$(SRC) -m pip install -i https://pypi.org/simple -r source.lock.txt
check:
	$(PY) -m pip check
	$(SRC) -m pip check
test:
	$(PY) -m pytest -q
demo:
	$(PY) -m finance_lab.core
app:
	$(PY) -m streamlit run app.py --server.address 127.0.0.1 --server.port 8513
probe:
	$(SRC) scripts/probe.py 20231231 20221231 20241231
