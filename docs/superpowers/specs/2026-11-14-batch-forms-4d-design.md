# 배치 실행 형태 확장 4d: 빌드 도구·Java/Spring 버전·멀티 모듈 확장 설계

- 날짜: 2026-11-14
- 브랜치: `batch-forms-4d`(기반: `batch-forms-4c` `83d12c4`, plugin 1.8.0)
- 요구사항명세: `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(4d 역전파: REQ-585~589 승격, REQ-597~606 신설)
- 상위 설계: 4a·4b·4c 설계(`docs/superpowers/specs/2026-10-2*-batch-forms-4*-design.md`)
- 구현 계획: `docs/superpowers/plans/2026-11-14-batch-forms-4d.md`(계획 판정 R-1~R-29). 구현 뒤 정오표: §18(2026-11-15, plugin 1.9.0; 최종 리뷰 수정 §18.4 2026-11-16). 본문은 정오표 내용을 반영해 고쳤고, 고친 자리에는 `(E-n)` 표식을 달았다.

## 1. 목적과 배경

### 1.1 왜 하는가

bbtg가 실제로 다뤄야 하는 사내 배치 프로젝트들은 기술 조합이 여러 가지다(사용자 진술, 2026-11-14).

- 빌드: Maven, Gradle, Ant, Eclipse(빌드 도구 없이 `.classpath`와 `lib/*.jar`로만 관리되는 프로젝트).
- 런타임: Spring Boot 앱과 순수 Java 앱.
- 언어·프레임워크 버전: 4c까지는 Java 17, Spring 6, Boot 3, Batch 5만 지원했다. 이 범위 밖인 Java 8·11, Spring 5, Boot 2, Batch 4 프로젝트는 지원하지 않았다(REQ-585~588이 연기 또는 Won't 상태).

지금 bbtg의 지원 범위는 다음과 같다.

| 항목 | 4c 지원 범위 |
|---|---|
| 빌드 | Maven 단일 모듈. Boot 앱은 Gradle도 일부 지원한다. |
| 소스 루트 | `src/main/java` 하나 |
| Java | 17 |
| 런타임 이미지 | `eclipse-temurin:17-jre` 고정 |
| 지원 클래스·생성 테스트 문법 | Java 16 이상(템플릿 26개, 약 7.9k줄) |
| bbtg agent | `--release 17` |

이 범위 밖의 프로젝트는 대부분 `build_unsupported:`로 미지원 처리된다. 일부는 Maven으로 잘못 판정된 뒤 빌드 단계에서 실패한다. `coverage_tools.detect_build_system`이 빌드 파일이 없어도 `"maven"`을 돌려주기 때문이다.

### 1.2 목표

F1~F9 배치 형태 전반에서 아래 조합을 지원한다. 지원은 "탐지 → 판정 → 컨테이너화 → 테스트 생성 → 실행 → 결과 판정"이 4c와 같은 단언으로 통과하는 것을 뜻한다.

- **빌드 도구:** Maven, Gradle, Ant, Eclipse(빌드 도구 없음).
- **모듈 구성:** Maven·Gradle 멀티 모듈, 비표준 소스 루트.
- **Java 버전:** 8, 11, 17, 21.
- **프레임워크:** Spring 5.3 / Boot 2.7 / Batch 4.3(`javax.*`)과 Spring 6 / Boot 3 / Batch 5(`jakarta.*`).

### 1.3 비목표

- **1차 HTTP 파이프라인 확장:** `generate-tests`·`run-tests`·`plan-tests`·`derive-test-data`·`scan-test-assets`·`mutate-red-params`·`find-external-calls`·`assess-mutation`·`server-coverage`는 지금 동작(Maven·Gradle, `src/main/java`)을 그대로 둔다. 이 도구들의 Ant·Eclipse·멀티 모듈 지원은 범위 밖이다. 다만 이 중 **배치 생성 단계에서도 쓰이는 도구**(`plan-tests`·`derive-test-data`·`find-external-calls`·`scan-test-assets`·`troubleshoot-failures`, run-* 테스트 탐색)는 선택 입력 `--layout <runtime.json>`(또는 `.bbtg/artifacts/test-env/runtime.json` 자동 인식)을 받아 모듈·소스 루트·테스트 루트를 그 값으로 쓴다. 입력이 없으면 지금 기본값 그대로다(§5.6, R-2). 다만 4d의 공용 코드 변경이 이 도구들을 깨면 안 되므로 회귀로 보호한다. 이 도구들이 부르는 `coverage_tools.detect_build_system`은 바꾸지 않는다(§3.6).
- **Boot 2의 listener(3a)·dbjob(3b) 파이프라인:** dbjob 어댑터는 이미 `runtime_boot_majors = (3,)`이어서 Boot 2 앱은 지금도 미지원으로 막힌다. 이 동작을 유지한다. listener는 Boot 2를 검증하지 않는다. Boot 2 앱에 listener 파이프라인을 실행하면 `unverified_runtime` 경고를 남긴다(§7.4).
- **Ant·Eclipse 프로젝트의 Boot 앱:** Boot fat jar는 Boot의 Maven·Gradle 플러그인으로만 만든다. 따라서 Ant·Eclipse 빌드인 Boot 앱은 `build_unsupported:`로 막는다(§4.5).
- **Java 7 이하, Spring 4 이하, Boot 1.x, Batch 3 이하.**
- **4c에서 남긴 HTTP 파이프라인 비밀값 마이그레이션(`-Dtest.db.password`)과 check-test-code 백로그 3건:** 별도 후속 작업이다.
- **Gradle 동적 설정의 완전한 해석:** `settings.gradle`의 계산된 `include`, 플러그인이 만드는 소스셋 등은 정적으로 읽을 수 있는 범위만 다룬다(§5.3).
- **Ant 빌드 의미론 전체 재현:** 대상 실행은 Ant 자신에게 맡긴다. bbtg는 산출물 위치와 classpath만 정적으로 읽는다(§4.3).

### 1.4 반목표(되면 실패)

- 4c까지 지원하던 조합(Java 17 Maven·Gradle Boot, Maven 비 Boot)의 회귀. 아래 기존 산출물이 바뀌면 안 된다.
  - goldens `tests/golden/forms-baseline/*`
  - 1~3b·forms E2E 단언 집합
  - 기존 fixture의 `prepare-test-env` 출력(`eclipse-temurin:17-jre` 포함)
- 판정이 약해지는 것. 빌드·버전을 정적으로 확정하지 못하면 다른 도구나 기본값으로 바꿔 진행하지 않는다. 미지원 사유를 붙여 막는다(fail closed). 예외는 §6.2의 Boot 버전 불명 하나뿐이며, 지금 동작을 그대로 유지하고 경고를 남긴다.
- SUT 소스·빌드 파일을 고치는 것(REQ-535). 생성 테스트와 지원 클래스를 테스트 소스 루트에 넣는 것만 허용한다. Ant·Eclipse는 bbtg 전용 테스트 디렉터리를 쓴다(§8.2).

## 2. 핵심 결정 요약

| # | 결정 | 근거 | 결정 주체 |
|---|---|---|---|
| D1 | **생성 테스트 위치:** 프로젝트 안에 둔다. 지원 클래스는 Java 8 문법으로 고친다. Maven·Gradle은 SUT 빌드로 테스트를 돌린다. Ant·Eclipse는 bbtg가 javac와 JUnit Platform Console Standalone으로 컴파일·실행한다. | 기존 실행 경로를 유지해 회귀 위험이 가장 작다. 1차 HTTP 파이프라인의 Java 8 대응표와 같은 방식이다. | **사용자(2026-11-14)** |
| D2 | **빌드 어댑터 계층** `common_lib/build_adapters/`(maven·gradle·ant·eclipse)를 새로 만든다. 런타임 어댑터(boot·spring·plain)와는 다른 축이다. 빌드 도구 리터럴은 lint로 이 계층 안에만 둔다. | REQ-581의 어댑터 원칙을 빌드 축으로 넓힌다. | 추천 |
| D3 | **소스 레이아웃 해석기** `common_lib/source_layout.py` 하나로 모듈·소스 루트·리소스 루트·출력 디렉터리·테스트 루트를 정한다. 배치 파이프라인의 `src/main/java` 하드코딩을 이것으로 바꾼다. | 같은 규칙을 22곳에 흩어 두면 멀티 모듈·비표준 루트에서 어긋난다. | 추천 |
| D4 | **Java 수준(release)을 모듈마다 정적으로 판정한다.** 판정할 수 없으면 `java_level_unknown:`으로 막는다. `--java-release N`으로 사용자가 지정할 수 있다. 지원 수준은 8~21이고(E2E가 8·11·17·21을 각각 실행), 런타임 이미지는 판정한 수준 이상인 가장 가까운 LTS(8/11/17/21)의 `eclipse-temurin:<N>-jre`다. 21 초과는 `java_level_unsupported:`다(ByteBuddy 1.14.19 검증 범위와 E2E 범위에 맞춤, R-12). | 지금은 Java 수준을 못 찾으면 조용히 17로 둔다. 이렇게 두면 Java 8 SUT에 17 이미지가 붙는다. | 추천 |
| D5 | **bbtg agent는 `--release 8`로 빌드한다.** override 소스는 SUT의 Java 수준으로 컴파일한다(`build_override`의 `release`). **툴체인을 둘로 나눈다:** SUT 빌드 JDK(`--build-java-home`, Maven·Gradle·Ant 실행)와 bbtg 도구 JDK(`--tool-java-home`/`BBTG_TOOL_JAVA_HOME`, agent·override·Eclipse 컴파일·Ant/Eclipse 테스트 컴파일·Console Launcher). 도구 JDK는 `max(17, java_release)` 이상이어야 한다(§6.4). | agent는 SUT JVM 안에서 돈다. 8로 빌드하면 8~21 모두에서 로드되고 ByteBuddy 1.14.19가 그 범위의 계측을 지원한다. 한 JDK로는 "옛 빌드 도구는 JDK 8 필요"와 "`--release`는 JDK 9+ 필요"를 동시에 만족할 수 없다. | 추천 |
| D6 | **Boot 2와 Spring 5는 런타임 어댑터를 추가해서 지원한다.** 버전은 **점수가 아니라 관문(gating)**으로 쓴다: `runtime_adapters/versions.py`가 메이저를 먼저 정하고, `Boot2Adapter.matches`는 메이저가 2가 아니면 `None`, `Boot3Adapter.matches`는 메이저가 2이면 `None`이다(Spring5/6도 같음). 그래서 기존 최대 점수·동점 규칙에서 동점이 생기지 않는다(R-F2). 실행 인자는 어댑터가 정한다(Boot 2는 `--spring.batch.job.names=`). | REQ-581(b)의 구조를 그대로 쓴다. | 추천 |
| D7 | **Batch 4 메타 스키마 차이는 런타임에 컬럼을 보고 판정한다**(`information_schema.COLUMNS`). 정적 버전 판정에 기대지 않는다. | `BATCH_JOB_EXECUTION_PARAMS`의 컬럼이 4(`KEY_NAME`·`STRING_VAL`…)와 5(`PARAMETER_NAME`·`PARAMETER_VALUE`)에서 다르다. 실제 DB를 보면 정적 판정이 틀릴 일이 없다. Java 쪽은 기존 `BatchMeta.columns()`(JDBC `DatabaseMetaData`)를 써서 PostgreSQL에서도 동작한다(R-5). | 추천 |
| D8 | **Ant는 bbtg가 Ant를 직접 실행한다**(호스트 `ant`, 또는 `ANT_HOME`). 산출물 경로와 classpath는 `build.xml`을 정적으로 읽고, 빌드 뒤 디스크에서 확인한다. Ivy는 따로 다루지 않는다(Ant 대상이 retrieve를 부르면 그 결과 디렉터리가 classpath fileset에 잡힌다). | Ant 의미론을 다시 구현하지 않으려는 것이다. | 추천 |
| D9 | **Eclipse는 bbtg가 직접 컴파일한다.** `.classpath`의 `src`·`lib`·`output`·`con` 항목을 읽어 `javac --release N`으로 컴파일하고, 비 Java 리소스를 복사한다. 해석할 수 없는 항목(`var`, `USER_LIBRARY`, 다른 프로젝트 참조)은 사용자 매핑 플래그가 없으면 `build_unsupported:`로 막는다. | 빌드 도구가 없으므로 bbtg가 빌드 도구 역할을 맡는다. | 추천 |
| D10 | **빌드 도구 판정 우선순위:** `--build` 플래그 → Gradle → Maven → Ant → Eclipse. Gradle과 Maven 파일이 함께 있으면 경고(`build_ambiguous`)를 남기고 Gradle을 쓴다. 빌드 파일이 하나도 없으면 `build_unsupported: no build file`이다. | 기존 정본 `coverage_tools.detect_build_system`의 Gradle 우선과 맞춘다. Ant와 `.classpath`가 함께 있으면 Ant가 실제 빌드이고 `.classpath`는 IDE 메타데이터다. | 추천 |
| D11 | **Ant 빌드는 호스트 Ant를 요구한다.** bbtg 제품 코드는 Ant를 내려받지 않는다. E2E 하네스만 체크섬을 검증한 Apache Ant 1.10.15 배포본을 캐시에 받아 쓴다. | 제품이 네트워크에서 실행 파일을 받으면 공급망 위험이 생긴다. 테스트 하네스에서는 재현성이 더 중요하다. | 추천 |
| D12 | **새 E2E는 별도 하네스 `tests/e2e/variants/run_e2e.py`(E2E-V1~V8)에 둔다.** V1은 batch, V2·V3은 forms, V8은 scheduled 하네스를 `--fixture`로 다시 쓴다. 이렇게 해서 "같은 단언 집합"(REQ-585a·586a·587a)을 문자 그대로 만족한다. | forms `--all`의 시간 예산(1800초, REQ-596)을 지키려는 것이다. | 추천 |

## 3. 빌드 어댑터 계층(`skills/common_lib/build_adapters/`)

### 3.1 계약

```python
class BuildAdapter:                # 구현 시그니처(E-1·E-2) — 계약 selftest가 모든 어댑터의 매개변수 이름을 inspect.signature로 대조한다
    id: str                        # "maven" | "gradle" | "ant" | "eclipse"
    def detect(root: Path, opts: BuildOptions | None = None) -> Evidence | None   # R-24: --ant-file 등 옵션을 본다
    def legacy_argv(packaging: str) -> list                                       # R-20: coverage_tools.package_command 호환(고정 argv)
    def layout(root: Path, opts: BuildOptions) -> Layout                          # §5
    def java_release(root: Path, module: Module, opts: BuildOptions) -> int | None   # §6.1
    def package(root: Path, module: Module, packaging: str, opts: BuildOptions) -> BuildStep   # packaging ∈ {"boot_fat_jar", "plain_jar"} (R-23)
    def runtime_classpath(root: Path, module: Module, opts: BuildOptions, resolve: bool, runner=None) -> ClasspathResult
    def test_step(root: Path, module: Module, test_classes: str, invocation: dict, sys_props: list, env: dict,
                  opts: BuildOptions) -> BuildStep
    def test_reports_dir(root: Path, module: Module, run_id: str, task: str | None = None) -> Path
    def class_output_dirs(root: Path, module: Module) -> list[Path]   # JaCoCo classfiles, 빌드 뒤
    def coverage_report_dir(root: Path, module: Module) -> Path
    def dependencies(root: Path, module: Module) -> dict[str, str]    # artifactId → version (런타임 어댑터 증거, §6.2a)

@dataclass
class ClasspathResult:             # 경로는 프로젝트 루트 기준 상대, 모듈 접두 포함(R-22)
    strategy: str                  # boot_fat_jar | runnable_jar | copy_dependencies | classes_dir
    app_artifact: str | None
    lib_dir: str | None
    entries: tuple = ()            # Ant·Eclipse 순서 보존 항목(§4.6), Maven·Gradle은 ()
    checks: dict

@dataclass
class BuildOptions:                # 필드 = §10.1 플래그의 snake_case(복수형 maven_profiles·ant_properties·eclipse_vars·eclipse_userlibs) + run_id·dialect (R-28)
    build, module, maven_profiles, ant_file, ant_target, ant_properties, eclipse_workspace, eclipse_vars, eclipse_userlibs,
    test_root, test_lib_dir, java_release, boot_major, build_java_home, tool_java_home, run_id: str | None = None, dialect: str = "mysql"
```

- `test_step`은 클래스 목록만이 아니라 **기존 `resolve_test_invocation` 계약**(`--test-task`·`--test-cmd`·Maven 프로필·Gradle 작업·포함/제외 태그·빈 테스트 감지·래퍼 선택)을 입력으로 받는다. Maven·Gradle 어댑터는 지금 `build_test_command`가 만드는 argv를 그대로 낸다(모듈 `.`). Ant·Eclipse는 `--test-task`·`--test-cmd`를 지원하지 않고(`build_unsupported: … test task option`), 태그는 Console Launcher `--include-tag`·`--exclude-tag`로 옮긴다. 빈 테스트(실행 0건)는 모든 어댑터에서 지금처럼 실패다(R-8).
- 결과 파싱(`coverage_tools.parse_test_counts`)과 커버리지 리포트(`generate_report`)는 `Module`과 어댑터를 인자로 받는다. 모듈 `.`의 Maven·Gradle은 지금 경로(`target/classes`·`build/classes/java/main`)를 그대로 쓴다(R-1).

- **Gradle 테스트 단계의 시스템 프로퍼티(E-3):** Gradle은 명령행 `-D`를 Gradle JVM에만 주고 포크된 Test JVM에는 넘기지 않는다. 그래서 `GradleAdapter.test_step`은 argv 끝에 `--init-script <build_adapters/gradle/bbtg-test-init.gradle> -Dbbtg.test.forward=<keys>`를 붙이고, 이 init script가 나열된 키를 Test 작업의 `systemProperty`로 옮긴다(SUT 빌드 파일은 고치지 않음). 비밀값은 여기서도 env로만 간다.
- `BuildStep`은 `argv`, `cwd`, `env`, `timeout` 묶음이다. 또는 `callable`(bbtg 내부 빌드, Eclipse의 javac 컴파일)일 수 있다. 실행은 기존 `run_step`이 맡는다. **비밀값(DB 비밀번호)은 `env`로만 넘긴다. argv에 넣지 않는다**(4c 규칙). `secret_argv.py` 검사를 모든 BuildStep에 적용한다.
- `registry.py`는 `ADAPTERS=[GradleAdapter, MavenAdapter, AntAdapter, EclipseAdapter]`이고 `classify(root, override=None, opts=None)`를 제공한다(D10, R-24). 런타임 어댑터 registry와 같은 모양이다(`register`·`unregister`·`by_id`).
- 판정 결과는 `.bbtg/artifacts/test-env/runtime.json`에 기록한다. `build`는 이미 있는 필드이고(`prepare-test-env/cli.py:1275`) 값의 출처만 `build_adapters.registry.classify`로 바뀐다(Maven·Gradle은 같은 값). 새 필드는 `build_evidence`·`modules`·`module`·`java_release`(정수)·`java_release_source`·`runtime_image`·`app_artifact` 7종이다(R-18, E-4). 기존 `java_version`(문자열)은 HTTP 소비자 호환으로 남기고, `java_release`는 그 정수 정규화다(R-F10).

### 3.2 런타임 어댑터와의 경계

- 지금 런타임 어댑터의 `package_command(build)`는 빌드 도구 명령을 직접 만든다. 앞으로는 **패키징 의도**(`packaging()` → `"boot_fat_jar"` | `"plain_jar"`)만 내놓는다. 명령은 빌드 어댑터가 만든다.
- `coverage_tools.package_command(build, runtime)`는 레지스트리를 거치는 얇은 호환 함수로 남긴다. 기존 호출부(run-batch-job·run-scheduled-job·run-listener-tests·run-dbjob-tests)는 새 API로 옮기되, 출력 argv가 바뀌지 않음을 selftest로 고정한다. Maven 단일 모듈 Boot의 `mvn -q -DskipTests package`와 비 Boot의 기존 명령이 대상이다.
- **비 Boot classpath 소유:** `runtime_adapters/base.py:resolve_nonboot_classpath`는 `jar_checks`·jdeps 기반 `runnable_jar` 판정과 프로브의 `force="copy_dependencies"` 폴백을 유지하되, 복사 단계·`lib_dir`·앱 산출물 경로는 `BuildAdapter.runtime_classpath`에 위임한다. 전략은 `boot_fat_jar | runnable_jar | copy_dependencies | classes_dir` 넷이다. `COPY_DEPS` 상수는 maven 어댑터로 옮긴다. `startup_probe.find_app_jar`는 `Layout`·어댑터 인지형으로 바꾼다(`target`·`build/libs` 하드코딩 제거, 모듈 `.`의 결과 불변)(R-F5).
- 런타임 lint(`runtime_adapters/lint.py`)에 **빌드 lint**를 추가한다.
  - 토큰: `mvn`, `mvnw`, `gradlew`, `dependency:copy-dependencies`, `dependency:build-classpath`, `copy-dependencies`, `build.xml`, `.classpath`, `ANT_HOME`, `--init-script`.
  - 이 토큰들은 `build_adapters/` 밖에 있으면 안 된다.
  - 대상 목록은 배치 파이프라인 파일(RUNTIME_TARGETS·FORMS_TARGETS 합집합 + run-* cli + prepare-test-env + `runtime_adapters/base.py` + `startup_probe.py` + `run_resources.py`)이다.
  - HTTP 파이프라인 파일은 대상이 아니다(§1.3).

### 3.3 `packaging × build` 행렬

| packaging \ build | maven | gradle | ant | eclipse |
|---|---|---|---|---|
| boot_fat_jar | `mvn -q -DskipTests [-pl M -am] package` (기존 Boot 경로) | `./gradlew`(래퍼가 있으면) 또는 PATH `gradle` `-q [:M:]bootJar`. 호환 함수 `package_command`는 고정 argv `./gradlew -q bootJar`(R-20) | `build_unsupported: boot app requires maven or gradle (ant)` | 같은 사유(eclipse) |
| plain_jar(비 Boot) | 모듈 `.`: 두 단계 — `mvn -q -DskipTests package` 뒤 기존 `COPY_DEPS`(`mvn -q dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=target/bbtg-lib`). 멀티 모듈: 한 reactor로 `mvn -q -DskipTests -pl M -am package dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=target/bbtg-lib` (R-2, E-5) | init script `bbtgCopyRuntimeLibs`(§3.4) + `[:M:]jar` | `ant -f <build.xml> <target>`(§4.3) | bbtg 내부 컴파일(§4.4) |

### 3.4 Gradle 비 Boot classpath

- bbtg는 init script 파일 `build_adapters/gradle/bbtg-init.gradle`을 함께 배포하고 `--init-script <abs path>`로 붙인다. SUT 빌드 파일은 고치지 않는다.
- 이 스크립트는 `java` 플러그인을 쓰는 프로젝트마다 `bbtgCopyRuntimeLibs`(Copy 작업)를 등록한다. 이 작업은 `configurations.runtimeClasspath`를 `build/bbtg-lib`에 복사하고 `jar`에 의존한다.
- 복사 대상에는 형제 모듈의 jar도 들어간다. 멀티 모듈일 때 `:common`이 그렇다.
- 실행 명령은 `./gradlew`(래퍼가 있으면) 또는 `gradle`(PATH)로 `-q [:M:]bbtgCopyRuntimeLibs`를 부른다. 둘 다 없으면 `build_unsupported: gradle not found`다.
- 앱 산출물은 `build/libs/*.jar`에서 `-plain`·`-sources`·`-javadoc` 접미를 뺀 하나다. 둘 이상 남으면 `build_unsupported: gradle jar ambiguous`다.

### 3.5 Maven 멀티 모듈

- 모듈이 하나뿐이면 `-pl` 없이 지금과 같은 argv를 쓴다(골든·selftest 불변).
- 모듈이 둘 이상이면 패키징·classpath는 `mvn -q -DskipTests -pl <M> -am package dependency:copy-dependencies …`이고(한 reactor 안에서 `package` 뒤 복사 — `-pl M -am dependency:copy-dependencies` 단독은 형제 모듈 산출물을 찾지 못해 실패한다, 실측 mvn 3.9.9, E-5), 테스트는 `mvn -pl <M> -am test -Dtest=<classes> -Dsurefire.failIfNoSpecifiedTests=false`다. `-am` 때문에 형제 모듈에도 copy-dependencies가 돌지만 결과는 각 모듈의 `target/bbtg-lib`에만 남으므로 무해하다.
- Maven 프로필(`--maven-profile`)은 레이아웃·패키징·classpath·테스트 argv 모두에 `-P`로 전달한다.
- `coverage_tools.build_test_command`의 `-pl .` 하드코딩은 HTTP 파이프라인 소유라 바꾸지 않는다. 배치 파이프라인은 빌드 어댑터의 `test_step`을 쓴다.

### 3.6 HTTP 파이프라인과의 공존

`coverage_tools.detect_build_system`(빌드 파일이 없으면 `"maven"`으로 폴백)과 `build_test_command`는 HTTP 파이프라인이 쓰므로 그대로 둔다. 배치 파이프라인 진입점의 판정은 `build_adapters.registry.classify`로 바꾼다. 이 진입점은 다음과 같다.

- `inspect-batch`
- `prepare-test-env`
- `run-batch-job`
- `run-scheduled-job`
- `run-listener-tests`
- `run-dbjob-tests`
- `generate-*-tests`(SKILL 안내)

두 판정이 같은 Maven·Gradle 프로젝트에서 같은 결과를 내는지는 하네스 케이스로 확인한다.

## 4. Ant·Eclipse 빌드

### 4.1 탐지

- **Ant:** 프로젝트 루트에 `build.xml`이 있다(또는 `--ant-file`로 지정). 이것만 보면 Ant 증거로 친다. 단, 루트에 `pom.xml`이나 `build.gradle(.kts)`가 있으면 그 빌드 도구가 우선한다(D10).
- **Eclipse:** 루트에 `.classpath`가 있고 `.project`의 `natures`에 `org.eclipse.jdt.core.javanature`가 있다. 다음 경우에는 Eclipse 빌드로 판정하지 않는다.
  - `.classpath`에 `org.eclipse.m2e.MAVEN2_CLASSPATH_CONTAINER`나 `org.eclipse.buildship.core.gradleclasspathcontainer`가 있는데 해당 빌드 파일이 없다. 이 경우는 `build_unsupported: eclipse project managed by m2e/buildship but build file missing`이다.
  - 루트에 다른 빌드 파일이 있다. 그 빌드 도구가 우선한다.

### 4.2 Ant 정적 해석(`build_adapters/ant_model.py`)

- **입력:**
  - `build.xml`과, 거기서 정적 경로로 `<import file>`·`<include file>`하는 파일들(깊이 3까지)
  - `<property file="...">`
  - `<property name value|location>`
  - `<property environment="env"/>` 아래 `${env.X}` 참조. 해석할 수 없는 참조로 기록한다.
- **속성 해석:** Ant의 불변 규칙(먼저 정의된 값 우선)을 따른다. `-D` 명령행 값은 `--ant-property K=V`로만 받는다. 해석하지 못한 `${…}`가 산출물 경로나 classpath에 남으면 `build_unsupported: ant property unresolved: <name>`이다.
- **대상 선택:**
  1. `--ant-target`이 있으면 그것을 쓴다.
  2. 없으면 의존 그래프(`depends`)를 따라 `<jar>` 작업에 닿는 대상을 찾는다. 하나뿐이면 그것이다.
  3. `<jar>`에 닿는 대상이 없으면 `<javac>`에 닿는 대상을 찾는다. 하나뿐이면 그것이다.
  4. 여러 개면 `default` 대상이 그중 하나일 때 `default`를 쓴다.
  5. 그래도 정할 수 없으면 `build_unsupported: ant target ambiguous (candidates: …; use --ant-target)`이다.
- **읽을 수 없는 빌드 파일(E-6):** `build.xml`(또는 `--ant-file`)이 없거나 XML로 읽을 수 없으면(외부 엔티티 선언 포함) `build_unsupported: ant build file unreadable: <path>`다.
- **줄 번호(E-7):** agent 사이트는 소스 줄로 매칭하므로, agent 경로 엔트리(하드코딩 시각·cron 발화·시계 이동)는 선택한 `<javac>`가 줄 번호를 남길 때만 생성한다. 마지막 `-g` 계열 `<compilerarg>`가 정하고, 없으면 `debug="true"`이고 `debuglevel`이 없거나 `lines`를 포함해야 한다. 아니면 그 엔트리에 `trigger_unavailable: ant <javac> compiles without line numbers (debug off or debuglevel without lines) — bbtg agent sites are matched by source line; set debug="true" on <javac>`를 단다(fail closed). 판정 중 예상 밖 예외면 같은 문구 끝에 ` (internal: <예외 종류>)`를 붙인다(E-38).
- **산출물:** 선택한 대상의 폐포에 든 `<jar destfile>`이 앱 jar다. `<jar>`가 없으면 `<javac destdir>`이 클래스 디렉터리다. `<javac>`가 여러 개면 `srcdir`가 테스트 경로(`test`·`tests`·`src/test`를 포함)인 것을 빼고, 하나가 남아야 한다.
- **classpath:** 선택한 `<javac>`의 `classpath`·`classpathref`·중첩 `<classpath>`가 참조하는 `<path>`를 해석한다. `<fileset dir includes|excludes>`, `<pathelement location|path>`, `<path refid>`가 대상이다. 해석은 **빌드를 실행한 뒤** 디스크에서 glob으로 한다. 이렇게 하면 Ivy retrieve 결과도 잡힌다.
  - 실행 classpath는 이 컴파일 classpath에 클래스 디렉터리(또는 앱 jar)를 더한 것이다. Ant는 런타임 scope 구분이 없으므로 컴파일 classpath를 실행 classpath로 쓴다.
  - 테스트 전용 jar(`junit*`, `hamcrest*`, `mockito*`)는 실행 classpath에서 뺀다. 이 제외 목록은 닫힌 집합이고 레지스트리에 둔다.
- **소스 루트:** 선택한 `<javac srcdir>`(쉼표·`<src path>` 다중 지원)가 소스 루트다.
- **리소스 루트:** 같은 대상의 폐포에 든 `<copy todir=<classes destdir>>`의 `<fileset dir>`이다. 없으면 소스 루트에서 비 Java 파일을 찾는다.

### 4.3 Ant 실행

- 실행 파일은 `ant` on PATH, 그다음 `$ANT_HOME/bin/ant` 순서로 찾는다. 둘 다 없으면 `build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)`이다.
- argv는 `ant -noinput -buildfile <build.xml> [-D…(--ant-property)] <target>`이다. JDK는 빌드 JDK(§6.4)를 쓴다.
- 산출물 jar나 클래스 디렉터리가 빌드 뒤에 없으면 `build_failed:`로 실패한다. 이것은 실행 오류다. 판정 사유가 아니다.
- 실행 classpath는 `<module>/.bbtg/build/lib/`로 복사한다. 비 Boot 경로의 Dockerfile은 이 디렉터리를 `/app/lib`로 COPY한다(§9.2).
- `runtime_classpath(resolve=True)`는 산출물이 없으면 선택한 대상을 먼저 실행한다(새 체크아웃의 `prepare-test-env --resolve-classpath`, E-8). 빌드 뒤 classpath 순서가 정적 예측과 다르면 실행기 사전 검사 실패다.
- JaCoCo classfiles는 `<javac destdir>`(legacy-ant: `build/classes`)이다. bbtg는 Ant 산출물을 다시 컴파일하지 않으므로 `.bbtg/build/classes`는 Eclipse 어댑터만 쓴다(R-17).

### 4.4 Eclipse 정적 해석·컴파일(`build_adapters/eclipse_model.py`)

`.classpath`를 XML로 읽을 수 없으면(선언 인코딩을 존중한 바이트 파싱 실패) `build_unsupported: eclipse classpath unreadable: <path>`다(E-6). 항목은 아래처럼 처리한다.

| kind | 처리 |
|---|---|
| `src`(상대 경로) | 소스 루트다. `output` 속성이 있으면 출력 디렉터리, `including`·`excluding` 패턴은 컴파일 대상 필터로 쓴다. `<attribute name="test" value="true"/>`가 있으면 테스트 소스이므로 제외한다. |
| `src`(`/OtherProject`로 시작) | 다른 프로젝트 참조다. `--eclipse-workspace <dir>`가 있으면 `<dir>/OtherProject`를 같은 규칙으로 먼저 컴파일해 classpath에 넣는다. 없으면 `build_unsupported: eclipse project reference /OtherProject (use --eclipse-workspace)`다. |
| `lib`(상대 경로) | jar 또는 클래스 디렉터리다. |
| `lib`(`/OtherProject/…` 워크스페이스 경로) | `--eclipse-workspace`로 해석한다. 없으면 위와 같은 사유다. |
| `lib`(절대 경로) | 그대로 쓴다. 파일이 없으면 `build_unsupported: eclipse lib missing: <path>`다. |
| `var` | `--eclipse-var NAME=<dir>`로 해석한다. 없으면 `build_unsupported: eclipse classpath variable <NAME>`이다. |
| `con` `org.eclipse.jdt.launching.JRE_CONTAINER[/…/JavaSE-X]` | Java 수준 증거다(§6.1). |
| `con` `org.eclipse.jdt.USER_LIBRARY/<name>` | `--eclipse-userlib <name>=<dir>`(디렉터리 안의 `*.jar`)로 해석한다. 없으면 `build_unsupported: eclipse user library <name>`이다. |
| `con` `org.eclipse.jdt.junit.JUNIT_CONTAINER/*` | 무시한다(테스트 전용). |
| 그 밖의 `con` | `build_unsupported: eclipse container <path>`다. |
| `output` | 기본 출력 디렉터리다. bbtg는 이 디렉터리에 쓰지 않는다. 대신 `<module>/.bbtg/build/classes`에 컴파일한다(IDE 산출물 오염 방지). |

- **소스 인코딩(E-9, P-20 수정):** `.settings/org.eclipse.core.resources.prefs`에서 **가장 구체적인 키가 이긴다**(Eclipse 의미): 파일 `encoding//<file path>` → 중간 폴더 → 소스 루트 `encoding/<src path>`(또는 `encoding//<src path>`) → 프로젝트 `encoding/<project>` → UTF-8. 파일 단위 인코딩이 다른 소스는 그 인코딩으로 따로 컴파일한다(출력 디렉터리를 `-cp`에 포함).
- **컴파일:** argv는 `javac --release N -encoding E -d <module>/.bbtg/build/classes -cp <libs> @<sources.txt>`이고 도구 JDK로 돈다. 도구 javac 메이저가 21 이상이면 `-proc:full`을 붙인다(JDK 23부터 annotation processing 기본 비활성, JDK-8306819). 17~20은 기본값으로 classpath의 processor(Lombok 등)가 적용된다. `--release` < 11이면 `-Xlint:-options`를 붙여 "source value 8 is obsolete" 경고가 진단을 가리지 않게 한다(이 두 규칙은 bbtg가 내는 모든 javac 호출에 공통, R-F3·R-F13).
  - 컴파일 오류는 `build_failed:`(실행 오류)이고, javac 출력 마지막 40줄을 함께 남긴다.
  - 비 Java 파일(`.properties`, `.xml`, `.sql` 등. `including`·`excluding` 필터 적용)은 출력 디렉터리로 복사한다.
- **실행 classpath:** §4.6의 순서 보존 규칙으로 `<module>/.bbtg/build/lib/`에 둔다. 앱 산출물은 클래스 디렉터리이며 `strategy: "classes_dir"`로 기록한다.

### 4.6 Ant·Eclipse 실행 classpath 순서 보존

- Ant·Eclipse는 classpath 순서가 의미를 가질 수 있고 같은 파일 이름의 jar가 둘일 수 있다. 그래서 `/app/lib/*` 와일드카드를 쓰지 않는다.
- 선언 순서대로 항목을 `<module>/.bbtg/build/lib/NNN-<basename>`(jar) 또는 `NNN-<dirname>/`(클래스 디렉터리, 통째 복사)로 둔다. `NNN`은 0부터의 3자리 순번이다. 같은 경로가 두 번 나오면 첫 번째만 둔다.
- `lib/classpath.txt`에 순서 목록을 남기고, Dockerfile entrypoint는 그 순서의 명시적 `-cp`(`/bbtg-overlay:/app/classes:/app/lib/000-a.jar:…`)를 쓴다.
- Maven·Gradle은 지금처럼 `copy_dependencies` + `/app/lib/*`다(golden 불변)(R-14).

### 4.5 Boot 앱과 Ant·Eclipse

런타임이 `boot`(Boot 2·3)인데 빌드가 Ant·Eclipse면 `build_unsupported: boot app requires maven or gradle (<build>)`이다. 이 사유는 패키징 단계가 아니라 **판정 단계(`inspect-batch --list`)**에서 엔트리의 `generation: unsupported`로 나온다. 실행기는 runtime.json `runtime`이 `boot`이면 `executor_build.resolve`에서 같은 문구로 EXIT_PRECHECK를 낸다(E-36). 이 사유는 `forms.scope_reasons`와 1차 batch(F1)·scheduled(F6) 진입점에서 같은 문구로 낸다.

## 5. 소스 레이아웃(`skills/common_lib/source_layout.py`)

### 5.1 데이터

```python
@dataclass(frozen=True)
class Module:
    path: str                  # 프로젝트 루트 기준 상대 경로, 단일 모듈은 "."
    name: str                  # artifactId / Gradle project path(":batch-app") / Ant project name / Eclipse project name
    source_roots: tuple[str]   # 모듈 기준 상대
    resource_roots: tuple[str]
    test_source_root: str      # 생성 테스트가 들어갈 곳
    test_resource_root: str
    output_dir: str            # 컴파일 산출물(빌드 뒤)
    java_release: int | None
    packaging: str             # "jar" | "war" | "pom"(집계 모듈) | "unknown"

@dataclass(frozen=True)
class Layout:
    build: str
    root: Path
    modules: tuple[Module]
    warnings: tuple[str]
```

### 5.2 Maven

- **모듈:** `<modules><module>`를 재귀로 읽는다(깊이 4까지). `<profiles>` 안의 모듈은 `--maven-profile`로 켠 프로필만 읽는다. 패키징이 `pom`인 집계 모듈은 대상에서 뺀다.
- **루트:**
  - `<build><sourceDirectory>`·`<resources><resource><directory>`·`<testSourceDirectory>`·`<testResources>`가 있으면 그 값, 없으면 기본값이다.
  - `${project.basedir}`·`${basedir}`는 해석한다. 다른 `${…}`는 `<properties>` 안에서 해석하고, 해석하지 못하면 `build_unsupported: maven property unresolved: <name>`이다.
  - `build-helper-maven-plugin`의 `add-source`·`add-resource` 실행 설정도 소스 루트에 더한다.
- **부모 상속:** 자식 POM에 없는 `sourceDirectory`는 상대 경로 `<parent><relativePath>`(기본값 `../pom.xml`)가 저장소 안에 있을 때만 상속한다. 저장소 밖 부모(BOM 등)는 기본값을 쓰고 경고를 남긴다.

### 5.3 Gradle

- **모듈:** `settings.gradle(.kts)`의 `include(...)`·`include '...'`에서 문자열 리터럴만 읽는다. `project(':x').projectDir = file('...')`도 리터럴일 때만 반영한다.
  - 계산된 include(루프, 변수)가 있으면 경고 `gradle_settings_dynamic`을 남긴다. 이때는 하위 디렉터리 중 `build.gradle(.kts)`가 있는 곳을 모듈로 쓴다(지금의 `inspect-stack` 방식).
  - 이 폴백은 판정을 약하게 하지 않는다. 모듈 목록은 대상 탐지 범위일 뿐이고, 각 모듈은 자기 빌드 파일로 다시 검증하기 때문이다.
- **루트:** `sourceSets { main { java { srcDirs = [...] / srcDir '...' } resources {…} } }`의 리터럴만 읽는다. 없으면 기본값이다. 계산식이면 `build_unsupported: gradle sourceSets dynamic`이다.

### 5.4 Ant·Eclipse

- 모듈은 하나(`"."`)이고, 루트는 §4.2·§4.4에서 정한다. `--eclipse-workspace`로 참조 프로젝트를 넣어도 대상 모듈은 하나이고, 참조 프로젝트는 classpath에만 들어간다.
- **테스트 소스 루트:** `bbtg-test/java`. **테스트 리소스 루트:** `bbtg-test/resources`. 모듈 기준 상대 경로이고 `--test-root`로 바꿀 수 있다.
  - Ant·Eclipse에는 테스트 디렉터리 관례가 없다. 기존 `test/`를 쓰면 프로젝트의 기존 JUnit 4 테스트와 섞이므로 전용 디렉터리를 쓴다.

### 5.5 엔트리포인트 필드

- batch-map 엔트리에 `module`(Module.path)을 추가한다. 단일 모듈 프로젝트에서는 `"."`이다.
- golden 비교에서는 `module == "."`인 필드를 정규화한다. 그래서 기존 goldens는 바뀌지 않는다(REQ-594).
- 같은 FQN의 클래스가 두 모듈에 있으면 엔트리 이름 앞에 `<module>:`을 붙이고 경고 `entry_name_qualified`를 남긴다.

### 5.6 바꿀 소비자(배치 파이프라인만)

조사(2026-11-14)에서 나온 하드코딩 위치 중 배치 파이프라인 소유인 것을 `source_layout`으로 옮긴다.

- `inspect-batch/{cli.py, detect_cron_main.py, detect_sched.py}`
- `prepare-test-env/cli.py`(5곳)
- `common_lib/{runtime_adapters/base.py(build_text, scan_project), startup_probe.py(find_app_jar), coverage_tools.py(parse_test_counts, generate_report — 모듈 인자 추가), config_sources.py(overlay base), spring_props.py, sql_tables.py, inspector.py}`. 이 중 HTTP 파이프라인도 쓰는 `inspector.py`·`sql_tables.py`는 `layout=None`일 때 지금 동작을 유지하는 인자를 추가한다.
- `run-batch-job/probe_forms.py`
- `run_resources.py(stale_support_classes)`
- 지원 클래스 템플릿 `BatchLauncher.java`·`ScheduledLauncher.java`의 `src/main/resources` 읽기. 실행기가 시스템 프로퍼티 `bbtg.resource.roots`(경로 구분자 `File.pathSeparator`)로 넘기고, 값이 없으면 지금 경로를 쓴다.

- 배치 생성 단계에서도 쓰는 공용 도구(`plan-tests._batch_focal`·`find-external-calls._find_src_root`·`derive-test-data`의 매퍼 기본 경로·`scan-test-assets`의 테스트 루트·`troubleshoot-failures`·`run-batch-job`의 `src/test/java` 테스트 탐색)는 `--layout` 선택 입력을 받는다. 입력이 없으면 지금 기본값이다. 하네스 케이스로 비표준 루트(`multimodule`의 `src/java`, `legacy-eclipse`의 `src`)에서 이 도구들이 엔트리를 찾고 테스트를 선택함을 확인한다(R-2).
- `mutate-red-params`·`assess-mutation`(HTTP 전용)은 바꾸지 않는다.

## 6. Java 수준과 런타임 이미지

### 6.1 판정(모듈 단위, 처음 맞는 값)

| 빌드 | 증거(우선순위 순) |
|---|---|
| Maven | `maven.compiler.release` → `<release>`(compiler plugin) → `java.version` → `maven.compiler.target` → `maven.compiler.source`. 자식에 없으면 저장소 안 부모에서 상속한다. |
| Gradle | `java { toolchain { languageVersion = JavaLanguageVersion.of(N) } }` → `options.release = N` → `targetCompatibility` → `sourceCompatibility`(`'1.8'`, `JavaVersion.VERSION_1_8`, `8` 모두). 하위 프로젝트에 없으면 루트의 `allprojects`·`subprojects` 블록 리터럴을 쓴다. |
| Ant | 선택한 `<javac>`의 `release` → `target` → `source`(속성 해석 후). 없으면 `ant.build.javac.target`·`ant.build.javac.source` 속성이다. |
| Eclipse | `.settings/org.eclipse.jdt.core.prefs`의 `org.eclipse.jdt.core.compiler.release=enabled`일 때 `compiler.compliance` → `org.eclipse.jdt.core.compiler.codegen.targetPlatform` → `compiler.source` → `.classpath` JRE_CONTAINER의 `JavaSE-X`/`J2SE-1.X`. |

- `"1.8"`은 8로 정규화한다. 9 미만이면 `"1.N"`을 N으로 읽는다.
- 판정할 수 없으면 `java_level_unknown: <module>`로 미지원이다(새 사유 접두, §11). `--java-release N`이 있으면 그 값을 쓰고 근거를 `user_flag`로 기록한다.
- `run_resources.detect_java_release`의 "못 찾으면 17" 폴백은 HTTP 파이프라인과의 호환을 위해 함수 시그니처만 남긴다. 배치 파이프라인 경로는 `source_layout`의 값을 쓴다.
  - **기존 fixture 회귀 위험:** golden 대상 fixture 11종과 `tests/springboot-jpa`(Gradle `sourceCompatibility '17'`)는 17로 판정됨을 하네스로 고정한다. `tests/spring-mybatis`는 `java.version 11`이므로 11(`eclipse-temurin:11-jre`)이고 HTTP 파이프라인 fixture다. Java 수준 선언이 없는 정적 fixture(`tests/forms-static/*` 일부)는 그 fixture의 목적(음성 판정)에 따라 하네스 기대값을 fixture별 표(`tests/expected_java_release.py`)로 둔다(R-10).
- **MIN_RELEASE 분리:** `run_resources.MIN_RELEASE = 17`은 "호스트 javac 최소"와 "대상 release 최소"를 겸하고 있고 run-scheduled-job·run-listener-tests·run-dbjob-tests가 release < 17을 거부한다. 이것을 `MIN_TOOL_JAVAC = 17`과 `MIN_TARGET_RELEASE = 8`로 나누고 세 실행기의 사전 검사를 바꾼다. Boot 2 Java 8이 `build_override`까지 도달함을 selftest로 확인한다(R-3).

### 6.2 Boot·Spring·Batch 버전 판정

- **Boot 메이저:** 기존 `detect_dbjob.boot_major`(parent·BOM·Gradle plugin)를 `runtime_adapters/versions.py`로 옮기고 공유한다. 2이면 `Boot2Adapter`, 3이면 `Boot3Adapter`다.
  - `--boot-major N`(2|3)이 있으면 그 값을 쓰고 근거를 `user_flag`로 기록한다.
  - 판정할 수 없으면 Boot 3로 두고 경고 `boot_version_unknown`을 남긴다. 이것은 지금 동작(`scheduled_launcher_class`의 3.2 기본값)을 그대로 유지하는 것이다. §1.4 반목표의 유일한 예외로, 회귀 회피를 위해 둔다.
- **Spring 메이저(비 Boot):** 다음 중 하나로 판정한다. 5이면 `Spring5Adapter`, 6이면 `Spring6Adapter`다.
  - Maven·Gradle은 의존 선언의 `spring-context`·`spring-core` 버전, `spring.version` 속성, `spring-framework-bom` 버전이다.
  - Ant·Eclipse는 classpath jar 파일 이름(`spring-context-5.3.39.jar`)이다.
  - 판정할 수 없으면 `runtime_unknown: spring version`이다(비 Boot는 지금도 버전 증거가 없으면 점수 차이로만 고르므로, 사유를 구체화하는 변경이다).
  - **Boot 부모에서 추론(E-10):** Spring 버전 선언이 없으면 Boot 부모·BOM의 메이저로 정한다(Boot 3 → 6, Boot 2 → 5). `--boot-major`에서는 추론하지 않고 추가 증거 점수도 주지 않는다 — 명시 Spring 버전이 있으면 그것이 이긴다. 이 규칙으로 `forms-static/runtime-conflict`의 기존 판정(`tie between boot3, spring6`)이 그대로다(REQ-594a).
- **Batch 메이저:** 탐지에는 필요 없다. `JobBuilderFactory`(4)와 `JobBuilder(name, repo)`(5)를 둘 다 탐지한다(§7.2). 메타 스키마는 런타임에 판정한다(D7).

### 6.2a 런타임 어댑터에 주는 의존 증거

- 지금 런타임 어댑터 규칙은 `Project.build_text`(pom·gradle 텍스트 연결)에 기댄다. 예: `Spring6Adapter`의 F2 XML Job 규칙(`spring-batch-core`), `_spring6_dep`, `Boot3Adapter`의 Boot 플러그인 규칙. Ant·Eclipse는 이 텍스트가 비어 분류가 `runtime_unknown`이 된다.
- `Project`에 `dependencies: dict[str, str]`(artifactId → version)를 추가하고 `BuildAdapter.dependencies(module)`가 채운다. Maven·Gradle은 빌드 파일 선언(속성·BOM 해석 포함, 지금 `build_text` 정규식과 같은 범위), Ant·Eclipse는 해석한 classpath jar 파일 이름(`<artifactId>-<version>.jar`)에서 읽는다. 버전을 못 읽는 jar는 이름만 넣는다.
- 기존 규칙은 `"spring-batch-core" in project.build_text`를 `"spring-batch-core" in project.dependencies or … in build_text`로 바꾼다. Ant·Eclipse의 `build_text`는 `build.xml`·`.classpath` 텍스트다. `scan_project`는 `Layout.source_roots`를 훑는다.
- selftest: `legacy-eclipse` → `spring5`, `legacy-ant` → `plain_java17`, Maven·Gradle 기존 fixture의 분류 불변(R-F1).

### 6.3 런타임 이미지

- `runtime_image = "eclipse-temurin:%d-jre" % lts(java_release)`이다. `lts(n)`은 {8, 11, 17, 21} 중 n 이상인 최솟값이고, 21보다 크면 `java_level_unsupported:`다.
  - `java_release=17`이면 지금과 같은 `eclipse-temurin:17-jre`다(golden 불변).
- 비 Boot Dockerfile(`render_plain.py`)은 이 값을 쓴다. Boot Dockerfile은 LLM이 SKILL 안내로 작성하므로, generate-batch-tests·generate-scheduled-tests·generate-tests SKILL.md의 `FROM eclipse-temurin:17-jre` 예시를 "`runtime.json`의 `runtime_image`를 쓴다"로 바꾼다. `check-test-code`는 Dockerfile의 `FROM` 값이 `runtime_image`와 같은지 검사한다(§10.3).

### 6.4 빌드 JDK

- **SUT 빌드 JDK:** Maven·Gradle BuildStep(패키징·classpath 복사·재빌드 runner·**테스트 단계**, E-11·E-35)과 Ant 대상 실행은 `--build-java-home <dir>` 또는 `BBTG_BUILD_JAVA_HOME`이 있으면 그 JDK로 돈다(`JAVA_HOME`과 `PATH` 앞부분 교체). 플래그가 없으면 env를 바꾸지 않고 호스트 JDK다. JDK 8이어도 된다. Ant·Eclipse 테스트 단계(테스트 컴파일·Console Launcher)와 Eclipse 컴파일은 빌드 JDK를 쓰지 않고 도구 JDK가 `--release N`으로 처리한다(E-11 정정, E-37).
- **bbtg 도구 JDK:** agent 빌드·override 컴파일·Eclipse 컴파일·Ant/Eclipse 테스트 컴파일·Console Launcher는 `--tool-java-home` 또는 `BBTG_TOOL_JAVA_HOME`, 없으면 호스트 JDK다. 메이저가 `max(17, java_release)` 미만이면 `build_unsupported: tool JDK <m> < required <n> (use --tool-java-home)`, javac를 찾지 못하면 `build_unsupported: tool JDK javac not found (use --tool-java-home)`이다(E-12). **이 검사는 bbtg가 직접 javac·launcher를 돌리는 곳에만 적용한다(E-13):** Ant·Eclipse 빌드·테스트 컴파일·Console Launcher, 그리고 `--build-agent`·`--build-override` 사전 단계(그 javac는 `--javac` > `--tool-java-home`/`BBTG_TOOL_JAVA_HOME` 순으로 고르고 `JAVA_HOME`(빌드 JDK)을 쓰지 않는다). Maven·Gradle 실행기 경로는 검사하지 않는다. selftest로 "빌드 JDK 8 + 도구 JDK 17" 조합의 argv·환경을 고정한다(R-4).
- 호스트 JDK 17 이상에서 `--release 8`·`--release 11` 컴파일은 지원된다. 오래된 Maven 플러그인이나 Gradle 7.3 미만 래퍼처럼 JDK 17에서 돌지 않는 빌드는 이 플래그로 해결하도록 문서화한다.
- Maven·Gradle 프로젝트의 생성 테스트는 SUT 빌드(빌드 JDK)가 컴파일·실행한다. 빌드 JDK가 8이면 surefire도 8에서 돈다. 지원 클래스가 Java 8 API만 쓰므로 문제없다(§8.1).

## 7. Spring 5 / Boot 2 / Batch 4

### 7.1 런타임 어댑터

| 어댑터 | runtime | 선택 증거 | 차이점 |
|---|---|---|---|
| `Boot2Adapter`(신규) | `boot` | Boot 기동 main + Boot 메이저 2(관문) | `job_launch_args` → `--spring.batch.job.names=<name>`. 로더 클래스는 `org.springframework.boot.loader.JarLauncher`·`PropertiesLauncher`(기존 분기 재사용). |
| `Boot3Adapter`(기존) | `boot` | Boot 기동 main + Boot 메이저 3(또는 불명) | 지금 그대로 |
| `Spring5Adapter`(신규) | `spring` | 비 Boot Spring 컨텍스트 + Spring 메이저 5(관문) | 탐지는 `javax.annotation.PostConstruct`. `forms.py`는 비한정 이름이라 이미 양쪽 namespace를 잡는다. |
| `Spring6Adapter`(기존) | `spring` | 메이저 6 | 지금 그대로 |
| `PlainJavaAdapter`(이름 변경: `PlainJava17Adapter` → `plain_java`) | `plain` | Spring 텍스트 없음 | id 변경은 기존 runtime.json·golden 호환을 위해 `id="plain_java17"`을 유지한다(이름만 정리하지 않음). |

- `registry._boot_priority`와 `classify`(registry.py:60-62)의 `Boot3Adapter` 하드코딩은 `best` 중 `runtime == "boot"`인 어댑터로 바꾼다.
- **override 템플릿의 Spring 5·6 이중 호환:** `NoopTaskScheduler`는 Spring 5.3의 `Date`·`long` 메서드와 Spring 6의 `Instant`·`Duration` 메서드를 **합집합으로** 구현하고, 한쪽 API에만 있는 메서드에는 `@Override`를 붙이지 않는다. 다른 override 템플릿도 같은 원칙이다. selftest는 Spring 5.3.39와 6.1.14 양쪽으로 컴파일하고 no-op 동작을 양쪽에서 실행한다(R-7).
- selftest(관문): Boot 2.7 pom → `boot2`만(동점 없음), Boot 3 pom → `boot3`, 버전 없는 Boot pom → `boot3` + `boot_version_unknown`. Spring 5/6/불명도 같은 3분기.
- `runtime_adapters/__init__.py`의 "어댑터 파일 추가 + `ADAPTERS` 등록만으로 선택된다" 계약(REQ-581b)을 Boot2·Spring5 추가로 실제 검증한다.

### 7.2 Batch 4 탐지(`inspect-batch/detect.py`)

- `jobBuilderFactory.get("<name>")`과 `stepBuilderFactory.get("<name>")`을 Batch 5의 `new JobBuilder("<name>", repo)`와 같은 방식으로 추출한다. 필드명은 주입 이름과 상관없이 `JobBuilderFactory` 타입 필드·파라미터 이름에서 찾는다.
- `detect.py:101`의 "JobBuilderFactory 미지원" 경고와 `inspect-batch/cli.py:324`의 "JobBuilder(5.x)" 문구를 지운다.
- `@EnableBatchProcessing`은 Batch 4·5 모두에서 F2 신호다. `DefaultBatchConfiguration`은 Batch 5에만 있으므로 그대로 둔다.

### 7.3 Batch 메타 스키마(런타임 판정)

- `BatchMeta.java`·`BatchLauncher.java`는 연결마다 1회 기존 `BatchMeta.columns(conn, "BATCH_JOB_EXECUTION_PARAMS")`(JDBC `DatabaseMetaData.getColumns`, MySQL 대소문자 처리 포함)로 컬럼을 읽어 아래 표로 방언을 고른다. 이 방식은 PostgreSQL에서도 동작한다. `probe_forms.py`(mysql 클라이언트, MySQL/MariaDB 전용 범위)만 아래 SQL을 쓴다.

  ```sql
  SELECT COLUMN_NAME FROM information_schema.COLUMNS
   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'BATCH_JOB_EXECUTION_PARAMS'
  ```

  | 컬럼 | 방언 | 조회 |
  |---|---|---|
  | `PARAMETER_NAME` 있음 | Batch 5 | 지금 쿼리 |
  | `KEY_NAME` 있음 | Batch 4 | `KEY_NAME = ? AND STRING_VAL = ?` |
  | 둘 다 없음 | — | `AssertionError("batch meta schema unrecognized: <columns>")` |

  `probe_forms.py`의 SQL은 `lower_case_table_names` 차이 때문에 `UPPER(TABLE_NAME)`으로 비교한다. selftest는 Java 쪽 3분기를 가짜 `DatabaseMetaData`로(PostgreSQL 소문자 컬럼 포함), probe 쪽 3분기를 가짜 mysql 출력으로 확인한다(R-5).
- 메타 스키마 프로비저닝: 확인 결과(2026-11-14) `prepare-test-env`의 `DB_MATRIX`는 `schema_resource`로 리소스 이름(`schema-mysql.sql`·`schema-mariadb.sql`·`schema-postgresql.sql`)만 정하고, 내용은 SUT classpath의 `spring-batch-core` jar(`org/springframework/batch/core/`)에서 꺼낸다. 그래서 4·5 스키마는 자동으로 맞는다. 단, Batch 4.3 jar에는 `schema-mariadb.sql`이 없으므로 MariaDB + Batch 4면 `schema-mysql.sql`로 대체하고 경고를 남긴다. 판정은 **버전 증거**로 한다(Boot 메이저 2·명시 Batch 4·Spring 5 → `schema-mysql.sql`, Boot 3·Batch ≥ 5 → `schema-mariadb.sql`). jar 조회는 증거가 없을 때만 보조로 쓴다 — 출력이 `~/.m2` 내용에 따라 달라지지 않게 한다(E-14, selftest).

- **스키마 초기화 프로퍼티:** `prepare-test-env`의 `compute_schema_init`은 `spring.batch.jdbc.initialize-schema`를 읽고, 없고 Boot 메이저가 2이면 `spring.batch.initialize-schema`를 읽는다(R-F11).

### 7.4 Boot 2와 listener·dbjob

- `run-dbjob-tests`는 지금처럼 `runtime_boot_majors`로 막는다.
- `run-listener-tests`는 Boot 2 앱이면 `warnings`에 `unverified_runtime: boot2 (listener pipeline verified on Boot 3 only)`를 남기고 진행한다. 이것은 막지 않는 경고다. 판정 약화가 아니라 검증 범위 고지다.

## 8. 생성 테스트와 지원 클래스(Java 8 문법)

### 8.1 지원 클래스 변환

대상은 `skills/**/templates/*.java`와 `skills/common_lib/java_templates/*.java` 중 생성 테스트와 함께 SUT 테스트 소스로 복사되는 26개 파일이다. override 템플릿(SUT JVM 안)과 agent 소스도 포함한다. 모두 Java 8로 컴파일되게 바꾼다.

| 금지 구성 | 대체 |
|---|---|
| `record` | `final class` + `final` 필드 + 생성자 + 접근자(이름 유지: `x()`). `equals`·`hashCode`·`toString`은 쓰는 곳이 있으면 구현한다. |
| `var` | 명시 타입 |
| `switch` 화살표·식 | 전통 `switch` 또는 if-else |
| `instanceof` 패턴 | 캐스트 |
| `List.of`·`Map.of`·`Set.of`·`Map.entry` | `Collections.unmodifiableList(Arrays.asList(…))`, 공용 헬퍼 `J8.listOf`·`mapOf` |
| `Stream.toList()` | `collect(Collectors.toList())` |
| `Files.readString`·`writeString`, `Path.of` | `new String(Files.readAllBytes(p), UTF_8)`, `Files.write`, `Paths.get` |
| `String.isBlank`·`strip`·`repeat`·`lines` | 공용 헬퍼 `J8.isBlank`·`strip`·`repeat` |
| `java.net.http.HttpClient` | `HttpURLConnection` 기반 공용 헬퍼 `J8Http`(GET·POST·DELETE, 타임아웃, 상태·본문) |
| `List.copyOf`·`Set.copyOf`·`Map.copyOf` | `Collections.unmodifiableList(new ArrayList<>(…))` 등 |
| `String.stripLeading`·`stripTrailing` | 공용 헬퍼 |
| `Optional.isEmpty`·`orElseThrow()`(무인자) | `!isPresent()`·`get()` |
| `InputStream.readAllBytes`·`transferTo` | 버퍼 루프 헬퍼 |
| 텍스트 블록 | 문자열 연결 |

- 이 표는 시작점이다. 구현 첫 단계에서 템플릿 전체(26개 파일, 약 7.9k줄, `record` 27개, `java.net.http` 3개 파일)를 `javac --release 8`로 컴파일해 나온 오류 목록이 실제 변환 목록이다. §10.3 토큰 표도 그 목록으로 보강한다(R-13).
- 공용 헬퍼 `J8.java`·`J8Http.java`는 `skills/common_lib/java_templates/`에 둔다. 지원 클래스와 함께 같은 패키지(`bbtg.support` 또는 지금 패키지)로 복사된다. 이름 충돌을 피하려고 package-private로 한다. `J8`은 `BatchLauncher`만 쓰고, `TestSchema`·`SchemaDb`·`Db`·`BatchMeta`는 파일 안 private 헬퍼를 쓴다(단독 컴파일·프로젝트 자체 `Db` 재사용, E-15).
- **동작 동등성:** 바꾼 뒤에도 기존 selftest(generate-scheduled-tests 288, generate-batch-tests, listener·dbjob 템플릿 selftest)가 모두 통과해야 한다. 지금 batch·scheduled·listener·dbjob·forms E2E도 Java 17 fixture에서 그대로 green이어야 한다.
- **stale 검사(R-7, E-16):** 모든 지원 클래스 템플릿은 1행 `package ${PACKAGE};`를 두고 2행에 `// bbtg-support-version: 4d`를 둔다. `stale_support_classes(project_dir, test_root=None)`는 사본의 앞 5행에 표식이 없으면 `STALE_SUPPORT_VERSION_MSG`(`%s predates 4d Java 8 support classes — regenerate tests or re-copy support classes (%s: no bbtg-support-version: 4d)`)로 exit 3이다. 일반 이름 7종(`Db`·`WireMockStubs`·`MiniJson`·`CronEval`·`TestSchema`·`SchemaDb`·`JavaSerial`)은 표식 줄을 뺀 본문에 `bbtg` 글자도 옛 bbtg 지문도 없을 때만 프로젝트 자체 클래스로 보고 면제하며, 그 밖의 bbtg 전용 이름은 항상 표식을 요구한다(2단 규칙).

### 8.2 Ant·Eclipse 테스트 실행기(`skills/common_lib/junit_runner.py`)

1. **테스트 의존 해석:** 테스트 의존 버전의 단일 출처는 `inspect-stack/cli.py COMPAT_MATRIX`를 옮긴 `common_lib/test_compat.py`다. 정수 release 키(8·11·17·21)로 행을 고르고, `"1.8"`은 8로 파싱한다(지금 `_resolve_test_env_compat`의 `int("1.8")` 실패 → 17 폴백 결함을 고친다). `inspect-stack`도 이 모듈을 읽는다. 실행기는 이 행의 좌표(Console Standalone 1.10.2 + JUnit Jupiter(api·engine·params)·Platform(commons·engine·launcher)·opentest4j·apiguardian·WireMock(행)·DB 드라이버 — 전이 의존이 필요 없는 것만, RestAssured 없음, R-27, E-17)를 `build_adapters.maven.copy_artifacts`(좌표마다 `mvn -q dependency:copy`)로 `~/.cache/bbtg/test-lib/<sha256(좌표 목록)>/`에 받는다. `junit_runner`는 `copier`를 주입받을 뿐 빌드 도구 토큰을 갖지 않는다(R-29). 캐시는 키별 `fcntl.flock` 잠금, 임시 디렉터리 다운로드, 파일 목록·sha256 검증 뒤 완료 표식(`manifest.json`)을 마지막에 써서 원자적으로 공개한다(agent 빌더와 같은 방식). 표식이 없거나 검증이 틀리면 다시 받는다(R-15, R-F8).

   호스트에 `mvn`이 없으면 `--test-lib-dir <dir>`(미리 준비한 jar 디렉터리)를 요구하고, 둘 다 없으면 `build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)`이다.
2. **테스트 컴파일:** (도구 JDK, §4.4의 `-proc:full`·`-Xlint:-options` 규칙 적용) `javac --release N -encoding UTF-8 -d <module>/.bbtg/build/test-classes -cp <test-lib>:<app classes|jar>:<runtime lib> @tests.txt`이다. 대상은 `bbtg-test/java/**/*.java`다. `bbtg-test/resources`는 출력으로 복사한다.
3. **실행:** `java -jar junit-platform-console-standalone.jar execute --class-path <test-classes>:<test-lib>:<runtime lib> --select-class <FQN>… --reports-dir <module>/.bbtg/build/test-reports/<RUN_ID> --details=tree --disable-banner`이다. 시스템 프로퍼티와 환경변수는 Maven 경로와 같은 값을 넘긴다(`build_sys_props`). 비밀값은 env로만 넘긴다.
4. **결과:** Console Launcher의 레거시 XML 리포트(`TEST-junit-jupiter.xml`)를 기존 surefire 파서가 읽는 위치와 형식으로 정규화한다. 클래스별 `TEST-<FQN>.xml` 분할이 대상이다. 그래서 `troubleshoot-failures`·E2E의 `surefire()`가 바뀌지 않는다.
5. **종료 코드:** 테스트 실패는 1, 컴파일 실패·도구 부재는 `build_failed:`로 2다.

- `BuildAdapter.test_step`은 Ant·Eclipse에서 이 실행기를 `callable` BuildStep으로 돌려준다.
- `commands/run.md`의 실행기 라우팅(테스트 클래스 접미사)은 바뀌지 않는다.

### 8.3 생성 안내(SKILL.md)

- generate-batch·generate-scheduled·generate-listener·generate-dbjob SKILL.md에 "대상 모듈 `java_release`에 맞는 문법" 절을 추가한다. 1차 `generate-tests/SKILL.md:745-770`의 Java 8 대응표를 공용 문서 `docs/java-level-compat.md`로 옮기고 각 SKILL이 이것을 가리키게 한다.
- SKILL 예시의 `List.of`·`Map.of`는 `J8.listOf`·`mapOf`로 바꾼다. 4개 SKILL에서 약 46곳이다.
- 테스트 파일 위치는 `runtime.json.modules[*].test_source_root`를 쓴다. Ant·Eclipse에서는 `bbtg-test/java`다.
- 테스트 의존 선언 안내는 다음과 같다.
  - Maven·Gradle: 지금처럼 사용자가 빌드 파일에 선언하도록 안내한다(SUT 빌드 파일을 bbtg가 고치지 않음).
  - Ant·Eclipse: 실행기가 해석하므로 선언하지 않는다.

## 9. 컨테이너화(prepare-test-env)

### 9.1 runtime.json 추가 필드

```json
{ "build": "ant", "build_evidence": {...}, "modules": [{"path": ".", "name": "legacy-ant", "java_release": 8, ...}],
  "module": ".", "java_release": 8, "runtime_image": "eclipse-temurin:8-jre",
  "strategy": "copy_dependencies" | "classes_dir", "app_artifact": "build/legacy.jar", "lib_dir": ".bbtg/build/lib" }
```

`jar`는 지금처럼 프로젝트 루트 기준 상대 경로(빌드 전 `None`)이고, 모듈 접두가 붙은 산출물 경로는 `app_artifact`에 둔다. 하위 모듈은 패키징 뒤 `jar`·`jar_digest`를 그 모듈 jar로 기록한다(E-4·E-18). `java_release_source`는 `--java-release`이면 `user_flag`다.

`module`은 이번 실행 대상 모듈이다. 멀티 모듈에서 대상 엔트리가 여러 모듈에 걸치면 `prepare-test-env --module <path>`로 하나를 고른다. 지정이 없고 배치 엔트리가 있는 모듈이 둘 이상이면 오류로 멈춘다. 이것은 실행 오류이고, 메시지는 후보 모듈 목록이다.

### 9.2 비 Boot Dockerfile(`render_plain.py`)

- **`FROM`:** `runtime_image`.
- **`COPY`:** 앱 산출물(`app_artifact`가 jar면 `/app/app.jar`, `classes_dir`이면 `/app/classes/`)과 `lib_dir` → `/app/lib`. **Docker build context와 Dockerfile 위치는 지금과 같다**(compose `context: ..` = 프로젝트 루트, `dockerfile: docker/Dockerfile`). 멀티 모듈이면 COPY 원본은 모듈 접두가 이미 든 `app_artifact`·`lib_dir` 값을 그대로 쓴다(`COPY batch-app/target/batch-app-1.0.jar /app/app.jar` — `render_dockerfile`은 접두를 덧붙이지 않는다, R-22). 모듈 `.`이면 접두가 없어 지금과 바이트 단위로 같다(R-6). selftest는 Maven·Gradle(`projectDir` 재지정 포함)·Eclipse의 정확한 COPY 원본 문자열을 고정하고, compose 해석은 E2E-V4가 실제 빌드로 검증한다(selftest는 Docker를 요구하지 않음, E-19).
- **entrypoint classpath:** Maven·Gradle은 `/bbtg-overlay:/app/app.jar:/app/lib/*`. Ant·Eclipse는 §4.6의 명시적 순서 `-cp`.
- 기존 fixture(Maven, 17, 단일 모듈)의 렌더 Dockerfile·compose는 바이트 단위로 같아야 한다(golden). `prepare-test-env` JSON 출력에 들어가는 **새 필드**는 의도된 추가다: runtime 객체 7종(`build_evidence`·`modules`·`module`·`java_release`·`java_release_source`·`runtime_image`·`app_artifact`)과 Boot 출력 `project` 객체 2종(`java_release`·`runtime_image`, `java_version` 문자열 유지). `inspect-batch --list`의 최상위 `build`·`modules`도 같다. golden 비교기는 이 목록(정본 `prepare-test-env/cli.py`의 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D`, `tests/forms_golden.py`의 `LIST_FIELDS_4D`)만 무시하고 나머지 기존 필드는 그대로 비교한다(R-9, R-18, E-4·E-20).

### 9.3 Boot Dockerfile

LLM이 쓰는 Boot Dockerfile의 `FROM`은 `runtime_image`이고, jar 경로는 `<module>/target/*.jar` 또는 `<module>/build/libs/*.jar`다. `check-test-code`가 이를 검사한다.

## 10. 실행(run-*)과 정적 검사

### 10.1 실행기

- run-batch-job·run-scheduled-job·run-listener-tests·run-dbjob-tests는 `detect_build_system` → `package_command` → `build_test_command` 대신 `build_adapters.registry.classify` → `adapter.package` → `adapter.test_step`을 쓴다.
- `--skip-package`·`--module`·`--build`·`--build-java-home`·Ant·Eclipse 플래그(`--ant-target`·`--ant-property`·`--eclipse-workspace`·`--eclipse-var`·`--eclipse-userlib`·`--test-root`·`--test-lib-dir`·`--java-release`·`--boot-major`·`--tool-java-home`·`--maven-profile`·`--ant-file`·`--layout`)를 공통 인자 모듈(`common_lib/build_cli.py`)로 둔다. 네 실행기와 `prepare-test-env`·`inspect-batch`가 같은 정의를 쓴다.
- 오류 문구의 `target/*.jar` 하드코딩(`run-dbjob-tests/cli.py:999`, `run-listener-tests/cli.py:369`)은 어댑터의 산출물 경로로 바꾼다.
- 하위 모듈 실행에서 테스트 JVM의 작업 디렉터리는 모듈이므로, 생성 테스트에 넘기는 launch-argv의 compose 파일 경로는 **절대 경로**다(E-21). `forms-probe.json` 낡음 검사는 범위 안에 `probe.required` 맵이 있을 때만 한다(다른 모듈 jar 해시로 막지 않음, E-21; 패키징 뒤 재검사도 같은 조건, E-39).
- 비밀 env는 Ant·Eclipse `test_step`을 만들기 전에 합친다(E-21).
- run-* 사전 검사는 대상 모듈의 `test_source_root`(Ant·Eclipse는 `bbtg-test/java`) 아래에서 stale 지원 클래스와 미지원 테스트 클래스를 찾는다(E-31).
- `--module X`가 runtime.json `module Y`와 다르면 `--module X differs from runtime.json module Y — re-run prepare-test-env --module X`로 EXIT_PRECHECK다(E-34). 패키징 뒤 `BuildUnsupported`(예: `gradle jar ambiguous`)도 EXIT_PRECHECK다(E-35).

### 10.2 agent

- `agent_build.py`: `--release 8`이고 `MIN_JAVAC = 17`은 유지한다.
- agent 소스의 `List.of`·`isBlank`·`strip`을 Java 8 API로 바꾼다.
- ByteBuddy 1.14.19는 Java 8을 지원하므로 그대로 쓴다.
- selftest로 agent jar의 모든 class 파일 major version이 52(Java 8)임을 검사한다.
- `ScheduledLauncher`는 SUT의 준비 신호 `BBTG_AGENT ready version= sites= clock=` 줄(고정 형식 앞부분만)을 run record에 남겨, 컨테이너가 지워진 뒤에도 agent 증거를 볼 수 있게 한다. 정지 기록과 "SUT exited before effect" 꼬리는 클래스 `redact()`를 거친다(E-32).

### 10.3 check-test-code

새 검사(전 생성 테스트 유형, 대상 모듈 `java_release` 입력)는 아래 표와 같다. 위반이면 지금 형식으로 ERROR이고, 1차 HTTP 파이프라인 생성물에도 같은 검사를 적용한다. 1차 SKILL이 이미 같은 표를 안내하므로 행위 변화가 아니라 강제다.

| `java_release` < | 금지 토큰(주석·문자열 제외) |
|---|---|
| 9 | `List.of(`, `Set.of(`, `Map.of(`, `Map.entry(`, `.readAllBytes()`(InputStream), `.transferTo(` |
| 10 | `var `(지역 변수 선언 문맥), `orElseThrow()` |
| 10 | `List.copyOf(`, `Set.copyOf(`, `Map.copyOf(` (위 `var`·`orElseThrow()` 행에 합침) |
| 11 | `java.net.http.`, `.isBlank()`, `.strip()`, `.stripLeading()`, `.stripTrailing()`, `.repeat(`, `.lines()`, `Files.readString`, `Files.writeString`, `Path.of(`, `Optional.isEmpty` |
| 14 | `case … ->`(switch 화살표) |
| 15 | `"""` |
| 16 | `record `, `instanceof <Type> <ident>`, `.toList()` |

- 토큰 검사는 조기 진단이다. 최종 관문은 실제 컴파일이다: Maven·Gradle은 SUT 빌드가 대상 release로, Ant·Eclipse는 실행기가 `--release N`으로 컴파일하며 실패는 `build_failed:`다.
- Dockerfile `FROM` 값이 `runtime_image`와 다르면 ERROR다.
- 테스트 파일이 `test_source_root` 밖에 있으면 ERROR다.

## 11. 미지원 사유(닫힌 집합 갱신)

| 접두 | 변경 | 뜻 |
|---|---|---|
| `build_unsupported:` | 의미 확장 | 빌드 도구를 판정할 수 없거나, 판정한 빌드에서 산출물·classpath·대상을 정적으로 확정할 수 없음. 4d 문구 목록은 §3~§4에 나온 것이 전부이며 selftest가 열거한다. |
| `java_level_unknown:` | 신규 | 대상 모듈의 Java 수준을 정적으로 판정할 수 없고 `--java-release`도 없음 |
| `java_level_unsupported:` | 신규 | 판정한 Java 수준이 8 미만이거나 21 초과 |
| `runtime_unknown:` | 문구 추가 | `spring version`(§6.2) |
| `trigger_unavailable:` | 문구 추가 | `ant <javac> compiles without line numbers (debug off or debuglevel without lines) — …`(§4.2, E-7) |

- **`build_unsupported:` 문구 전체**(정본 `build_adapters/reasons.py`의 `BUILD_UNSUPPORTED_MESSAGES`, 22개): `no build file`, `boot app requires maven or gradle (%s)`, `gradle not found`, `gradle jar ambiguous`, `maven property unresolved: %s`, `maven pom unreadable: %s`(E-6), `gradle sourceSets dynamic`, `ant property unresolved: %s`, `ant target ambiguous (candidates: %s; use --ant-target)`, `ant not found (install Apache Ant 1.10+ or set ANT_HOME)`, `ant build file unreadable: %s`(E-6), `eclipse project managed by m2e/buildship but build file missing`, `eclipse project reference %s (use --eclipse-workspace)`, `eclipse lib missing: %s`, `eclipse classpath variable %s`, `eclipse user library %s`, `eclipse container %s`, `eclipse classpath unreadable: %s`(E-6), `tool JDK %d < required %d (use --tool-java-home)`, `tool JDK javac not found (use --tool-java-home)`(E-12), `test libraries unavailable (mvn not found; use --test-lib-dir)`, `%s build does not support --test-task/--test-cmd (ant/eclipse test task option)`. 경고는 `build_ambiguous`·`gradle_settings_dynamic`·`maven_parent_outside_repo`·`boot_version_unknown`·`entry_name_qualified`·`unverified_runtime`이다.
- `forms.REASON_PREFIXES_FORMS`에 두 신규 접두를 더한다. 3b `dbjob_judge.REASON_PREFIXES`와 이름이 겹치지 않음을 기존 selftest가 계속 확인한다.
- `build_failed:`는 실행 오류 접두다(판정 사유가 아님). `troubleshoot-failures` 규칙에 추가한다.

## 12. 테스트 전략(이중 루프)

### 12.1 fixture(신규, `tests/variants/`)

| fixture | 빌드 | Java | 런타임 | 형태 | 검증 REQ |
|---|---|---|---|---|---|
| `springboot2-batch` | Maven | 8 | Boot 2.7.18 / Batch 4.3 | F1(`springboot-batch`의 Boot 2 이식, 같은 잡·같은 기대값) | REQ-586a, 588 |
| `springboot2-scheduled` | Maven | 8 | Boot 2.7.18 | F6b·F6c(`springboot-scheduled`의 Boot 2 이식) | REQ-586b, 588 |
| `spring5-batch-plain` | Maven | 11 | Spring 5.3.39 / Batch 4.3.10 | F2(`spring-batch-plain` 이식) | REQ-585a |
| `spring5-quartz-plain` | Maven | 11 | Spring 5.3.39 / Quartz 2.3.2 | F3(`spring-quartz-plain` 이식) | REQ-585a |
| `gradle-batch-plain` | Gradle(래퍼 없음, 호스트 gradle 9.5.1 — R-1) | 17 | Spring 6 / Batch 5 | F2(`spring-batch-plain`과 같은 소스, `build.gradle`만 다름) | REQ-587a |
| `gradle-java-executor` | Gradle | **21**(toolchain 없이 `sourceCompatibility 21`, 빌드·도구 JDK 21) | plain | F8(`java-executor`와 같은 소스) | REQ-587a, REQ-600(21) |
| `multimodule` | Maven `<modules>`: `common`(jar, 유틸), `batch-app`(F2, `<sourceDirectory>src/java</sourceDirectory>`, Spring 5.3.39 + Batch 4.3.10 — Spring 6은 Java 17이 필요해 Java 11 축을 따름, E-22), `cron-app`(F9 cron4j), 그리고 Gradle 판 `multimodule-gradle`(같은 모듈, `settings.gradle` include) | 11 | spring5·plain | F2, F9 | REQ-589a·b |
| `legacy-ant` | Ant `build.xml`(`release="8"`, `lib/` fileset, `<jar>`), `.classpath`도 함께 둠(Ant 우선 검증) | 8 | plain | F8(Timer), F9(cron4j, agent fire) | REQ-597, 588, 600 |
| `legacy-eclipse` | Eclipse `.classpath`(`src` 루트, `lib/*.jar`, `JavaSE-1.8`), `.settings` 인코딩 MS949 파일 1개 | 8 | Spring 5 / Batch 4 비 Boot | F2(CommandLineJobRunner), F9(one_shot — F9는 `spring` 런타임에서 one_shot만 받는다, E-23) | REQ-598, 588, 589(비표준 루트) |

- fixture 보강(E-24): Gradle fixture의 `junit-platform-launcher:1.10.2` 버전 고정, 멀티 모듈 fixture의 테스트 범위 JUnit 5.10.2(Maven·Gradle은 SUT 빌드로 테스트를 돈다, D1), `legacy-ant`의 `<javac debug="true">`(E-7), `legacy-eclipse`의 Batch 4.3 런타임 폐포(jackson 2.11.4·javax.batch-api 1.0·HdrHistogram 2.1.12·LatencyUtils 2.0.3). 업무 소스(`src/main/**`)는 그대로다.
- **jar를 저장소에 넣지 않는다.** `legacy-ant`·`legacy-eclipse`는 `lib.txt`(Maven 좌표 목록)만 둔다. 하네스와 selftest가 스크래치 복사본의 `lib/`에 `mvn dependency:copy`로 채운다. 원본 fixture는 바뀌지 않는다(REQ-535).
- **소스 공유:** 같은 소스를 쓰는 Gradle fixture는 하네스가 기준 fixture의 `src/`를 스크래치에 복사한 뒤 fixture 자신의 빌드 파일을 덮어 만든다(`variant.json` `{"base": "tests/spring-batch-plain", "drop": ["pom.xml"]}`). 이식 fixture(Boot 2·Spring 5·legacy)는 API·namespace 차이 때문에 전체 소스를 둔다.

### 12.2 E2E(`tests/e2e/variants/run_e2e.py`, 바깥 루프)

| 케이스 | 내용 | REQ |
|---|---|---|
| E2E-V1 | `tests/e2e/batch/run_e2e.py --all --fixture tests/variants/springboot2-batch` 실행. 단언 집합은 batch `--all`과 같다. | 586a, 588 |
| E2E-V2 | forms `case_f2`·`case_f3`를 `spring5-*` fixture로 실행(`--fixture-map F2=…,F3=…`). | 585a |
| E2E-V3 | forms `case_f2`·`case_f8`을 Gradle fixture로 실행. F8은 Java 21(`eclipse-temurin:21-jre`, agent 포함)이다. 추가로 runtime.json `build=gradle`·`strategy=copy_dependencies`·`build/bbtg-lib` 존재, classpath jar의 **artifactId 집합**이 Maven 기준 fixture와 같음을 단언한다(`target/bbtg-lib` vs `build/bbtg-lib`; Gradle 충돌 해소로 버전이 다를 수 있어 버전 차이는 INFO로 보고만 한다, R-25). | 587a |
| E2E-V4 | `multimodule`: `inspect-batch --list`가 두 모듈의 엔트리를 `module` 필드와 함께 낸다(고정 산출물은 루트 `runtime.json` 대신 모듈별 `runtime-batch-app.json`·`runtime-cron-app.json` — 루트 `runtime.json`이 있으면 R-12 자동 레이아웃이 첫 `--list`를 그 모듈로 좁힌다, E-27). `plan-tests`·`derive-test-data`·`scan-test-assets`가 `--layout`으로 `src/java` 엔트리를 찾는다. JaCoCo exec가 생기고 모듈 클래스 디렉터리로 리포트가 만들어진다. `prepare-test-env --module batch-app` → F2 테스트 green, `--module cron-app` → F9 테스트 green. `multimodule-gradle`도 같은 단언을 낸다. 모듈 미지정 시 후보 목록 오류를 낸다. | 589a·b |
| E2E-V5 | `legacy-ant`: build=ant(`.classpath` 공존), java_release=8, `runtime_image=eclipse-temurin:8-jre`, F8·F9 테스트가 `bbtg-test/java`에 생성·실행돼 green. F9는 agent fire(`cron4j_fire`)를 쓰며 Java 8 JVM에서 `BBTG_AGENT ready version=… sites=… clock=<batch-map agent.clock이 있으면 yes, 없으면 no>` 신호를 낸다 — cron4j F9는 시계 이동을 쓰지 않으므로 `clock=no`다(E-25). 신호는 run record에 남은 줄로 본다. 테스트 리포트는 surefire 형식 위치에 있다. JaCoCo exec·리포트가 어댑터 `class_output_dirs`(`build/classes`) 기준으로 만들어진다(R-17). 실행 classpath가 `classpath.txt` 순서의 명시적 `-cp`다. | 597, 588, 600, 601, 602 |
| E2E-V6 | `legacy-eclipse`: build=eclipse, `.bbtg/build/classes` 컴파일(MS949 소스 포함, IDE `bin/` 미생성), F2(Batch 4 메타 방언 판정 포함)·F9 one_shot green, JaCoCo 리포트(classfiles `.bbtg/build/classes`)·`target/surefire-reports/TEST-*.xml`·entrypoint `-cp` = `classpath.txt` 순서(`/app/classes` 선두)·`check-test-code --java-release 8` ERROR 0(F-I7, E-26). `.classpath`의 `var` 항목을 하나 추가한 변형은 `--eclipse-var` 없이 `build_unsupported: eclipse classpath variable`, 있으면 green이다. | 598, 588, 589c, 603 |
| E2E-V7 | 음성 판정 묶음(정적, Docker 불필요): 도구 JDK < release → `tool JDK` 사유. 빌드 파일 없음 → `build_unsupported: no build file`. Boot + Ant → `boot app requires maven or gradle`. Java 수준 불명 Ant → `java_level_unknown:`, `--java-release 8`이면 supported. Ant 대상 모호 → 후보 목록 사유. pom+gradle 공존 → `build_ambiguous` 경고. | 599, 600 |
| E2E-V8 | `tests/e2e/scheduled/run_e2e.py --all --fixture tests/variants/springboot2-scheduled`. 단언 집합은 scheduled `--all`과 같다. | 586b, 588 |

- 공통 단언: fixture 원본 불변(REQ-535), RUN_ID 컨테이너·네트워크·볼륨·overlay·agent-cfg 잔여 0(REQ-595).
- **시간 예산:** `variants --all` 총 소요 ≤ 5400초(Should). V1(batch `--all` 실측 1266초)과 V8(scheduled 실측 1246초)이 대부분을 차지한다.
- **회귀:** 기존 하네스 전체(`run_tests.py`, `run_selftests.py`, forms `--all`·`--regression`, batch·scheduled·listener·dbjob `--all`)가 4c와 같은 단언으로 green이어야 한다(REQ-590~594).

### 12.4 하네스 변경(신규 플래그)

- `--fixture <dir>`(batch·scheduled)와 `--fixture-map F2=…,F3=…,F8=…`(forms)은 **새로 만드는** 플래그다. 지금 하네스는 `FIXTURE`·`PLAIN`·`SQP`·`JX` 같은 상수, 패키지·잡 이름, DB 설정, frozen 산출물 경로, Java 17 시대 기대값을 하드코딩한다.
- 바꿀 것: fixture 경로·frozen 산출물·패키지/산출물 이름·Dockerfile `FROM`(runtime_image)·기대 어댑터 id·Java 수준·소스/테스트 루트를 fixture 프로필(`tests/variants/<name>/variant.json`)에서 읽는다. 기본값은 지금 상수 그대로다.
- docs check의 `needed` 목록(`"springboot-batch"`·`"springboot-scheduled"` 리터럴)은 기준 fixture에 묶고, `--fixture`가 있으면 docs check를 건너뛰고 그 사실을 로그에 남긴다(docs는 기준 실행이 검증).
- `--self-check`에 플래그 조립 순수 검사를 더하고, 기준 실행과 변형 실행의 케이스 id·라벨 집합이 같음(fixture별 기대값만 다름)을 단언한다. 플래그 없는 기준 실행은 지금과 같은 명령·단언이다(R-16).

### 12.3 안쪽 루프(대표)

- **`build_adapters` selftest:** 각 어댑터의 `detect`·`layout`·`java_release`·`package`·`test_step` argv 고정, D10 우선순위 표, 사유 문구 열거, 비밀 argv 금지.
- **`ant_model` selftest:** 속성 불변성, import, `depends` 폐포, 대상 선택 5분기, fileset glob(빌드 후), 미해석 속성 사유.
- **`eclipse_model` selftest:** kind별 처리 11행, test 속성 src 제외, 인코딩 우선순위, 매핑 플래그.
- **`source_layout` 하네스:** Maven 모듈 재귀·profile·build-helper·부모 상속, Gradle include 리터럴·동적 폴백·sourceSets, 기존 fixture 전부 `modules == [{"path": "."…}]`·`java_release == 17`.
- **템플릿 Java 8 컴파일 selftest:** 26개 지원 클래스, override 템플릿, agent 소스를 `javac --release 8`로 컴파일한다. classpath는 selftest가 `~/.m2`에서 찾는 JUnit 5.10.2, Spring 5.3·6.1, Spring Batch 4.3·5.1, Quartz 2.3, MySQL 드라이버, ByteBuddy다. override 템플릿은 Spring 5와 Spring 6 양쪽에서 컴파일한다. 지원 클래스 동작 selftest는 JDK 8 런타임(기본 `~/Library/Java/JavaVirtualMachines/corretto-1.8.0_382` — `temurin-8.jdk`는 x86_64라 arm64 호스트에서 "bad CPU type", E-28 — 또는 `BBTG_JDK8_HOME`)에서도 실행한다. JDK 8이 없으면 SKIP을 명시한다.
- **템플릿 토큰 lint:** §10.3의 표를 `java_release=8`로 템플릿 원본에 적용해 0건이어야 한다. 실수로 Java 9+ API가 다시 들어오는 회귀를 막는다.
- **runtime 어댑터 selftest:** Boot2·Spring5 선택, `job_launch_args`, `_boot_priority`의 Boot 2 처리, REQ-581b 가짜 어댑터 계약이 그대로 통과한다.
- **Batch 4 탐지 selftest:** `JobBuilderFactory`·`StepBuilderFactory` 추출, 경고 문구 제거 확인.
- **메타 방언 selftest:** `BatchMeta` 방언 판정 3분기(가짜 `ResultSet`), `probe_forms` 같은 3분기.
- **junit_runner selftest:** 좌표 목록 동등성(SKILL 안내와), 리포트 분할 정규화, 종료 코드 매핑, `--test-lib-dir` 경로, 비밀 env 전달.
- **check-test-code selftest:** 금지 토큰 표 행마다 양성·음성(주석·문자열 안은 무시), Dockerfile `FROM` 불일치, 테스트 루트 밖 파일.

## 13. 문서·버전

- README KO/EN에 "지원 빌드·버전" 표를 추가한다. 행은 (빌드 4종 × 런타임 어댑터 5종(Boot 2·Boot 3·Spring 5·Spring 6·plain Java) × Java 수준)이고 열은 빌드 | 런타임 | Java | 상태 | 근거·비고다(하네스 파서 형식). **셀 규칙(R-26, E-29):** 어떤 E2E가 그 조합을 실제로 돌릴 때만 `지원`(EN `supported`), 코드 경로만 있으면 `지원(미검증)`(EN `supported (unverified)`), 설계상 막힌 조합은 `미지원(<이유>)`이다. E2E-V-DOCS가 KO/EN 셀 동일과 `지원` 셀 집합 = 하네스 `verified_cells()`(기존 하네스 조합 + `variant.json`)를 단언한다. "한계" 절은 갱신한다(Ant 호스트 요구, Eclipse 매핑 플래그, Boot+Ant·Eclipse 미지원, HTTP 파이프라인은 Maven·Gradle 단일 모듈만).
- `docs/batch-forms.md`(REQ-580)에 "새 빌드 도구·버전을 추가할 때 고칠 위치" 절을 추가한다(빌드 어댑터·레이아웃·lint·fixture·E2E).
- `docs/java-level-compat.md`(신규, §8.3)를 추가한다.
- plugin version은 1.9.0이다. 정본은 `plugin.json`이고 `tests/expected_counts.py`의 `PLUGIN_VERSION`·`HARNESS_CASES`(최종 실측)·`SKILLS`와 README를 함께 갱신한다. `marketplace.json`에는 version 필드가 없으므로 추가하지 않는다(R-11).
- README KO/EN fixture 표에 `tests/variants/*` 10종 행을 추가하고 `run_tests.FIXTURES`에 `variants/<name>` 키로 등록한다(forms E2E-F12가 두 목록의 일치를 단언, R-F9; `multimodule-gradle`도 한 행).
- 각 SKILL.md의 `metadata.compatibility` frontmatter를 갱신한다(예: inspect-batch "Spring Batch 4.3/5.x, Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, Java 8+, Maven/Gradle/Ant/Eclipse"). listener·dbjob 스킬은 Boot 전용이라 빌드가 Maven/Gradle이다.

## 14. 요구사항 역전파 요약

- **REQ-585~589:** 우선순위를 Must로, 단계를 4d로 바꾼다. 수용기준은 §12.2에 맞게 구체화한다.
  - REQ-586에 (b) scheduled를 추가한다.
  - REQ-588의 설명을 수용기준으로 바꾼다.
  - REQ-589에 (b) Gradle 멀티 모듈과 (c) 비표준 소스 루트(Eclipse `src`, Maven `sourceDirectory`)를 추가한다.
- **신설:**

  | REQ | 내용 |
  |---|---|
  | REQ-597 | Ant 빌드 |
  | REQ-598 | Eclipse 프로젝트 |
  | REQ-599 | 빌드 판정·어댑터·lint |
  | REQ-600 | Java 수준 판정·런타임 이미지·agent/override release |
  | REQ-601 | 지원 클래스 Java 8 호환 + check-test-code 수준 검사 |
  | REQ-602 | Ant·Eclipse 테스트 실행기 |
  | REQ-603 | Batch 4 메타 방언 |
  | REQ-604 | 실행 대상 모듈 선택(`--module`) |
  | REQ-605 | variants 시간 예산(Should) |
  | REQ-606 | README 지원 빌드·버전 표 |

- **부수 갱신:**
  - §1 기준 버전 문단을 갱신한다.
  - 사유 접두 표에 `java_level_unknown:`·`java_level_unsupported:`를 추가하고 `build_unsupported:` 설명을 갱신한다.
  - 추적 매트릭스와 Coverage 줄을 갱신한다.
  - REQ-594 (a)의 golden 제외 필드에 `module`, runtime 신규 필드 7종, project 신규 필드 2종, `--list` 최상위 `build`·`modules`를 추가한다(R-F12, R-18, E-20).

## 15. 위험과 완화

| 위험 | 영향 | 완화 |
|---|---|---|
| 지원 클래스 약 7.9k줄(26개 파일)의 Java 8 변환이 동작을 바꾼다 | 기존 E2E 회귀 | 동작 selftest를 먼저 녹색으로 둔다. 변환은 파일 단위 커밋으로 한다. 전체 회귀(1~3b·forms `--all`)를 다시 돌린다. `HttpClient`→`HttpURLConnection`은 타임아웃·리다이렉트·본문 인코딩 차이를 헬퍼 selftest로 고정한다. |
| 빌드 lint가 기존 배치 파일의 정당한 Maven 리터럴을 대량으로 잡는다 | 리팩터 범위 폭증 | lint 대상과 토큰을 §3.2로 한정한다. 첫 태스크에서 위반 목록을 뽑아 plan 크기를 확정한다. |
| Ant 빌드 실제 다양성(사내 커스텀 태스크, `<exec>`) | 판정 불가 | 대상 실행은 Ant에 맡기고 산출물·classpath만 정적으로 읽는다. 못 읽으면 구체 사유로 막고 플래그로 우회 경로를 준다. |
| Eclipse 프로젝트가 IDE 설정(사용자 라이브러리, 워크스페이스 변수)에 의존 | 판정 불가 | 매핑 플래그 3종을 둔다. 미해석 항목을 사유에 명시한다. |
| E2E 시간 증가 | CI 비용 | variants 하네스를 분리한다(D12). 예산 5400초. |
| JDK 8 런타임 이미지 pull·네트워크 | E2E 불안정 | `eclipse-temurin:8-jre`는 이미 로컬에 있다. `11-jre`는 E2E 준비 단계에서 1회 pull하고 실패하면 명시적 FAIL로 처리한다(SKIP 아님). |
| 호스트 Ant 부재 | Ant E2E 불가 | 하네스가 Apache Ant 1.10.15 바이너리를 `archive.apache.org`에서 받는다. 같은 출처의 `.sha512`와 대조하고, 구현 시점에 확인한 값을 코드에 고정해 이후 다운로드를 검증한다. 캐시는 `~/.cache/bbtg/ant/`다. |
| Boot 버전 불명 시 Boot 3 가정 | Boot 2 앱이 Boot 3 경로로 실행 | 경고 `boot_version_unknown`을 남기고 README 한계에 적는다. Boot 2 기동 실패는 로더 클래스 오류로 나타나므로 `troubleshoot-failures` 규칙에 "Boot 버전 지정(`--boot-major 2`)" 안내를 추가한다. |

## 16. 빌더에게 맡기는 것

- 각 fixture의 구체 업무 로직. 단, 이식 fixture는 기준 fixture와 같은 기대값을 낸다.
- `J8`·`J8Http` 헬퍼의 내부 구현.
- 공통 CLI 인자 모듈의 내부 구조. 단, 플래그 이름은 §10.1 그대로다.
- 하네스 내부 구조. 단, 케이스 id·라벨·REQ 태그는 §12.2 그대로다.

## 17. 3-벤더 리뷰 반영(1라운드, 2026-11-14)

리뷰어: Claude Fable(`design-doc-reviewer`), GPT `kiro gpt-5.6-sol`, Gemini(`agy` 체인, 결과는 아래 표 끝에 덧붙임). 대상: 이 spec + 요구사항명세 4d 변경분 합본. 두 리뷰 모두 `needs_revision`. 판정은 아래와 같고, "수용"은 본문에 반영했다(본문의 `R-n`·`R-Fn` 표식).

| id | 지적 | 판정 | 반영 위치 |
|---|---|---|---|
| R-1 (GPT I1) | 커버리지·결과 파싱이 모듈·Ant·Eclipse를 모름 | 수용 | §3.1 계약(`class_output_dirs`·`coverage_report_dir`·`test_reports_dir(run_id)`), §5.6, E2E-V4·V5 단언 |
| R-2 (GPT I2) | plan-tests 등 공용 도구가 배치 생성 단계인데 레이아웃 고정 | 수용(선택 입력 `--layout`, 기본값 불변) | §1.3, §5.6, E2E-V4 |
| R-3 (GPT I3) | `MIN_RELEASE=17`이 대상 release 하한까지 겸함 | 수용 | §6.1 MIN_RELEASE 분리 |
| R-4 (GPT I4) | 한 JDK로 옛 빌드 도구와 `--release` 동시 불가, Java 21 미검증 | 수용 | D5, §6.4 툴체인 분리, `gradle-java-executor` Java 21 |
| R-5 (GPT I5, Fable I4) | 메타 방언 SQL이 MySQL 전용(PostgreSQL 회귀) | 수용 | D7, §7.3(`BatchMeta.columns()`) |
| R-6 (GPT I6) | 멀티 모듈 Dockerfile·context 위치 미정 | 수용(context·Dockerfile 불변, COPY 접두) | §9.2 |
| R-7 (GPT I7, Fable I14) | NoopTaskScheduler가 Spring 5에서 컴파일 안 됨 | 수용 | §7.1 이중 호환 |
| R-8 (GPT I8) | test_step이 기존 테스트 선택·빈 테스트 보호를 잃음, 플래그 누락 | 수용 | §3.1, §3.5, §10.1 |
| R-9 (GPT I9) | runtime 신규 필드로 prepare-test-env golden이 바뀜 | 수용(허용 목록) | §9.2 |
| R-10 (GPT I10, Fable I7) | "기존 fixture 전부 17"은 거짓(spring-mybatis 11) | 수용 | §6.1, REQ-600a |
| R-11 (GPT I11, Fable I9) | `expected_counts.py`·README fixture 표·`run_tests.FIXTURES` 누락, marketplace version 없음 | 수용 | §13 |
| R-12 (GPT I12) | 25까지 허용은 ByteBuddy·E2E 근거 없음 | 수용(8~21) | D4, §6.3, §11 |
| R-13 (GPT I13) | `List.copyOf`·`stripLeading` 등 누락, 토큰 검사만으로 부족 | 수용(전수 javac 목록 + 컴파일이 최종 관문) | §8.1, §10.3 |
| R-14 (GPT I14) | lib 평탄화가 순서·동명 jar를 잃음 | 수용 | §4.6 |
| R-15 (GPT I15) | 캐시 동시성 | 수용 | §8.2 |
| R-16 (GPT I16, Fable I6) | `--fixture`·`--fixture-map`이 없는 기능처럼 쓰임 | 수용 | §12.4 |
| R-F1 (Fable I1) | Ant·Eclipse에 런타임 어댑터 증거(`build_text`)가 없음 | 수용 | §6.2a |
| R-F2 (Fable I2) | Boot2/3·Spring5/6가 최대 점수 모델에서 동점 | 수용(관문) | D6, §7.1 |
| R-F3 (Fable I3) | JDK 23+ annotation processing 기본 비활성 | 수용(`-proc:full` on ≥21) | §4.4, §8.2 |
| R-F5 (Fable I5) | `resolve_nonboot_classpath`·`find_app_jar` 소유 불명 | 수용 | §3.2, §5.6 |
| R-F8 (Fable I8) | 테스트 의존 버전 출처 불일치, `"1.8"` 파싱 결함 | 수용(`test_compat.py` 단일 출처) | §8.2 |
| R-F10 (Fable I10) | `build`는 기존 필드, `java_version`과의 관계 | 수용 | §3.1 |
| R-F11 (Fable I11) | 스키마 초기화는 prepare-test-env 소관 | 수용 | §7.3 |
| R-F12 (Fable I12) | REQ-594 golden 제외 필드 갱신 누락 | 수용 | §14, REQ-594 |
| R-F13 (Fable I13) | JDK 21+ `--release 8` obsolete 경고 | 수용(`-Xlint:-options`) | §4.4 |
| R-F15 (Fable I15) | 1만 줄은 과대(실측 7.9k) | 수용 | §1.1, §15 |

Gemini 슬롯: `agy gemini-4-argon-high`·`gemini-3.8-flash-high`가 10분 제한으로 실패해 래퍼 체인이 `kiro glm-5`(4번째 벤더)로 넘어갔다. 판정 `approved_with_conditions`.

| id | 지적 | 판정 | 근거·반영 |
|---|---|---|---|
| G-1 (I1) | detect.py에 JobBuilderFactory 미지원 경고가 남아 있어 §7.2와 불일치 | 거부 | 설계 문서는 바꿀 대상을 적는다. §7.2가 그 경고 제거를 명시한다(selftest·SKILL 문구 포함은 plan에서 열거). |
| G-2~G-8 (I2~I8) | build_adapters·source_layout·junit_runner·ant/eclipse_model·tests/variants·variants 하네스·Boot2/Spring5 어댑터가 저장소에 없음 | 거부 | 모두 4d가 새로 만드는 것이며 본문이 "신규"로 표시한다. |
| G-9 (I9) | plugin.json은 1.8.0 | 거부 | 1.9.0은 4d 완료 시 올리는 값(§13). |
| G-10 (I10) | LTS 집합 {…,25} 불일치 | 이미 반영 | R-12로 {8,11,17,21}. |
| G-11 (I11) | 스키마 리소스 방식 확인 결과 미기재 | 수용 | §7.3에 확인 결과와 MariaDB+Batch 4 대체 규칙 기재 |
| G-12 (I12) | Boot+Ant/Eclipse를 판정 단계에서 막아야 | 수용 | §4.5 |
| G-13 (I13) | 테스트 의존 버전 출처 | 이미 반영 | R-F8(`test_compat.py`). |

거부한 지적: G-1~G-9(근거는 위 표).

## 18. 정오표(구현 뒤, 2026-11-15)

구현(계획 Task 0~24, BASE `2ed63ca` → plugin 1.9.0) 중 확정된 계획 판정 R-1~R-29와, 실행 중 드러난 차이(E-n)를 옮긴다. 본문의 해당 자리는 이 내용으로 고쳤다. 판정의 원문은 계획 Global Constraints와 SDD 기록(`.superpowers/sdd/2026-11-14-batch-forms-4d/progress.md`)이다.

### 18.1 계획 판정 R-1~R-29

| 판정 | 내용 | 본문 반영 |
|---|---|---|
| R-1 | 호스트 Gradle은 9.5.1이다(spec 초안 "gradle 8"). Gradle fixture는 래퍼 없이 PATH `gradle`로 돌고, init script는 Gradle 9에서 제거된 API를 쓰지 않는다. Gradle 9는 프로젝트 수준 `sourceCompatibility = N`을 없앴으므로 fixture는 `java { sourceCompatibility = JavaVersion.VERSION_N }` 블록을 쓰고 `java_release_of`가 블록 안 `sourceCompatibility`·`targetCompatibility`도 읽는다. | §12.1 |
| R-2 | 모듈 `.`의 Maven 비 Boot 패키징은 두 단계(`mvn -q -DskipTests package` → `COPY_DEPS`)로 둔다(REQ-599c argv 바이트 동일). 멀티 모듈은 두 argv에 `-pl M -am`을 더하되, 실측(Task 18)으로 복사 단계는 `-DskipTests -pl M -am package dependency:copy-dependencies …` 한 reactor다. | §3.3, §3.5 |
| R-3 | selftest 스위트 수 21 유지. 새 모듈 selftest는 `common_lib/selftest_parts/{build_adapters,source_layout,java_level,junit_runner}.py`. 템플릿 Java 8 컴파일 검사는 소유 스위트에 둔다. `SUITE_TIMEOUTS`에 `common_lib`·`run-batch-job`·`generate-listener-tests`·`generate-dbjob-tests` 300초를 더했다(CI selftest 단계 시한 65분). | §12.3 |
| R-4 | variants 고정 산출물은 `examples/variants/<fixture>/{docker,<test_source_root>,.bbtg}`. `variant.json`의 `frozen`이 경로다. | §12.1 |
| R-5 | `variant.json` 스키마(`name`·`base`·`drop`·`build`·`java_release`·`runtime_image`·`runtime`·`adapter`·`forms`·`base_package`·`test_source_root`·`frozen`·`lib`·`jdk`·`docker_images`·`expect`). 멀티 모듈은 최상위 `runtime`·`adapter`가 `null`이고 모듈별 값은 `expect.module_adapters`·`expect.module_runtimes`다. 공용 로더는 `tests/variant_profile.py`. | §12.1 |
| R-6 | `J8`·`J8Http`는 `package ${PACKAGE};` 플레이스홀더를 쓰는 package-private `final class`이고 지원 클래스와 함께 복사된다. | §8.1 |
| R-7 | stale 표식은 2행 `// bbtg-support-version: 4d`(1행 `package` 치환 안내와 충돌하지 않게). 앞 5행을 본다. 가족별 "복사 + 1행 치환 뒤 표식 유지" selftest. 일반 이름 7종 면제 2단 규칙. | §8.1 |
| R-8 | `test_compat.ROWS` 정수 키 8·11·17·21(8·11 → wiremock-jre8-standalone 2.35.2 행, 17·21 → wiremock-standalone 3.5.4 행, 같은 dict 객체). DB 드라이버 좌표 정본은 중립 모듈 `common_lib/db_drivers.py`. inspect-stack은 Java 8 미만을 jre8 행으로 매핑한다(`test_compat.row()`는 여전히 오류). | §8.2 |
| R-9 | E2E-V1·V8은 호스트 J17로 `mvn`을 돈다(V1 `java.version 1.8` → source/target 8, V8 `maven.compiler.release 8`). "빌드 JDK 8 + 도구 JDK 17" 조합은 selftest와 E2E-V5·V6(`BBTG_BUILD_JAVA_HOME`=J8)이 검증한다. | §6.4 |
| R-10 | Ant·Eclipse 테스트 리포트 원본은 `<module>/.bbtg/build/test-reports/<RUN_ID>/`, 정규화 `TEST-<FQN>.xml`은 `<module>/target/surefire-reports/`. | §8.2 |
| R-11 | `prepare-test-env --module` 후보 = `main`이 있거나 F2 XML Job이 있는 모듈(집계 `pom`·`common` 제외). 후보 둘 이상 + `--module` 없음 → `ERROR: multiple modules contain batch entry points: batch-app, cron-app — use --module <path>` + exit 2. | §9.1 |
| R-12 | 공용 도구는 `--layout`이 없으면 `<root>/.bbtg/artifacts/test-env/runtime.json`의 `modules`를 자동으로 쓴다(`module`이 있으면 그 모듈만). 정의는 `build_cli.add_layout_arg`·`layout_from_args` 한 곳. | §5.6 |
| R-13 | `PlainJavaAdapter`, `id = "plain_java17"` 유지, `PlainJava17Adapter` 별칭. | §7.1 |
| R-14 | JaCoCo < 0.8.11이고 대상 `java_release ≥ 21`이면 실행기 사전 검사 `EXIT_PRECHECK`(판정 사유 아님). | §10.1 |
| R-15 | `--fixture`·`--fixture-map` 실행은 `docs_check`를 `SKIP (docs checked by baseline run)`으로 남긴다. variants 자신의 docs 검사는 E2E-V-DOCS. | §12.4 |
| R-16 | 각 하네스 `--self-check`가 기준 실행과 변형 실행의 케이스 id·라벨 집합이 같음을 단언한다. | §12.4 |
| R-17 | Ant JaCoCo classfiles = `AntAdapter.class_output_dirs` = `<javac destdir>`(legacy-ant `build/classes`). `.bbtg/build/classes`는 Eclipse만. | §4.2, §12.2 |
| R-18 | 골든 허용 추가 = runtime 7종(`build_evidence`·`modules`·`module`·`java_release`·`java_release_source`·`runtime_image`·`app_artifact`) + project 2종(`java_release`·`runtime_image`). 정본 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D`. | §3.1, §9.2, §14 |
| R-19 | 기대 red 매니페스트 `tests/expected_red.py`(`EXPECTED_RED`): 든 케이스는 XFAIL(exit 0), 통과하면 "unexpected pass" 실패. Task 24 끝에 `EXPECTED_RED == {}`(variants `--self-check`가 고정). | §12.2 |
| R-20 | `coverage_tools.package_command(build, runtime)`는 파일 시스템을 보지 않는 고정 argv(`legacy_argv`)다. 실행기는 `adapter.package(...)`를 쓴다. | §3.2, §3.3 |
| R-21 | Gradle `Module.name`은 루트면 `rootProject.name`, 그 밖은 선행 콜론 포함 project path. 작업 경로는 `source_layout.gradle_task_path(module, task)` 하나로만 만든다. | §5.3 |
| R-22 | `ClasspathResult`의 경로와 runtime.json `app_artifact`·`lib_dir`는 프로젝트 루트 기준 상대이고 모듈 접두를 포함한다. `render_dockerfile`은 그대로 COPY 원본으로 쓴다. | §3.1, §9.2 |
| R-23 | 패키징 의도는 `boot_fat_jar`·`plain_jar` 둘뿐이다. `EclipseAdapter.package(..., "plain_jar", opts)`가 컴파일·리소스 복사를 하고 `runtime_classpath`가 `classes_dir`을 돌려준다. | §3.1 |
| R-24 | `registry.classify(root, override=None, opts=None)`·`BuildAdapter.detect(root, opts=None)`. `--ant-file`이 가리키는 파일이 있으면 루트 `build.xml`이 없어도 Ant다. | §3.1, §4.1 |
| R-25 | E2E-V3의 jar 집합 비교는 artifactId 기준, 버전 차이는 보고만. | §12.2 |
| R-26 | README 지원 표 셀 규칙(`지원`·`지원(미검증)`·`미지원(<이유>)`), Gradle × Boot 2 fixture는 두지 않는다(`지원(미검증)`). E2E-V-DOCS가 `지원` 셀 = 검증 셀을 단언. | §13 |
| R-27 | junit_runner 테스트 의존에 RestAssured 없음(생성 배치·스케줄·리스너·DB 잡 테스트는 RestAssured를 쓰지 않음). `rest_assured`는 inspect-stack 안내용으로 `ROWS`에 남는다. | §8.2 |
| R-28 | `BuildOptions.run_id`·`dialect`(실행기가 `runtime.json` `db_type`으로 채움, P-7). 계약 selftest가 매개변수 이름을 대조한다. | §3.1 |
| R-29 | 테스트 의존 획득은 `build_adapters/maven.py`의 `copy_artifacts(coords, dest, runner=None)`. `junit_runner.ensure_test_lib`은 `copier` 주입만 받고 `mvn` 토큰이 없다(`scan_build` 대상). | §8.2 |

### 18.2 구현 중 드러난 차이(E-n)

| id | 내용 | 출처 | 본문 반영 |
|---|---|---|---|
| E-1 | `BuildAdapter` 계약 메서드는 모두 `root`를 첫 인자로 받고, `runtime_classpath`는 `resolve`·`runner`, `test_step`은 `test_classes: str`·`invocation: dict`·`sys_props: list`, `test_reports_dir`는 `task`를 받는다. `legacy_argv`가 추가됐다. | Task 4, P-20 | §3.1 |
| E-2 | `BuildOptions` 필드 = §10.1 플래그 snake_case(목록형은 복수형 `maven_profiles`·`ant_properties`·`eclipse_vars`·`eclipse_userlibs`) + `run_id`·`dialect`. 정본 `build_adapters/base.py`의 `FLAG_TO_FIELD`. | P-4, Task 14 | §3.1 |
| E-3 | Gradle 테스트 단계는 `--init-script bbtg-test-init.gradle -Dbbtg.test.forward=<keys>`로 `-D`를 포크된 Test JVM에 옮긴다(없으면 생성 테스트가 `test.*` 프로퍼티를 받지 못해 실행 0건 — E2E-V3에서 드러남). | Task 23 P2 | §3.1 |
| E-4 | runtime.json `jar`는 프로젝트 루트 기준 상대(빌드 전 `None`)로 유지하고 모듈 접두 경로는 `app_artifact`에만 둔다(P-1 전제 정정 — `jar`는 원래 절대 경로가 아니었다). | Task 14 판정 | §3.1, §9.1 |
| E-5 | 멀티 모듈 Maven 복사 단계 argv(R-2 참조). | Task 18 | §3.3, §3.5 |
| E-6 | 새 `build_unsupported:` 문구 3개: `maven pom unreadable: %s`(깨진 pom — "no build file"로 접으면 오도), `ant build file unreadable: %s`, `eclipse classpath unreadable: %s`. 구현 중 쓰인 임시 문구는 모두 제거됐다. | Task 4·19·20 | §4.2, §4.4, §11 |
| E-7 | Ant `<javac>`가 줄 번호를 남기지 않으면(기본 debug off, 또는 `debuglevel`에 `lines` 없음) agent 사이트를 찾지 못하고 준비 시한 초과로 조용히 실패한다 → 판정 단계 사유 `trigger_unavailable: ant <javac> compiles without line numbers (debug off or debuglevel without lines) — bbtg agent sites are matched by source line; set debug="true" on <javac>`(마지막 `-g` 계열 `<compilerarg>` 우선, 예상 밖 예외도 이 사유로 fail closed하며 그때는 끝에 ` (internal: <예외 종류>)`를 붙인다 — E-38). | Task 23 P12, fix M1·M2 | §4.2, §11 |
| E-8 | Ant `runtime_classpath(resolve=True)`는 산출물이 없으면 Ant 대상을 먼저 돈다. 빌드 뒤 classpath가 정적 예측과 다르면 사전 검사 실패. `--ant-file`이 없는 파일이면 E-6 사유(조용한 폴백 없음). | Task 19·23 P9 | §4.3 |
| E-9 | Eclipse 소스 인코딩은 가장 구체적인 키 우선(파일 → 폴더 → 소스 루트 → 프로젝트 → UTF-8). 초안 §4.4의 "`encoding/<project>` 먼저"는 Eclipse 의미와 반대였다. | Task 20 판정(P-20 수정) | §4.4 |
| E-10 | Spring 메이저는 명시 버전이 없으면 Boot 부모에서 추론(Boot 3 → 6, Boot 2 → 5), `--boot-major`에서는 추론하지 않음, 추가 점수 없음. | Task 6 판정 | §6.2 |
| E-11 | `--build-java-home`(또는 `BBTG_BUILD_JAVA_HOME`)의 JDK env는 패키징과 테스트 단계 모두에 적용하고, 플래그가 없으면 env를 바꾸지 않는다. **정정(E-37):** 테스트 단계 적용은 Maven·Gradle argv 단계에만 해당한다. Ant·Eclipse call 단계(junit_runner)는 도구 JDK로 테스트를 컴파일(`--release N`)하고 Console을 돌린다(설계). | Task 16 판정 | §6.4 |
| E-12 | 도구 JDK에 javac가 없으면 `build_unsupported: tool JDK javac not found (use --tool-java-home)`(전에는 "tool JDK 0 < required 17"). | Task 5·16 | §6.4, §11 |
| E-13 | 도구 JDK(≥ 17) 검사는 bbtg가 직접 javac·launcher를 돌리는 곳(Ant·Eclipse 컴파일·테스트·Console Launcher, `--build-agent`·`--build-override` 사전 단계)에만 적용한다. Maven·Gradle 실행기 경로에 무조건 검사를 두면 회귀다. `run-scheduled-job`의 agent·override javac는 `--javac` > `--tool-java-home`/`BBTG_TOOL_JAVA_HOME` 순이고 `JAVA_HOME`(빌드 JDK 8일 수 있음)을 쓰지 않는다. | Task 16 판정, Task 23 P10 | §6.4 |
| E-14 | MariaDB + Batch 4 메타 스키마 대체는 버전 증거로 판정한다(jar 조회는 증거 없을 때 보조). | Task 7 판정 | §7.3 |
| E-15 | `BatchLauncher`는 메타 방언 규칙을 인라인으로 둔다(2차·3a·3b 생성기가 `BatchMeta` 없이 `BatchLauncher`를 복사하므로). `TestSchema`·`SchemaDb`·`Db`·`BatchMeta`는 `J8` 대신 파일 안 private 헬퍼. | Task 7·8 판정 | §8.1 |
| E-16 | stale 검사 2단 규칙(일반 이름 7종 면제 조건, 그 밖 이름은 항상 표식 요구). 4c 사본 26종이 모두 stale로 판정된다. | Task 10 판정 | §8.1 |
| E-17 | Java 8 변환 목록은 `javac --release 8` 오류 + `--release 17` 컴파일 + JDK 8 API 검사 + 정규식 스캔의 합집합이다(`record` 파싱 연쇄가 javac 오류를 가림). §10.3 토큰 표에 `Duration.toSeconds`·`Matcher.appendReplacement(StringBuilder)`·`Class.getPackageName`·`PrintStream`/`URLDecoder`/`URLEncoder` `Charset` 오버로드·기존 변수 try-with-resources·익명 클래스 다이아몬드를 더했다. 수신자 타입을 모르면 잡지 않는 쪽(거짓 음성은 `javac --release`가 막음). `J8.*` 정적 헬퍼 호출은 금지 토큰이 아니다(P-2). agent의 `StackWalker`·`transform(Module, …)`·`getPlatformClassLoader`는 Java 8 대체(5인자 transform, 스레드 스택, 리플렉션 플랫폼 로더)로 바꿨고, Java 9+에서는 `Proxy`로 6인자 transform을 받아 ByteBuddy에 위임한다. | Task 0·11·12 판정 | §8.1, §10.2, §10.3 |
| E-18 | 하위 모듈 `prepare-test-env`는 패키징 뒤 runtime.json `jar`·`jar_digest`를 그 모듈 jar로 기록하고, Gradle 하위 모듈 `--resolve-classpath`의 `app_artifact`는 정적 예측이 아니라 빌드된 jar다. `jar_content_digest`는 디렉터리(Eclipse `classes_dir`)도 계산한다. | Task 23 P4·P5·P13 | §9.1 |
| E-19 | compose 해석(`docker compose config`)은 selftest가 아니라 E2E-V4가 검증한다. | P-20 | §9.2 |
| E-20 | `inspect-batch --list` 최상위 `build`·`modules`도 골든 허용 추가다(`tests/forms_golden.py`의 `LIST_FIELDS_4D`). | Task 15 | §9.2, §14 |
| E-21 | 하위 모듈 실행: launch-argv의 compose 경로는 절대 경로(테스트 JVM 작업 디렉터리가 모듈), `forms-probe.json` 낡음 검사는 범위 안 `probe.required` 맵이 있을 때만, 비밀 env는 Ant·Eclipse `test_step` 생성 전에 합침, cron4j 작업이 바깥 클래스의 static 중첩 클래스여도 `execute` 본문으로 해석, Boot 2 `batch_job`의 `launch.property`는 `spring.batch.job.names`. | Task 23 P1·P6·P7·P8·P11 | §10.1 |
| E-22 | `multimodule(-gradle)/batch-app`은 Spring 5.3.39 + Batch 4.3.10(`JobBuilderFactory` 형식), 기대 어댑터 `spring5`(Spring 6은 Java 17 필요 — Java 11 축 우선). | Task 1 판정 | §12.1 |
| E-23 | F9는 `spring`(비 Boot) 런타임에서 `one_shot`만 받는다. Spring 앱의 cron4j·cron-utils 루프는 지원하지 않고, Spring `CronExpression` 자체 루프는 4c처럼 `form_unknown`, 그 `main`의 one_shot 행도 거른다(REQ-502c). | Task 20 판정 | §12.1 |
| E-24 | fixture 보강(테스트 범위·런타임 폐포만, 업무 소스 불변): Gradle `junit-platform-launcher:1.10.2`, 멀티 모듈 테스트 범위 JUnit, `legacy-ant` `debug="true"`, `legacy-eclipse` Batch 4.3 런타임 폐포. REQ-535는 도구가 실행 중 fixture를 고치는 것을 금지하며 작성자의 fixture 결함 수정은 대상이 아니다. | Task 23 판정 | §12.1 |
| E-25 | REQ-588b·E2E-V5의 "`clock=yes`"는 "`clock=<batch-map agent.clock 유무>`"로 고친다. 4c 설계상 agent 시계는 F9 `hand_rolled`에만 쓰이고 cron4j F9는 `cron4j_fire` 사이트를 쓰므로 `clock=no`가 정답이다. **알려진 공백:** Java 8 JVM에서 시계 이동 경로(ClockInstaller)를 E2E로 도는 fixture는 없다(Java 17 forms E2E-F9-HR·HRC만). | Task 23 판정 | §12.2 |
| E-26 | E2E-V6 단언에 JaCoCo·`TEST-*.xml`·`-cp` 순서·check-test-code를 더했다. | F-I7, P-20 | §12.2 |
| E-27 | 멀티 모듈 고정 산출물은 루트 `runtime.json`을 두지 않고 `runtime-batch-app.json`·`runtime-cron-app.json`·`mm-parent.json`으로 기록한다. | Task 23 Gap2 | §12.2 |
| E-28 | JDK 8 경로는 `corretto-1.8.0_382`(`temurin-8.jdk`는 x86_64라 arm64 호스트에서 실행 불가). 하네스 `tests/variant_profile.py JDK_HOMES`와 selftest 기본값이 이 경로다. 기본 경로의 루트는 `BBTG_JVM_DIR`로 바꿀 수 있다(E-33). | Task 0 판정 | §12.3 |
| E-29 | README 지원 표는 하네스 파서 형식(빌드 \| 런타임 \| Java \| 상태 \| 근거·비고, 런타임 = 어댑터 5종)으로 쓴다. 초안의 "빌드 × 런타임 3종 행, Java 열" 형식 대신 `지원` 셀 집합을 기계적으로 대조할 수 있는 형식을 택했다. | Task 2·24 | §13 |
| E-30 | 결정적 시계 `BBTG_FIXED_NOW`: `detect_quartz_plain._now()`가 읽고 `tests/run_tests.py`·`tests/forms_golden.py`가 `2026-01-01T12:00:00Z`로 설정한다(java-quartz 하트비트 크론이 guard 창에 들면 골든 판정이 흔들리던 4c부터의 불안정). | Task 22·23 | — (하네스) |
| E-31 | run-* 사전 검사는 모듈의 `test_source_root`(Ant·Eclipse는 `bbtg-test/java`) 아래에서 stale 지원 클래스·미지원 테스트를 찾는다. | Task 23 carry | §10.1 |
| E-32 | `ScheduledLauncher`는 SUT의 `BBTG_AGENT ready version= sites= clock=` 줄(고정 형식 앞부분만)을 run record에 남기고, 정지 기록과 "SUT exited before effect" 꼬리는 클래스 `redact()`를 거친다(scheduled 비밀 마스킹). | Task 23 P3·P3s | §10.2 |

### 18.3 검증

최종 회귀 수치(run_tests·selftests·골든·lint·다섯 기존 E2E `--all`·forms `--regression`·variants `--all`·누수 게이트)는 요구사항명세 추적 매트릭스의 `Coverage(4d)` 줄과 `tests/e2e/variants/README.md` "실측" 절에 있다.

### 18.4 최종 리뷰 수정(2026-11-16)

브랜치 전체 최종 리뷰(BASE `7044b03`)에서 나온 항목을 고친 결과다. 기록은 `.superpowers/sdd/2026-11-14-batch-forms-4d/final-fix-report.md`에 있다.

| id | 내용 | 출처 | 본문 반영 |
|---|---|---|---|
| E-33 | `tests/variant_profile.py`의 `jdk_env`·`java_env_for`는 `bin/javac`가 없는 JDK 홈을 내보내지 않고 경고 한 줄을 남긴 뒤 호스트 `JAVA_HOME`/`PATH`로 진행한다. CI 러너(JDK 17만 있음)에서 `tests/run_tests.py`의 정적 `variants/legacy-ant`·`legacy-eclipse` 케이스가 `tool JDK javac not found`로 실패하던 문제다. Docker E2E 하네스(variants·forms)는 `strict=True`로 대신 실패한다(특정 JDK가 필요한 E2E가 호스트 JDK로 조용히 통과하지 않게). 기본 경로 루트는 `BBTG_JVM_DIR`(없으면 `~/Library/Java/JavaVirtualMachines`)이고, CI는 fixture 단계에 `BBTG_E2E_JAVA_HOME=$JAVA_HOME`을 준다. selftest의 도구 JDK 실행 검사는 javac 메이저 17 이상인 홈만 쓰고 없으면 SKIP한다. | final-fix C-1 | §12.3 |
| E-34 | 실행기에 준 `--module X`가 runtime.json `module Y`와 다르면 `--module X differs from runtime.json module Y — re-run prepare-test-env --module X`로 EXIT_PRECHECK다(runtime.json의 compose·jar는 다른 모듈 것이다). 판정 사유(`build_unsupported:` 닫힌 목록)가 아니라 사전 검사 문구다. | final-fix I-1 | §10.1 |
| E-35 | Maven·Gradle `package()`와 `runtime_classpath(resolve=True)` 재빌드 runner(Gradle `bbtgCopyRuntimeLibs`, Maven `copy-dependencies`)도 빌드 JDK env를 받는다(`build_adapters.base.build_jdk_env`, `runtime_adapters.base.call_runner`). 패키징 뒤 사유(`gradle jar ambiguous` 등 `BuildUnsupported`)는 `package_or_exit`가 `❌ <사유>` + EXIT_PRECHECK로 낸다. `패키징:` 안내 줄은 비밀값을 가린다. | final-fix I-2·I-3·m-1 | §6.4, §10.1 |
| E-36 | runtime.json `runtime: boot` × Ant·Eclipse는 `executor_build.resolve`에서 `build_unsupported: boot app requires maven or gradle (<build>)`로 막는다(도구 JDK 사유 뒤). runtime.json이 없으면 막지 않는다(정적 조회용, Boot 패키징은 `package_step`이 같은 사유로 막는다). `run-listener-tests`·`run-dbjob-tests`는 Ant·Eclipse call 단계 생성 시 관리자·앱 DB 비밀번호 env를 합친다. | final-fix m-3 | §4.5 |
| E-37 | E-11 정정: `--build-java-home`은 Ant·Eclipse JUnit Console 호출에 닿지 않는다. junit_runner는 설계상 도구 JDK를 쓰고 테스트 컴파일은 `--release N`이다. | final-fix m-6 | §6.4 |
| E-38 | Ant 줄 번호 판정 중 예상 밖 예외의 fail-closed 사유는 `trigger_unavailable: ant <javac> compiles without line numbers (debug off or debuglevel without lines) — bbtg agent sites are matched by source line; set debug="true" on <javac> (internal: <예외 종류>)`다(접두 그대로, 예: `(internal: KeyError)`). | final-fix m-2 | §4.2 |
| E-39 | `run-batch-job` 패키징 뒤 `forms-probe.json` 낡음 재검사도 범위 안 `probe.required` batch-map이 있을 때만 한다(E-21과 같은 조건). `run-listener-tests`·`run-dbjob-tests`의 stale 지원 클래스 검사는 모듈 테스트 루트를 쓴다(E-31). variants E2E의 fixture 원본 불변 검사는 `git status --porcelain --ignored`로 gitignore 대상 쓰기도 잡고, 라벨 단위 unexpected pass는 케이스 단위 XFAIL로 바뀌지 않는다. | final-fix I-4·I-5·I-6·m-4 | §10.1, §12.2 |
