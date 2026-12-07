import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.utils import clock  # noqa: E402


@pytest.fixture
def market_time():
    """Freeze the bot clock at a Wednesday 10:30 IST (market open)."""
    t = {"now": datetime(2026, 12, 9, 10, 30)}
    clock.set_provider(lambda: t["now"])
    yield t
    clock.set_provider(None)


@pytest.fixture
def settings(tmp_path):
    from app.config.settings import Settings
    return Settings(path=str(tmp_path / "settings.json"))


class FakeAPI:
    """Records every broker call; prices are set by the test."""

    is_simulation = False

    def __init__(self):
        self.ltp = {}
        self.calls = []
        self.orders = {}
        self._n = 0

    def _oid(self, status, price=0.0, qty=0):
        self._n += 1
        oid = f"O{self._n}"
        self.orders[oid] = {"status": status, "avg_price": price, "filled_qty": qty, "text": ""}
        return oid

    def get_ltp(self, symbol, exchange="NSE", token=None, max_age=2.0):
        return self.ltp.get(token or symbol)

    def place_order(self, tradingsymbol, token, side, quantity, exchange="NFO", product="INTRADAY", **kw):
        self.calls.append(("order", side, quantity, exchange))
        px = self.ltp.get(token, 100.0)
        return {"status": "SUCCESS", "order_id": self._oid("complete", px, quantity), "price": px}

    def order_status(self, order_id):
        return dict(self.orders.get(order_id, {"status": "unknown", "avg_price": 0, "filled_qty": 0}))

    def cancel_order(self, order_id, variety="NORMAL"):
        self.calls.append(("cancel", order_id, variety))
        if self.orders.get(order_id, {}).get("status") == "trigger pending":
            self.orders[order_id]["status"] = "cancelled"

    def place_sl_order(self, tradingsymbol, token, quantity, trigger, **kw):
        self.calls.append(("sl", quantity, trigger))
        return {"status": "SUCCESS", "order_id": self._oid("trigger pending"), "trigger": trigger}

    def modify_sl_order(self, order_id, tradingsymbol, token, quantity, trigger, **kw):
        self.calls.append(("modify", order_id, trigger))
        return {"status": "SUCCESS", "trigger": trigger}


@pytest.fixture
def fake_api():
    return FakeAPI()


def make_plan(**over):
    p = dict(valid=True, symbol="NIFTY", direction="BUY_CE", option_type="CE", strike=26000.0,
             tradingsymbol="NIFTY15DEC2626000CE", symbol_token="T1", exchange="NFO", tick_size=0.05,
             lot_size=65, num_lots=1, quantity=65, option_ltp=100.0, premium_sl=80.0, premium_target=180.0,
             delta=0.45, spot_price=25900.0, spot_sl=None, spot_target=None)
    p.update(over)
    return p
