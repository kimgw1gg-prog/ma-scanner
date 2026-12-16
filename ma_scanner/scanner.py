"""종목 x 시간대 조합을 병렬로 돌며 크로스 종목을 모은다."""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd

from .signals import find_crosses
from .sources import naver, tradingview
from .timeframes import Timeframe

RESULT_COLUMNS = [
    "symbol", "code", "name", "timeframe", "signal", "bars_ago",
    "cross_time", "close", "fast_ma", "slow_ma",
]


def _fetch(source: str, symbol: str, code: str, tf: Timeframe, bars: int) -> pd.DataFrame:
    if source == "naver":
        return naver.fetch_ohlcv(code, tf, bars)
    return tradingview.fetch_ohlcv(symbol, tf, bars)


def scan_symbols(
    universe: pd.DataFrame,
    timeframes: list[Timeframe],
    source: str = "naver",
    fast: int = 50,
    slow: int = 200,
    lookback: int = 1,
    kind: str = "golden",
    confirmed_only: bool = False,
    workers: int = 8,
    progress: bool = True,
) -> tuple[pd.DataFrame, list[str]]:
    """universe: columns symbol, code, name

    반환: (결과 DataFrame, 경고 메시지 목록)
    """
    bars = slow + lookback + 60
    jobs = [(row, tf) for row in universe.itertuples(index=False) for tf in timeframes]
    results: list[dict] = []
    warnings: list[str] = []
    short: dict[str, int] = {}

    def work(row, tf: Timeframe):
        df = _fetch(source, row.symbol, row.code, tf, bars)
        if confirmed_only and len(df) > 0:
            df = df.iloc[:-1]  # 진행 중인 마지막 봉 제외
        if len(df) < slow + 1:
            return row, tf, None, len(df)
        return row, tf, find_crosses(df, fast, slow, lookback, kind), len(df)

    done = 0
    tty = sys.stderr.isatty()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(work, row, tf) for row, tf in jobs]
        for fut in as_completed(futs):
            done += 1
            if progress and (done % (50 if tty else 500) == 0 or done == len(futs)):
                print(f"\r진행 {done}/{len(futs)}", end="" if tty else "\n",
                      file=sys.stderr, flush=True)
            try:
                row, tf, sigs, n = fut.result()
            except Exception as e:  # 개별 종목 실패는 건너뜀
                warnings.append(f"조회 실패: {e}")
                continue
            if sigs is None:
                short[tf.key] = short.get(tf.key, 0) + 1
                continue
            for s in sigs:
                results.append(
                    {
                        "symbol": row.symbol, "code": row.code, "name": row.name,
                        "timeframe": tf.key, "signal": s.kind, "bars_ago": s.bars_ago,
                        "cross_time": s.cross_time, "close": s.close,
                        "fast_ma": round(s.fast_ma, 2), "slow_ma": round(s.slow_ma, 2),
                    }
                )
    if progress and tty:
        print(file=sys.stderr)
    for k, cnt in short.items():
        msg = f"[{k}] 봉 수가 {slow + 1}개 미만이라 건너뛴 종목: {cnt}개"
        if source == "naver" and k.endswith("m"):
            msg += " (네이버 분봉은 최근 약 7거래일치뿐이라 15분봉 이상은 --source tradingview 권장)"
        warnings.append(msg)
    out = pd.DataFrame(results, columns=RESULT_COLUMNS)
    return sort_results(out, [tf.key for tf in timeframes]), warnings


def sort_results(df: pd.DataFrame, tf_order: list[str]) -> pd.DataFrame:
    """입력한 시간대 순서 -> 최근 발생 순 -> 종목코드 순 정렬"""
    if df.empty:
        return df
    rank = {k: i for i, k in enumerate(tf_order)}
    df = df.assign(_r=df["timeframe"].map(rank))
    return df.sort_values(["_r", "bars_ago", "code"]).drop(columns="_r").reset_index(drop=True)
