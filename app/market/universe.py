"""
Instrument universe built from the Angel One scrip master (~1.6 lakh rows).

Gives the rest of the bot ONE way to resolve any tradable thing:
  * indices      NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, NIFTYNXT50, SENSEX, BANKEX ... (+ India VIX)
  * stocks       every NSE -EQ stock (2,800+), with a flag if it has F&O (options)
  * commodities  MCX futures (GOLD, GOLDM, SILVER, CRUDEOIL, NATURALGAS, COPPER ...) and their options
  * currency     CDS futures/options (USDINR ...) — listed for the scanner

For each underlying we know: where its price comes from (exchange + token) and where its
options trade (NFO / BFO / MCX), so the scanner, signal engine and strike selector work
the same way for NIFTY, RELIANCE or GOLDM.
"""
import logging
import threading
from datetime import datetime

import pandas as pd

logger = logging.getLogger(__name__)

# index name -> (price exchange, price token, options exchange)
INDEX_MAP = {
    "NIFTY": ("NSE", "99926000", "NFO"),
    "BANKNIFTY": ("NSE", "99926009", "NFO"),
    "FINNIFTY": ("NSE", "99926037", "NFO"),
    "MIDCPNIFTY": ("NSE", "99926074", "NFO"),
    "NIFTYNXT50": ("NSE", "99926013", "NFO"),
    "INDIAVIX": ("NSE", "99926017", None),
    "SENSEX": ("BSE", "99919000", "BFO"),
    "BANKEX": ("BSE", "99919012", "BFO"),
}

# Trading sessions (IST). MCX runs into the night; equity/F&O 09:15–15:30.
SESSIONS = {
    "NSE": ("09:15", "15:30"), "NFO": ("09:15", "15:30"), "BSE": ("09:15", "15:30"), "BFO": ("09:15", "15:30"),
    "CDS": ("09:00", "17:00"), "MCX": ("09:00", "23:30"),
}


def _num(s, div=100.0):
    return pd.to_numeric(s, errors="coerce") / div


class Universe:
    def __init__(self, api):
        self.api = api
        self._lock = threading.RLock()
        self._built_for = None
        self.instruments = pd.DataFrame()   # every row, normalised
        self.underlyings = pd.DataFrame()   # one row per tradable underlying (what users pick)
        self.options = pd.DataFrame()       # every option contract (index, stock, commodity)
        self.futures = pd.DataFrame()

    # ------------------------------------------------------------------
    def ensure(self):
        sm = self.api.get_scrip_master() if hasattr(self.api, "get_scrip_master") else pd.DataFrame()
        if sm is None or sm.empty:
            return False
        with self._lock:
            if self._built_for is sm:
                return True
            self._build(sm)
            self._built_for = sm
        return True

    def _build(self, sm):
        df = sm.copy(deep=False)  # new columns only; no second copy of the data
        df["strike_num"] = _num(df["strike"])
        df["tick"] = _num(df["tick_size"]).where(lambda s: s > 0, 0.05)
        df["lotsize"] = pd.to_numeric(df["lotsize"], errors="coerce").fillna(1).astype(int)
        df["expiry_dt"] = pd.to_datetime(df["expiry"], format="%d%b%Y", errors="coerce")
        today = pd.Timestamp(datetime.now().date())
        live = df["expiry_dt"].isna() | (df["expiry_dt"] >= today)
        df = df[live]
        self.instruments = df

        opt = df[df["instrumenttype"].isin(["OPTIDX", "OPTSTK", "OPTFUT"])].copy()
        opt["option_type"] = opt["symbol"].str[-2:]
        self.options = opt
        self.futures = df[df["instrumenttype"].isin(["FUTIDX", "FUTSTK", "FUTCOM", "FUTCUR"])].copy()

        rows = []
        # indices
        for name, (ex, tok, oex) in INDEX_MAP.items():
            rows.append(dict(name=name, kind="index", exchange=ex, token=tok, symbol=name, options_exchange=oex,
                             lot=self._opt_lot(name, oex), has_options=oex is not None and self._has_opts(name, oex)))
        # stocks
        eq = df[(df["exch_seg"] == "NSE") & (df["symbol"].str.endswith("-EQ"))]
        fo_names = set(opt[(opt["exch_seg"] == "NFO") & (opt["instrumenttype"] == "OPTSTK")]["name"])
        fo_lot = opt[(opt["exch_seg"] == "NFO") & (opt["instrumenttype"] == "OPTSTK")].groupby("name")["lotsize"].agg(
            lambda s: int(s.mode().iloc[0]))
        for r in eq.itertuples():
            has = r.name in fo_names
            rows.append(dict(name=r.name, kind="stock", exchange="NSE", token=str(r.token), symbol=r.symbol,
                             options_exchange="NFO" if has else None, lot=int(fo_lot.get(r.name, 1)) if has else 1,
                             has_options=has))
        # commodities: nearest live future is the "price" of the commodity
        com = self.futures[(self.futures["exch_seg"] == "MCX")].sort_values("expiry_dt")
        mcx_opt_names = set(opt[opt["exch_seg"] == "MCX"]["name"])
        for name, g in com.groupby("name"):
            r = g.iloc[0]
            rows.append(dict(name=name, kind="commodity", exchange="MCX", token=str(r.token), symbol=r.symbol,
                             options_exchange="MCX" if name in mcx_opt_names else None, lot=int(r.lotsize),
                             has_options=name in mcx_opt_names, expiry=r.expiry))
        # currency futures (nearest)
        cur = self.futures[(self.futures["exch_seg"] == "CDS") & (self.futures["instrumenttype"] == "FUTCUR")].sort_values("expiry_dt")
        for name, g in cur.groupby("name"):
            r = g.iloc[0]
            rows.append(dict(name=name, kind="currency", exchange="CDS", token=str(r.token), symbol=r.symbol,
                             options_exchange=None, lot=int(r.lotsize), has_options=False, expiry=r.expiry))
        u = pd.DataFrame(rows).drop_duplicates(subset=["name", "kind"])
        self.underlyings = u
        logger.info(f"Universe: {len(u)} underlyings ({(u.kind == 'stock').sum()} stocks, "
                    f"{int(u[u.kind == 'stock'].has_options.sum())} with options, {(u.kind == 'commodity').sum()} commodities), "
                    f"{len(opt):,} option contracts")

    def _has_opts(self, name, oex):
        o = self.instruments
        return bool(((o["name"] == name) & (o["exch_seg"] == oex) & (o["instrumenttype"].str.startswith("OPT"))).any())

    def _opt_lot(self, name, oex):
        if not oex:
            return 1
        o = self.instruments
        m = o[(o["name"] == name) & (o["exch_seg"] == oex) & (o["instrumenttype"].str.startswith("OPT"))]
        return int(m["lotsize"].mode().iloc[0]) if not m.empty else 1

    # ------------------------------------------------------------------ lookups
    def resolve(self, name):
        """name -> dict(name, kind, exchange, token, symbol, options_exchange, lot, has_options) or None."""
        name = str(name).upper().strip()
        if ":" in name:  # allow "MCX:GOLDM" style
            name = name.split(":", 1)[1]
        if name in INDEX_MAP and self.underlyings.empty:
            ex, tok, oex = INDEX_MAP[name]
            return dict(name=name, kind="index", exchange=ex, token=tok, symbol=name, options_exchange=oex, lot=None,
                        has_options=oex is not None)
        if not self.ensure():
            return None
        u = self.underlyings
        m = u[u["name"] == name]
        if m.empty:
            m = u[u["symbol"].str.upper() == name]
        if m.empty:
            return None
        order = {"index": 0, "commodity": 1, "stock": 2, "currency": 3}
        r = m.assign(o=m["kind"].map(order)).sort_values("o").iloc[0]
        return {k: (None if (isinstance(v, float) and v != v) else v) for k, v in r.drop(labels=["o"]).to_dict().items()}

    def search(self, q, kind=None, only_options=False, limit=50):
        if not self.ensure():
            return []
        u = self.underlyings
        if kind and kind != "all":
            u = u[u["kind"] == kind]
        if only_options:
            u = u[u["has_options"]]
        if q:
            q = str(q).upper()
            u = u[u["name"].str.contains(q, regex=False) | u["symbol"].str.upper().str.contains(q, regex=False)]
            u = u.assign(_r=(u["name"] != q).astype(int)).sort_values(["_r", "name"]).drop(columns="_r")
        return u.head(limit).fillna("").to_dict("records")

    def stats(self):
        if not self.ensure():
            return {}
        u, o, i = self.underlyings, self.options, self.instruments
        return dict(
            total_rows=int(len(i)), underlyings=int(len(u)),
            indices=int((u.kind == "index").sum()), stocks=int((u.kind == "stock").sum()),
            stocks_with_options=int(u[u.kind == "stock"].has_options.sum()),
            commodities=int((u.kind == "commodity").sum()),
            commodities_with_options=int(u[u.kind == "commodity"].has_options.sum()),
            currencies=int((u.kind == "currency").sum()), option_contracts=int(len(o)),
            by_segment=i.groupby("exch_seg").size().astype(int).to_dict(),
        )

    def fo_stocks(self):
        if not self.ensure():
            return []
        u = self.underlyings
        return u[(u.kind == "stock") & u.has_options].to_dict("records")

    def commodities(self):
        if not self.ensure():
            return []
        u = self.underlyings
        return u[u.kind == "commodity"].to_dict("records")

    # ------------------------------------------------------------------ options
    def expiries(self, name, oex):
        o = self.options
        if o.empty:
            return []
        m = o[(o["name"] == name) & (o["exch_seg"] == oex)]
        return sorted(m["expiry_dt"].dropna().unique())

    def chain(self, name, oex, expiry=None, center=None, n=10):
        """Contracts around `center` for the nearest (or given) expiry."""
        self.ensure()
        o = self.options
        if o.empty or not oex:
            return []
        m = o[(o["name"] == name) & (o["exch_seg"] == oex)]
        if m.empty:
            return []
        if expiry is None:
            expiry = m["expiry_dt"].min()
        m = m[m["expiry_dt"] == pd.Timestamp(expiry)]
        strikes = sorted(m["strike_num"].unique())
        if center is not None and strikes:
            j = min(range(len(strikes)), key=lambda k: abs(strikes[k] - center))
            keep = set(strikes[max(0, j - n): j + n + 1])
            m = m[m["strike_num"].isin(keep)]
        return [dict(token=str(r.token), tradingsymbol=r.symbol, strike=float(r.strike_num), option_type=r.option_type,
                     lotsize=int(r.lotsize), expiry=r.expiry, expiry_dt=r.expiry_dt, tick_size=float(r.tick) or 0.05,
                     exchange=oex) for r in m.itertuples()]

    def strike_step(self, name, oex, expiry=None):
        ch = self.chain(name, oex, expiry)
        ks = sorted({c["strike"] for c in ch})
        if len(ks) < 2:
            return None
        diffs = pd.Series(ks).diff().dropna()
        return float(diffs.mode().iloc[0])
