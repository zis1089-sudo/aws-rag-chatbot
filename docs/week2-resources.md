# 2주차 생성 리소스

리전: ap-northeast-2 (서울). 구성 절차는 [week2-setup.md](week2-setup.md)의 4~6단계다. API Gateway는 콘솔 대신 AWS CLI로 구성했다.

| 서비스 | 리소스 이름 | 주요 설정 | ID 또는 주소 |
|---|---|---|---|
| IAM 역할 | deptroom-ask-role | 인라인 정책 deptroom-ask-policy: 조각 테이블 GetItem·Scan, deptroom-ask 로그 쓰기 | `arn:aws:iam::993191530399:role/deptroom-ask-role` |
| IAM 역할 | deptroom-ingest-role | 인라인 정책 deptroom-ingest-policy: 원본 버킷 GetObject, 조각 테이블 PutItem·DeleteItem·Query·BatchWriteItem, deptroom-ingest 로그 쓰기 | `arn:aws:iam::993191530399:role/deptroom-ingest-role` |
| IAM 그룹 | deptroom-operators | 인라인 정책 deptroom-operators-policy: 원본 버킷 ListBucket·PutObject·DeleteObject | `arn:aws:iam::993191530399:group/deptroom-operators` |
| CloudWatch Logs | /aws/lambda/deptroom-ask | 보관 기간 7일 | 로그 그룹 `/aws/lambda/deptroom-ask` |
| Lambda | deptroom-ask | python3.12, 핸들러 app.handler, 제한 시간 10초, 환경 변수 TABLE_NAME·ALLOW_ORIGIN | `arn:aws:lambda:ap-northeast-2:993191530399:function:deptroom-ask` |
| API Gateway | deptroom-api | REST API(리전), /ask에 POST(Lambda 프록시)와 OPTIONS(CORS), 스테이지 dev | API ID `zt5sol6pq6`<br>호출 URL `https://zt5sol6pq6.execute-api.ap-northeast-2.amazonaws.com/dev/ask` |
| S3 객체 | deptroom-web-2022018713/index.html | Content-Type `text/html; charset=utf-8` | 웹사이트 `http://deptroom-web-2022018713.s3-website.ap-northeast-2.amazonaws.com` |
