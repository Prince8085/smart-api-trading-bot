"""
Start the trading bot dashboard:   python run.py
Then open http://127.0.0.1:5000

.env options:
  DATA_MODE=sim      -> practice on the built-in market simulator (no Angel One needed)
  SIM_SPEED=20       -> simulator clock speed (20x = full day in ~19 minutes)
  HOST / PORT        -> default 127.0.0.1:5000 (localhost only — dashboard can place orders, never expose it)
"""
import os

from app.server import create_app

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 5000))
    print(f"\n  Dashboard → http://{host}:{port}\n")
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
