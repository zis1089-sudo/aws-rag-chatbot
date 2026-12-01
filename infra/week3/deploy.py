"""3주차 AWS 구성 스크립트 (boto3).

사용법 (저장소 최상위 폴더에서):
  pip install boto3
  python infra/week3/deploy.py network     # VPC, 서브넷, 게이트웨이 엔드포인트, 보안 그룹 (무료, 한 번만)
  python infra/week3/deploy.py ecr         # ECR 저장소 생성, 모델 서버 이미지 빌드·업로드 (Docker 필요)
  python infra/week3/deploy.py ecs         # ECS 클러스터, 실행 역할, 태스크 정의, 대상 그룹 (무료)
  python infra/week3/deploy.py lambdas     # 두 Lambda를 VPC에 배포, S3 이벤트 연결
  python infra/week3/deploy.py up          # [요금 발생] NAT, 내부 ALB, 모델 서버 켜기
  python infra/week3/deploy.py reindex     # 안내문을 다시 올려 문서 등록 실행
  python infra/week3/deploy.py test        # 테스트 질문 12개 실행, 결과 CSV 저장
  python infra/week3/deploy.py logs        # 질문 처리 로그(검색 점수 등) 보기
  python infra/week3/deploy.py threshold 0.45   # 유사도 기준값 바꾸기
  python infra/week3/deploy.py status      # 요금이 나오는 리소스 상태
  python infra/week3/deploy.py down        # 모델 서버, ALB, NAT, Elastic IP 정리 (절전 상태)

만든 리소스 ID는 infra/week3/state.json 에 저장한다(.gitignore 대상).
"""
import base64
import csv
import io
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ---------------- 설정 ----------------
REGION = "ap-northeast-2"
P = "deptroom"
DOCS_BUCKET = "deptroom-docs-2022018713"
WEB_BUCKET = "deptroom-web-2022018713"
TABLE = "deptroom-chunks"
API_URL = "https://zt5sol6pq6.execute-api.ap-northeast-2.amazonaws.com/dev/ask"
WEB_ORIGIN = f"http://{WEB_BUCKET}.s3-website.{REGION}.amazonaws.com"

VPC_CIDR = "10.20.0.0/16"
SUBNETS = {  # 이름: (CIDR, AZ, 퍼블릭 여부)
    "public-a": ("10.20.0.0/24", f"{REGION}a", True),
    "public-c": ("10.20.1.0/24", f"{REGION}c", True),
    "private-a": ("10.20.10.0/24", f"{REGION}a", False),
    "private-c": ("10.20.11.0/24", f"{REGION}c", False),
}
ECR_REPO = f"{P}-model-server"
CLUSTER = f"{P}-cluster"
SERVICE = f"{P}-model-svc"
TASK_FAMILY = f"{P}-model"
TASK_CPU, TASK_MEM = "4096", "8192"   # 4 vCPU, 8GB (CPU 추론 속도를 위해)
EXEC_ROLE = f"{P}-ecs-exec-role"
ALB_NAME = f"{P}-alb"
TG_NAME = f"{P}-model-tg"
ASK_FN, INGEST_FN = f"{P}-ask", f"{P}-ingest"
ASK_ROLE, INGEST_ROLE = f"{P}-ask-role", f"{P}-ingest-role"

ROOT = Path(__file__).resolve().parents[2]
STATE_FILE = Path(__file__).resolve().parent / "state.json"

session = boto3.Session(region_name=REGION)
ec2, elbv2, ecs, ecr = (session.client(x) for x in ("ec2", "elbv2", "ecs", "ecr"))
iam, lam, logs, s3, ddb, sts = (session.client(x) for x in ("iam", "lambda", "logs", "s3", "dynamodb", "sts"))


# ---------------- 공통 ----------------
def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def tags(rtype, name):
    return [{"ResourceType": rtype, "Tags": [{"Key": "Name", "Value": name}, {"Key": "Project", "Value": P}]}]


def step(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def retry(fn, what, tries=8, wait=8, codes=("InvalidParameterValueException", "AccessDeniedException")):
    """IAM 변경 직후처럼 잠시 뒤 성공하는 호출을 재시도한다."""
    for n in range(1, tries + 1):
        try:
            return fn()
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in codes and n < tries:
                step(f"  {what}: {code}, {wait}초 뒤 다시 시도 ({n}/{tries})")
                time.sleep(wait)
                continue
            raise


def find_one(describe, key, filters):
    items = describe(Filters=filters)[key]
    return items[0] if items else None


def by_name(name):
    return [{"Name": "tag:Name", "Values": [name]}]


def account_id():
    return sts.get_caller_identity()["Account"]


# ---------------- network ----------------
def cmd_network():
    st = load_state()
    vpc = find_one(ec2.describe_vpcs, "Vpcs", by_name(f"{P}-vpc"))
    if vpc:
        vpc_id = vpc["VpcId"]
        step(f"VPC 있음: {vpc_id}")
    else:
        vpc_id = ec2.create_vpc(CidrBlock=VPC_CIDR, TagSpecifications=tags("vpc", f"{P}-vpc"))["Vpc"]["VpcId"]
        ec2.get_waiter("vpc_available").wait(VpcIds=[vpc_id])
        step(f"VPC 생성: {vpc_id}")
    ec2.modify_vpc_attribute(VpcId=vpc_id, EnableDnsSupport={"Value": True})
    ec2.modify_vpc_attribute(VpcId=vpc_id, EnableDnsHostnames={"Value": True})
    st["vpc_id"] = vpc_id

    subnets = {}
    for name, (cidr, az, _) in SUBNETS.items():
        full = f"{P}-{name}"
        sn = find_one(ec2.describe_subnets, "Subnets", by_name(full) + [{"Name": "vpc-id", "Values": [vpc_id]}])
        if not sn:
            sn = ec2.create_subnet(VpcId=vpc_id, CidrBlock=cidr, AvailabilityZone=az,
                                   TagSpecifications=tags("subnet", full))["Subnet"]
            step(f"서브넷 생성: {full} {sn['SubnetId']}")
        subnets[name] = sn["SubnetId"]
    st["subnets"] = subnets

    igw = find_one(ec2.describe_internet_gateways, "InternetGateways", by_name(f"{P}-igw"))
    if not igw:
        igw = ec2.create_internet_gateway(TagSpecifications=tags("internet-gateway", f"{P}-igw"))["InternetGateway"]
        ec2.attach_internet_gateway(InternetGatewayId=igw["InternetGatewayId"], VpcId=vpc_id)
        step(f"인터넷 게이트웨이 생성: {igw['InternetGatewayId']}")
    st["igw_id"] = igw["InternetGatewayId"]

    def route_table(name, subnet_names):
        rt = find_one(ec2.describe_route_tables, "RouteTables", by_name(name))
        if not rt:
            rt = ec2.create_route_table(VpcId=vpc_id, TagSpecifications=tags("route-table", name))["RouteTable"]
            step(f"라우팅 테이블 생성: {name}")
        associated = {a.get("SubnetId") for a in rt.get("Associations", [])}
        for sn in subnet_names:
            if subnets[sn] not in associated:
                ec2.associate_route_table(RouteTableId=rt["RouteTableId"], SubnetId=subnets[sn])
        return rt["RouteTableId"]

    public_rt = route_table(f"{P}-public-rt", ["public-a", "public-c"])
    try:
        ec2.create_route(RouteTableId=public_rt, DestinationCidrBlock="0.0.0.0/0", GatewayId=st["igw_id"])
    except ClientError as e:
        if e.response["Error"]["Code"] != "RouteAlreadyExists":
            raise
    private_rt = route_table(f"{P}-private-rt", ["private-a", "private-c"])
    st["public_rt"], st["private_rt"] = public_rt, private_rt

    for svc in ("s3", "dynamodb"):
        name = f"{P}-{svc}-endpoint"
        ep = find_one(ec2.describe_vpc_endpoints, "VpcEndpoints",
                      by_name(name) + [{"Name": "vpc-endpoint-state", "Values": ["available", "pending"]}])
        if not ep:
            ep = ec2.create_vpc_endpoint(VpcEndpointType="Gateway", VpcId=vpc_id,
                                         ServiceName=f"com.amazonaws.{REGION}.{svc}",
                                         RouteTableIds=[private_rt],
                                         TagSpecifications=tags("vpc-endpoint", name))["VpcEndpoint"]
            step(f"게이트웨이 엔드포인트 생성: {svc}")
        st[f"{svc}_endpoint"] = ep["VpcEndpointId"]

    def sg(name, desc):
        g = find_one(ec2.describe_security_groups, "SecurityGroups",
                     [{"Name": "group-name", "Values": [name]}, {"Name": "vpc-id", "Values": [vpc_id]}])
        if g:
            return g["GroupId"]
        gid = ec2.create_security_group(GroupName=name, Description=desc, VpcId=vpc_id,
                                        TagSpecifications=tags("security-group", name))["GroupId"]
        step(f"보안 그룹 생성: {name} {gid}")
        return gid

    lambda_sg = sg(f"{P}-lambda-sg", "Lambda functions (outbound only)")
    alb_sg = sg(f"{P}-alb-sg", "Internal ALB: HTTP 80 from Lambda only")
    model_sg = sg(f"{P}-model-sg", "Model server: 11434 from ALB only")

    def allow(group, port, source):
        try:
            ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": port, "ToPort": port,
                "UserIdGroupPairs": [{"GroupId": source}]}])
        except ClientError as e:
            if e.response["Error"]["Code"] != "InvalidPermission.Duplicate":
                raise

    allow(alb_sg, 80, lambda_sg)
    allow(model_sg, 11434, alb_sg)
    st["sg"] = {"lambda": lambda_sg, "alb": alb_sg, "model": model_sg}
    save_state(st)
    step("network 완료")


# ---------------- ecr ----------------
def cmd_ecr():
    st = load_state()
    try:
        repo = ecr.create_repository(repositoryName=ECR_REPO)["repository"]
        step(f"ECR 저장소 생성: {ECR_REPO}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "RepositoryAlreadyExistsException":
            raise
        repo = ecr.describe_repositories(repositoryNames=[ECR_REPO])["repositories"][0]
    uri = repo["repositoryUri"]
    st["image_uri"] = f"{uri}:latest"
    save_state(st)

    def run(args, **kw):
        step("$ " + " ".join(args))
        subprocess.run(args, check=True, **kw)

    run(["docker", "build", "--platform", "linux/amd64", "-t", f"{ECR_REPO}:latest", str(ROOT / "model-server")])
    auth = ecr.get_authorization_token()["authorizationData"][0]
    user, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
    registry = auth["proxyEndpoint"].replace("https://", "")
    step(f"$ docker login {registry}")
    subprocess.run(["docker", "login", "--username", user, "--password-stdin", registry],
                   input=password.encode(), check=True)
    run(["docker", "tag", f"{ECR_REPO}:latest", st["image_uri"]])
    run(["docker", "push", st["image_uri"]])
    step("ecr 완료")


# ---------------- ecs ----------------
def ensure_role(name, service, managed_policies):
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": service},
                                                     "Action": "sts:AssumeRole"}]}
    try:
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        step(f"IAM 역할 생성: {name}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    for pol in managed_policies:
        iam.attach_role_policy(RoleName=name, PolicyArn=pol)
    return arn


def ensure_log_group(name):
    try:
        logs.create_log_group(logGroupName=name)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceAlreadyExistsException":
            raise
    logs.put_retention_policy(logGroupName=name, retentionInDays=7)


def cmd_ecs():
    st = load_state()
    if "image_uri" not in st or "vpc_id" not in st:
        sys.exit("먼저 network, ecr 를 실행하세요.")
    ecs.create_cluster(clusterName=CLUSTER)
    exec_arn = ensure_role(EXEC_ROLE, "ecs-tasks.amazonaws.com",
                           ["arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"])
    ensure_log_group("/ecs/deptroom-model")
    td = ecs.register_task_definition(
        family=TASK_FAMILY, networkMode="awsvpc", requiresCompatibilities=["FARGATE"],
        cpu=TASK_CPU, memory=TASK_MEM, executionRoleArn=exec_arn,
        runtimePlatform={"cpuArchitecture": "X86_64", "operatingSystemFamily": "LINUX"},
        containerDefinitions=[{
            "name": "ollama", "image": st["image_uri"], "essential": True,
            "portMappings": [{"containerPort": 11434, "protocol": "tcp"}],
            "logConfiguration": {"logDriver": "awslogs", "options": {
                "awslogs-group": "/ecs/deptroom-model", "awslogs-region": REGION,
                "awslogs-stream-prefix": "ollama"}},
        }])["taskDefinition"]
    st["task_def"] = td["taskDefinitionArn"]
    step(f"태스크 정의 등록: {td['taskDefinitionArn'].split('/')[-1]}")

    try:
        tg = elbv2.describe_target_groups(Names=[TG_NAME])["TargetGroups"][0]
    except ClientError:
        tg = elbv2.create_target_group(
            Name=TG_NAME, Protocol="HTTP", Port=11434, VpcId=st["vpc_id"], TargetType="ip",
            HealthCheckProtocol="HTTP", HealthCheckPath="/", HealthCheckIntervalSeconds=15,
            HealthCheckTimeoutSeconds=5, HealthyThresholdCount=2, UnhealthyThresholdCount=3,
            Matcher={"HttpCode": "200"})["TargetGroups"][0]
        step(f"대상 그룹 생성: {TG_NAME}")
    st["tg_arn"] = tg["TargetGroupArn"]
    save_state(st)
    step("ecs 완료")


# ---------------- lambdas ----------------
def zip_code(path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(path, "app.py")
    return buf.getvalue()


def wait_fn(name):
    lam.get_waiter("function_updated_v2").wait(FunctionName=name, WaiterConfig={"Delay": 5, "MaxAttempts": 60})


def set_env(name, updates):
    env = lam.get_function_configuration(FunctionName=name).get("Environment", {}).get("Variables", {})
    env.update(updates)
    retry(lambda: lam.update_function_configuration(FunctionName=name, Environment={"Variables": env}),
          f"{name} 환경 변수", codes=("ResourceConflictException",))
    wait_fn(name)


def cmd_lambdas():
    st = load_state()
    if "sg" not in st:
        sys.exit("먼저 network 를 실행하세요.")
    vpc_cfg = {"SubnetIds": [st["subnets"]["private-a"], st["subnets"]["private-c"]],
               "SecurityGroupIds": [st["sg"]["lambda"]]}
    vpc_policy = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
    for role in (ASK_ROLE, INGEST_ROLE):
        iam.attach_role_policy(RoleName=role, PolicyArn=vpc_policy)
    model_url = st.get("model_url", "")
    acct = account_id()

    # 질문 처리 함수: 코드 교체 + VPC 연결
    lam.update_function_code(FunctionName=ASK_FN, ZipFile=zip_code(ROOT / "lambda/ask/app.py"))
    wait_fn(ASK_FN)
    env = lam.get_function_configuration(FunctionName=ASK_FN).get("Environment", {}).get("Variables", {})
    env.update({"TABLE_NAME": TABLE, "ALLOW_ORIGIN": WEB_ORIGIN, "MODEL_URL": model_url,
                "EMBED_MODEL": "bge-m3", "CHAT_MODEL": "exaone3.5:2.4b",
                "TOP_K": "7", "MIN_SCORE": env.get("MIN_SCORE", "0.5"),
                "MODEL_TIMEOUT": "22"})
    retry(lambda: lam.update_function_configuration(FunctionName=ASK_FN, Timeout=28, MemorySize=256,
                                                    VpcConfig=vpc_cfg, Environment={"Variables": env}),
          "질문 처리 함수 VPC 연결")
    wait_fn(ASK_FN)
    step(f"{ASK_FN}: 코드 교체, VPC 연결 완료")

    # 문서 등록 함수: 생성 또는 갱신
    ensure_log_group(f"/aws/lambda/{INGEST_FN}")
    ingest_env = {"Variables": {"TABLE_NAME": TABLE, "MODEL_URL": model_url, "EMBED_MODEL": "bge-m3"}}
    code = zip_code(ROOT / "lambda/ingest/app.py")
    try:
        lam.get_function(FunctionName=INGEST_FN)
        lam.update_function_code(FunctionName=INGEST_FN, ZipFile=code)
        wait_fn(INGEST_FN)
        retry(lambda: lam.update_function_configuration(FunctionName=INGEST_FN, Timeout=120, MemorySize=256,
                                                        VpcConfig=vpc_cfg, Environment=ingest_env),
              "문서 등록 함수 설정")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        role_arn = iam.get_role(RoleName=INGEST_ROLE)["Role"]["Arn"]
        retry(lambda: lam.create_function(FunctionName=INGEST_FN, Runtime="python3.12", Role=role_arn,
                                          Handler="app.handler", Code={"ZipFile": code}, Timeout=120,
                                          MemorySize=256, Environment=ingest_env, VpcConfig=vpc_cfg),
              "문서 등록 함수 생성")
        lam.get_waiter("function_active_v2").wait(FunctionName=INGEST_FN)
        step(f"{INGEST_FN}: 생성")
    wait_fn(INGEST_FN)
    ingest_arn = lam.get_function(FunctionName=INGEST_FN)["Configuration"]["FunctionArn"]

    try:
        lam.add_permission(FunctionName=INGEST_FN, StatementId="s3-docs-bucket", Action="lambda:InvokeFunction",
                           Principal="s3.amazonaws.com", SourceArn=f"arn:aws:s3:::{DOCS_BUCKET}",
                           SourceAccount=acct)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise
    retry(lambda: s3.put_bucket_notification_configuration(Bucket=DOCS_BUCKET, NotificationConfiguration={
        "LambdaFunctionConfigurations": [{
            "Id": "ingest-txt", "LambdaFunctionArn": ingest_arn,
            "Events": ["s3:ObjectCreated:*", "s3:ObjectRemoved:*"],
            "Filter": {"Key": {"FilterRules": [{"Name": "suffix", "Value": ".txt"}]}}}]}),
          "S3 이벤트 연결", codes=("InvalidArgument",))
    step("S3 원본 버킷 → 문서 등록 함수 이벤트 연결 완료")
    step("lambdas 완료")


# ---------------- up / down ----------------
def active_nat(st):
    return find_one(ec2.describe_nat_gateways, "NatGateways",
                    by_name(f"{P}-nat") + [{"Name": "state", "Values": ["pending", "available"]}])


def get_alb():
    try:
        return elbv2.describe_load_balancers(Names=[ALB_NAME])["LoadBalancers"][0]
    except ClientError:
        return None


def service_status():
    s = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    return s[0] if s and s[0]["status"] != "INACTIVE" else None


def cmd_up():
    st = load_state()
    for k in ("vpc_id", "tg_arn", "task_def"):
        if k not in st:
            sys.exit("먼저 network, ecr, ecs, lambdas 를 실행하세요.")
    t0 = time.time()

    nat = active_nat(st)
    if not nat:
        eip = ec2.allocate_address(Domain="vpc", TagSpecifications=tags("elastic-ip", f"{P}-nat-eip"))
        st["eip_alloc"] = eip["AllocationId"]
        save_state(st)
        nat = ec2.create_nat_gateway(SubnetId=st["subnets"]["public-a"], AllocationId=eip["AllocationId"],
                                     TagSpecifications=tags("natgateway", f"{P}-nat"))["NatGateway"]
        step(f"NAT 게이트웨이 생성 중: {nat['NatGatewayId']} (1~2분)")
    ec2.get_waiter("nat_gateway_available").wait(NatGatewayIds=[nat["NatGatewayId"]])
    st["nat_id"] = nat["NatGatewayId"]
    try:
        ec2.replace_route(RouteTableId=st["private_rt"], DestinationCidrBlock="0.0.0.0/0", NatGatewayId=st["nat_id"])
    except ClientError:
        ec2.create_route(RouteTableId=st["private_rt"], DestinationCidrBlock="0.0.0.0/0", NatGatewayId=st["nat_id"])
    step("NAT 준비, 프라이빗 라우팅 연결")

    alb = get_alb()
    if not alb:
        alb = elbv2.create_load_balancer(
            Name=ALB_NAME, Scheme="internal", Type="application", IpAddressType="ipv4",
            Subnets=[st["subnets"]["private-a"], st["subnets"]["private-c"]],
            SecurityGroups=[st["sg"]["alb"]])["LoadBalancers"][0]
        step("내부 ALB 생성 중 (2~3분)")
    elbv2.get_waiter("load_balancer_available").wait(LoadBalancerArns=[alb["LoadBalancerArn"]])
    if not elbv2.describe_listeners(LoadBalancerArn=alb["LoadBalancerArn"])["Listeners"]:
        elbv2.create_listener(LoadBalancerArn=alb["LoadBalancerArn"], Protocol="HTTP", Port=80,
                              DefaultActions=[{"Type": "forward", "TargetGroupArn": st["tg_arn"]}])
    st["alb_arn"], st["model_url"] = alb["LoadBalancerArn"], f"http://{alb['DNSName']}"
    save_state(st)
    step(f"ALB 준비: {st['model_url']}")

    svc = service_status()
    net = {"awsvpcConfiguration": {"subnets": [st["subnets"]["private-a"], st["subnets"]["private-c"]],
                                   "securityGroups": [st["sg"]["model"]], "assignPublicIp": "DISABLED"}}
    if svc:
        ecs.update_service(cluster=CLUSTER, service=SERVICE, desiredCount=1, taskDefinition=st["task_def"])
    else:
        ecs.create_service(cluster=CLUSTER, serviceName=SERVICE, taskDefinition=st["task_def"], desiredCount=1,
                           launchType="FARGATE", networkConfiguration=net, healthCheckGracePeriodSeconds=600,
                           loadBalancers=[{"targetGroupArn": st["tg_arn"], "containerName": "ollama",
                                           "containerPort": 11434}])
    step("모델 서버 시작 중 (이미지 내려받기 + 모델 예열, 3~8분)")
    deadline = time.time() + 15 * 60
    while time.time() < deadline:
        health = elbv2.describe_target_health(TargetGroupArn=st["tg_arn"])["TargetHealthDescriptions"]
        states = [h["TargetHealth"]["State"] for h in health]
        if "healthy" in states:
            break
        step(f"  대상 상태: {states or '등록 대기'}")
        time.sleep(20)
    else:
        sys.exit("15분 안에 모델 서버가 healthy가 되지 않았습니다. ECS 콘솔과 /ecs/deptroom-model 로그를 확인하세요.")

    for fn in (ASK_FN, INGEST_FN):
        set_env(fn, {"MODEL_URL": st["model_url"]})
    step(f"up 완료 ({(time.time() - t0) / 60:.1f}분). 모델 예열이 끝날 때까지 1~2분 더 기다린 뒤 질문하세요.")
    step("작업이 끝나면 반드시: python infra/week3/deploy.py down")


def cmd_down():
    st = load_state()
    svc = service_status()
    if svc:
        ecs.update_service(cluster=CLUSTER, service=SERVICE, desiredCount=0)
        ecs.delete_service(cluster=CLUSTER, service=SERVICE, force=True)
        step("모델 서버 서비스 삭제 요청")

    alb = get_alb()
    if alb:
        elbv2.delete_load_balancer(LoadBalancerArn=alb["LoadBalancerArn"])
        step("ALB 삭제 중")
        elbv2.get_waiter("load_balancers_deleted").wait(LoadBalancerArns=[alb["LoadBalancerArn"]])
        step("ALB 삭제 완료")

    nat = active_nat(st)
    if nat:
        ec2.delete_nat_gateway(NatGatewayId=nat["NatGatewayId"])
        step("NAT 게이트웨이 삭제 중 (1~2분)")
        while True:
            s = ec2.describe_nat_gateways(NatGatewayIds=[nat["NatGatewayId"]])["NatGateways"][0]["State"]
            if s == "deleted":
                break
            time.sleep(10)
        step("NAT 게이트웨이 삭제 완료")
    for addr in ec2.describe_addresses(Filters=by_name(f"{P}-nat-eip"))["Addresses"]:
        ec2.release_address(AllocationId=addr["AllocationId"])
        step(f"Elastic IP 해제: {addr['PublicIp']}")
    try:
        ec2.delete_route(RouteTableId=st["private_rt"], DestinationCidrBlock="0.0.0.0/0")
    except (ClientError, KeyError):
        pass

    if svc:
        ecs.get_waiter("services_inactive").wait(cluster=CLUSTER, services=[SERVICE])
    st.pop("model_url", None)
    st.pop("alb_arn", None)
    st.pop("nat_id", None)
    st.pop("eip_alloc", None)
    save_state(st)
    for fn in (ASK_FN, INGEST_FN):
        try:
            set_env(fn, {"MODEL_URL": ""})
        except ClientError:
            pass
    step("down 완료: 시간당 요금이 나오는 리소스(NAT, Elastic IP, ALB, Fargate)를 모두 정리했습니다.")


def cmd_status():
    st = load_state()
    nat = active_nat(st)
    alb = get_alb()
    svc = service_status()
    eips = ec2.describe_addresses(Filters=by_name(f"{P}-nat-eip"))["Addresses"]
    print(f"NAT 게이트웨이 : {nat['State'] if nat else '없음'}")
    print(f"Elastic IP     : {', '.join(a['PublicIp'] for a in eips) or '없음'}")
    print(f"내부 ALB       : {alb['State']['Code'] if alb else '없음'}")
    if svc:
        print(f"모델 서버      : 원하는 수 {svc['desiredCount']}, 실행 중 {svc['runningCount']}")
    else:
        print("모델 서버      : 서비스 없음")
    if "tg_arn" in st:
        h = elbv2.describe_target_health(TargetGroupArn=st["tg_arn"])["TargetHealthDescriptions"]
        print(f"대상 상태      : {[x['TargetHealth']['State'] for x in h] or '대상 없음'}")
    for fn in (ASK_FN, INGEST_FN):
        try:
            v = lam.get_function_configuration(FunctionName=fn).get("Environment", {}).get("Variables", {})
            print(f"{fn:15}: MODEL_URL={v.get('MODEL_URL') or '(비어 있음)'}  MIN_SCORE={v.get('MIN_SCORE', '-')}")
        except ClientError:
            print(f"{fn:15}: 없음")
    billing = bool(nat or alb or eips or (svc and svc["desiredCount"] > 0))
    print("\n시간당 요금 발생 중" if billing else "\n절전 상태 (시간당 요금 없음)")


# ---------------- reindex / test / logs / threshold ----------------
def cmd_reindex():
    files = sorted((ROOT / "data").glob("*.txt"))
    for f in files:
        s3.upload_file(str(f), DOCS_BUCKET, f.name, ExtraArgs={"ContentType": "text/plain; charset=utf-8"})
        step(f"업로드: {f.name}")
    step("문서 등록 함수가 처리하기를 기다리는 중...")
    expected = sum(len([l for l in f.read_text(encoding="utf-8-sig").splitlines() if l.strip()]) for f in files)
    for _ in range(18):
        time.sleep(10)
        items = ddb.scan(TableName=TABLE, ProjectionExpression="source_id, embedding")["Items"]
        with_vec = [i for i in items if "embedding" in i]
        step(f"  조각 {len(items)}개 중 벡터 있음 {len(with_vec)}개 (기대 {expected}개)")
        if len(with_vec) >= expected and len(items) == expected:
            step("reindex 완료")
            return
    print("시간 안에 끝나지 않았습니다. CloudWatch /aws/lambda/deptroom-ingest 로그를 확인하세요.")


def post(question):
    req = urllib.request.Request(API_URL, data=json.dumps({"question": question}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=40) as res:
            return res.status, json.loads(res.read().decode("utf-8")), time.time() - t
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return e.code, body, time.time() - t


def cmd_test():
    rows = list(csv.DictReader((ROOT / "tests/test_questions.csv").open(encoding="utf-8-sig")))
    out = []
    for r in rows:
        code, body, secs = post(r["질문"])
        got = ";".join(s["source_id"] for s in body.get("sources", []))
        expected = r["기대 출처 ID"].strip()
        if r["유형"] == "근거 없음":
            ok = body.get("status") == "no_evidence"
        else:
            ok = code == 200 and bool(got) and all(e in got for e in expected.split(";") if e)
        out.append({"id": r["id"], "유형": r["유형"], "질문": r["질문"], "HTTP": code, "상태": body.get("status", ""),
                    "답변": body.get("answer") or body.get("error") or body.get("message", ""),
                    "출처": got, "기대 출처": expected, "판정": "통과" if ok else "확인 필요",
                    "답 내용 판정": "",  # 판정은 출처만 보므로, 답 내용은 사람이 확인해 적는다.
                    "응답 시간(초)": f"{secs:.1f}"})
        print(f"{r['id']} [{out[-1]['판정']}] {secs:5.1f}s HTTP {code} {out[-1]['답변'][:60]} | {got}")
    path = ROOT / "tests" / f"results-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    passed = sum(1 for o in out if o["판정"] == "통과")
    print(f"\n{passed}/{len(out)} 통과, 결과 저장: {path.relative_to(ROOT)}")


def cmd_logs(minutes=30):
    start = int((time.time() - minutes * 60) * 1000)
    for group in (f"/aws/lambda/{ASK_FN}", f"/aws/lambda/{INGEST_FN}"):
        print(f"== {group} (최근 {minutes}분)")
        try:
            pages = logs.get_paginator("filter_log_events").paginate(logGroupName=group, startTime=start)
            evs = [e for page in pages for e in page["events"]]
        except ClientError as e:
            print(f"  {e.response['Error']['Code']}")
            continue
        for e in evs:
            msg = e["message"].strip()
            if msg.startswith("[INFO]") and "{" in msg:  # Lambda 로거 형식: [INFO] 시각 요청ID {JSON}
                msg = msg[msg.index("{"):]
            if msg.startswith("{") or "ERROR" in msg or "Task timed out" in msg or "Traceback" in msg:
                print("  " + msg[:300])


def cmd_threshold(value):
    float(value)
    set_env(ASK_FN, {"MIN_SCORE": str(value)})
    step(f"MIN_SCORE = {value}")


COMMANDS = {"network": cmd_network, "ecr": cmd_ecr, "ecs": cmd_ecs, "lambdas": cmd_lambdas, "up": cmd_up,
            "down": cmd_down, "status": cmd_status, "reindex": cmd_reindex, "test": cmd_test,
            "logs": cmd_logs, "threshold": cmd_threshold}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    args = sys.argv[2:]
    if sys.argv[1] == "logs" and args:
        args = [int(args[0])]
    COMMANDS[sys.argv[1]](*args)
