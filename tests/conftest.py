"""Tests use a throwaway data folder so they never touch real contracts."""
import os
import tempfile

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="grain-test-"))
os.environ.setdefault("GRAIN_PROVIDER", "demo")
