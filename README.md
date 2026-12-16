# ma-scanner

네이버페이 증권 / 트레이딩뷰 시세로 **시간대별 50선·200선 골든크로스** 종목을 찾아 리스트업하는 스캐너.

## 설치

```bash
pip install -r requirements.txt
```

## 빠른 사용법

```bash
# 1) 가장 빠름: 트레이딩뷰 스캐너로 전 종목(코스피+코스닥) 즉시 조회 (~5초/시간대)
#    '가장 최근 봉'에서 골든크로스가 난 종목만 판정
python -m ma_scanner -s tv-screen -t 15m 60m 240m 1d 1w

# 2) 네이버 시세로 일봉 전 종목, 최근 3봉 안에 난 골든크로스까지 (~2분)
python -m ma_scanner -s naver -t 1d -l 3

# 3) 트레이딩뷰 시세로 60분/4시간봉, 코스피 시총 상위 100개, 최근 5봉
python -m ma_scanner -s tradingview -t 60m 240m -m KOSPI --top 100 -l 5

# 특정 종목만 / 데드크로스 / 완성된 봉 기준으로만
python -m ma_scanner -s tradingview -t 60m 1d --symbols 005930 000660
python -m ma_scanner -s tv-screen -t 1d -k dead
python -m ma_scanner -s naver -t 1d -l 3 --confirmed
```

결과는 화면에 시간대별로 출력되고 `results/golden_cross_<시각>.csv`(엑셀에서 바로 열리는 UTF-8 BOM)로 저장된다.

## 옵션

| 옵션 | 설명 | 기본값 |
|---|---|---|
| `-s, --source` | `naver` / `tradingview` / `tv-screen` | `naver` |
| `-t, --timeframes` | `1m 3m 5m 10m 15m 30m 60m(1h) 120m 240m(4h) 1d 1w 1M` | `1d` |
| `-m, --market` | `KOSPI`, `KOSDAQ` | 둘 다 |
| `--symbols` | 특정 종목 (`005930`, `NASDAQ:AAPL` 등) | |
| `--top N` | 시장별 시가총액 상위 N개 | 전체 |
| `--include-etf` | ETF/ETN 포함 | 제외 |
| `--fast / --slow` | 단기/장기 이평 기간 | 50 / 200 |
| `-l, --lookback N` | 최근 N봉 안에 난 크로스까지 포함 | 1 |
| `-k, --kind` | `golden` / `dead` / `both` | `golden` |
| `--confirmed` | 진행 중인 마지막 봉 제외 | |
| `-w, --workers` | 동시 요청 수 | 8 |
| `-o, --out` / `--no-save` | CSV 경로 / 저장 안 함 | |
| `--tv-market` | tv-screen 대상 시장 (`korea`, `america`, `japan` …) | `korea` |

## 소스별 특징

| 소스 | 데이터 | 지원 시간대 | 속도(전 종목 1시간대) |
|---|---|---|---|
| `tv-screen` | 트레이딩뷰 스캐너 API의 SMA 현재값·직전값 | 모든 시간대, **최근 1봉 크로스만** | 약 5초 |
| `naver` | 네이버 일/주/월봉 OHLCV, 분봉은 1분 종가로 재구성 | 일·주·월봉 + **10분봉 이하** 분봉 | 약 2분 |
| `tradingview` | 트레이딩뷰 차트 웹소켓 OHLCV (최대 5000봉) | 모든 시간대 | 약 5분 |

- 네이버 분봉은 최근 약 7거래일치 1분 종가만 제공돼서, 200선을 계산할 수 있는 건 10분봉까지다. 15분봉 이상 분봉은 `tradingview`나 `tv-screen`을 쓴다.
- 비로그인 트레이딩뷰 시세는 국내 기준 약 20분 지연될 수 있다.
- 기본으로는 장중에 진행 중인 봉도 판정에 포함한다. 확정된 크로스만 보려면 `--confirmed`를 쓴다.

## 판정 기준

- 골든크로스: 직전 봉 `SMA50 <= SMA200`이고 현재 봉 `SMA50 > SMA200`
- 데드크로스: 직전 봉 `SMA50 >= SMA200`이고 현재 봉 `SMA50 < SMA200`
- `N봉전`: 0이면 가장 최근 봉에서 발생한 크로스

## 테스트

```bash
python -m pytest -q
```
