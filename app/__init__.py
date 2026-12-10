"""Advanced SMC Options Trading Bot. Build the server with app.server.create_app()."""
import os
import time

# Market hours and candles are all IST; cloud servers (Render) run on UTC.
if hasattr(time, "tzset"):  # Linux/macOS only; Windows already uses the PC's clock
    os.environ["TZ"] = "Asia/Kolkata"
    time.tzset()
