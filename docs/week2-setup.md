# 2주차 환경 구성 절차

1주차 아키텍처 중 이번 주에 만드는 범위는 S3 버킷 두 개, DynamoDB 조각 테이블, IAM 역할·그룹, 질문 처리 Lambda(테스트 버전), API Gateway다. 모델 서버(ECS Fargate, ECR)와 VPC·NAT·내부 ALB는 켜 두는 동안 요금이 나오므로 3주차에 만든다.

명령은 Windows PowerShell 기준이고, 저장소 최상위 폴더에서 실행한다.

## 사용하는 이름

| 항목 | 이름 |
|---|---|
| 리전 | ap-northeast-2 (서울) |
| 원본 버킷 | deptroom-docs-2022018713 |
| 웹 버킷 | deptroom-web-2022018713 |
| 조각 테이블 | deptroom-chunks (파티션 키 file_name: S, 정렬 키 sentence_no: N) |
| 질문 처리 함수 | deptroom-ask |
| 실행 역할 | deptroom-ask-role, deptroom-ingest-role |
| 운영진 그룹 | deptroom-operators |
| API | deptroom-api, 스테이지 dev, POST /ask |

S3 버킷 이름은 전 세계에서 겹치면 안 된다. 이미 쓰이고 있다는 오류가 나면 뒤에 `-a`처럼 글자를 붙이고, `infra/` 아래 JSON 파일과 `infra/lambda-env.json`의 이름도 함께 바꾼다.

## 0. 계정 준비

1. 루트 계정으로 로그인해 결제 콘솔에서 월 예산 알림(예: 5 USD)을 만든다.
2. IAM에서 작업용 사용자를 만들고 액세스 키를 발급한다. 이후 작업은 이 사용자로 한다.
3. 계정 ID(12자리)를 확인해 둔다. `infra/iam/` 안의 `<ACCOUNT_ID>`를 VS Code의 찾아 바꾸기로 이 값으로 바꾼다.

## 1. 로컬 개발 환경

설치: VS Code, Git, AWS CLI v2, Python 3.12, Claude Code

```powershell
git --version
aws --version
python --version
claude --version
aws configure          # 액세스 키, 비밀 키, 리전 ap-northeast-2, 출력 json
aws sts get-caller-identity
```

캡처: 버전 확인 결과, `get-caller-identity` 결과(계정 ID 일부 가림)

## 2. GitHub 저장소

```powershell
git clone https://github.com/zis1089-sudo/aws-rag-chatbot.git
cd aws-rag-chatbot
# 이 파일 묶음을 저장소 폴더에 복사한 뒤
git add .
git commit -m "2주차: 환경 구성 파일과 테스트 API 추가"
git push
```

커밋 전에 `git status`로 액세스 키나 `.env`가 포함되지 않았는지 확인한다.

캡처: GitHub 저장소 첫 화면(폴더 구조가 보이게)

## 3. 저장소 (S3, DynamoDB)

```powershell
# 원본 버킷: 비공개
aws s3 mb s3://deptroom-docs-2022018713 --region ap-northeast-2
aws s3api put-public-access-block --bucket deptroom-docs-2022018713 --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3 cp data/ s3://deptroom-docs-2022018713/ --recursive --content-type "text/plain; charset=utf-8"
aws s3 ls s3://deptroom-docs-2022018713/

# 웹 버킷: index.html만 공개
aws s3 mb s3://deptroom-web-2022018713 --region ap-northeast-2
aws s3api put-public-access-block --bucket deptroom-web-2022018713 --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=false,RestrictPublicBuckets=false
aws s3 website s3://deptroom-web-2022018713/ --index-document index.html
aws s3api put-bucket-policy --bucket deptroom-web-2022018713 --policy file://infra/iam/web-bucket-policy.json

# 조각 테이블
aws dynamodb create-table --table-name deptroom-chunks `
  --attribute-definitions AttributeName=file_name,AttributeType=S AttributeName=sentence_no,AttributeType=N `
  --key-schema AttributeName=file_name,KeyType=HASH AttributeName=sentence_no,KeyType=RANGE `
  --billing-mode PAY_PER_REQUEST
aws dynamodb wait table-exists --table-name deptroom-chunks
aws dynamodb put-item --table-name deptroom-chunks --item file://infra/dynamodb/seed-item.json
```

`put-bucket-policy`에서 AccessDenied가 나면 계정 단위 퍼블릭 액세스 차단이 켜져 있는 것이다. S3 콘솔의 "이 계정에 대한 퍼블릭 액세스 차단 설정"에서 퍼블릭 정책 관련 두 항목만 해제하고 다시 실행한다.

캡처: 원본 버킷 객체 목록과 퍼블릭 차단 설정, DynamoDB 테이블과 시험 항목

## 4. 접근 권한 (IAM)

```powershell
# 질문 처리 Lambda 역할
aws iam create-role --role-name deptroom-ask-role --assume-role-policy-document file://infra/iam/lambda-trust-policy.json
aws iam put-role-policy --role-name deptroom-ask-role --policy-name deptroom-ask-policy --policy-document file://infra/iam/ask-lambda-policy.json

# 문서 등록 Lambda 역할 (함수는 3주차에 만든다)
aws iam create-role --role-name deptroom-ingest-role --assume-role-policy-document file://infra/iam/lambda-trust-policy.json
aws iam put-role-policy --role-name deptroom-ingest-role --policy-name deptroom-ingest-policy --policy-document file://infra/iam/ingest-lambda-policy.json

# 운영진 그룹
aws iam create-group --group-name deptroom-operators
aws iam put-group-policy --group-name deptroom-operators --policy-name deptroom-operators-policy --policy-document file://infra/iam/operator-group-policy.json
```

| 대상 | 허용 | 범위 |
|---|---|---|
| deptroom-ask-role | DynamoDB GetItem, Scan / 로그 쓰기 | deptroom-chunks 테이블, deptroom-ask 로그 그룹 |
| deptroom-ingest-role | S3 GetObject / DynamoDB PutItem, DeleteItem, Query, BatchWriteItem / 로그 쓰기 | 원본 버킷, 조각 테이블, deptroom-ingest 로그 그룹 |
| deptroom-operators | S3 ListBucket, PutObject, DeleteObject | 원본 버킷 |

캡처: 각 역할의 권한 정책 JSON 화면

## 5. 테스트 API 배포

```powershell
# Lambda 함수
Compress-Archive -Path lambda/ask/app.py -DestinationPath ask.zip -Force
$acct = aws sts get-caller-identity --query Account --output text
aws lambda create-function --function-name deptroom-ask `
  --runtime python3.12 --handler app.handler --timeout 10 `
  --role arn:aws:iam::${acct}:role/deptroom-ask-role `
  --zip-file fileb://ask.zip `
  --environment file://infra/lambda-env.json
```

역할을 만든 직후에는 "role cannot be assumed" 오류가 날 수 있다. 10초쯤 기다렸다가 다시 실행한다.

API Gateway는 콘솔에서 만든다(화면 캡처를 남기기 좋다).

1. API Gateway > REST API 생성 > 이름 `deptroom-api`, 엔드포인트 유형 리전
2. 리소스 `/ask` 생성 > 메서드 POST > 통합 유형 Lambda 함수, Lambda 프록시 통합 켬, 함수 `deptroom-ask`
3. `/ask` 선택 > CORS 활성화 > Access-Control-Allow-Origin에 웹 버킷 주소 `http://deptroom-web-2022018713.s3-website.ap-northeast-2.amazonaws.com` 입력
4. API 배포 > 새 스테이지 `dev` > 호출 URL 복사

```powershell
$url = "https://<api-id>.execute-api.ap-northeast-2.amazonaws.com/dev/ask"
$body = [System.Text.Encoding]::UTF8.GetBytes('{"question":"학과방에서 뭐 빌릴 수 있어요?"}')
Invoke-RestMethod -Method Post -Uri $url -ContentType "application/json; charset=utf-8" -Body $body | ConvertTo-Json -Depth 5
```

정상이면 `answer`와 함께 `sources`에 `대여품목.txt#1` 문장이 나온다.

웹 화면:

1. `frontend/index.html`의 `API_URL`을 위의 호출 URL로 바꾼다.
2. 업로드한다.
   ```powershell
   aws s3 cp frontend/index.html s3://deptroom-web-2022018713/index.html --content-type "text/html; charset=utf-8"
   ```
3. 브라우저에서 `http://deptroom-web-2022018713.s3-website.ap-northeast-2.amazonaws.com`을 열고 질문을 보낸다. 답변 아래 "근거 보기"를 펼치면 출처 문장이 보인다.

캡처: `Invoke-RestMethod` 응답, 웹 화면 결과(근거 보기 펼친 상태), CloudWatch Logs의 `/aws/lambda/deptroom-ask` 로그(요청 ID, 처리 시간, 상태만 기록됨)

## 6. 마무리

- 수정한 `index.html`을 커밋하고 push한다.
- 이번 주 리소스(S3, DynamoDB 온디맨드, Lambda, API Gateway)는 사용량이 거의 없어 켜 둬도 비용이 거의 나오지 않는다.
- 보고서에 GitHub 주소: https://github.com/zis1089-sudo/aws-rag-chatbot

## 문제가 생기면

| 증상 | 확인할 곳 |
|---|---|
| 웹에서 CORS 오류 | API Gateway CORS의 Origin 주소가 웹 버킷 주소와 정확히 같은지, CORS 설정 후 다시 배포했는지 |
| 응답 500 | CloudWatch Logs의 오류 내용, 함수 환경 변수 TABLE_NAME |
| AccessDeniedException | `ask-lambda-policy.json`의 계정 ID와 테이블 이름 |
| 웹 주소 403 | 웹 버킷 퍼블릭 차단 해제, 버킷 정책, index.html 업로드 경로 |
