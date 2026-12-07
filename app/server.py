"""
Builds the Flask app and all bot components.

DATA_MODE (.env):
  live  -> Angel One SmartAPI (default when credentials exist)
  sim   -> built-in market simulator (test strategy 24x7, nights/weekends)
PAPER_TRADING=true keeps all orders virtual even with live data (default).
"""
import logging
import os

from dotenv import load_dotenv
from flask import Flask

load_dotenv()

logger = logging.getLogger(__name__)


def build_components():
    from app.config import Settings
    from app.strategy.engine import StrategyEngine
    from app.utils.option_chain_analyzer import OptionChainAnalyzer
    from app.utils.fo_engine import FOEngine
    from app.utils.position_manager import PositionManager
    from app.bot import TradingBot

    settings = Settings()
    if os.getenv("MAX_CAPITAL") and not os.path.exists(settings.path):
        settings.update({"capital": float(os.getenv("MAX_CAPITAL"))})

    mode = (os.getenv("DATA_MODE") or "").lower()
    api = None
    if mode != "sim":
        from app.api.smart_api_wrapper import SmartAPIWrapper
        api = SmartAPIWrapper(
            api_key=os.getenv("API_KEY"), secret_key=os.getenv("SECRET_KEY"), client_code=os.getenv("CLIENT_CODE"),
            password=os.getenv("PIN") or os.getenv("PASSWORD"), totp_secret=os.getenv("TOTP_SECRET"), totp=os.getenv("TOTP"),
        )
        if not api.configured() and mode != "live":
            logger.warning("No Angel One credentials → starting SIMULATION market")
            api = None
    if api is None:
        from app.api.sim_market import SimMarket
        api = SimMarket()

    engine = StrategyEngine(settings)
    oc = OptionChainAnalyzer(api)
    fo = FOEngine(api, settings, engine)
    paper = os.getenv("PAPER_TRADING", "true").lower() != "false"
    pm = PositionManager(api, settings, paper_trading=True)  # ALWAYS start in paper; live is switched on from the UI
    if not paper:
        pm.event("warn", "PAPER_TRADING=false in .env — bot still starts in PAPER. Switch to LIVE from the dashboard.")
    llm = None
    if os.getenv("GROQ_API_KEY"):
        try:
            from app.models.deepseek_model import DeepSeekModel
            llm = DeepSeekModel(api_key=os.getenv("GROQ_API_KEY"))
        except Exception as e:
            logger.warning(f"LLM disabled: {e}")
    bot = TradingBot(api, settings, engine, oc, fo, pm, llm)
    return dict(settings=settings, api=api, engine=engine, oc=oc, fo=fo, pm=pm, bot=bot)


def create_app():
    os.makedirs("logs", exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler("logs/bot.log", encoding="utf-8"), logging.StreamHandler()],
    )
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = Flask(__name__, template_folder=os.path.join(root, "templates"), static_folder=os.path.join(root, "static"))
    app.config["C"] = build_components()
    from app.api.routes import register
    from app.security import protect
    protect(app)
    register(app)
    app.config["C"]["bot"].start_agents()
    return app
