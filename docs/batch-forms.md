# 배치 실행 형태 추가 가이드

bbtg는 배치를 실행 형태(F1~F9)로 나눠 다룬다. 형태마다 다른 사실(탐지 신호, 수명, 런타임, 트리거 수단, 설정 주입 수단)은 **형태 레지스트리**와 **런타임 어댑터** 두 곳에 모여 있다. 이 문서는 새 형태를 추가하려는 개발자를 위한 것이다. 4a(F2·F6a)와 4b(F3 Spring Quartz, F5 순수 Java Quartz, F7 Boot Timer·Executor, F8 순수 Java Timer·Executor)와 4c(F9 순수 Java `main` 크론)가 이 절차로 추가됐고, 4b의 사례는 10~12절, 4c의 사례는 13절에 있다. 4d는 형태가 아니라 빌드 도구·Java/Spring 버전·멀티 모듈 축을 넓혔고, 그 축에 새 값을 더할 때 고칠 위치는 14절에 있다. 지원 형태와 한계 표는 README의 "지원 배치 형태" 절, 빌드·버전 조합 표는 "지원 빌드·버전" 절에 있다.

## 읽기 전에

- **형태(form)**: 엔트리포인트 하나의 실행 방식 코드. `F1`·`F1r`·`F2`·`F3`·`F4`·`F5`·`F6a`·`F6b`·`F6c`·`F7`·`F8`·`F9`가 등록돼 있고, 3a·3b 형태(리스너·DB 저장 잡)는 `ext`, 분류할 수 없으면 `unknown`이다.
- **런타임(runtime)**: 앱을 띄우는 방식. `boot`(Spring Boot), `spring`(Boot 없이 Spring `ApplicationContext`를 직접 띄움), `plain`(Spring 없음).
- **수명(lifecycle)**: `terminating`(작업 후 프로세스가 끝남) 또는 `resident`(스스로 끝나지 않음).
- batch-map에는 `runtime`·`runtime_evidence`·`form`·`lifecycle`만 새로 쓴다(4b는 그 형태의 진입점에만 `readiness`·`agent`·`injection.mode`·`isolation.components`·`site`·`task`를 더한다). 기존 4개 fixture(`springboot-batch`·`springboot-scheduled`·`springboot-listener`·`springboot-dbjob`)의 기존 판정 필드는 바뀌면 안 되며, 골든 비교(`tests/golden/forms-baseline/`, 제외 필드 목록은 `tests/forms_golden.py`의 `EXCLUDED_TOP`·`EXCLUDED_NESTED`)가 이를 검사한다.
- 탐지기·실행기·생성 지시서에는 형태별 리터럴(예: `CommandLineJobRunner`)과 Boot 로더 리터럴(예: `BOOT-INF`)을 쓰지 않는다. 형태 lint와 런타임 lint가 이를 검사한다(아래 "9. 검증 명령").

## 추가 절차 요약

| 순서 | 위치 | 할 일 |
|---|---|---|
| 1 | `skills/common_lib/forms.py` | 형태 레지스트리 `FORMS`에 형태 한 줄과 신호 추가 |
| 2 | `skills/common_lib/runtime_adapters/` | 새 런타임이면 어댑터 추가 + `registry.ADAPTERS` 등록 |
| 3 | `skills/inspect-batch/detect_*.py` | 탐지기 추가(신호는 레지스트리에서 읽음) + 하네스 케이스 |
| 4 | `skills/prepare-test-env/render_plain.py` | 비 Boot 형태의 컨테이너화·샌드박스 |
| 5 | `skills/generate-*-tests/SKILL.md` | `<!-- forms:begin -->` 절에 생성 패턴 |
| 6 | `skills/run-batch-job`·`skills/run-scheduled-job` | 실행기 경로, 필요하면 `--probe-forms` 확장 |
| 7 | `tests/<fixture>`, `tests/forms-static` | 양성 fixture와 정적 음성 앱 |
| 8 | `tests/e2e/forms/run_e2e.py` | 형태별 E2E 케이스 |

## 1. 형태 레지스트리

`skills/common_lib/forms.py`의 `FORMS`는 형태 코드 → `Form(kind, lifecycle, family, runtimes, signals)`다.

- `kind`는 하류 스킬이 쓰는 닫힌 집합 값이다(`batch_job`·`runner`·`quartz_job`·`resident_loop`·`scheduled_method`·`executor_task`(4b), 4c가 `cron_main`을 더한다). 새 kind를 더하면 `common_lib/entry_point.py`의 시작 방법 매핑과 plan-tests·dependency-map·scan-test-assets·derive-test-data의 케이스 도출·파일명 규칙도 그 kind를 처리해야 하고, 각 스킬에 양성 selftest를 둔다.
- `signals`는 탐지 신호 리터럴(어노테이션 이름, API 이름, XML 태그)의 정본이다. 탐지기는 `forms.signal("<코드>", "<키>")` 또는 `forms.FORMS[...].signals`로만 읽는다. 정규식도 신호 값으로 만든다.
- `family`는 레지스트리 속성으로만 둔다. batch-map에 쓰지 않는다(골든이 바뀐다).
- 상주형 kind는 `RESIDENT_KINDS`가 레지스트리의 `lifecycle == "resident"`에서 계산한다(4b부터 하드코딩 목록이 아니다). 한 kind를 여러 런타임이 쓰면(F3·F5 `quartz_job`, F7·F8 `executor_task`) `(kind, runtime)`이 형태를 정하도록 `runtimes`가 겹치지 않게 둔다.

미지원 사유는 닫힌 집합이다. 엔트리포인트에 사유를 붙일 때는 항상 `forms.add_reason(entry, "<접두> …")`를 쓴다. 이 함수가 `forms.check_reason()`으로 접두를 확인한다. 허용 접두는 `REASON_PREFIXES_FORMS`(`runtime_unknown:`, `form_unknown:`, `config_source_dynamic:`, `override_unverified:`, `trigger_unavailable:`, `jdbc_url_hardcoded:`, `quartz_sched_ambiguous:`, `readiness_unknown:`, `build_unsupported:`, `dialect_unsupported:`, `external_url_hardcoded:`)와 3b `dbjob_judge.REASON_PREFIXES`의 합집합이다. 새 접두가 필요하면 `REASON_PREFIXES_FORMS`와 요구사항명세의 "미지원 사유 접두" 표를 함께 고친다. 두 집합이 서로소인지는 `common_lib` selftest가 확인한다.

지원 범위 상수 `SUPPORTED_BUILDS`(4a: `maven`)와 `SUPPORTED_DIALECTS`(4a: `mysql`·`mariadb`)는 `scope_reasons()`가 쓰며, 탐지기·prepare-test-env·run-batch-job이 같은 값을 import한다. 범위를 넓힐 때는 이 상수만 바꾸고 해당 경로의 실측 E2E를 더한다.

## 2. 런타임 어댑터

런타임별 사실은 `skills/common_lib/runtime_adapters/`의 어댑터 클래스에만 둔다. 계약은 `base.RuntimeAdapter`다.

| 메서드 | 반환 | 쓰는 곳 |
|---|---|---|
| `matches(project)` | `Evidence(score, reasons)` 또는 `None` — 점수는 근거 가중치의 최댓값 | `registry.classify` |
| `entry_main(project, entry)` | `MainInfo(main, style, args_format, job_arg, xml)` | inspect-batch(F2 기동 방법) |
| `package_command(build)` | 패키징 명령 argv | prepare-test-env |
| `classpath_strategy(project, jar, …)` | `Classpath(strategy, jar, lib_dir, runtime_path, checks)` — `boot_fat_jar`·`runnable_jar`·`copy_dependencies` | prepare-test-env `--resolve-classpath` |
| `compose_entrypoint(cp)` | compose `entrypoint` 목록(`java <JVM 옵션> -cp <classpath> <MainClass>`) | `render_plain.render_compose` |
| `override_via(source)` | 설정 출처 → 주입 수단(`cli_arg`·`jvm_sysprop`·`overlay_file`·`env`) 또는 `None` | inspect-batch `overrides[].via` |
| `readiness_kinds()` | 이 런타임이 쓸 수 있는 준비 신호 kind 튜플(우선순위 순) — Boot `("started_log",)`, 비 Boot `("log_marker", "agent_marker", "listen_port", "db_write", "log_literal")` | `common_lib/readiness.py`(4b 준비 신호 선택) |
| `resident_main(project, entry)` | 비 Boot 상주 진입점을 띄우는 `MainInfo` 또는 `None`(후보 없음). 후보가 둘 이상이면 `AmbiguousMain`을 raise. Boot는 항상 `None` | inspect-batch(F3·F5·F8 `launch.runtime_main`) |

등록된 어댑터는 `Boot3Adapter`(`boot`), `Spring6Adapter`(`spring`), `PlainJava17Adapter`(`plain`)다. 새 런타임이나 버전(예: Spring 5)은 다음처럼 추가한다.

1. `runtime_adapters/<이름>.py`에 `RuntimeAdapter` 하위 클래스를 만들고 `id`·`runtime`과 추상 메서드를 채운다. 기존 어댑터를 상속해 바뀐 것만 덮어써도 된다.
2. `registry.py`의 `ADAPTERS` 목록(어댑터 **클래스**의 목록)에 한 줄을 추가한다. `classify`는 최고 점수 어댑터 하나를 고르고, 동점이거나 근거가 없으면 `runtime_unknown:`으로 처리한다.
3. 판정기·실행기 코드는 고치지 않는다. `common_lib` selftest의 가짜 어댑터 케이스가 "레지스트리에 끼우기만 하면 선택된다"를 검사한다.

Boot 로더·패키징 리터럴(`bootJar`, `BOOT-INF`, `PropertiesLauncher`, `JarLauncher`, `spring-boot-maven-plugin`)과 `javax.`/`jakarta.` 접두는 어댑터 모듈 안에만 둔다. 이를 검사하는 대상 파일 목록은 `runtime_adapters/lint.py`의 `RUNTIME_TARGETS`·`FORMS_TARGETS`다. 새 탐지기·실행기 파일을 만들면 이 목록에 추가한다(목록에 있는데 파일이 없으면 `missing_targets`가 실패한다).

## 3. 탐지기

형태별 탐지기는 `skills/inspect-batch/detect_*.py`다. 4a는 `detect_plain_batch.py`(F2)와 `detect_resident.py`(F6a)를, 4b는 `detect_quartz_plain.py`(F3·F5)와 `detect_executor.py`(F7·F8)를 추가했다.

- 탐지기는 진입점별 분석 함수(`analyze_*`)와 `--list` 행 함수(`list_row`)를 두고, `cli.py`가 이를 부른다. 진입점별 CLI 인자 이름은 형태를 드러내게 정한다(예: F6a는 `--resident FQN#method`, 4b는 `--quartz "<SCHED_NAME>/<group>.<name>"`·`--executor "<FQN>#<method>@<k>"`). 진입점 이름이 그대로 선택자이고, `file_stem`·`pascal_name`은 탐지기가 정해 batch-map에 저장하며 하류 스킬은 다시 만들지 않는다.
- 신호 리터럴은 1절의 레지스트리에서 읽는다. docstring과 주석에도 형태별 리터럴 대신 일반어를 쓴다(형태 lint는 주석을 가리지만, 코드 문자열은 가리지 않는다).
- 판정할 수 없으면 약한 결과로 진행하지 않고 `generation: unsupported` + 사유로 막는다.
- 기존 fixture 출력이 바뀌지 않게 한다. 새 키는 그 형태의 진입점에만 붙이고, 개수가 0보다 클 때만 요약 키를 둔다.
- 하네스 케이스는 `tests/run_tests.py`에 `{"id": "inspect-batch(<이름>)", "cmd": …, "check": …}` 형식으로 추가한다(예: `inspect-batch(forms-plain-list)`, `inspect-batch(resident-list)`). 함수 단위 검사는 `skills/inspect-batch/selftest.py`에 `REQ-5xx[a-z]: <설명>` 이름으로 추가한다.

## 4. 컨테이너화

비 Boot 앱의 Dockerfile·compose 서비스는 `skills/prepare-test-env/render_plain.py`가 만든다.

- `render_dockerfile(runtime, artifact_file)`은 앱 jar와 의존성 classpath를 이미지에 넣는다. classpath는 실행 jar 판정을 통과하면 jar를, 아니면 `copy-dependencies` 결과를 쓴다(`prepare-test-env --resolve-classpath`, 먼저 `mvn package`).
- `render_compose(head, entrypoint)`는 `batch` 서비스를 만들고, `attach_sandbox(head)`가 외부 송신이 막힌 내부 네트워크 `bbtg-sandbox`(`internal: true`)를 붙인다. 비 Boot 서비스는 이 네트워크에서 DB·WireMock만 본다. 설정 주입이 실패해도 원래 DB와 실제 외부 시스템에 닿지 않게 하려는 것이다.
- 런타임 정보는 `.bbtg/artifacts/test-env/runtime.json`에 쓴다(`container_db`, classpath 전략, jar 다이제스트). 지원 범위 밖(빌드·방언)이면 비 Boot 레시피를 만들지 않고 `runtime.unsupported`에 사유를 남기며 `--resolve-classpath`는 exit 2다.
- 상주형 비 Boot(4b)는 `render_plain.render_scheduled_service`가 `scheduled` 서비스(`profiles: [scheduled]`, `bbtg-sandbox`만)를 만든다. 종료형과 상주형이 같이 있으면 `batch`·`scheduled`를 모두 렌더링하고, `runtime.json`에 `services`·`wiremock_aliases`를 더한다. 비 Boot 섹션을 만들지는 `forms.nonboot_signals_present(project, runtime)`(그 런타임 형태의 신호가 소스에 있는가)로 정한다.
- 하드코딩 외부 URL이 `http://<host>:8080`이면 WireMock 컨테이너에 샌드박스 별칭(`aliases: [<host>]`)을 붙이고 그 진입점의 외부 격리를 `lock`(키 `bbtg.wiremock.host:<host>:<port>`)으로 둔다. `https`·다른 포트는 `external_url_hardcoded:`다.
- Boot 앱의 출력은 바뀌면 안 된다. `prepare-test-env(forms-golden)` 하네스가 골든과 비교한다.

## 5. 생성 패턴

테스트 생성 지시는 각 생성 스킬 SKILL.md의 `<!-- forms:begin -->` … `<!-- forms:end -->` 사이에 둔다(F2·F9 1회 실행형은 `skills/generate-batch-tests/SKILL.md`, F6a·F3·F5·F7·F8·F9 상주형은 `skills/generate-scheduled-tests/SKILL.md`). 런타임·형태 lint는 이 사이만 본다.

- 새 형태도 기존 클래스 접미사를 쓸지, 새 접미사를 둘지 정한다. 4a·4b·4c는 새 접미사를 두지 않았다(F2·F9 1회 실행형 `*BatchBlackBoxTest`, F6a·F3·F5·F7·F8·F9 상주형 `*ScheduledBlackBoxTest`).
- 라우팅 표를 함께 고친다: `commands/create.md`(형태·런타임 → 생성 스킬), `commands/run.md`(클래스 접미사 → 실행기).
- 생성물 정적 검사 규칙은 `skills/check-test-code/cli.py`에 둔다. 4a 규칙: `[R-F1]`(상주형 SUT 정지가 try-with-resources 또는 `finally`의 `stop()`/`close()`), `[R-F2]`(overlay를 쓰면 `finally`/`@AfterEach`에서 `BatchLauncher.removeOverlay(`), `[SQL1]`(batch·scheduled 프로필에서 따옴표로 감싼 `${KEY}` 바인딩 금지). 4b 규칙: `[R-F3]`(Boot 상주형의 외부 URL 재정의 인자 `--<key>=http://wiremock:8080/t/` + tid, `lock` 진입점의 `@ResourceLock("bbtg.wiremock.host:<host>:<port>", READ_WRITE)`), `[R-F4]`(테스트 소스가 agent 경로·설정을 직접 참조하지 않음 — 양성·음성 사본 `tests/validate-fixtures/rf3-*`·`rf4-*`). 규칙마다 양성·음성 검사를 둔다. R-F1·R-F2는 `tests/validate-fixtures/resident-*`·`forms-batch-*` 사본과 하네스 케이스, SQL1은 `skills/check-test-code/selftest.py`의 `REQ-552c:` 검사다.
- Java 헬퍼(`skills/generate-batch-tests/templates/BatchLauncher.java`, `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`)는 형태 lint 대상이다. 형태별 값은 batch-map에서 읽는다.

## 6. 실행기

- 종료형(F2, F9 1회 실행형)은 `run-batch-job`, 상주형(F6a·F3·F5·F7·F8·F9)은 `run-scheduled-job`이 실행한다. run record 형식(상태·소요·tid, `forced`·`leak`)은 1~3b와 같다.
- F2는 생성 전에 `run-batch-job --probe-forms`로 설정 주입이 실제로 먹는지 확인한다. 결과는 `.bbtg/artifacts/test-env/forms-probe.json`(`{jar_sha256, resources, entries}`)이고, 종료 코드는 0(전부 확인) / 1(일부 미확인) / 3(사전 조건) / 4(정리 누수) / 130(중단)이다. 다시 빌드해 jar가 바뀌면 프로브를 다시 돌려야 한다. **패키징 프로파일을 바꿔도 같다**: `mvn -Pshaded package`로 프로브한 뒤 테스트 실행이 기본 `package`로 다시 패키징하면 jar 다이제스트와 `classpath_strategy`가 달라져 사전 검사가 exit 3이다. 같은 프로파일로 패키징하고 `--skip-package`로 실행하거나, 바뀐 패키징으로 `--resolve-classpath` → `--probe-forms`를 다시 실행한다.
- 상주형 비 Boot(4b)는 `run-scheduled-job`이 `runtime.json`의 `jar_digest`(prepare-test-env가 기록한 jar 내용 다이제스트)를 지금 jar와 비교한다. 없거나 다르면("stale jar") exit 3이므로 패키징을 바꾼 뒤에는 `prepare-test-env --resolve-classpath`를 다시 실행한다. 테스트의 앱 DB 비밀번호는 `runtime.json` `container_db.password`를 env `BBTG_SCHED_DB_PASSWORD`로만 넘긴다(argv에 싣지 않음).
- 테스트 실행 시 `run-batch-job`의 `forms_precheck`가 범위·`probe.verified`·jar 다이제스트·classpath 전략·샌드박스 연결을 확인하고, 어긋나면 exit 3으로 거부한다.
- `-D` 시스템 프로퍼티는 `JAVA_TOOL_OPTIONS`로 JaCoCo 옵션 뒤에 합친다. 허용 문자는 키 `[A-Za-z0-9._-]+`, 값 `[A-Za-z0-9._:/?&=%@+,-]+`이며, 공용 검사 함수는 `common_lib/coverage_tools.validate_jvm_props`다.
- Docker 정리는 RUN_ID 라벨(`bbtg.run=<RUN_ID>`)·compose 프로젝트·프로브 라벨(`bbtg.probe=<스키마>`) 범위로만 한다. overlay 디렉터리는 `docker/bbtg-overlay/<tid>/`(프로브는 `PROBE-<nonce>-<n>`)만 지운다.

## 7. fixture

- 양성 fixture는 `tests/<fixture>`에 둔다. 4a: `tests/spring-batch-plain`(Spring Framework 6.1 + Spring Batch 5.1, JavaConfig F2 + XML F2), `tests/springboot-resident`(F6a 3개 + F6b 1개). 4b: `tests/spring-quartz-plain`(F3), `tests/java-quartz`(F5), `tests/springboot-executor`(F7), `tests/java-executor`(F8, 한 `main`에 등록 사이트 7개), `tests/forms-mixed`(F6c·F7·F6a 혼합, E2E-F10). 4c: `tests/java-cron-main`(F9, 앱 7개 — 13절).
- 정적 음성 앱은 `tests/forms-static/<이름>/`에 둔다(4a: 11개 — `job-operator`, `hardcoded-jdbc`, `remote-config`, `runtime-conflict`, `plain-java` 등). 빌드하지 않고 `inspect-batch --list`의 판정과 사유만 검사한다.
- fixture의 `src/main/**`, `pom.xml`, `build.gradle*`, `src/main/resources/**`는 어떤 단계도 고치지 않는다. 생성 단계가 쓸 수 있는 위치는 `docker/**`, `.bbtg/**`, `target/**`, `src/test/**`뿐이며, E2E가 실행 뒤 git diff 0을 확인한다.
- README의 Fixture 표와 하네스 케이스 수를 함께 고친다.

## 8. E2E

형태 E2E는 `tests/e2e/forms/run_e2e.py`다(설명은 `tests/e2e/forms/README.md`).

- E2E-F1은 `--list` 판정(runtime·form·lifecycle·kind·미지원 사유), E2E-F2·E2E-F6은 형태별 컨테이너화 → 프로브 → 생성 산출물 실행 → 효과 판정 + 소스 무수정·누수 사후 단언, E2E-F11은 `examples/forms/` 고정 산출물, E2E-F12는 README 표·수치·이 문서·lint·라우팅 표, E2E-F13(`--regression`)은 전체 회귀다.
- 새 형태는 E2E-F<n> 케이스를 추가하고, 단언 라벨에 검증하는 REQ-ID를 넣는다. 케이스는 자기 compose 프로젝트를 올리고 내린 뒤 다음 케이스로 넘어간다.
- `--all` 합계 시간 예산은 1800초다. 케이스별 `CASE_BUDGET`은 참고값이다.
- E2E는 한 번에 하나만 실행한다. 모든 E2E가 호스트 포트 MySQL 13307·WireMock 9091을 쓴다.

## 9. 검증 명령

Java 단계(fixture 빌드, Java selftest, E2E)는 JDK 17로 실행한다. `tests/run_tests.py`를 `tests/run_selftests.py`보다 먼저 실행한다(일부 selftest가 하네스가 만든 fixture batch-map을 읽는다).

```bash
python3 tests/run_tests.py
python3 tests/run_selftests.py --skill common_lib
python3 tests/run_selftests.py --skill inspect-batch
python3 tests/e2e/forms/run_e2e.py --self-check
python3 tests/e2e/forms/run_e2e.py --all
```

lint만 따로 확인하려면 다음을 실행한다. 세 줄 모두 `[]`이어야 한다.

```bash
python3 -c "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; print(lint.missing_targets('.')); print(lint.scan_runtime('.')); print(lint.scan_forms('.'))"
```

형태를 추가한 뒤에는 기존 회귀도 직렬로 실행한다: `tests/e2e/batch`·`scheduled`·`listener`·`dbjob`의 `run_e2e.py --all`, 그리고 `python3 tests/e2e/forms/run_e2e.py --regression`.

## 10. 4b 사례: 즉시 실행 agent

하드코딩 지연·주기·크론으로 등록된 작업은 설정 재정의로 당길 수 없다. 4b는 이 경우에만 JVM agent(`bbtg-agent`)를 쓴다. 설계 때 agent 사용 범위를 둘로 좁혔다: 지연·주기·크론이 코드에 박힌 Timer·Executor·메모리 저장 Quartz 대상, 그리고 agent 없이는 멈출 수 없는 동거 작업. 설정으로 당길 수 있는 작업에는 쓰지 않는다.

- **동작**: `fire`(등록 호출 위치가 사이트와 같으면 첫 실행 지연을 0으로 — 반복 주기는 그대로), `suppress`(첫 실행을 먼 미래로 — 동거 작업 무력화), `quartz_fire`(스케줄러 이름이 같을 때 원래 트리거를 멈추고 대상 Job을 한 번 발화), `quartz_pause`(동거 Job 멈춤). 대상 API는 `ScheduledThreadPoolExecutor`와 `java.util.Timer`(Spring `ThreadPoolTaskScheduler`·`Executors` 팩토리도 이를 거친다), Quartz 스케줄러 코어다.
- **사이트**: `class`·`method`·`line`(등록 메서드 이름 토큰이 있는 소스 줄). 정적 탐지기와 agent가 같은 정의를 쓰고, agent는 등록 순간의 스택에서 같은 프레임을 찾는다. 줄 정보 없이 빌드된 클래스, 람다·익명 클래스 안 등록, 허용 문자 밖 이름(생성자 `<init>` 포함)은 정적 단계가 `trigger_unavailable:`로 막는다.
- **계획**: `common_lib/agent_plan.py`가 진입점마다 `injection.mode`(`agent`·`none`)와 batch-map `agent`(`sites[]`, 스케줄러별 `quartz[]`)를 정한다. 직렬화(`agent_plan.serialize`)와 Java `ScheduledLauncher`의 직렬화가 같은 바이트를 내는지 selftest가 비교한다.
- **빌드**: `run-scheduled-job --build-agent`가 `skills/run-scheduled-job/agent/src/`를 `<compose 디렉터리>/bbtg-agent/`에 빌드한다(ByteBuddy 1.14.19, 다이제스트가 같으면 건너뜀). `injection.mode == "agent"`인 batch-map이 있는데 빌드가 없거나 오래됐으면 테스트 실행이 exit 3이다.
- **격리**: 설정은 테스트별 `<compose 디렉터리>/bbtg-agent-cfg/<tid>.properties`이고 런처가 쓰고 지운다. 테스트 코드는 agent를 언급하지 않는다(`[R-F4]`). 테스트가 줄 수 있는 것은 런처 전용 토큰 `--bbtg.agent.period-ms=<ms>`·`--bbtg.agent.fire=<siteId>`뿐이다(plan-tests 케이스가 낸 경우).
- **실패 정책**: agent가 제대로 붙지 않으면 앱을 그냥 띄우지 않고 실행을 막는다(약한 상태로 진행해 원래 스케줄대로 돌거나 동거 작업이 살아 있는 것보다 실패가 낫기 때문이다). 설정을 못 읽거나 변환 설치가 실패하면 `BBTG_AGENT error=<사유>`를 찍고 JVM 기동이 실패한다. 실행기 누수 검사는 이 run의 agent 설정 잔존도 본다(exit 4).
- 새 형태가 agent를 써야 하면: 대상 API가 위 두 클래스·Quartz 코어를 거치는지 먼저 확인하고(아니면 agent advice를 추가하고 JVM 시나리오 selftest를 더한다), 탐지기가 사이트 줄을 같은 정의로 기록하게 한 뒤 `agent_plan`의 조건 표에 행을 더한다.

## 11. 4b 사례: 비 Boot 상주형 준비 신호

Boot 앱은 `Started … in N seconds` 로그로 기동 완료를 안다. 비 Boot 상주 앱에는 그런 줄이 없으므로 4b는 진입점마다 준비 신호를 고른다(`common_lib/readiness.py`, 런타임 어댑터 `readiness_kinds()`).

| 순위 | `kind` | 조건 |
|---|---|---|
| ① | `log_marker` | 사용자가 `inspect-batch --readiness-marker <선택자>=<리터럴>`로 지정 (`.bbtg/forms-readiness.json`) |
| ② | `agent_marker` | `injection.mode == "agent"` — 대상 사이트의 `BBTG_AGENT applied` 신호 |
| ③ | `listen_port` | `main`이 리터럴 포트로 서버 소켓을 연다 |
| ④ | `db_write` | Quartz JDBC — 이번 테스트 스키마의 `QRTZ_TRIGGERS`에 대상 트리거 행 |
| ⑤ | `log_literal` | 스케줄러 시작 호출 뒤 `main`이 찍는 로그 리터럴(8자 이상) |

- 하나도 없으면 `generation: unsupported` + `readiness_unknown:`이다. 약한 신호로 진행하지 않는다.
- 런처는 기동 뒤 500ms마다 컨테이너 상태와 신호를 본다. 컨테이너가 끝나면 "SUT startup failed (exit …)", 시한(`timeout_s`, 기본 120, `--readiness-timeout`)을 넘기면 스레드 덤프를 받아 "SUT readiness timeout"으로 실패한다.
- 재정의 크론은 `fireAt = 기동 + fire_lead_s`(기본 30, `--fire-lead`)로 정하고, 준비가 `fireAt − 5초`보다 늦으면 "SUT ready too close to fire time"으로 실패한다(놓친 1회 발화는 복구할 수 없다). `--fire-lead`는 관측한 기동 시간의 2배 이상으로 잡는다.
- 새 런타임을 추가하면 어댑터의 `readiness_kinds()`에 그 런타임이 쓸 수 있는 신호를 우선순위 순으로 둔다.

## 12. 4b 사례: 트리거 경로와 동거 작업

- **트리거 경로**(spec §8.4): Quartz JDBC는 준비(④) 뒤 nudge(`SCHED_NAME`·그룹·이름으로 `NEXT_FIRE_TIME`을 당김, 갱신 행이 정확히 1이어야 함), Quartz RAM의 설정값 크론은 `${FIRE_CRON_QUARTZ}` 재정의, 하드코딩이면 agent. Executor·Timer는 설정값이면 재정의(첫 지연 0), 하드코딩이면 agent `fire`.
- **비 Boot 설정 주입**: `overrides[].via`가 `jvm_sysprop`(`JAVA_TOOL_OPTIONS`의 `-D`), `env`, `overlay_file`(classpath 맨 앞 `/bbtg-overlay`의 같은 경로 파일) 중 하나다. 크론 값(공백 포함)은 `jvm_sysprop`로 넘길 수 없어 `overlay_file`·`env`만 쓴다. DB·base URL 역할의 키는 런처가 채운다. `env`로 넘기는 키는 호스트 docker CLI의 환경에도 들어가므로 금지 목록이 있다 — 이름 `PATH`·`HOME`·`HTTP(S)_PROXY`·`NO_PROXY`·`ALL_PROXY`·`SSL_CERT_FILE`·`SSL_CERT_DIR`·`KUBECONFIG`·`SSH_AUTH_SOCK`·`CONTAINER_HOST`·`DOCKER_CONFIG`·`GLIBC_TUNABLES`·`LOCALDOMAIN`·`HOSTALIASES`·`PERL5OPT`·`RUBYOPT`·`ZDOTDIR` 등과 접두 `DOCKER_`·`COMPOSE_`·`LD_`·`DYLD_`·`BUILDKIT_`·`PYTHON`·`NODE_`·`JAVA_`·`JDK_`·`_JAVA_`·`BBTG_`·`GO`·`XDG_`·`GIT_`·`SSH_`·`CONTAINERS_`·`MALLOC_`·`AWS_`·`GOOGLE_`·`AZURE_`·`RES_`(대소문자 무시), 그리고 문자 집합 `[A-Z_][A-Z0-9_]*` 밖의 키. 단일 목록은 `common_lib/config_sources.py`(`checked_via` — 모든 탐지기가 이 함수로 via를 정한다)와 `ScheduledLauncher.java`(실행 시점 재검사)에 같은 값으로 있고 selftest가 대조한다. 걸린 키는 inspect 단계에서 `via: null` + `config_source_dynamic:`이 된다. 넓은 접두(`PYTHON`·`JAVA_`·`GO` 등)는 `PYTHONISTA_MODE`·`JAVA_APP_PROFILE`·`GOOD_KEY` 같은 정당한 앱 키도 막는다 — 의도된 fail closed이며, 그런 앱은 키 이름을 바꾸거나 `jvm_sysprop`·`overlay_file` 출처를 쓴다.
- **동거 작업 무력화**(spec §9.1): 같은·다른 스케줄러의 Quartz Job은 설정값 크론이면 먼 미래 크론 재정의, 아니면 agent pause. Executor·Timer는 지연 재정의 또는 agent suppress. 스케줄러 없는 루프와, 대상이 뜨는 경로에서 무력화가 먹지 않는 작업(F7 대상 옆의 하드코딩 `@Scheduled`·하드코딩 `SchedulingConfigurer`, F6a 대상 옆의 F7 작업)은 무력화할 수 없다 — 효과가 겹치면 `coexisting_conflict:`, 안 겹치면 `cohabitants_uncontrolled`다. 무력화한 작업은 생성 테스트가 효과 0을 사후 단언한다.
- **작업 실패 관측**(spec §8.6): Quartz Job 예외(업무 롤백·오류 기록), Executor 작업 예외(이후 실행 중단), 같은 Timer의 형제 작업 중단을 실패 시나리오 + 대조군 쌍으로 생성한다. 실패 쪽은 green이 정상이다.

## 13. 4c 사례: F9 순수 Java `main` 크론

F9는 순수 Java `main`이 스스로 크론을 도는 앱이다. 한 형태가 상주형과 1회 실행형을 함께 가지는 첫 사례이고(`lifecycle`이 엔트리마다 다름), 즉시 실행 agent와 시계 이동을 쓰는 첫 사례다. 아래는 레지스트리에서 E2E까지 한 줄로 따라가는 예다. fixture는 `tests/java-cron-main/`(앱 7개), 고정 산출물은 `examples/forms/f9/<앱>/`이다.

1. **레지스트리 `per_entry`** (`skills/common_lib/forms.py`): `FORMS["F9"] = Form("cron_main", PER_ENTRY, "scheduled", ("plain",), 신호)`. 레지스트리 `lifecycle`이 `per_entry`이면 탐지기가 엔트리마다 `lifecycle`(`resident`·`terminating`)을 batch-map에 쓰고, `forms.annotate`는 그 값을 그대로 둔다(없으면 `form_unknown: cron_main entry without lifecycle`). 라우팅은 lifecycle 필터 상수 대신 술어 `forms.is_resident(entry)`·`forms.is_terminating_nonboot(entry)`를 쓴다 — `--list`처럼 annotate 전 행에서는 레지스트리 lifecycle로 폴백하므로 기존 형태의 결과는 바뀌지 않는다(골든 비교가 고정). 신호는 크론 라이브러리 토큰만이다. `hand_rolled`·`one_shot`은 흔한 시각 API·`main`이라 신호가 아니라 탐지 결과로 판정한다.
2. **탐지기** (`skills/inspect-batch/detect_cron_main.py`): `project.mains`의 도달 범위에서 패턴 사이트(cron-utils 루프·cron4j `Scheduler`·시각 비교 루프·1회 실행형)를 찾고, 합성 엔트리로 어댑터 `resident_main`을 불러 기동 `main`을 정한다. 이름은 `<main FQN>#<작업 메서드>@<k>`. 크론 값·목표 시각의 출처는 `config_sources.trace_java_expr`가 추적해 `externalized`(설정 키가 있음)와 `hardcoded`(리터럴)로 가른다. 지원할 수 없는 모양은 `generation: unsupported` + 닫힌 접두 사유(`trigger_unavailable:` 등)로 남기고 새 접두를 만들지 않는다.
3. **트리거 경로**: `externalized`는 설정으로 1회 발화 값을 재정의한다(`property`). `hardcoded`는 agent가 필요하다.
   - **agent 액션**: `cron4j_fire`(`schedule`·`start()`를 가로채 등록한 작업을 1회 발사)·`cron4j_suppress`(no-op 작업으로 교체)·`cronutils_fire`(`ExecutionTime`의 첫 다음-실행 계산만 lead 뒤로)·`cronutils_suppress`(매 계산 36500일 뒤로). 같은 `main` 안의 동거 크론 등록은 `*_suppress`로 무력화된다(`neutralized_by: agent`).
   - **시계 이동** (`clock.*`): 시각을 직접 비교하는 루프(`hand_rolled`)이고 목표 시각이 리터럴이면 설정으로 당길 수 없다. agent가 `clock.scope`(기본 = 작업 클래스·`main` 클래스의 패키지) 접두 클래스의 `Instant.now()`·`currentTimeMillis()`·`new Date()` 등을 `OFFSET`만큼 이동해 목표 시각이 `lead_ms` 뒤에 오게 한다. 이동 상태는 SUT 프로세스 안에만 있어 원복 = 프로세스 종료다. 범위 밖 클래스가 시각을 읽으면 `trigger_unavailable: clock read outside app scope (<class>)`, 같은 JVM에 시각 기반 동거가 있으면 `coexisting_conflict: clock shift would move cohabitant <name>`이다.
   - **설정 v2**: `agent_plan.serialize`(Python)와 `ScheduledLauncher.serializeAgent`(Java)와 `AgentConfig.parse`(agent)가 같은 바이트를 낸다. cron 액션·`site.N.expr`·`clock.*`가 하나라도 있으면 `version=2`, 없으면 4b와 같은 `version=1`이다. 값 문자 집합은 키별(`expr`·`clock.target`·`clock.zone`)이고 `clock.scope`는 JDK·라이브러리 접두를 금지한다. 세 구현의 parity는 selftest가 고정한다.
   - **readiness**: `fires_target(plan)`은 `*_fire` 대상 사이트가 있을 때만 `agent_marker`를 고르고, `clock`만 있으면 고르지 않는다(`log_literal` 등 다른 신호 사용).
4. **실행기**: 상주형은 `run-scheduled-job`(4b 비 Boot와 같은 `scheduled` 서비스·`runtime.json` 사전 검사), 1회 실행형은 `run-batch-job`이 `BatchLauncher.launchPlainMain`으로 돌린다. 1회 실행형은 tid를 전할 파라미터 채널이 없어 `db_per_test`(테스트별 스키마 `TestSchema`)를 쓰고(DB effects가 있을 때), `--probe-forms`가 프로브 스키마로 먼저 한 번 실행해 주입이 먹는지 확인한다. 지원 클래스 `TestSchema`·`SchemaDb`는 두 생성기가 공통 위치 `skills/common_lib/java_templates/`에서 복사한다.
5. **plan-tests**: `cron_main` 분기는 모드가 lifecycle을 따른다 — 상주형은 `--entry-kind scheduled`(`cronProperty_`·`cronAgent_`·`clockProperty_`·`clockShift_`·`failureContinues_`·`failureStops_`·`failureControl_`), 1회 실행형은 `--entry-kind batch`(`oneShot_`·`oneShotFailure_`). 어긋나면 exit 2.
6. **생성**: 상주형은 `generate-scheduled-tests`의 "4c" 절, 1회 실행형은 `generate-batch-tests`의 "4c" 절. 시계 이동 케이스는 앱이 쓴 시각 컬럼을 실제 시각과 비교하지 않는다(행 수·값만). 테스트는 agent·시계 이동 설정을 직접 다루지 않는다(`[R-F4]`).
7. **fixture**: 앱 7개 — `cron-utils`(설정 크론 + 하드코딩 크론 + 동거 감사 루프), `cron4j`, `hand-rolled`(리터럴 `LocalTime`), `hand-rolled-config`(설정 시각), `one-shot`(`System.exit` 경로 포함), `cron-expression`(spring `CronExpression` → `form_unknown`), `cron-unsupported`(`trigger_unavailable:` 2행). 각자 Maven 단일 모듈이고 SUT 소스는 도구가 고치지 않는다.
8. **E2E**: E2E-F9는 앱별로 나뉜 케이스(`f9-cu`·`f9-c4j`·`f9-hr`·`f9-hrc`·`f9-os`·`f9-static`)가 prepare → agent 빌드 → analyze → generate → run 순으로 돌고, 효과 판정(원래 주기가 관측 창보다 긴 작업의 "창 안 정확히 1회" 독립 관측 포함)·시계 원복의 독립 관측(기동 하트비트 행의 시각이 실제 시각 ±5분)·소스 무수정·누수 0을 단언한다. E2E-F1은 앱 7개의 `--list` 판정, E2E-F11은 `examples/forms/f9/`의 check-test-code·plan 일치·지원 클래스 = 현재 템플릿이다.

새 형태가 F9처럼 한 kind 안에서 수명이 갈리면 `PER_ENTRY`를 쓰고, 엔트리 `lifecycle`을 쓰는 곳(라우팅·plan 모드·runner 수집)이 레지스트리 상수가 아니라 술어를 보는지 확인한다.

## 14. 새 빌드 도구·버전을 추가할 때 고칠 위치

4d는 빌드 도구(Maven·Gradle·Ant·Eclipse)와 런타임 버전(Boot 2·3, Spring 5·6)을 형태와 다른 축으로 분리했다. 빌드 축의 사실은 **빌드 어댑터**(`skills/common_lib/build_adapters/`)에, 버전 축의 사실은 **런타임 어댑터의 버전 관문**(`skills/common_lib/runtime_adapters/versions.py`)에 모여 있다. 실행기·prepare-test-env·inspect-batch는 `build_adapters.registry.classify(root, override, opts)`로 빌드를 정하고 어댑터 API(`layout`·`package`·`runtime_classpath`·`test_step`·`test_reports_dir`·`class_output_dirs`·`coverage_report_dir`·`dependencies`)만 부른다. 새 빌드 도구나 버전을 더할 때 고칠 곳은 다음과 같다.

| 순서 | 위치 | 할 일 |
|---|---|---|
| 1 | `skills/common_lib/build_adapters/<id>.py` + `registry.ADAPTERS` | `BuildAdapter` 계약 메서드를 모두 구현하고(매개변수 이름까지 같게 — 계약 selftest가 `inspect.signature`로 대조) 판정 우선순위 자리에 등록한다. 빌드 도구 명령·파일 이름 리터럴은 이 디렉터리 안에만 둔다. |
| 2 | `skills/common_lib/build_adapters/reasons.py` | 새 `build_unsupported:` 문구는 설계 문서에 먼저 적고 `BUILD_UNSUPPORTED_MESSAGES`에 더한다. 사유는 `reason(template, *args)`로만 만든다(목록 밖 템플릿은 `AssertionError`). |
| 3 | `skills/common_lib/source_layout.py` | 모듈·소스 루트·리소스 루트·테스트 루트 규칙(`Layout`·`Module`). 멀티 모듈이면 모듈 이름과 작업 경로 규칙(Gradle은 `gradle_task_path`)도 여기에 둔다. |
| 4 | `skills/common_lib/source_layout.py`의 `java_release_of` + `skills/common_lib/java_level.py` | 그 빌드의 Java 수준 증거 행(우선순위 순). 정규화(`parse_release`)·이미지(`lts`·`runtime_image`)·사유(`level_reason`)·javac 공통 플래그(`javac_common_flags`)는 `java_level.py` 하나다. |
| 5 | `skills/common_lib/runtime_adapters/versions.py` + 런타임 어댑터 | 새 Boot·Spring 메이저면 버전 관문(`boot_major`·Spring 메이저 판정)에 분기를 더하고, 그 버전 전용 어댑터(`Boot2Adapter`·`Spring5Adapter`와 같은 꼴)를 `runtime_adapters/registry.ADAPTERS`에 등록한다. |
| 6 | `skills/common_lib/runtime_adapters/lint.py` | 새 빌드 도구 리터럴을 `BUILD_TOKENS`에, 새 배치 파이프라인 파일을 `BUILD_TARGETS`에 더한다. `scan_build(repo) == []`이어야 한다. |
| 7 | `skills/common_lib/forms.py`의 `SUPPORTED_BUILDS` | 비 Boot 형태가 받는 빌드 id 목록(`registry.ADAPTERS` id와 같게). |
| 8 | `skills/common_lib/test_compat.py`의 `ROWS` | 새 Java 수준이면 테스트 의존 버전 행. Ant·Eclipse 테스트 실행기(`junit_runner.py`)와 inspect-stack이 이 행을 읽는다. |
| 9 | `tests/variants/<name>/` + `variant.json` | fixture(빌드 파일·소스 또는 `base`·`drop`, jar는 `lib.txt` 좌표만) + 고정 산출물 `examples/variants/<name>/`. `tests/expected_java_release.py`에 기대 Java 수준 행, `tests/run_tests.py FIXTURES`에 `variants/<name>` 키를 더한다. |
| 10 | `tests/e2e/variants/run_e2e.py` | variants 하네스 케이스(파이프라인 전체를 그 fixture로) + `CASE_REQS`. |
| 11 | README KO/EN "지원 빌드·버전" 표 | 그 (빌드 × 런타임 × Java) 셀을 E2E가 돌리면 `지원`, 코드 경로만 있으면 `지원(미검증)`. E2E-V-DOCS가 KO/EN 셀 동일과 `지원` 셀 = 하네스 `verified_cells()`(기존 하네스 조합 + `variant.json`)를 단언한다. |

검증 명령:

```bash
python3 tests/run_tests.py                                   # variants/<name> 정적 케이스 포함
python3 tests/run_selftests.py --skill common_lib </dev/null # build_adapters·source_layout·java_level·junit_runner parts
python3 -c "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; print(lint.scan_build('.'))"
python3 tests/e2e/variants/run_e2e.py --self-check
python3 tests/e2e/variants/run_e2e.py --case E2E-V-DOCS
python3 tests/e2e/variants/run_e2e.py --case <새 케이스>
```

- 기존 Maven 단일 모듈 argv와 prepare-test-env 출력은 바뀌면 안 된다(골든 `tests/forms_golden.py --compare inspect`·`--compare env`, runtime 객체에 허용된 추가 필드는 `skills/prepare-test-env/cli.py`의 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D`).
- 비밀값은 어떤 `BuildStep.argv`에도 넣지 않고 `env`로만 넘긴다. 모든 BuildStep selftest가 비밀 argv 검사를 한다.
- 지원 클래스 템플릿(`java_templates`·generate-* 템플릿)은 Java 8 문법이다. 템플릿을 바꾸면 `examples/**`의 사본을 다시 복사하고 지원 클래스 게이트를 돌린다.
