"""명령줄 실행: python -m ma_scanner ..."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime

import pandas as pd

from .service import run_scan
from .timeframes import parse_timeframe

KIND_LABEL = {"golden": "골든크로스", "dead": "데드크로스"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ma_scanner",
        description="시간대별 이동평균(기본 50/200) 골든크로스 종목 스캐너",
    )
    p.add_argument("-s", "--source", default="auto", choices=["auto", "screen", "chart"],
                   help="auto(기본): 마지막 봉만 보면 screen, 아니면 chart / "
                        "screen: 트레이딩뷰 스캐너로 전 종목 몇 초 만에(최근 1봉 크로스만) / "
                        "chart: 종목마다 차트 시세를 받아 직접 계산(--lookback, --confirmed 지원)")
    p.add_argument("-t", "--timeframes", nargs="+", default=["1d"],
                   help="시간대 목록. 예: 5m 15m 60m 240m 1d 1w 1M (기본 1d)")
    p.add_argument("-m", "--market", nargs="+", default=["KOSPI", "KOSDAQ"],
                   choices=["KOSPI", "KOSDAQ", "NASDAQ", "NYSE", "AMEX"],
                   help="대상 시장 (기본 KOSPI KOSDAQ). 미국: NASDAQ NYSE AMEX")
    p.add_argument("--symbols", nargs="+",
                   help="특정 종목만: 005930 000660 AAPL NASDAQ:TSLA")
    p.add_argument("--top", type=int, help="시장별 시가총액 상위 N개만")
    p.add_argument("--top-value", type=int,
                   help="거래대금 상위 N위 안만 (한국/미국 나라별, 고른 시장 안에서 당일 거래대금 순위)")
    p.add_argument("--include-etf", action="store_true", help="ETF/ETN 포함")
    p.add_argument("--us-session", default="24h", choices=["24h", "extended", "regular"],
                   help="미국 종목 분·시간봉 계산 기준. 24h(기본): 야간+프리+정규+애프터 "
                        "(트레이딩뷰 앱 연장·야간거래 켠 차트) / extended: 프리·애프터까지 / regular: 정규장만")
    p.add_argument("--fast", type=int, default=50, help="단기 이평 (기본 50)")
    p.add_argument("--slow", type=int, default=200, help="장기 이평 (기본 200)")
    p.add_argument("-l", "--lookback", type=int, default=1,
                   help="최근 N봉 이내 발생한 크로스까지 포함 (기본 1 = 마지막 봉)")
    p.add_argument("-k", "--kind", default="golden", choices=["golden", "dead", "both"])
    p.add_argument("--confirmed", action="store_true",
                   help="진행 중인 마지막 봉 제외(완성된 봉 기준으로만 판정)")
    p.add_argument("-w", "--workers", type=int, default=8, help="동시 요청 수 (기본 8)")
    p.add_argument("-o", "--out", help="CSV 저장 경로 (기본 results/<시각>.csv)")
    p.add_argument("--no-save", action="store_true", help="CSV 저장 안 함")
    return p


def print_results(df: pd.DataFrame, tfs) -> None:
    if df.empty:
        print("조건에 맞는 종목이 없습니다.")
        return
    for tf in tfs:
        sub = df[df["timeframe"] == tf.key]
        print(f"\n=== [{tf.key}] {len(sub)}종목 ===")
        if sub.empty:
            continue
        view = sub.assign(
            signal=sub["signal"].map(KIND_LABEL),
            cross_time=sub["cross_time"].map(
                lambda t: "" if pd.isna(t) else
                (t.strftime("%Y-%m-%d %H:%M") if tf.is_intraday else t.strftime("%Y-%m-%d"))),
        )[["market", "code", "name", "signal", "bars_ago", "cross_time", "close", "fast_ma", "slow_ma"]]
        view.columns = ["시장", "코드", "종목명", "신호", "N봉전", "발생시점", "종가", "단기MA", "장기MA"]
        print(view.to_string(index=False))


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        tfs = [parse_timeframe(t) for t in args.timeframes]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2

    if args.source == "screen":
        if args.lookback != 1:
            print("(screen은 최근 1봉 크로스만 판정합니다. --lookback 무시)", file=sys.stderr)
        if args.confirmed:
            print("(screen은 --confirmed를 지원하지 않습니다)", file=sys.stderr)
    result, warnings = run_scan(args, tfs, log=lambda m: print(m, file=sys.stderr))

    print_results(result, tfs)
    fails = [w for w in warnings if w.startswith("조회 실패")]
    for w in warnings:
        if not w.startswith("조회 실패"):
            print("※ " + w, file=sys.stderr)
    if fails:
        print(f"※ 조회 실패 {len(fails)}건 (예: {fails[0]})", file=sys.stderr)

    if not args.no_save:
        out = args.out or os.path.join(
            "results", f"{args.kind}_cross_{datetime.now():%Y%m%d_%H%M%S}.csv")
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        result.to_csv(out, index=False, encoding="utf-8-sig")
        print(f"\n저장: {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
