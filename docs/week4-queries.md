# 4주차 캡처 가이드: Logs Insights 쿼리, 대시보드 URL, 시간 범위

시각은 KST(UTC+9)이고 날짜는 2026-12-05다. 콘솔이 UTC로 보이면 UTC 열(날짜는 2026-12-04)을 쓴다.

## 먼저 알아둘 것

- Lambda 로그 보존 기간이 7일이다. Logs Insights 캡처는 2026-12-11까지 찍는다. 지표(그래프)는 더 오래 남는다.
- API Gateway 지표는 같은 요청이 Lambda 지표보다 1분 늦은 칸에 나온다(A의 첫 요청 00:48:27은 Lambda가 00:48, API Gateway가 00:49). 앞뒤 10분 여유 안에 들어간다.
- 대시보드의 ALB 위젯 3개는 이번에 켠 ALB(`app/deptroom-alb/50874460d6024688`) 기준이다. down 뒤에 `monitor.py dashboard`를 다시 실행하면 ALB 위젯이 빠진다. 캡처가 끝나기 전에는 실행하지 않는다.
- 경보 History에는 트래픽 전의 알람 시험(00:27:34 시작, 00:28~00:36 전환)도 남아 있다. 시간 범위를 00:38 이후로 잡으면 보이지 않는다.
- 경보는 3개다: `deptroom-ask-errors`, `deptroom-api-5xx`, `deptroom-ask-app-errors`.
- 대시보드를 열면 기본 범위가 최근 3시간이므로, 아래 표의 절대 시간으로 바꾼 뒤 캡처한다.

## 대시보드 URL

https://ap-northeast-2.console.aws.amazon.com/cloudwatch/home?region=ap-northeast-2#dashboards/dashboard/deptroom-dashboard

화면 오른쪽 위의 시간 선택에서 "사용자 지정"을 고르고 절대 시간으로 시작과 끝을 입력한다.

위젯 배치(13개): 1줄 API Gateway 요청·4XX·5XX / Latency, 2줄 Lambda 호출·오류·스로틀 / Duration / ConcurrentExecutions, 3줄 AskAppErrors / ECS CPU·메모리, 4줄 ALB 3개, 5줄 Logs Insights 3개.

## 캡처별 시간 범위

앞뒤 10분 여유는 첫 요청(00:48:27) 10분 전과 마지막 요청(01:05:16) 10분 뒤를 분 단위로 바깥으로 맞춘 값이다.

| # | 캡처 | 어디서 | 시작(KST) | 끝(KST) | 시작(UTC) | 끝(UTC) | 확인할 것 |
|---|---|---|---|---|---|---|---|
| 1 | 대시보드 전체 | 대시보드 | 00:38 | 01:16 | 15:38 | 16:16 | 위젯 13개에 모두 데이터가 있음 |
| 2 | API Gateway 요청 수·4XX·5XX | 대시보드 1줄 왼쪽 | 00:38 | 01:16 | 15:38 | 16:16 | 요청 83건, 5XX는 B(00:58~01:01 칸 7건)와 D(01:06 칸 5건), 4XX는 C(01:01 칸 2건) |
| 3 | Lambda Duration, ConcurrentExecutions | 대시보드 2줄 가운데와 오른쪽 | 00:38 | 01:16 | 15:38 | 16:16 | 동시 실행은 A 1, B 5, D 1 |
| 4 | ECS CPU·메모리 | 대시보드 3줄 오른쪽 | 00:38 | 01:11 | 15:38 | 16:11 | CPU 50%(A), 메모리 43%. ECS 지표는 서비스가 있던 00:47~01:01에만 있음 |
| 5 | Logs Insights 3개 | Logs Insights 또는 대시보드 5줄 | 00:38 | 01:16 | 15:38 | 16:16 | 아래 쿼리 3개. 결과가 `tests/week4/summary-20261205-010604.md`의 표와 같아야 함 |
| 6 | 경보 3개 History 또는 그래프 | 경보 > 각 경보 > 기록 탭 | 00:38 | 01:24 | 15:38 | 16:24 | `api-5xx` 00:59:42 ALARM → 01:13:42 OK, `ask-app-errors` 00:58:08 ALARM → 00:59:08 OK → 01:00:08 ALARM → 01:06:08 OK, `ask-errors`는 전환 없음 |
| 7 | 시나리오 C·D 결과 CSV | 파일 | | | | | `tests/week4/traffic-C-20261205-010039.csv`, `tests/week4/traffic-D-20261205-010515.csv` |
| 8 | quality-review.csv | 파일 | | | | | `tests/week4/quality-review.csv` |
| 9 | status 절전 화면 | 터미널 | | | | | `.venv\Scripts\python.exe infra/week3/deploy.py status`가 "절전 상태"를 보여 줌 |

## Logs Insights 쿼리

콘솔에서 CloudWatch > Logs Insights를 열고 로그 그룹 `/aws/lambda/deptroom-ask`를 고른 뒤, 표 5번의 절대 시간을 넣고 쿼리를 붙여 넣어 실행한다. 대시보드 5줄의 위젯도 같은 쿼리다.

로그가 `[INFO]\t시각\t요청ID\t{JSON}` 형식이라 JSON 필드가 자동으로 나뉘지 않아, 쿼리에서 `parse`로 꺼낸다.

### 1) 상태별 건수

```
parse @message /"status": "(?<status>[a-z_]+)"/
| filter ispresent(status)
| stats count(*) as requests by status
| sort requests desc
```

예상: answer 52, no_evidence 17, model_timeout 7, model_unavailable 5, bad_request 2.

### 2) 상태별 응답 시간(duration_ms)

```
parse @message /"status": "(?<status>[a-z_]+)"/
| parse @message /"duration_ms": (?<duration_ms>[0-9]+)/
| filter ispresent(status)
| stats count(*) as requests, avg(duration_ms) as avg_ms, pct(duration_ms, 95) as p95_ms, max(duration_ms) as max_ms by status
| sort requests desc
```

예상: answer 평균 10,016, p95 18,048, 최대 21,812. model_timeout 평균 22,684. model_unavailable와 bad_request는 0.

### 3) embed_ms·chat_ms 평균

```
parse @message /"status": "(?<status>[a-z_]+)"/
| parse @message /"embed_ms": (?<embed_ms>[0-9]+)/
| parse @message /"chat_ms": (?<chat_ms>[0-9]+)/
| filter ispresent(status) and ispresent(embed_ms)
| stats count(*) as requests, avg(embed_ms) as avg_embed_ms, avg(chat_ms) as avg_chat_ms, max(embed_ms) as max_embed_ms, max(chat_ms) as max_chat_ms by status
| sort requests desc
```

예상: answer 평균 embed 138, chat 9,861. model_timeout 평균 embed 579, chat 22,040. 모델을 부르지 않은 요청은 0으로 계산된다.

## 시나리오별 구간

시나리오 하나만 보고 싶을 때의 구간이다. 앞뒤 여유를 주면 이웃 시나리오가 섞이므로 `summary-*.md`와 같은 구간을 쓴다.

| 구간 | 시작(KST) | 끝(KST) | 시작(UTC) | 끝(UTC) | 집계 파일 |
|---|---|---|---|---|---|
| 전체 | 00:48:00 | 01:06:00 | 15:48:00 | 16:06:00 | `summary-20261205-010604.md` |
| A | 00:48:20 | 00:57:10 | 15:48:20 | 15:57:10 | `summary-20261205-010609.md` |
| B | 00:57:15 | 01:00:35 | 15:57:15 | 16:00:35 | `summary-20261205-010614.md` |
| C | 01:00:35 | 01:00:45 | 16:00:35 | 16:00:45 | `summary-20261205-010618.md` |
| D | 01:05:10 | 01:05:20 | 16:05:10 | 16:05:20 | `summary-20261205-010623.md` |

## 분석에 쓴 추가 쿼리

`docs/week4-findings.md`의 근거로 쓴 쿼리다. 로그 그룹 `/aws/lambda/deptroom-ask`, 구간 00:48:00~01:06:00에서 실행한다.

모델을 부른 뒤 거절된 요청(F-03)에서 모델이 유효한 출처 ID를 줬는지:

```
parse @message /"status": "(?<status>[a-z_]+)"/
| parse @message /"chat_ms": (?<chat_ms>[0-9]+)/
| parse @message /"model_ids_valid": (?<valid>true|false)/
| filter status = "no_evidence" and chat_ms > 0
| stats count(*) as n by valid
```

시간 초과의 원인(F-01). 7건 모두 `timed out`이다.

```
parse @message /"status": "(?<status>[a-z_]+)"/
| parse @message /"detail": "(?<detail>[^"]*)"/
| filter status = "model_timeout"
| stats count(*) as n by detail
```

콜드 스타트(Init Duration). 6건이고 모두 0.4~0.5초다.

```
filter @type = "REPORT" and ispresent(@initDuration)
| fields @timestamp, @initDuration, @duration
| sort @timestamp asc
```

모델 서버가 받은 요청(F-01). 로그 그룹 `/ecs/deptroom-model`, 구간 00:56:50~01:01:00에서 `/api/chat`의 처리 시간과 HTTP 500(22.0초에 끊긴 요청)을 볼 수 있다.

```
fields @timestamp, @message
| filter @message like /POST/
| sort @timestamp asc
```
