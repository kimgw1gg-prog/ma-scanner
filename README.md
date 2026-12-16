# ma-scanner

트레이딩뷰 시세로 **시간대별 50선·200선 골든크로스** 종목을 찾아 리스트업하는 스캐너.
한국(코스피·코스닥)과 미국(나스닥·뉴욕·아멕스)을 지원한다.

## 설치

```bash
pip install -r requirements.txt
```

## 웹 화면

```bash
python -m ma_scanner.web            # http://127.0.0.1:8000
python -m ma_scanner.web --port 8080
```

- 차트(5분~월봉), 시장, 거래대금 순위, 신호 종류, 기간을 고르고 **찾아보기**를 누른다.
- 결과는 차트별 탭, 정렬(최근 신호·거래대금·이격·이름), CSV 다운로드를 지원한다.
- 종목을 누르면 종가·50선·200선 차트와 크로스 지점이 나온다.
- 다크 모드를 지원한다. 설정은 브라우저에 저장된다.

## 명령줄

```bash
# 한국 전 종목, 1시간봉·일봉, 마지막 봉에서 난 골든크로스 (몇 초)
python -m ma_scanner -t 60m 1d

# 한·미 거래대금 100위 안에서
python -m ma_scanner -t 60m 1d -m KOSPI KOSDAQ NASDAQ NYSE --top-value 100

# 미국, 최근 5봉 안에 난 크로스까지, 완성된 봉 기준
python -m ma_scanner -t 240m 1d -m NASDAQ NYSE -l 5 --confirmed

# 특정 종목 / 데드크로스
python -m ma_scanner -t 1d --symbols 005930 AAPL TSLA -l 20
python -m ma_scanner -t 1d -k dead
```

결과는 화면에 시간대별로 출력되고 `results/golden_cross_<시각>.csv`(엑셀에서 바로 열리는 UTF-8 BOM)로 저장된다.

| 옵션 | 설명 | 기본값 |
|---|---|---|
| `-t, --timeframes` | `1m 3m 5m 10m 15m 30m 60m(1h) 120m 240m(4h) 1d 1w 1M` | `1d` |
| `-m, --market` | `KOSPI KOSDAQ NASDAQ NYSE AMEX` | `KOSPI KOSDAQ` |
| `--top-value N` | 거래대금 상위 N위 안만 (한국·미국 따로, 고른 시장 안에서 당일 거래대금 순위) | |
| `--top N` | 시장별 시가총액 상위 N개 | |
| `--symbols` | 특정 종목 (`005930`, `AAPL`, `NASDAQ:TSLA`) | |
| `--include-etf` | ETF 포함 | 제외 |
| `--fast / --slow` | 단기/장기 이평 기간 | 50 / 200 |
| `-l, --lookback N` | 최근 N봉 안에 난 크로스까지 포함 | 1 |
| `-k, --kind` | `golden` / `dead` / `both` | `golden` |
| `--confirmed` | 진행 중인 마지막 봉 제외 | |
| `--us-session` | 미국 분·시간봉 기준: `24h`(야간·연장 포함) / `extended` / `regular` | `24h` |
| `-s, --source` | `auto` / `screen` / `chart` (아래 참고) | `auto` |
| `-w, --workers` | 동시 요청 수 | 8 |
| `-o, --out` / `--no-save` | CSV 경로 / 저장 안 함 | |

## 동작 방식

데이터는 모두 트레이딩뷰에서 받는다. 종목 목록, 한글 종목명, 시장 구분, 거래대금, 시세가 다 여기서 나온다.

- **screen**: 트레이딩뷰 스캐너 API가 주는 SMA 현재값·직전값으로 전 종목을 몇 초 만에 판정한다. 마지막 봉에서 난 크로스만 찾는다.
- **chart**: 종목마다 차트 시세(최대 5000봉)를 받아 직접 계산한다. `--lookback`과 `--confirmed`를 지원하며, 1시간봉·일봉 2개를 전 종목에 돌리면 수 분이 걸린다.
- **auto**: 마지막 봉만 볼 때는 screen, 그 외에는 chart를 쓴다.

판정 기준은 다음과 같다.
- 골든크로스: 직전 봉 `SMA50 <= SMA200`, 현재 봉 `SMA50 > SMA200`
- 데드크로스: 직전 봉 `SMA50 >= SMA200`, 현재 봉 `SMA50 < SMA200`

주의할 점이 있다.
- 비로그인 시세라 국내 기준 약 20분 지연될 수 있다.
- 기본으로는 장중 진행 중인 봉도 판정에 포함한다. 확정된 신호만 보려면 `--confirmed`를 쓴다.
- 시각은 거래소 현지 기준이다(한국 KST, 미국 ET).
- 미국 종목의 분·시간봉은 기본으로 야간·프리·정규·애프터 거래를 모두 넣은 24시간 세션으로 계산한다. 트레이딩뷰 앱에서 연장거래와 야간거래를 켠 차트와 같다. 프리·애프터까지만 보려면 `--us-session extended`, 정규장만 보려면 `--us-session regular`를 쓴다. 스캐너 API 값은 정규장 기준이라, 이 조합은 screen 모드에서도 차트 시세로 계산한다.

## claude.ai 페이지 (자동 갱신)

- `python -m ma_scanner.snapshot --out site/data.json`: 5분봉부터 주봉까지 7개 차트에서 한국·미국 거래대금 상위 300 종목은 최근 10봉, 전 종목은 마지막 봉 크로스를 모아 저장한다.
- 같은 종목들의 시간대별 이평 배열도 저장한다. 50선 > 200선이면 정배열(상승 추세), 50선 < 200선이면 역배열(하락 추세)이다.
- 회사 로고는 `site/logos.json`에 SVG로 함께 저장한다. claude.ai 페이지는 외부 이미지를 못 불러오기 때문이다. `--no-logos`로 끌 수 있다.
- `site/index.html`은 이 데이터를 화면에서 걸러 보여주는 페이지다. 위쪽에서 "크로스 신호"와 "이평 배열 추세" 중 고른다. 추세 보기에서 차트를 여러 개 고르면 모두 같은 배열일 때만 상승·하락으로 친다. 예약 작업이 장중에 스냅샷을 다시 만들어 올린다.

## 테스트

```bash
python -m pytest -q
```
