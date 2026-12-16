"""명령줄 실행: python -m ma_scanner ..."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime

import pandas as pd

from .scanner import RESULT_COLUMNS, scan_symbols, sort_results
from .sources import naver, tradingview
from .timeframes import parse_timeframe

KIND_LABEL = {"golden": "골든크로스", "dead": "데드크로스"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ma_scanner",
        description="시간대별 이동평균(기본 50/200) 골든크로스 종목 스캐너",
    )
    p.add_argument("-s", "--source", default="naver",
                   choices=["naver", "tradingview", "tv-screen"],
                   help="naver: 네이버 시세 / tradingview: 트레이딩뷰 시세(모든 시간대 5000봉) / "
                        "tv-screen: 트레이딩뷰 스캐너로 전 종목 즉시 조회(최근 1봉 크로스만)")
    p.add_argument("-t", "--timeframes", nargs="+", default=["1d"],
                   help="시간대 목록. 예: 5m 15m 60m 240m 1d 1w 1M (기본 1d)")
    p.add_argument("-m", "--market", nargs="+", default=["KOSPI", "KOSDAQ"],
                   choices=["KOSPI", "KOSDAQ"], help="대상 시장 (기본 KOSPI KOSDAQ)")
    p.add_argument("--symbols", nargs="+",
                   help="특정 종목만: 005930 000660 또는 NASDAQ:AAPL (tradingview 소스)")
    p.add_argument("--top", type=int, help="시가총액 상위 N개만")
    p.add_argument("--include-etf", action="store_true", help="ETF/ETN 포함")
    p.add_argument("--tv-market", default="korea",
                   help="tv-screen 대상 트레이딩뷰 시장 (korea, america, japan ...)")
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


def build_universe(args) -> pd.DataFrame:
    if args.symbols:
        rows = []
        for s in args.symbols:
            code = s.split(":")[-1]
            sym = s if ":" in s else f"KRX:{s}"
            rows.append({"symbol": sym, "code": code, "name": ""})
        uni = pd.DataFrame(rows)
        try:  # 국내 종목명 채우기
            names = naver.list_symbols(("KOSPI", "KOSDAQ"), include_etf=True)
            m = dict(zip(names["code"], names["name"]))
            uni["name"] = uni["code"].map(m).fillna("")
        except Exception:
            pass
        return uni
    uni = naver.list_symbols(tuple(args.market), include_etf=args.include_etf)
    if args.top:
        # 시장별 시총순으로 받아오므로 시장마다 상위 N개
        uni = uni.groupby("market", sort=False).head(args.top)
    uni["symbol"] = "KRX:" + uni["code"]
    return uni[["symbol", "code", "name"]].reset_index(drop=True)


def run_tv_screen(args, tfs) -> pd.DataFrame:
    frames = []
    for tf in tfs:
        print(f"트레이딩뷰 스캐너 조회: {tf}", file=sys.stderr)
        frames.append(tradingview.screen_cross(
            args.tv_market, tf, args.fast, args.slow, args.kind,
            stocks_only=not args.include_etf))
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=RESULT_COLUMNS)
    if args.tv_market == "korea" and not args.symbols:
        # 국내: 네이버 목록으로 시장(KOSPI/KOSDAQ) 필터 + 한글 종목명
        try:
            uni = naver.list_symbols(tuple(args.market), include_etf=args.include_etf)
            if args.top:
                uni = uni.groupby("market", sort=False).head(args.top)
            m = dict(zip(uni["code"], uni["name"]))
            df = df[df["code"].isin(m)].copy()
            df["name"] = df["code"].map(m)
        except Exception as e:
            print(f"(네이버 종목목록 조회 실패, 시장 필터 생략: {e})", file=sys.stderr)
    elif args.symbols:
        want = {s if ":" in s else f"KRX:{s}" for s in args.symbols}
        df = df[df["symbol"].isin(want)]
    return sort_results(df[RESULT_COLUMNS], [tf.key for tf in tfs])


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
        )[["code", "name", "signal", "bars_ago", "cross_time", "close", "fast_ma", "slow_ma"]]
        view.columns = ["코드", "종목명", "신호", "N봉전", "발생시점", "종가", "단기MA", "장기MA"]
        print(view.to_string(index=False))


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        tfs = [parse_timeframe(t) for t in args.timeframes]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2

    if args.source == "tv-screen":
        if args.lookback != 1:
            print("(tv-screen은 최근 1봉 크로스만 판정합니다. --lookback 무시)", file=sys.stderr)
        if args.confirmed:
            print("(tv-screen은 --confirmed를 지원하지 않습니다)", file=sys.stderr)
        result = run_tv_screen(args, tfs)
        warnings: list[str] = []
    else:
        uni = build_universe(args)
        print(f"대상 {len(uni)}종목 x 시간대 {len(tfs)}개 ({args.source})", file=sys.stderr)
        result, warnings = scan_symbols(
            uni, tfs, args.source, args.fast, args.slow, args.lookback,
            args.kind, args.confirmed, args.workers,
        )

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
