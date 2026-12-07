"""
Start the trading bot dashboard:   python run.py
Then open http://127.0.0.1:5000

.env options:
  DATA_MODE=sim      -> practice on the built-in market simulator (no Angel One needed)
  SIM_SPEED=20       -> simulator clock speed (20x = full day in ~19 minutes)
  HOST / PORT        -> default 127.0.0.1:5000 (this computer only)
  Phone access       -> HOST=0.0.0.0 AND DASHBOARD_PASSWORD=<6+ characters>, then open
                        http://<computer's Wi-Fi IP>:5000 on the phone (same Wi-Fi only).
                        Never port-forward this to the internet: the dashboard can place orders.
"""
import os
import socket

from app.security import password
from app.server import create_app

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 5000))
    if host not in ("127.0.0.1", "localhost", "::1") and not password():
        print("\n  Phone access needs DASHBOARD_PASSWORD (6+ characters) in .env - staying on this computer only.")
        host = "127.0.0.1"
    print(f"\n  Dashboard → http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}")
    if host == "0.0.0.0":
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))  # sends nothing; only picks the Wi-Fi interface
            print(f"  On your phone (same Wi-Fi) → http://{s.getsockname()[0]}:{port}")
        except OSError:
            print("  Could not detect the Wi-Fi IP - check it with: ipconfig")
        finally:
            s.close()
    print()
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
