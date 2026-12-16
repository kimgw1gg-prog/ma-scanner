"""CLI와 웹 화면이 함께 쓰는 스캔 실행 로직 (데이터: 트레이딩뷰).

args 는 argparse.Namespace 또는 같은 속성을 가진 객체:
source, market, symbols, top, top_value, include_etf, fast, slow,
lookback, kind, confirmed, workers

source
  auto        : 마지막 봉만(lookback=1, 진행 중 봉 포함, 종목 지정 없음)이면 screen, 아니면 chart
  screen      : 스캐너 API로 전 종목을 몇 초 만에 (최근 1봉 크로스만)
  chart       : 종목마다 차트 시세(OHLCV)를 받아 직접 계산 (lookback, --confirmed 지원)
"""
from __future__ import annotations

import pandas as pd

from .scanner import RESULT_COLUMNS, scan_symbols, sort_results
from .sources import tradingview


def _country_lists(countries, include_etf: bool) -> dict[str, pd.DataFrame]:
    return {c: tradingview.list_symbols(c, include_etf=include_etf) for c in countries}


def _resolve_symbols(raw: list[str], include_etf: bool = True) -> pd.DataFrame:
    """'005930' -> KRX:005930, 'AAPL' -> NASDAQ:AAPL (미국 목록에서 거래소 확인)"""
    need = {"korea" if s.isdigit() or s[:1].isdigit() else "america"
            for s in raw if ":" not in s}
    need |= {"korea" if s.startswith("KRX:") else "america" for s in raw if ":" in s}
    lists = {}
    for c in need:
        try:
            lists[c] = tradingview.list_symbols(c, include_etf=include_etf)
        except Exception:
            lists[c] = pd.DataFrame(columns=["symbol", "code", "name", "market",
                                             "currency", "value_traded"])
    rows = []
    for s in raw:
        s = s.strip().upper()
        if ":" in s:
            sym = s
        elif s[:1].isdigit():
            sym = f"KRX:{s}"
        else:
            us = lists.get("america")
            hit = us[us["code"] == s]["symbol"] if us is not None else []
            sym = hit.iloc[0] if len(hit) else f"NASDAQ:{s}"
        country = "korea" if sym.startswith("KRX:") else "america"
        lst = lists.get(country)
        info = lst[lst["symbol"] == sym] if lst is not None else pd.DataFrame()
        if len(info):
            rows.append(info.iloc[0].to_dict())
        else:
            rows.append({"symbol": sym, "code": sym.split(":")[-1], "name": "",
                         "market": sym.split(":")[0] if country == "america" else None,
                         "currency": "KRW" if country == "korea" else "USD",
                         "value_traded": None})
    return pd.DataFrame(rows)


def build_universe(args) -> pd.DataFrame:
    """columns: symbol, code, name, market, currency, value_traded

    - --market 으로 고른 시장만
    - --top N        : 시장별 시가총액 상위 N개
    - --top-value N  : 나라별(한국/미국) 당일 거래대금 상위 N개 (고른 시장 안에서 순위)
    """
    if args.symbols:
        return _resolve_symbols(args.symbols)
    countries = sorted({tradingview.MARKETS[m] for m in args.market})
    frames = []
    for country, uni in _country_lists(countries, args.include_etf).items():
        uni = uni[uni["market"].isin(args.market)]
        if args.top:
            uni = uni.groupby("market", sort=False).head(args.top)
        if getattr(args, "top_value", None):
            uni = uni.sort_values("value_traded", ascending=False, na_position="last") \
                     .head(args.top_value)
        frames.append(uni)
    return pd.concat(frames, ignore_index=True) if frames else \
        pd.DataFrame(columns=["symbol", "code", "name", "market", "currency", "value_traded"])


def resolve_source(args) -> str:
    if args.source != "auto":
        return args.source
    if args.lookback <= 1 and not args.confirmed and not args.symbols:
        return "screen"
    return "chart"


def run_screen(args, tfs, log=print, on_progress=None) -> pd.DataFrame:
    uni = build_universe(args).set_index("symbol")
    countries = sorted({"korea" if x.startswith("KRX:") else "america" for x in uni.index})
    frames = []
    steps, step = len(tfs) * len(countries), 0
    for tf in tfs:
        log(f"{tf} 차트를 확인하고 있어요")
        for country in countries:
            frames.append(tradingview.screen_cross(
                country, tf, args.fast, args.slow, args.kind, include_etf=args.include_etf))
            step += 1
            if on_progress:
                on_progress(step, steps)
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=RESULT_COLUMNS)
    df = df[df["symbol"].isin(uni.index)].copy()
    for col in ("name", "market", "currency", "value_traded"):
        df[col] = df["symbol"].map(uni[col])
    return sort_results(df[RESULT_COLUMNS], [tf.key for tf in tfs])


def run_scan(args, tfs, log=print, on_progress=None) -> tuple[pd.DataFrame, list[str]]:
    """반환: (결과 DataFrame, 경고 목록)"""
    if resolve_source(args) == "screen":
        return run_screen(args, tfs, log, on_progress), []
    uni = build_universe(args)
    log(f"{len(uni)}종목 x {len(tfs)}개 차트를 확인하고 있어요")
    return scan_symbols(
        uni, tfs, args.fast, args.slow, args.lookback,
        args.kind, args.confirmed, args.workers,
        progress=on_progress is None, on_progress=on_progress,
    )
