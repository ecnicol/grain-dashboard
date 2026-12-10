#!/usr/bin/env bash
# Start the Grain Dashboard on Mac/Linux:  ./run_app.sh
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "First run: setting things up, this takes a minute..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi
[ -f secrets.yaml ] || cp secrets.example.yaml secrets.yaml
.venv/bin/streamlit run Home.py
