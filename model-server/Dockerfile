# 모델 서버: Ollama + BGE-M3(임베딩) + EXAONE 3.5 2.4B(생성)
# 모델을 이미지 안에 미리 넣어 두어, Fargate 태스크가 뜰 때마다 모델을 내려받지 않게 한다.
FROM ollama/ollama:latest

# 헬스 체크와 예열(warm-up)에 쓸 curl
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV OLLAMA_HOST=0.0.0.0:11434 \
    OLLAMA_KEEP_ALIVE=-1 \
    OLLAMA_MAX_LOADED_MODELS=2 \
    OLLAMA_NUM_PARALLEL=1

# 빌드할 때 모델 두 개를 내려받아 이미지에 포함한다.
RUN ollama serve > /tmp/ollama-build.log 2>&1 & \
    pid=$!; \
    until curl -sf http://127.0.0.1:11434/ > /dev/null; do sleep 1; done; \
    ollama pull bge-m3 && ollama pull exaone3.5:2.4b; \
    status=$?; kill $pid; exit $status

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 11434
ENTRYPOINT ["/entrypoint.sh"]
