# 빌드·Java/Spring 버전·멀티 모듈 variants E2E (`tests/e2e/variants/run_e2e.py`)

4d spec §12.2의 E2E-V1~V8, E2E-V-DOCS, E2E-V-ALL 수용 테스트다. 4d 완료(plugin 1.9.0) 뒤 모든 케이스가 green이고 `tests/expected_red.py`의 `EXPECTED_RED`는 비어 있다(`--self-check`가 고정). 구현 중에는 바깥 루프 테스트라 기능보다 먼저 쓰였고, 기대 red는 `EXPECTED_RED`에 케이스 id로 등록돼 `XFAIL`(종료 코드 0)로 찍혔다. 등록된 케이스가 통과하면 `unexpected pass`로 실패하므로 새 기능 작업도 같은 방식으로 red를 먼저 등록한다. 단언은 약화하지 않는다.

## 전제

- Docker, Maven 3.9, 호스트 `gradle`(9.5.1 실측, 래퍼 없음), JDK 8·11·17·21. JDK 경로 표는 `tests/variant_profile.py`의 `JDK_HOMES`이고 `BBTG_JDK8_HOME`·`BBTG_JDK11_HOME`·`BBTG_E2E_JAVA_HOME`(17)·`BBTG_JDK21_HOME`으로 바꿀 수 있다. 기본 경로의 루트(`~/Library/Java/JavaVirtualMachines`)는 `BBTG_JVM_DIR`로 바꾼다. 이 Docker E2E 하네스는 javac 없는 JDK 홈을 만나면 실패한다. `tests/run_tests.py`의 정적 `variants/*` 케이스는 경고 한 줄을 남기고 호스트 `JAVA_HOME`으로 진행한다(CI 러너에는 JDK 17만 있다).
- Apache Ant는 호스트에 없어도 된다. E2E-V5가 `ensure_ant()`로 1.10.15를 `~/.cache/bbtg/ant/`에 받고 sha512를 대조한다(불일치면 파일을 지우고 실패).
- 호스트 포트 MySQL 13307, WireMock 9091을 쓴다. 다른 E2E와 동시에 실행하지 않는다(직렬).
- 같은 RUN_ID가 필요하면 `BBTG_E2E_RUN_ID`를 지정한다. 자식 하네스(batch·scheduled·forms)에도 같은 값이 넘어간다.

## 실행

```bash
python3 tests/e2e/variants/run_e2e.py --self-check          # Docker 불필요 (표·파서·매니페스트·materialize 검사)
python3 tests/e2e/variants/run_e2e.py --case E2E-V7         # 정적 음성 판정 6건 (Docker 불필요)
python3 tests/e2e/variants/run_e2e.py --case E2E-V2 --case E2E-V3
python3 tests/e2e/variants/run_e2e.py --all                 # V1~V8 + V-DOCS, 끝에 E2E-V-ALL (≤ 5400초)
python3 tests/e2e/variants/run_e2e.py --all --keep          # 스크래치·자식 작업공간을 지우지 않음
```

결과는 `.bbtg/artifacts/e2e/variants-<ts>.json`에, 자식 하네스 전체 출력은 `child-<하네스>-<RUN_ID>-<시각>.log`에 남는다. 케이스별 참고 소요는 `CASE_BUDGET`(INFO, 강제는 합계 5400초)이다.

## 케이스와 REQ

| 케이스 | 내용 | REQ |
|---|---|---|
| E2E-V1 | `tests/e2e/batch/run_e2e.py --all --keep --fixture tests/variants/springboot2-batch`(J17). 자식 결과 줄을 그대로 다시 남기고 FAIL이 있으면 실패. 자식 작업공간(`workspace: <path>` 줄)에서 `--spring.batch.job.names=`(run record·launch 로그)와 Dockerfile `FROM eclipse-temurin:8-jre`를 본 뒤 그 작업공간을 지운다 | 586a, 588a, 603a·b |
| E2E-V2 | forms `--case E2E-F2 --case E2E-F3 --fixture-map F2=spring5-batch-plain,F3=spring5-quartz-plain` + runtime.json `java_release 11`·`eclipse-temurin:11-jre`·`spring5` | 585a |
| E2E-V3 | forms `--case E2E-F2 --case E2E-F8 --fixture-map F2=gradle-batch-plain,F8=gradle-java-executor` + `build gradle`·`copy_dependencies`·`build/bbtg-lib`, artifactId 집합 = Maven 기준(`tests/spring-batch-plain`의 `target/bbtg-lib`, 버전 차이는 INFO로만 — R-25), F8 `eclipse-temurin:21-jre`·`BBTG_AGENT ready`·`build/reports/server-coverage` | 587a, 600a |
| E2E-V4 | `multimodule`·`multimodule-gradle`: `--list` 엔트리 `module`(batch-app·cron-app, common 없음), `--module` 없는 prepare-test-env exit 2 + 후보 목록, `--module batch-app` → plan-tests·derive-test-data·scan-test-assets `--layout`, F2 green + JaCoCo exec + 모듈 리포트, `--module cron-app` → `--build-agent` + F9 green | 589a·b·c, 604a·b |
| E2E-V5 | `legacy-ant`: `ensure_ant()`, build ant(`.classpath` 공존)·release 8·`eclipse-temurin:8-jre`·`.bbtg/build/lib`·`classpath.txt`(`000-` 시작, junit·hamcrest 없음) 순서의 명시적 `-cp`, F8·F9(`bbtg-test/java`) green, `BBTG_AGENT ready … clock=<batch-map agent.clock 이 있으면 yes, 없으면 no>`(Java 8 JVM, run record), `target/surefire-reports/TEST-*.xml`, JaCoCo(어댑터 `class_output_dirs` = `build/classes`, R-17) | 597a, 588a·b, 600c, 602a |
| E2E-V6 | `legacy-eclipse`: build eclipse·`classes_dir`·`.bbtg/build/classes`(MS949 `Messages.class`), `bin/` 미생성, Dockerfile COPY 두 줄, `-cp` 순서, `--probe-forms` → F2(Batch 4 메타 방언)·F9 one_shot green, JaCoCo, `check-test-code --java-release 8` ERROR 0, `var` 변형(`build_unsupported: eclipse classpath variable MYLIB` / `--eclipse-var` → supported) | 598a·c, 588a, 589c, 603a, 602a, 601c |
| E2E-V7 | 정적 음성 판정 6건: 도구 JDK 11 < 17, 빌드 파일 없음, Boot + Ant, `<javac release>` 없음 → `java_level_unknown: .`(+ `--java-release 8` → `user_flag`), `<jar>` 대상 둘, pom + build.gradle → `build_ambiguous` | 597c, 599a, 600b |
| E2E-V8 | `tests/e2e/scheduled/run_e2e.py --all --keep --fixture tests/variants/springboot2-scheduled`(V1과 같은 방식) | 586b, 588a |
| E2E-V-DOCS | README KO/EN `## 지원 빌드·버전` / `## Supported builds and versions` 표(열: 빌드 \| 런타임 \| Java \| 상태)의 셀 동일 + `지원` 셀 집합 = `VERIFIED_CELLS`(기존 하네스 조합 + `tests/variants/*/variant.json`, R-26) | 606a |
| E2E-V-ALL | `--all`일 때만: 전 케이스 green이고 합계 ≤ 5400초 | 605a |

모든 케이스 뒤 `common` 줄 두 개를 남긴다: fixture 원본 불변(`git status --porcelain --ignored tests/variants` 비어 있음 — gitignore 대상 쓰기(`.bbtg/`·`build/`·`target/`)도 잡는다, REQ-535)과 RUN_ID 잔여 0(label `bbtg.run=<RUN_ID>` 컨테이너, `-<RUN_ID>`로 끝나는 compose 프로젝트의 컨테이너·네트워크·볼륨, REQ-595). 이 두 줄은 XFAIL 대상이 아니다. 잔여가 있으면 이 RUN_ID 것만 지우고 실패로 남긴다.

## 자식 하네스 플래그 (spec §12.4)

- `tests/e2e/{batch,scheduled}/run_e2e.py --fixture tests/variants/<name>`: fixture·고정 산출물(`examples/variants/<name>`)·패키지·DB·기대 어댑터·`runtime_image`·Java 수준·잡 실행 접두를 `variant.json`에서 읽는다. 플래그가 없으면 명령·단언은 지금과 같다(`--self-check`가 기본값을 고정한다). `docs_check`는 `SKIP (docs checked by baseline run)`. 작업공간을 만들면 `workspace: <abs path>` 한 줄을 따로 찍는다.
- `tests/e2e/forms/run_e2e.py --fixture-map F2=<dir>,F3=<dir>,F8=<dir>`: 키는 늘리지 않고 f2·f3·f8 작업공간의 값만 덮는다. 사전 패키징은 `variant.build`로 갈린다(maven → 지금 명령, gradle → `gradle -q jar|bootJar`, ant·eclipse → 생략). 비 Maven F2에서는 F2b(`-Pshaded`) 두 라벨이 `SKIP`이다.

## 공용 모듈

- `tests/variant_profile.py`: `load_variant`·`materialize`·`fill_lib`·`jdk_env` — 이 하네스, batch·scheduled `--fixture`, forms `--fixture-map`, `tests/run_tests.py`의 `variants/<name>` 케이스가 같이 쓴다.
- `tests/expected_red.py`: 기대 red 매니페스트(R-19). `--self-check`가 모든 키의 실재성, `REQ-605a: EXPECTED_RED keys ⊆ {Task 24 owned}`, `R-19: tests/expected_red.py EXPECTED_RED == {} (4d complete)`를 본다.
- `tests/expected_java_release.py`: fixture별 기대 Java 수준·런타임 이미지 표(R-10).

## 실측 (4d 최종 회귀, 2026-11-15~16, HEAD `9383446`, J17, 엄격 직렬)

`--all` RUN_ID `t4va2309`: 186 PASS / 0 FAIL / 0 XFAIL / 4 SKIP, `E2E-V-ALL total 3691s (limit 5400s)`.

| 케이스 | 소요(초) | Task 23 참고값(`CASE_BUDGET`, t23all3) |
|---|---|---|
| E2E-V1 | 1548 | 1473 |
| E2E-V8 | 1452 | 1401 |
| E2E-V2 | 250 | 252 |
| E2E-V4 | 220 | 254 |
| E2E-V3 | 164 | 153 |
| E2E-V6 | 31 | 30 |
| E2E-V5 | 23 | 23 |
| E2E-V7 | 3 | 3 |
| E2E-V-DOCS | 0 | 0 |

- SKIP 4건은 설계상이다: V1·V8 자식 하네스의 `docs_check`(`--fixture` 실행은 기준 실행이 문서를 검사, R-15) 2건, V3의 Gradle F2에서 Maven 전용 F2b(`-Pshaded`) 2건.
- 누수: 모든 케이스의 `RUN_ID t4va2309 leftovers 0` PASS, 실행 뒤 `docker ps -a --filter label=bbtg.run=t4va2309`·`label=bbtg.probe.run=t4va2309` 0, 이름에 RUN_ID가 든 compose 프로젝트·네트워크·볼륨 0.
- E2E-S6(scheduled 5회 반복, 이전 `--all`에서 1회 flaky)은 V8 안에서 green(`max_concurrency=6`).
- 알려진 공백: Java 8 JVM에서 agent 시계 이동 경로를 도는 E2E는 없다(V5 `legacy-ant`는 cron4j F9라 `clock=no`).
