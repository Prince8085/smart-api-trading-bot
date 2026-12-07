# Backward-compatible entry point. Prefer: python run.py
from run import app  # noqa: F401

if __name__ == "__main__":
    import runpy
    runpy.run_module("run", run_name="__main__")
