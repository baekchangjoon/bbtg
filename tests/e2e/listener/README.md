# 리스너(Kafka/RabbitMQ) 블랙박스 E2E 수용 테스트

`run_e2e.py`는 리스너(Kafka/RabbitMQ) 블랙박스 지원 기능의 외부 루프 수용 테스트다. 각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식으로 출력하며, REQ-ID는 하위 기준 단위(예: `REQ-219b`)다. 요구 기능이 구현되기 전에는 FAIL(red)이 정상이며, 단언을 약화해 통과시키지 않는다.

## 전제

- Docker, JDK 17, Maven이 설치되어 있어야 한다. JDK는 `BBTG_E2E_JAVA_HOME`으로 지정할 수 있다.
- 포트 13307(MySQL), 9091(WireMock), 19092(Kafka), 5673/15673(RabbitMQ)이 비어 있어야 한다. 하나라도 사용 중이면 스크립트가 실패한다.
- `examples/listener/`(고정 산출물)가 있어야 한다. 없으면 워크스페이스가 필요한 케이스는 모두 FAIL로 기록하고 Docker는 호출하지 않는다.
- E2E-L14, L15, L16, docs_check는 워크스페이스를 만들지 않는다. L16은 하위 E2E를 서브프로세스로 실행하므로 Docker가 필요하다.
- 소요 시간 단축: L16 의 비-Docker 회귀(run_tests·run_selftests·compileall)는 실행 시작 때 백그라운드로 돌고 L16 에서 판정한다. `--all` 에서는 L3·L4·L5·L17 의 공유 모드 4클래스를 실행기 1회로 함께 돌리고 클래스별 surefire 결과로 판정한다(단독 케이스는 그 클래스만 실행). `--bundle` 을 주면 `--all` 이 아니어도 묶음으로 판정한다. 묶음·단독 모두 호출 직전에 surefire 리포트를 지우고, 묶음 결과는 클래스별 최소 테스트 수(5/5/3/3)와 실행기 실패 집계가 XML 과 맞을 때만 쓴다. 리포트 선택·병합 함수는 `python3 tests/e2e/listener/run_e2e.py --self-check`(Docker 불필요)로 검사한다.
- 이 스크립트가 compose 인프라(`db wiremock kafka rabbitmq`)를 직접 올리고, 모든 종료 경로에서 `down -v --remove-orphans`로 내린다. 실행기는 항상 `--keep-infra`로 호출한다.

## 실행

```bash
python3 tests/e2e/listener/run_e2e.py --all                 # 전체 (상한 2700초, REQ-268 — 2026-10-21 개정)
python3 tests/e2e/listener/run_e2e.py --case E2E-L14        # 단일 케이스 (여러 번 지정 가능)
python3 tests/e2e/listener/run_e2e.py --case docs_check     # README·plugin.json·ci.yml·지시서·라우팅 점검
python3 tests/e2e/listener/run_e2e.py --all --keep          # 스크래치 저장소 보존
```

알 수 없는 케이스 키는 종료 코드 2다. 결과는 `.bbtg/artifacts/e2e/listener-<시각>.json`에 저장된다. 하나라도 FAIL이면 종료 코드는 1이다. 종료 시 이 run의 컨테이너, `orderdb_T<RUN_ID>*` 스키마, `.T<RUN_ID>` 브로커 자원이 남아 있으면 FAIL로 기록한다.

## 케이스와 REQ 대응

| 케이스 | 주요 REQ | 내용 |
|---|---|---|
| E2E-L1 | 256 | 고정 산출물 존재, `check-test-code --profile listener` 전부 exit 0, 지원 클래스 컴파일 |
| E2E-L2 | 231, 235e, 266 | 비-diagnostic 리스너 7개 전체 green(20건 이상), 커버리지 70% 이상, assess-mutation PASS 기록 |
| E2E-L3 | 219b, 221d, 258 | Kafka shared_correlated: happy, invalid→DLT, poison→DLT, duplicate |
| E2E-L4 | 221b, 259 | Kafka 재시도(WireMock 요청 수 3/2)와 `payment-results` 회신 |
| E2E-L5 | 224a, 224c, 260 | Rabbit shared_correlated: happy, invalid→DLQ |
| E2E-L6 | 226, 227c, 228d, 229b, 261 | Kafka isolated_instance 병렬도 4 × 3회, 토픽·group 잔존 0, `stats-svc` 멤버 수 불변 |
| E2E-L7 | 226, 227c, 229b, 262 | Rabbit isolated_instance, `.T<RUN_ID>` 큐 잔존 0 |
| E2E-L8 | 263 | serialized(AuditListener) 4개 테스트 run record 구간 비중첩 |
| E2E-L9 | 232d, 264 | 공유 병렬도 4 × 5회(`max_concurrency` 3 이상), Rabbit 공유 경로 4클래스 × 3회 |
| E2E-L10 | 253b, 253c | 스케줄 발행 관측(`OutboxPublisher` 주입 + `KafkaProbe.awaitRecord`), `stock.q` 소비자 1 이하 |
| E2E-L11 | 220c, 223c | 장벽 정확성 diagnostic(Kafka·Rabbit 각 `@RepeatedTest(10)` 순차, 실행기 호출 1회씩) 오판 0 |
| E2E-L12 | 237b | SIGINT 후 컨테이너·스키마·토픽·group·큐 잔존 0, exit ≠ 0 |
| E2E-L13 | 236c | `close()` 우회 → exit 4 + 토픽명 출력 + 미삭제(스크립트가 직접 삭제) |
| E2E-L14 | 202d, 203d, 209b, 209c, 211, 213, 214 | 정적 전용 소스 `--list` 판정표, `CouponListener` terminal_topic |
| E2E-L15 | 254, 255, 257 | README KO/EN, plugin.json 1.4.0, ci.yml 주석, 지시서·라우팅 문구 |
| E2E-L16 | 238b, 257e, 267 | 2차 S1·S11·S12, 1차 B8·docs_check, run_tests 60/60, run_selftests 19/19, compileall |
| E2E-L17 | 265 | terminal_topic(CouponListener) 성공·만료 |
| E2E-L18 | 221c, 222b | unroutable·Kafka 미수신 diagnostic 2건 |
| E2E-L19 | 232c, 233d | `--ready-timeout 1` → exit 3, 이전 메시지 잔존(LAG>0) → exit 3 |
| docs_check | 254, 255, 257 | E2E-L15와 같은 점검(라벨만 다름) |

## 한계

- 고정 산출물이 계약을 만족하는지 검증한다. LLM이 테스트를 생성하는 과정 자체는 검증하지 않는다.
- 테스트 클래스·메서드 이름(`happyPath`, `retryThenDlt` 등)은 접두어로 찾는다. 고정 산출물 생성(Task 11) 후 실제 이름에 맞춰 판정을 보정할 수 있으나, 단언 약화는 금지한다.
- 스키마 격리는 MySQL/MariaDB 범위다.
