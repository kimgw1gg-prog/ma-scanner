"""네이버페이 증권 시세 소스.

- 종목 목록: m.stock.naver.com/api/stocks/marketValue/{KOSPI|KOSDAQ}
- 일/주/월봉: fchart.stock.naver.com/sise.nhn (OHLCV, 수십 년치)
- 분봉: fchart.stock.naver.com/sise.nhn?timeframe=minute
  -> 1분 '종가 + 누적거래량'만 최근 약 7거래일치 제공.
     여기서 N분봉을 재구성한다. 200선 계산이 가능한 건 대략 15분봉 이하.
"""
from __future__ import annotations

import re
import time

import pandas as pd
import requests

from ..timeframes import Timeframe

FCHART_URL = "https://fchart.stock.naver.com/sise.nhn"
LIST_URL = "https://m.stock.naver.com/api/stocks/marketValue/{market}"
HEADERS = {"User-Agent": "Mozilla/5.0 (ma-scanner)"}
ITEM_RE = re.compile(r'<item data="([^"]+)"')

_session = requests.Session()
_session.headers.update(HEADERS)


def _get(url: str, params: dict | None = None, retries: int = 3) -> requests.Response:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            r = _session.get(url, params=params, timeout=15)
            r.raise_for_status()
            return r
        except requests.RequestException as e:  # 일시 오류 재시도
            last = e
            time.sleep(0.5 * (2**attempt))
    raise RuntimeError(f"네이버 요청 실패: {url} ({last})")


def list_symbols(markets=("KOSPI", "KOSDAQ"), include_etf: bool = False) -> pd.DataFrame:
    """시가총액 순 종목 목록. columns: code, name, market, type"""
    rows = []
    for market in markets:
        page = 1
        while True:
            data = _get(
                LIST_URL.format(market=market), {"page": page, "pageSize": 100}
            ).json()
            stocks = data.get("stocks") or []
            if not stocks:
                break
            for s in stocks:
                t = s.get("stockEndType", "stock")
                if t != "stock" and not include_etf:
                    continue
                rows.append(
                    {
                        "code": s["itemCode"],
                        "name": s["stockName"],
                        "market": market,
                        "type": t,
                    }
                )
            page += 1
    return pd.DataFrame(rows, columns=["code", "name", "market", "type"])


def _fchart(code: str, timeframe: str, count: int) -> list[list[str]]:
    r = _get(
        FCHART_URL,
        {"symbol": code, "timeframe": timeframe, "count": count, "requestType": 0},
    )
    text = r.content.decode("euc-kr", errors="replace")
    return [m.split("|") for m in ITEM_RE.findall(text)]


def _num(x: str) -> float:
    return float("nan") if x in ("null", "") else float(x)


def fetch_ohlcv(code: str, tf: Timeframe, bars: int = 400) -> pd.DataFrame:
    """index=시간, columns=open high low close volume"""
    if tf.is_intraday:
        return _fetch_intraday(code, tf.minutes)  # type: ignore[arg-type]

    naver_tf = {"1d": "day", "1w": "week", "1M": "month"}[tf.key]
    items = _fchart(code, naver_tf, bars)
    if not items:
        return _empty()
    df = pd.DataFrame(items, columns=["t", "open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df.pop("t"), format="%Y%m%d")
    df = df.apply(lambda col: col.map(_num))
    return df


def _fetch_intraday(code: str, minutes: int) -> pd.DataFrame:
    items = _fchart(code, "minute", 20000)
    if not items:
        return _empty()
    df = pd.DataFrame(items, columns=["t", "o", "h", "l", "close", "cumvol"])
    df.index = pd.to_datetime(df.pop("t"), format="%Y%m%d%H%M")
    df["close"] = df["close"].map(_num)
    df["cumvol"] = df["cumvol"].map(_num)
    # 누적거래량 -> 분당 거래량 (일자별로 차분)
    day = df.index.normalize()
    df["volume"] = df.groupby(day)["cumvol"].diff().fillna(df["cumvol"]).clip(lower=0)
    df = df.dropna(subset=["close"])

    one = pd.DataFrame(
        {
            "open": df["close"],
            "high": df["close"],
            "low": df["close"],
            "close": df["close"],
            "volume": df["volume"],
        }
    )
    if minutes == 1:
        return one
    # 장 시작(09:00) 기준으로 N분 구간 정렬
    res = one.resample(
        f"{minutes}min", origin="start_day", offset=pd.Timedelta(hours=9),
        label="left", closed="left",
    ).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return res.dropna(subset=["close"])


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
