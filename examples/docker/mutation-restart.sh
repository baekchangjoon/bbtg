#!/usr/bin/env bash
# assess-mutation 용 SUT 재기동 스크립트 — 변형된 소스로 fat JAR 재빌드 → app 이미지 재빌드 → app 컨테이너 재기동 → health 대기
# 전제: JAVA_HOME 이 JDK 17 을 가리킨다. compose project 는 bbtg-example-run 으로 고정.
set -euo pipefail
cd "$(dirname "$0")/.."
mvn -q -o -DskipTests package
docker compose -p bbtg-example-run -f docker/docker-compose.yml up -d --build app >/dev/null 2>&1
for i in $(seq 1 40); do
  if curl -s -o /dev/null http://localhost:8080/OrderApi/; then exit 0; fi
  sleep 3
done
echo "app health timeout" >&2; exit 1
