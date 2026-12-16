"""트레이딩뷰 시세 소스.

- 스캐너 API (scanner.tradingview.com/{market}/scan)
  : 종목 목록(한글명, 코스피/코스닥 구분), 그리고 시간대별 SMA50/SMA200 '현재값 + 직전봉값([1])'을 한 번에 받아
    전 종목 골든크로스를 몇 초 만에 걸러낼 수 있다(최근 1봉 기준만 가능).
- 차트 웹소켓 (data.tradingview.com)
  : 임의 시간대 OHLCV 최대 5000봉. 비로그인 시세는 지연(국내 약 20분)될 수 있다.
"""
from __future__ import annotations

import json
import random
import re
import string
import threading
import time

import pandas as pd
import requests

from ..timeframes import Timeframe

SCAN_URL = "https://scanner.tradingview.com/{market}/scan"
WS_URL = "wss://data.tradingview.com/socket.io/websocket"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (ma-scanner)",
    "Origin": "https://www.tradingview.com",
    "Content-Type": "application/json",
}


# ---------------------------------------------------------------- 스캐너 API
def scan(market: str, columns: list[str], filters: list[dict] | None = None,
         page_size: int = 1000) -> pd.DataFrame:
    """스캐너 API 전체 페이지 조회. index=심볼(KRX:005930)"""
    rows, start = [], 0
    while True:
        body = {
            "columns": columns,
            "filter": filters or [],
            "range": [start, start + page_size],
            "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"},
            "options": {"lang": "ko"},  # 한글 종목명
        }
        r = requests.post(SCAN_URL.format(market=market), json=body,
                          headers=HEADERS, timeout=30)
        r.raise_for_status()
        data = r.json()
        chunk = data.get("data") or []
        rows += [[d["s"], *d["d"]] for d in chunk]
        start += page_size
        if not chunk or start >= data.get("totalCount", 0):
            break
    df = pd.DataFrame(rows, columns=["symbol", *columns]).set_index("symbol")
    return df


# 시장 -> 트레이딩뷰 스캐너 국가
MARKETS = {
    "KOSPI": "korea", "KOSDAQ": "korea",
    "NASDAQ": "america", "NYSE": "america", "AMEX": "america",
}
US_EXCHANGES = ["NASDAQ", "NYSE", "AMEX"]


def _filters(country: str, include_etf: bool) -> list[dict]:
    types = ["stock", "fund"] if include_etf else ["stock"]
    f = [{"left": "type", "operation": "in_range", "right": types}]
    if country == "america":  # 장외(OTC) 제외
        f.append({"left": "exchange", "operation": "in_range", "right": US_EXCHANGES})
    return f


def clean_name(name) -> str:
    """'삼성전자보통주' -> '삼성전자', '진도 보통주' -> '진도'"""
    if not isinstance(name, str):
        return ""
    return re.sub(r"\s*보통주$", "", name).strip()


def _kr_market(indexes) -> str | None:
    names = {i.get("proname") for i in (indexes or [])}
    if "KRX:KOSPI" in names:
        return "KOSPI"
    if "KRX:KOSDAQ" in names:
        return "KOSDAQ"
    return None


def list_symbols(country: str = "korea", include_etf: bool = False) -> pd.DataFrame:
    """시가총액 순 종목 목록.
    columns: symbol, code, name, market, currency, value_traded(당일 거래대금), logoid

    국내는 지수 소속으로 KOSPI/KOSDAQ 를 구분한다. 우선주처럼 지수에 없는
    종목은 보통주 코드(끝자리 0)의 시장을 따르고, 그래도 모르면 None.
    미국은 거래소(NASDAQ/NYSE/AMEX)가 곧 시장.
    """
    cols = ["name", "description", "exchange", "currency", "Value.Traded", "logoid"]
    if country == "korea":
        cols.append("indexes")
    df = scan(country, cols, _filters(country, include_etf))
    if country == "korea":
        market = [_kr_market(x) for x in df["indexes"]]
    else:
        market = list(df["exchange"])
    out = pd.DataFrame({
        "symbol": df.index,
        "code": df["name"].values,
        "name": [clean_name(n) for n in df["description"]],
        "market": market,
        "currency": df["currency"].values,
        "value_traded": pd.to_numeric(df["Value.Traded"], errors="coerce").values,
        "logoid": [x if isinstance(x, str) and x else None for x in df["logoid"]],
    })
    if country == "korea":
        known = dict(zip(out["code"], out["market"]))
        out["market"] = [
            m or known.get(c[:-1] + "0") for c, m in zip(out["code"], out["market"])
        ]
    return out


LOGO_URL = "https://s3-symbol-logo.tradingview.com/{}.svg"
_LOGO_ID = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,120}$")


def fetch_logo(logoid: str) -> str | None:
    """회사 로고 SVG 원문. 없거나 이상하면 None."""
    if not logoid or not _LOGO_ID.match(logoid) or ".." in logoid:
        return None
    r = requests.get(LOGO_URL.format(logoid), headers={"User-Agent": HEADERS["User-Agent"]}, timeout=15)
    if r.status_code != 200 or "svg" not in r.headers.get("Content-Type", ""):
        return None
    text = r.text.strip()
    if len(text) > 60_000 or "<svg" not in text[:500]:
        return None
    return text


def screen_cross(country: str, tf: Timeframe, fast: int = 50, slow: int = 200,
                 kind: str = "golden", include_etf: bool = False) -> pd.DataFrame:
    """스캐너 API로 '가장 최근 봉'에서 크로스한 종목을 전 종목 대상으로 조회."""
    sfx = tf.tv_suffix
    f, f1 = f"SMA{fast}{sfx}", f"SMA{fast}[1]{sfx}"
    s, s1 = f"SMA{slow}{sfx}", f"SMA{slow}[1]{sfx}"
    cols = ["name", f"close{sfx}", f, s, f1, s1]
    df = scan(country, cols, _filters(country, include_etf))
    df = df.dropna(subset=[f, s, f1, s1])
    golden = (df[f1] <= df[s1]) & (df[f] > df[s])
    dead = (df[f1] >= df[s1]) & (df[f] < df[s])
    if kind == "golden":
        mask = golden
    elif kind == "dead":
        mask = dead
    else:
        mask = golden | dead
    hit = df[mask]
    return pd.DataFrame(
        {
            "symbol": hit.index,
            "code": hit["name"].values,
            "timeframe": tf.key,
            "signal": ["golden" if g else "dead" for g in golden[mask]],
            "bars_ago": 0,
            "cross_time": pd.NaT,
            "close": hit[f"close{sfx}"].values,
            "price": hit[f"close{sfx}"].values,
            "fast_ma": hit[f].round(2).values,
            "slow_ma": hit[s].round(2).values,
        }
    )


# ---------------------------------------------------------------- 차트 웹소켓
_FRAME_RE = re.compile(r"~m~(\d+)~m~")


def _split_frames(raw: str) -> list[str]:
    """'~m~<len>~m~<payload>' 가 여러 개 붙은 웹소켓 메시지를 분리"""
    out, i = [], 0
    while True:
        m = _FRAME_RE.match(raw, i)
        if not m:
            break
        n = int(m.group(1))
        start = m.end()
        out.append(raw[start:start + n])
        i = start + n
    return out


def _rand(prefix: str) -> str:
    return prefix + "".join(random.choices(string.ascii_lowercase, k=12))


class _WsClient:
    def __init__(self) -> None:
        import websocket  # websocket-client

        self.ws = websocket.create_connection(
            WS_URL, header=[f"Origin: {HEADERS['Origin']}"], timeout=20
        )
        self._send("set_auth_token", ["unauthorized_user_token"])

    def _send(self, m: str, p: list) -> None:
        j = json.dumps({"m": m, "p": p}, separators=(",", ":"))
        self.ws.send(f"~m~{len(j)}~m~{j}")

    def bars(self, symbol: str, interval: str, n: int, session: str = "regular") -> pd.DataFrame:
        cs = _rand("cs_")
        self._send("chart_create_session", [cs, ""])
        sym = json.dumps({"symbol": symbol, "adjustment": "splits", "session": session})
        self._send("resolve_symbol", [cs, "sym_1", "=" + sym])
        self._send("create_series", [cs, "s1", "s1", "sym_1", interval, n])
        rows = []
        deadline = time.time() + 30
        done = False
        # 같은 연결을 재사용하므로 이전 세션의 늦은 메시지가 섞일 수 있다
        # -> 반드시 이번 세션(cs) 메시지만 사용
        while not done:
            if time.time() > deadline:
                raise TimeoutError(f"트레이딩뷰 응답 시간 초과: {symbol}")
            raw = self.ws.recv()
            for payload in _split_frames(raw):
                if payload.startswith("~h~"):  # heartbeat 응답
                    self.ws.send(f"~m~{len(payload)}~m~{payload}")
                    continue
                try:
                    msg = json.loads(payload)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                m, p = msg.get("m"), msg.get("p") or []
                if not p or p[0] != cs:
                    continue
                if m in ("timescale_update", "du"):
                    for bar in (p[1].get("s1") or {}).get("s", []) if len(p) > 1 else []:
                        v = bar.get("v") or []
                        if len(v) >= 5:
                            vol = v[5] if len(v) > 5 else float("nan")
                            rows.append((v[0], v[1], v[2], v[3], v[4], vol))
                elif m == "series_completed":
                    done = True
                elif m in ("symbol_error", "series_error", "critical_error"):
                    self._send("chart_delete_session", [cs])
                    raise RuntimeError(f"트레이딩뷰 오류 {symbol}: {m}")
        self._send("chart_delete_session", [cs])
        if not rows:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
        df = df.drop_duplicates("t", keep="last").sort_values("t")
        idx = pd.to_datetime(df.pop("t"), unit="s", utc=True)
        tz = "Asia/Seoul" if symbol.startswith("KRX:") else "America/New_York"
        df.index = idx.dt.tz_convert(tz).dt.tz_localize(None)  # 거래소 현지 시각
        return df

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


_local = threading.local()


# 미국 분·시간봉 기본 세션. 트레이딩뷰 앱에서 연장거래 + 야간거래(≈ 아이콘)를 켠 차트와 같다.
#   24h      : 야간(20:00~04:00 ET) + 프리 + 정규 + 애프터, 4시간봉이 하루 6개
#   extended : 프리 + 정규 + 애프터 (04:00~20:00 ET)
#   regular  : 정규장 (09:30~16:00 ET)
US_SESSIONS = ("24h", "extended", "regular")
DEFAULT_US_SESSION = "24h"


def session_for(symbol: str, tf: Timeframe, us_extended: bool | str = True) -> str:
    """us_extended: True -> 기본 세션(24h), False -> regular, 문자열이면 그 세션.
    국내(KRX)는 연장 데이터가 없고, 일봉 이상은 정규장 기준."""
    if not (tf.is_intraday and not symbol.startswith("KRX:") and ":" in symbol):
        return "regular"
    if isinstance(us_extended, str):
        return us_extended
    return DEFAULT_US_SESSION if us_extended else "regular"


def fetch_ohlcv(symbol: str, tf: Timeframe, bars: int = 400,
                session: str | None = None, us_extended: bool | str = True) -> pd.DataFrame:
    """session 을 주지 않으면 session_for() 규칙을 따른다."""
    """symbol: 'KRX:005930' 또는 '005930'(KRX로 간주), 'NASDAQ:AAPL' 등."""
    if ":" not in symbol:
        symbol = "KRX:" + symbol
    for attempt in range(3):
        client = getattr(_local, "client", None)
        try:
            if client is None:
                client = _local.client = _WsClient()
            return client.bars(symbol, tf.tv_interval, bars,
                               session or session_for(symbol, tf, us_extended))
        except Exception:
            if client is not None:
                client.close()
            _local.client = None
            if attempt == 2:
                raise
            time.sleep(1 + attempt)
    raise RuntimeError("unreachable")
