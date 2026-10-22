# 배치 실행 형태 추가 가이드

bbtg는 배치를 실행 형태(F1~F9)로 나눠 다룬다. 형태마다 다른 사실(탐지 신호, 수명, 런타임, 트리거 수단, 설정 주입 수단)은 **형태 레지스트리**와 **런타임 어댑터** 두 곳에 모여 있다. 이 문서는 새 형태(예: 4b의 F3 Spring Quartz, F7 Boot Timer·Executor)를 추가하려는 개발자를 위한 것이다. 지원 형태와 한계 표는 README의 "지원 배치 형태" 절에 있다.

## 읽기 전에

- **형태(form)**: 엔트리포인트 하나의 실행 방식 코드. `F1`·`F1r`·`F2`·`F4`·`F6a`·`F6b`·`F6c`가 등록돼 있고, 3a·3b 형태(리스너·DB 저장 잡)는 `ext`, 분류할 수 없으면 `unknown`이다.
- **런타임(runtime)**: 앱을 띄우는 방식. `boot`(Spring Boot), `spring`(Boot 없이 Spring `ApplicationContext`를 직접 띄움), `plain`(Spring 없음).
- **수명(lifecycle)**: `terminating`(작업 후 프로세스가 끝남) 또는 `resident`(스스로 끝나지 않음).
- batch-map에는 `runtime`·`runtime_evidence`·`form`·`lifecycle`만 새로 쓴다. 기존 4개 fixture(`springboot-batch`·`springboot-scheduled`·`springboot-listener`·`springboot-dbjob`)의 기존 판정 필드는 바뀌면 안 되며, 골든 비교(`tests/golden/forms-baseline/`, 제외 필드 목록은 `tests/forms_golden.py`의 `EXCLUDED_TOP`·`EXCLUDED_NESTED`)가 이를 검사한다.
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

- `kind`는 하류 스킬이 쓰는 닫힌 집합 값이다(`batch_job`·`runner`·`quartz_job`·`resident_loop`·`scheduled_method`, 4b·4c가 `executor_task`·`cron_main`을 더한다). 새 kind를 더하면 `common_lib/entry_point.py`의 시작 방법 매핑과 plan-tests·dependency-map·scan-test-assets·derive-test-data의 케이스 도출·파일명 규칙도 그 kind를 처리해야 하고, 각 스킬에 양성 selftest를 둔다.
- `signals`는 탐지 신호 리터럴(어노테이션 이름, API 이름, XML 태그)의 정본이다. 탐지기는 `forms.signal("<코드>", "<키>")` 또는 `forms.FORMS[...].signals`로만 읽는다. 정규식도 신호 값으로 만든다.
- `family`는 레지스트리 속성으로만 둔다. batch-map에 쓰지 않는다(골든이 바뀐다).
- 상주형 kind는 `RESIDENT_KINDS`에도 넣는다.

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

형태별 탐지기는 `skills/inspect-batch/detect_*.py`다. 4a는 `detect_plain_batch.py`(F2)와 `detect_resident.py`(F6a)를 추가했다.

- 탐지기는 진입점별 분석 함수(`analyze_*`)와 `--list` 행 함수(`list_row`)를 두고, `cli.py`가 이를 부른다. 진입점별 CLI 인자 이름은 형태를 드러내게 정한다(예: F6a는 `--resident FQN#method`).
- 신호 리터럴은 1절의 레지스트리에서 읽는다. docstring과 주석에도 형태별 리터럴 대신 일반어를 쓴다(형태 lint는 주석을 가리지만, 코드 문자열은 가리지 않는다).
- 판정할 수 없으면 약한 결과로 진행하지 않고 `generation: unsupported` + 사유로 막는다.
- 기존 fixture 출력이 바뀌지 않게 한다. 새 키는 그 형태의 진입점에만 붙이고, 개수가 0보다 클 때만 요약 키를 둔다.
- 하네스 케이스는 `tests/run_tests.py`에 `{"id": "inspect-batch(<이름>)", "cmd": …, "check": …}` 형식으로 추가한다(예: `inspect-batch(forms-plain-list)`, `inspect-batch(resident-list)`). 함수 단위 검사는 `skills/inspect-batch/selftest.py`에 `REQ-5xx[a-z]: <설명>` 이름으로 추가한다.

## 4. 컨테이너화

비 Boot 앱의 Dockerfile·compose 서비스는 `skills/prepare-test-env/render_plain.py`가 만든다.

- `render_dockerfile(runtime, artifact_file)`은 앱 jar와 의존성 classpath를 이미지에 넣는다. classpath는 실행 jar 판정을 통과하면 jar를, 아니면 `copy-dependencies` 결과를 쓴다(`prepare-test-env --resolve-classpath`, 먼저 `mvn package`).
- `render_compose(head, entrypoint)`는 `batch` 서비스를 만들고, `attach_sandbox(head)`가 외부 송신이 막힌 내부 네트워크 `bbtg-sandbox`(`internal: true`)를 붙인다. 비 Boot 서비스는 이 네트워크에서 DB·WireMock만 본다. 설정 주입이 실패해도 원래 DB와 실제 외부 시스템에 닿지 않게 하려는 것이다.
- 런타임 정보는 `.bbtg/artifacts/test-env/runtime.json`에 쓴다(`container_db`, classpath 전략, jar 다이제스트). 지원 범위 밖(빌드·방언)이면 비 Boot 레시피를 만들지 않고 `runtime.unsupported`에 사유를 남기며 `--resolve-classpath`는 exit 2다.
- Boot 앱의 출력은 바뀌면 안 된다. `prepare-test-env(forms-golden)` 하네스가 골든과 비교한다.

## 5. 생성 패턴

테스트 생성 지시는 각 생성 스킬 SKILL.md의 `<!-- forms:begin -->` … `<!-- forms:end -->` 사이에 둔다(F2는 `skills/generate-batch-tests/SKILL.md`, F6a는 `skills/generate-scheduled-tests/SKILL.md`). 런타임·형태 lint는 이 사이만 본다.

- 새 형태도 기존 클래스 접미사를 쓸지, 새 접미사를 둘지 정한다. 4a는 새 접미사를 두지 않았다(F2 `*BatchBlackBoxTest`, F6a `*ScheduledBlackBoxTest`).
- 라우팅 표를 함께 고친다: `commands/create.md`(형태·런타임 → 생성 스킬), `commands/run.md`(클래스 접미사 → 실행기).
- 생성물 정적 검사 규칙은 `skills/check-test-code/cli.py`에 둔다. 4a 규칙: `[R-F1]`(상주형 SUT 정지가 try-with-resources 또는 `finally`의 `stop()`/`close()`), `[R-F2]`(overlay를 쓰면 `finally`/`@AfterEach`에서 `BatchLauncher.removeOverlay(`), `[SQL1]`(batch·scheduled 프로필에서 따옴표로 감싼 `${KEY}` 바인딩 금지). 규칙마다 양성·음성 검사를 둔다. R-F1·R-F2는 `tests/validate-fixtures/resident-*`·`forms-batch-*` 사본과 하네스 케이스, SQL1은 `skills/check-test-code/selftest.py`의 `REQ-552c:` 검사다.
- Java 헬퍼(`skills/generate-batch-tests/templates/BatchLauncher.java`, `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`)는 형태 lint 대상이다. 형태별 값은 batch-map에서 읽는다.

## 6. 실행기

- 종료형(F2)은 `run-batch-job`, 상주형(F6a)은 `run-scheduled-job`이 실행한다. run record 형식(상태·소요·tid, `forced`·`leak`)은 1~3b와 같다.
- F2는 생성 전에 `run-batch-job --probe-forms`로 설정 주입이 실제로 먹는지 확인한다. 결과는 `.bbtg/artifacts/test-env/forms-probe.json`(`{jar_sha256, resources, entries}`)이고, 종료 코드는 0(전부 확인) / 1(일부 미확인) / 3(사전 조건) / 4(정리 누수) / 130(중단)이다. 다시 빌드해 jar가 바뀌면 프로브를 다시 돌려야 한다.
- 테스트 실행 시 `run-batch-job`의 `forms_precheck`가 범위·`probe.verified`·jar 다이제스트·classpath 전략·샌드박스 연결을 확인하고, 어긋나면 exit 3으로 거부한다.
- `-D` 시스템 프로퍼티는 `JAVA_TOOL_OPTIONS`로 JaCoCo 옵션 뒤에 합친다. 허용 문자는 키 `[A-Za-z0-9._-]+`, 값 `[A-Za-z0-9._:/?&=%@+,-]+`이며, 공용 검사 함수는 `common_lib/coverage_tools.validate_jvm_props`다.
- Docker 정리는 RUN_ID 라벨(`bbtg.run=<RUN_ID>`)·compose 프로젝트·프로브 라벨(`bbtg.probe=<스키마>`) 범위로만 한다. overlay 디렉터리는 `docker/bbtg-overlay/<tid>/`(프로브는 `PROBE-<nonce>-<n>`)만 지운다.

## 7. fixture

- 양성 fixture는 `tests/<fixture>`에 둔다. 4a: `tests/spring-batch-plain`(Spring Framework 6.1 + Spring Batch 5.1, JavaConfig F2 + XML F2), `tests/springboot-resident`(F6a 3개 + F6b 1개).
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
