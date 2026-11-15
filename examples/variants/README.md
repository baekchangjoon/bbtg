# bbtg 고정 산출물 — 빌드·Java/Spring 버전·멀티 모듈 variants (4d)

이 디렉터리는 `tests/variants/<이름>/` fixture 10개에 bbtg 배치 파이프라인을 실제로 돌려 얻은 고정 산출물이다.
`tests/e2e/variants/run_e2e.py`(E2E-V1~V8)와 자식 하네스(`tests/e2e/{batch,scheduled}/run_e2e.py --fixture`,
`tests/e2e/forms/run_e2e.py --fixture-map`)가 fixture를 스크래치로 복사한 뒤 이 디렉터리를 덮어 쓰고 실행한다.

생성 테스트는 기준 fixture의 고정 산출물(`examples/batch`·`examples/scheduled`·`examples/forms/{f2,f3,f8,f9}`)을
Java 8 문법(`J8.listOf`·`J8.mapOf`·`J8.readAllBytes` 등)으로 다시 쓴 것이다. 지원 클래스(`BatchLauncher`·`ScheduledLauncher`·`J8`·`J8Http` 등)는
현재 템플릿 사본이며 첫 줄 `package` 만 다르다. 모든 테스트 파일은
`check-test-code --java-release <N> --runtime-json …`에서 위반이 없다.

## fixture별 내용

| 디렉터리 | 기준 산출물 | 빌드 · 런타임 · Java | 테스트 위치 | E2E |
|---|---|---|---|---|
| `springboot2-batch` | `examples/batch` | Maven · Boot 2.7 / Batch 4.3 · 8 | `src/test/java` | V1 |
| `springboot2-scheduled` | `examples/scheduled` (+ `lock-mode/`) | Maven · Boot 2.7 · 8 | `src/test/java` | V8 |
| `spring5-batch-plain` | `examples/forms/f2` | Maven · Spring 5 / Batch 4 · 11 | `src/test/java` | V2 |
| `spring5-quartz-plain` | `examples/forms/f3` | Maven · Spring 5 + Quartz · 11 | `src/test/java` | V2 |
| `gradle-batch-plain` | `examples/forms/f2` (소스 그대로) | Gradle · Spring 6 · 17 | `src/test/java` | V3 |
| `gradle-java-executor` | `examples/forms/f8` (소스 그대로) | Gradle · plain Java · 21 | `src/test/java` | V3 |
| `multimodule` | f2(settleJob) + f9 cron4j | Maven 멀티 모듈 · Spring 5 / plain · 11 | `batch-app/src/test/java`, `cron-app/src/test/java` | V4 |
| `multimodule-gradle` | `multimodule` 과 같음 | Gradle 멀티 모듈 · Spring 5 / plain · 11 | 위와 같음 | V4 |
| `legacy-ant` | f8(Timer agent) + f9 cron4j | Ant · plain Java · 8 | `bbtg-test/java` | V5 |
| `legacy-eclipse` | f2(XML Job) + f9 one-shot | Eclipse · Spring 5 / Batch 4 · 8 | `bbtg-test/java` | V6 |

## 버전·빌드별 차이

- **Boot 2:** 잡 실행 인자는 `--spring.batch.job.names=<job>`(batch-map `launch.property`). Dockerfile 첫 줄은 `FROM eclipse-temurin:8-jre`다.
  `springboot2-scheduled`의 `scheduled-inject` 진입점은 Boot 2 로더 `org.springframework.boot.loader.PropertiesLauncher`를 쓰고,
  `docker/bbtg-override/override.jar`는 `run-scheduled-job --build-override`가 `javac --release 8`로 만든 결과다.
- **Spring Batch 4:** `docker/init-db/01-spring-batch-schema.sql`은 `spring-batch-core-4.3.10.jar`의 `schema-mysql.sql`이다.
- **Gradle:** 테스트 소스는 기준 산출물 그대로다. Dockerfile만 `build/libs/<jar>`·`build/bbtg-lib`을 복사한다.
- **멀티 모듈:** compose 하나에 `batch`(→ `docker/batch-app.Dockerfile`)와 `scheduled`(→ `docker/cron-app.Dockerfile`) 서비스를 둔다.
  Dockerfile은 `COPY <module>/target/…`(Gradle은 `<module>/build/…`)처럼 모듈 접두를 가진다. 루트 `runtime.json`은 `prepare-test-env --module`
  실행마다 다시 쓰이므로 고정하지 않는다. 모듈별 결과는 `.bbtg/artifacts/test-env/runtime-batch-app.json`·`runtime-cron-app.json`에 기록만 해 둔다.
- **Ant·Eclipse:** 테스트는 `bbtg-test/java`에 있고 bbtg가 `javac --release 8` + JUnit Console Launcher로 돌린다.
  Dockerfile은 `FROM eclipse-temurin:8-jre`, 실행 classpath는 `.bbtg/build/lib/classpath.txt` 순서의 명시적 `-cp`다.
  Eclipse는 앱 클래스를 `.bbtg/build/classes`로 컴파일해 `COPY .bbtg/build/classes/ /app/classes/`로 넣는다.

## 다시 만들기

`.bbtg/artifacts/{batch-map,test-env}`는 해당 E2E 실행의 작업공간에서 복사했고, 로컬 경로는 `tools/sanitize_examples.py`로 지웠다.
다시 만들려면 해당 케이스를 `--keep`으로 돌리고 출력의 작업공간에서 같은 파일을 복사한다.

```bash
python3 tests/e2e/variants/run_e2e.py --case E2E-V2 --keep
```
