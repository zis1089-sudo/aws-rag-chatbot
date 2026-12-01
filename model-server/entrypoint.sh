#!/bin/sh
# Ollama 서버를 띄운 뒤 두 모델을 메모리에 올려 둔다(첫 질문이 느려지는 것을 막는 예열).
ollama serve &
pid=$!

until curl -sf http://127.0.0.1:11434/ > /dev/null; do sleep 1; done
echo "ollama is up, warming models..."

curl -sf http://127.0.0.1:11434/api/embed \
  -d '{"model":"bge-m3","input":"warmup","keep_alive":-1}' > /dev/null \
  && echo "bge-m3 loaded"
curl -sf http://127.0.0.1:11434/api/generate \
  -d '{"model":"exaone3.5:2.4b","prompt":"hi","stream":false,"keep_alive":-1,"options":{"num_predict":1}}' > /dev/null \
  && echo "exaone3.5:2.4b loaded"

wait $pid
