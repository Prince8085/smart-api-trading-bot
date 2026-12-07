"""Single source of 'now' so the simulator can run a fast market replay."""
from datetime import datetime

_provider = None


def set_provider(fn):
    global _provider
    _provider = fn


def now():
    return _provider() if _provider else datetime.now()
