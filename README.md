# 학과방 공용 물품 대여 안내 챗봇 (AWS RAG)

학과방에서 우산이나 USB-C 충전기를 빌리려는 학생이 질문하면, 안내문에서 대여 방법과 반납 기한을 찾아 근거 문장과 함께 보여 주는 챗봇이다. 2026년 2학기 클라우드 아키텍처 수업 실습 과제다.

## 구성

| 구성 요소 | AWS 서비스 / 기술 | 진행 |
|---|---|---|
| 웹 프론트엔드 | Amazon S3 (웹 버킷) | 2주차 |
| 백엔드 API | Amazon API Gateway, AWS Lambda (질문 처리 함수) | 2주차 (테스트 버전) |
| 문서 저장소 | Amazon S3 (원본 버킷), AWS Lambda (문서 등록 함수) | 버킷 2주차, 함수 3주차 |
| 벡터 검색 저장소 | Amazon DynamoDB | 2주차 |
| 임베딩·생성 모델 | BGE-M3, EXAONE 3.5 2.4B (Ollama, ECS Fargate, 내부 ALB) | 3주차 |
| 네트워크 | Amazon VPC, 게이트웨이 엔드포인트, NAT, 내부 ALB | 3주차 |
| 운영 로그 | Amazon CloudWatch Logs | 2주차 |

## 폴더

```
data/              시연용 안내문 3개 (한 줄 = 한 문장, 줄 번호 = 출처 ID 문장 번호)
tests/             시연용 테스트 질문과 기대 답변
frontend/          웹 화면 (index.html)
lambda/ask/        질문 처리 함수
lambda/ingest/     문서 등록 함수 (S3 이벤트 → 문장 분할 → 벡터화 → DynamoDB)
model-server/      모델 서버 이미지 (Ollama + BGE-M3 + EXAONE 3.5 2.4B)
infra/week3/       3주차 AWS 구성 스크립트 deploy.py (network/ecr/ecs/lambdas/up/down …)
infra/iam/         IAM 신뢰·권한 정책
infra/dynamodb/    시험용 항목
infra/lambda-env.json  질문 처리 함수 환경 변수
docs/              주차별 절차와 보고서
```

## 실행 방법

- 2주차 환경 구성: [docs/week2-setup.md](docs/week2-setup.md)
- 3주차 RAG MVP: [docs/week3-setup.md](docs/week3-setup.md), 디버깅 이력 [docs/debug-log.md](docs/debug-log.md)

## 운영 방식

모델 서버, 내부 ALB, NAT 게이트웨이는 켜 둔 시간만큼 요금이 나오므로 시연 때만 켠다.

```
python infra/week3/deploy.py up      # 켜기 (10분 안팎)
python infra/week3/deploy.py down    # 끄기 (절전 상태)
```

꺼져 있을 때 웹에서 질문하면 "모델 서버가 꺼져 있다"는 안내가 나온다.

- 서비스: http://deptroom-web-2022018713.s3-website.ap-northeast-2.amazonaws.com/index.html
