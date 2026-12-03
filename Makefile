.PHONY: install run clean

VENV := .venv

install: $(VENV)/bin/streamlit

$(VENV)/bin/streamlit: requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements.txt
	@touch $@

run: install
	$(VENV)/bin/streamlit run app.py

clean:
	rm -rf $(VENV)
