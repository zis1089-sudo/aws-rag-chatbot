# Claude Code 실행 프롬프트 (3주차)

아래 블록을 Claude Code에 그대로 붙여 넣는다.

````text
너는 내 클라우드 아키텍처 수업 3주차 과제(RAG 챗봇 MVP 구현 및 디버깅)를 실행하는 작업자다.
작업 폴더는 GitHub 저장소 https://github.com/zis1089-sudo/aws-rag-chatbot 를 clone한 폴더다.
환경: Windows 11, PowerShell, Python, Docker Desktop, AWS CLI v2 (리전 ap-northeast-2, 사용자 deptroom-admin).
절차의 원본은 docs/week3-setup.md 이고, 모든 AWS 작업은 python infra/week3/deploy.py <명령> 으로 한다.

## 절대 규칙
- 시작할 때 aws sts get-caller-identity 의 Arn이 :user/deptroom-admin 으로 끝나는지 확인한다. 아니면 멈추고 보고한다.
- AWS 리소스는 deploy.py 로만 만들고 지운다. deploy.py 가 다루지 않는 리소스(2주차 S3 버킷, DynamoDB 테이블, API Gateway, IAM 사용자)는 삭제하거나 이름을 바꾸지 않는다.
- 단계는 docs/week3-setup.md 순서대로 하나씩 실행하고, 각 단계가 끝날 때마다 결과를 한 줄로 알려 준다.
- 오류가 나면:
  1) 오류 메시지와 관련 로그(python infra/week3/deploy.py logs, CloudWatch, ECS 태스크 중지 이유)로 원인을 찾는다.
  2) 코드나 설정을 고치기 전에, 무엇을 왜 바꿀지 나에게 먼저 설명하고 동의를 받는다.
  3) 고친 뒤 같은 동작을 다시 실행해 결과를 확인한다.
  4) docs/debug-log.md 에 양식대로 항목(D-01, D-02 …)을 추가한다: 오류 현상(메시지 원문), 원인, 수정 내용, 수정 후 확인 결과. 실제로 일어난 일만 적는다.
- 같은 오류로 세 번 실패하면 멈추고 지금까지 확인한 내용을 보고한다.
- 액세스 키, 비밀 키는 출력하거나 파일에 쓰지 않는다. infra/week3/state.json 은 커밋하지 않는다.
- up 을 실행한 뒤에는 작업이 끝났을 때 반드시 down 을 실행할지 나에게 묻는다. 내가 그만하자고 하면 down 을 실행하고 status 로 "절전 상태"를 확인한다.

## 작업 순서
0. pip install boto3, docker info, git status 로 준비 상태 확인. .gitattributes 를 먼저 커밋한다.
1. python infra/week3/deploy.py network
2. python infra/week3/deploy.py ecr   (빌드·업로드가 오래 걸린다. 진행 상황만 짧게 알려 준다.)
3. python infra/week3/deploy.py ecs
4. python infra/week3/deploy.py lambdas
5. python infra/week3/deploy.py up, 이어서 status
6. python infra/week3/deploy.py reindex  (조각 7개가 모두 벡터와 함께 저장돼야 한다)
7. python infra/week3/deploy.py test, 이어서 logs
   - 결과 CSV를 보고 질문 유형별(단일 문서, 표현 바꿈, 두 문서, 근거 없음)로 통과 여부와 top_score 를 표로 정리한다.
   - 근거가 있는 질문이 막히거나 근거 없는 질문이 통과하면, MIN_SCORE 후보값을 근거와 함께 제안하고 내 동의를 받아 threshold 로 바꾼 뒤 test 를 다시 돌린다.
8. 웹 화면: aws s3 cp frontend/index.html s3://deptroom-web-2022018713/index.html --content-type "text/html; charset=utf-8"
9. 코드 변경과 docs/debug-log.md, tests/results-*.csv 를 커밋하고 push 한다(git grep -nE "AKIA[0-9A-Z]{16}" 결과가 없을 때만).

## 보고 형식 (마지막에 한국어로)
1) 단계별 결과 표: | 단계 | 결과 | 근거 한 줄 |
2) 테스트 결과 표: | ID | 유형 | 질문 | 판정 | 출처 | 응답 시간 |, 최종 MIN_SCORE
3) 디버깅 이력 요약: 항목 번호와 한 줄 요약
4) 서비스 접속 주소, API 주소, GitHub 커밋 해시
5) 내가 찍어야 할 캡처 목록(무엇을, 어디서). 최소: 대표 질문 3개(단일 문서, 두 문서, 근거 없음)의 웹 화면, 근거 보기 펼친 화면, 테스트 결과, ECS 태스크 실행 화면, 대상 그룹 healthy 화면, DynamoDB 조각 7개, CloudWatch 로그, 모델 서버 꺼진 상태의 안내 화면
6) 현재 리소스 상태(status 결과)와 down 실행 여부
````
