# 3주차 RAG 챗봇 MVP 구성 절차

명령은 저장소 최상위 폴더의 VS Code 터미널(PowerShell)에서 실행한다. 모든 AWS 작업은 `infra/week3/deploy.py` 하나로 한다.

## 전체 구성

```
학생 브라우저 ─ S3 웹 버킷(index.html)
      │ POST /ask
API Gateway ─ 질문 처리 Lambda (VPC 프라이빗 서브넷)
                 │ ① 질문 벡터화, ③ 답변 생성      │ ② 조각 Scan
                 ▼                                   ▼
           내부 ALB ─ ECS Fargate(Ollama)      DynamoDB (게이트웨이 엔드포인트)
                       BGE-M3, EXAONE 3.5 2.4B
운영진 ─ S3 원본 버킷 ─(이벤트)─ 문서 등록 Lambda ─ 문장 분할 → 벡터화 → DynamoDB 저장
모델 서버 이미지는 NAT 게이트웨이를 거쳐 ECR에서 내려받는다.
```

| 구분 | 리소스 | 요금 |
|---|---|---|
| 한 번만 만들고 유지 | VPC, 서브넷 4개, 인터넷 게이트웨이, 라우팅 테이블, S3·DynamoDB 게이트웨이 엔드포인트, 보안 그룹 3개, ECS 클러스터, 태스크 정의, 대상 그룹, ECR 이미지, Lambda 2개 | 사실상 0 (ECR 저장 용량만 소액) |
| 필요할 때만 켜기 (`up`) | NAT 게이트웨이 + Elastic IP, 내부 ALB, Fargate 태스크(4 vCPU, 8GB) | 켜 둔 시간만큼 |

## 0. 준비

```powershell
pip install boto3
docker info --format "{{.ServerVersion}}"    # Docker Desktop 엔진 실행 확인
aws sts get-caller-identity                  # user/deptroom-admin 인지 확인
```

`.gitattributes`가 `entrypoint.sh`를 LF 줄바꿈으로 유지한다. 이 파일을 먼저 커밋한 뒤 작업하면 Windows의 CRLF 문제를 피할 수 있다.

## 1. 네트워크 (무료, 한 번만)

```powershell
python infra/week3/deploy.py network
```

VPC(10.20.0.0/16), 퍼블릭·프라이빗 서브넷(2a, 2c), 인터넷 게이트웨이, 라우팅 테이블, S3·DynamoDB 게이트웨이 엔드포인트, 보안 그룹 3개를 만든다. 보안 그룹은 Lambda → ALB(80), ALB → 모델 서버(11434)만 허용한다.

## 2. 모델 서버 이미지 (PC에서 빌드, 한 번만)

```powershell
python infra/week3/deploy.py ecr
```

`model-server/Dockerfile`로 Ollama 이미지에 BGE-M3와 EXAONE 3.5 2.4B를 넣어 빌드하고 ECR에 올린다. 이미지가 수 GB라 빌드와 업로드에 인터넷 속도에 따라 20~40분 걸릴 수 있다.

## 3. ECS 기본 구성 (무료)

```powershell
python infra/week3/deploy.py ecs
```

ECS 클러스터, 태스크 실행 역할(ECR 이미지 내려받기, 로그 쓰기), 로그 그룹 `/ecs/deptroom-model`(7일), 태스크 정의(4 vCPU, 8GB), 대상 그룹(헬스 체크 `/`)을 만든다.

## 4. Lambda 배포

```powershell
python infra/week3/deploy.py lambdas
```

- 두 역할에 VPC 접근 정책(AWSLambdaVPCAccessExecutionRole)을 붙인다.
- 질문 처리 함수: RAG 코드로 교체, 프라이빗 서브넷 연결, 제한 시간 28초(API Gateway 29초보다 짧게).
- 문서 등록 함수: 새로 만들고 원본 버킷의 `.txt` 업로드·삭제 이벤트에 연결.

## 5. 켜기 [요금 발생 시작]

```powershell
python infra/week3/deploy.py up
python infra/week3/deploy.py status
```

NAT 게이트웨이 → 내부 ALB → 모델 서버 순서로 켜고, 대상이 healthy가 되면 두 Lambda의 `MODEL_URL`을 ALB 주소로 바꾼다. 10분 안팎 걸린다.

## 6. 문서 등록

```powershell
python infra/week3/deploy.py reindex
```

`data/`의 안내문 3개를 원본 버킷에 다시 올려 문서 등록 함수를 실행한다. 조각 7개가 모두 벡터와 함께 저장되면 끝난다. 2주차 시험 항목은 이때 지워지고 새로 저장된다.

## 7. 테스트와 기준값 조정

```powershell
python infra/week3/deploy.py test
python infra/week3/deploy.py logs
python infra/week3/deploy.py threshold 0.45   # 필요하면
```

- `test`: `tests/test_questions.csv`의 12개 질문을 보내고 `tests/results-날짜.csv`로 저장한다.
- `logs`: 질문마다 `top_score`(가장 높은 유사도)가 남는다. 근거가 있는 질문과 없는 질문의 점수를 비교해 `MIN_SCORE`를 정한다.
- 웹 화면: http://deptroom-web-2022018713.s3-website.ap-northeast-2.amazonaws.com/index.html

## 8. 끄기 [반드시]

```powershell
python infra/week3/deploy.py down
python infra/week3/deploy.py status    # "절전 상태"가 나와야 함
```

모델 서버 서비스, ALB, NAT 게이트웨이를 지우고 Elastic IP를 해제한다. 이후 웹에서 질문하면 "모델 서버가 꺼져 있다"는 안내가 나온다. 다시 켤 때는 5단계부터 하면 된다(문서는 DynamoDB에 남아 있어 `reindex` 불필요).

## 웹 화면 배포

`frontend/index.html`을 바꾼 뒤:

```powershell
aws s3 cp frontend/index.html s3://deptroom-web-2022018713/index.html --content-type "text/html; charset=utf-8"
```

## 오류가 나면

오류마다 `docs/debug-log.md`에 현상, 원인, 수정 내용, 수정 후 확인 결과를 바로 적는다. 확인할 곳:

| 증상 | 확인할 곳 |
|---|---|
| `up`에서 대상이 healthy가 안 됨 | ECS 콘솔의 태스크 중지 이유, CloudWatch `/ecs/deptroom-model` 로그 |
| 웹에서 "모델 서버가 꺼져 있거나 준비 중" | `status`, 모델 예열이 끝났는지(`/ecs/deptroom-model`에 `exaone3.5:2.4b loaded`) |
| 응답이 504 / "Endpoint request timed out" | `logs`의 `duration_ms`, 답변 길이(`num_predict`), 태스크 CPU |
| 근거가 있는데 "확인할 수 없어요" | `logs`의 `top_score`, `retrieved`, `model_ids_valid` → `threshold` 조정 또는 프롬프트 수정 |
| 문서 등록 결과 0개 | CloudWatch `/aws/lambda/deptroom-ingest`, `MODEL_URL`이 비어 있지 않은지 |
