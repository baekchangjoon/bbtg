# 배치 실행 형태 확장 4a — 런타임 어댑터 · 비 Boot Spring Batch(F2) · 시작 시 무한루프(F6a) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 모든 진입점에 `runtime`·`form`·`lifecycle`을 기록하고, Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch(F2)와 Boot 앱의 시작 시 무한루프(F6a)를 기존 스킬(`generate-batch-tests`/`run-batch-job`, `generate-scheduled-tests`/`run-scheduled-job`)로 블랙박스 테스트한다. 1·2·3a·3b 판정은 바꾸지 않는다.

**Architecture:** 3b 위의 `batch-forms-expansion` 브랜치(HEAD `2eb8be6`)에 쌓는다.
- 런타임별 사실(기동 근거, 패키징 명령, classpath 전략, 엔트리포인트, 설정 주입 수단)은 `skills/common_lib/runtime_adapters/`(boot3·spring6·plain_java17)에만, 형태별 사실(kind·lifecycle·탐지 신호 리터럴·사유 접두)은 `skills/common_lib/forms.py`에만 둔다. lint 두 종(런타임 리터럴, 형태 리터럴)이 이를 강제한다.
- 탐지: `detect_plain_batch.py`(F2: JavaConfig `main` + XML `CommandLineJobRunner`), `detect_resident.py`(F6a: Runner·`@PostConstruct`·Ready 리스너 루프, 기동 차단 그래프, `observe.target`, 동거 작업). 비 Boot 설정 출처는 `common_lib/config_sources.py`.
- 실행: 비 Boot `batch` 서비스는 `java -cp /bbtg-overlay:<classpath>` 엔트리포인트 + 외부 송신이 막힌 `bbtg-sandbox` 네트워크. `BatchLauncher`가 `-D` 설정을 `JAVA_TOOL_OPTIONS`에 병합하고 overlay 디렉터리를 마운트한다. F2 생성 전 `run-batch-job --probe-forms`가 주입 실효를 프로브 전용 스키마·계정으로 확인한다. F6a는 `ScheduledLauncher.startResident`/`awaitEffect`로 "관측 후 정지"한다.

**Tech Stack:** Python 3.9+(스킬), Java 17(템플릿·fixture), Spring Framework 6.1.14 + Spring Batch 5.1.1 + HikariCP 5.1.0 + mysql-connector-j 8.0.33(`tests/spring-batch-plain`), Spring Boot 3.2.5(`tests/springboot-resident`, `tests/springboot-batch`와 같은 버전), maven-shade-plugin 3.5.2, maven-dependency-plugin 3.6.1(copy-dependencies), maven-compiler-plugin 3.13.0, maven-surefire-plugin 3.2.5, maven-jar-plugin 3.3.0, JUnit Jupiter 5.10.2, MySQL 8, Docker compose v2, WireMock 3.5.4, JaCoCo(로컬 캐시 공통 버전 — `find_jacoco_common_version()`). 버전은 모두 `~/.m2`에 캐시된 것을 골랐다(2026-10-20 확인).

**Spec:** `docs/superpowers/specs/2026-10-20-batch-forms-4a-design.md`
**요구사항명세:** `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md` — "단계"에 4a가 들어간 REQ 34개(분할 REQ는 4a 항목만).

## Global Constraints

- **worktree**: `/Users/changjoonbaek/workspace_claude-code/bbtg/.claude/worktrees/batch-dbjob-support`, 브랜치 `batch-forms-expansion`. 모든 명령은 이 디렉터리에서 평범한 형태로 실행한다. `git -C`를 쓰지 않고 다른 저장소로 `cd`하지 않는다. 변수로 계산한 경로를 git 명령에 넣지 않고, 복잡한 처리는 scratchpad의 Python 스크립트 파일로 실행한다(한글 줄이 있으면 `# -*- coding: utf-8 -*-`).
- **JDK**: 기본 `java`는 11이다. Java 단계(fixture 빌드, Java selftest, E2E)는 앞에 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`를 붙인다. 완료 판정 실행은 JDK 17이다.
- **회귀 실행 순서**: `python3 tests/run_tests.py`를 **먼저**, 그다음 `python3 tests/run_selftests.py`. 순서를 바꾸면 `plan-tests`·`derive-test-data`·`run-listener-tests` selftest가 fixture batch-map 부재로 실패한다(기존 순서 의존, 이번 범위에서 고치지 않는다).
- **selftest 실행 단위**: `tests/run_selftests.py --skill <name>`은 값 **하나**만 받는다. 여러 스위트는 스위트마다 따로 호출하거나 전체를 돌린다.
- **기준선(HEAD `2eb8be6`, 2026-10-20 실측)**: `run_tests.py` 70/70. selftest 21/21 — assess-coverage 55, check-test-code 305, common_lib 441, dependency-map 53, derive-test-data 66, find-external-calls 37, generate-dbjob-tests 143, generate-listener-tests 108, generate-scheduled-tests 138, inspect-batch 570, mutate-red-params 54, plan-tests 185, prepare-test-env 157, run-batch-job 67, run-dbjob-tests 187, run-listener-tests 124(+1 skip, 기존), run-scheduled-job 87(+1 skip, 기존), server-coverage 38, troubleshoot-failures 33, assess-mutation·scan-test-assets(수치 미출력). 모든 task 뒤 각 스위트는 이 수 이상이고 실패 0이다. 기존 2개 skip 외에 새 skip을 만들지 않는다(JDK17 환경에서 SKIP은 green이 아니다).
- **최종 수치**: `run_tests.py` **90/90**(기존 70 + 4a 20), `run_selftests.py` **21/21**(새 스위트 없음 — BatchLauncher 검증은 기존 `run-batch-job` 스위트에 둔다), `python3 -m compileall -q skills tests` 0, 스킬 29개 유지, plugin **1.6.0**.
- **Python 3.9 문법**: `from __future__ import annotations` 아래에서만 `list[str]`·`X | None` 어노테이션. `match`, 런타임 평가 위치의 `X | Y` 금지. CI `compat-py39` 잡은 tree-sitter 없이 `run_selftests.py`만 돌리므로 새 selftest는 batch-map을 스스로 만들거나 커밋된 입력만 읽는다.
- **E2E 직렬**: `tests/e2e/*/run_e2e.py`는 한 번에 하나만 실행한다. 모두 호스트 포트 MySQL 13307·WireMock 9091을 쓴다. forms E2E 안에서도 F2와 F6은 각자 compose를 올리고 내린 뒤 다음 케이스로 넘어간다.
- **정리 범위**: (`--probe-forms`는 RUN_ID 전체 라벨 정리 — `install_signal_cleanup`·atexit `leak_check` — 를 걸지 않고 자기 자원 라벨 `bbtg.probe=<schema>`만 정리한다, 사전 점검 #7.) Docker 정리는 RUN_ID 라벨(`--filter label=bbtg.run=<RUN_ID>`) 또는 이 세션이 만든 compose 프로젝트(`docker compose -p <project> down -v --remove-orphans`)로만 한다. `docker rm $(docker ps -aq)`, `docker system prune`, 넓은 `pkill`은 금지다. 프로브 스키마·계정(실제 이름은 `forms-probe.json`의 `resources`와 정리 레지스트리 `.bbtg/artifacts/test-env/probe-resources/<name>.json`에 기록)과 overlay 디렉터리(`docker/bbtg-overlay/<tid>`, 프로브는 `PROBE-<nonce>-<n>`)도 자기 것만 지운다. 상주 SUT의 시그널·시한 초과 정리는 라벨 범위로 `docker stop -t 10` 뒤 `rm -f`다.
- **사유 접두 닫힌 집합**: 4a가 만드는 `generation_reasons[]` 항목은 모두 `forms.add_reason()`(→ `forms.check_reason()`)을 거친다. 허용 접두 = `forms.REASON_PREFIXES_FORMS` = `runtime_unknown:`, `form_unknown:`, `config_source_dynamic:`, `override_unverified:`, `trigger_unavailable:`, `jdbc_url_hardcoded:`, `quartz_sched_ambiguous:`, `readiness_unknown:`, `build_unsupported:`, `dialect_unsupported:`, `external_url_hardcoded:`(마지막 3개는 리뷰 1라운드 G-I1·G-I2·S-I10으로 추가) ∪ 3b `dbjob_judge.REASON_PREFIXES`(`coexisting_conflict:`는 3b 것을 같은 의미로 재사용). 두 집합은 서로소다.
- **`JAVA_TOOL_OPTIONS` 허용 문자**: 키 `[A-Za-z0-9._-]+`, 값(`${TID}` 치환 후) `[A-Za-z0-9._:/?&=%@+,-]+`. 밖이면 Java `BatchLauncher`는 `IllegalArgumentException`, `run-batch-job`과 `--probe-forms`는 사전 검사 실패(exit 3). 오류 메시지에 비밀 키의 값을 넣지 않는다.
- **4a F2 지원 범위**: Maven 빌드 + MySQL/MariaDB만. Gradle은 `build_unsupported:`, 그 밖 DB 방언은 `dialect_unsupported:`(inspect-batch 사유). prepare-test-env는 범위 밖이면 비 Boot 레시피를 만들지 않고 `runtime.unsupported`에 사유를 남기며 `--resolve-classpath`는 exit 2, run-batch-job·`--probe-forms`는 사전 검사 exit 3. F2 외부 base URL이 코드 리터럴이면 `external_url_hardcoded:`. F6a의 Boot `scheduled` 서비스는 샌드박스에 넣지 않는다(2차 서비스 공유·REQ-594 — spec 정오표의 §14 한계).
- **종료 코드**: run-batch-job 관례 `EXIT_OK 0 / EXIT_TESTS 1 / EXIT_PRECHECK 3 / EXIT_LEAK 4`(`coverage_tools`). `--probe-forms`는 0(대상 전부 verified) / 1(하나 이상 미검증 — 결과 파일은 씀) / 3(사전 조건: `runtime.json` 없음, 범위 밖 build·방언, 관리자 접속 실패, 자원 생성 실패, 허용 문자 밖 값) / 130(중단). prepare-test-env는 기존대로 exit 2.
- **코드 위치 표기**: `파일:줄`·"N행"은 2026-10-20 HEAD 기준 **대략**의 위치다. 정본은 함수·심볼 이름이다 — 구현 전에 `grep -n "def <이름>"` 등으로 실제 위치를 찾는다.
- **E2E red 기간**: Task 1의 E2E는 소유 task가 끝날 때까지 red다(`--probe-forms`는 Task 12, 고정 산출물·E2E-F11은 Task 17). 이 기간의 red는 정상이며 단언을 약화하지 않는다.
- **SUT 소스 무수정(REQ-535)**: 어떤 단계도 fixture·사용자 프로젝트의 `src/main/**`, `pom.xml`, `build.gradle*`, `src/main/resources/**`를 쓰지 않는다. 쓰기 허용 위치는 `docker/**`, `.bbtg/**`, `target/**`, `src/test/**`뿐이다. 빌드 파일 자동 수정도 하지 않는다(`copy-dependencies`는 명령행 인자만).
- **Boot 불변**: 기존 4 fixture(`springboot-batch`·`springboot-scheduled`·`springboot-listener`·`springboot-dbjob`)의 inspect-batch 산출에서 4a 신규 필드를 뺀 나머지와 prepare-test-env 산출(`analysis_meta` 제외)은 Task 0 골든과 같아야 한다. 신규 필드 목록의 정본은 `tests/forms_golden.py`의 `EXCLUDED_TOP`·`EXCLUDED_NESTED`다. `generation`·`generation_reasons`·`family` 같은 키를 기존 fixture 진입점에 새로 붙이지 않는다(골든이 잡는다).
- **명명**: F2 테스트 클래스 `<pascal_name>BatchBlackBoxTest`, F6a `<pascal_name>ScheduledBlackBoxTest`(새 접미사 없음). F6a file_stem = `scheduled_file_stem(class, method)`. compose 서비스 `db`, `wiremock`, `batch`(비 Boot는 `bbtg-sandbox`에만), `scheduled`, `scheduled-inject`. 샌드박스 네트워크 `bbtg-sandbox`(`internal: true`). overlay 디렉터리 `<project>/docker/bbtg-overlay/<tid>/`. 프로브 스키마·계정 `bbtg_probe_<run 소문자 앞 12자>_<nonce 6 hex>`(32자 이하, 스키마 이름 = 계정 이름). 프로브 tid `PROBE-<nonce>-<n>`(같은 RUN_ID로 겹친 프로브끼리 WireMock 접두·overlay 디렉터리가 섞이지 않게). 산출물 `.bbtg/artifacts/test-env/runtime.json`, `.bbtg/artifacts/test-env/forms-probe.json`.
- **SKILL.md 4a 절 표식**: `<!-- forms:begin -->` … `<!-- forms:end -->`. 런타임 lint는 이 사이만 본다.
- **selftest 형식**: 모든 스위트는 기존 `check(name, actual, expected)` 3인자를 쓴다(`scan-test-assets`만 기존 `check(case_id, description, ok, detail)`). 이름은 `REQ-5xx[a-z]: <설명>`. 생성된 Java 테스트에는 REQ-ID를 넣지 않는다.
- **이중 루프**: 하네스 20케이스(Task 0·2·3·4)와 E2E(Task 1)는 기능보다 먼저 red로 작성하고 약화하지 않는다. 출력 형식 가정이 틀렸을 때만 매칭을 고치고, 동작이 틀리면 제품 코드를 재현 테스트와 함께 고친다.
- **언어·커밋**: 산문·주석은 한국어, 식별자·커밋 메시지는 영어. 모든 커밋 메시지는 다음 두 줄로 끝난다.
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU
  ```

## 공통 selftest 헬퍼 (각 스위트를 처음 고치는 task의 Step 1이 추가한다)

`skills/common_lib/selftest.py`(Task 5 Step 1) — 파일 끝의 요약 출력 앞에 둔다:

```python
_FX_PLAIN = _REPO / "tests" / "spring-batch-plain"
_FX_RES = _REPO / "tests" / "springboot-resident"
_FX_STATIC = _REPO / "tests" / "forms-static"


def _tmp_app(files: dict) -> Path:
    """{상대경로: 내용} → 임시 프로젝트 루트. pom.xml 이 없으면 빈 pom 을 둔다."""
    root = Path(_tf.mkdtemp(prefix="cl-forms-"))
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    if not (root / "pom.xml").exists():
        (root / "pom.xml").write_text("<project></project>", encoding="utf-8")
    return root
```

`skills/inspect-batch/selftest.py`(Task 7 Step 1) — 파일 끝 요약 앞에 둔다:

```python
import json as _json, shutil as _shutil, subprocess as _subprocess  # noqa: E402
_REPO = _SKILL.parent.parent
_FX_PLAIN = _REPO / "tests" / "spring-batch-plain"
_FX_RES = _REPO / "tests" / "springboot-resident"
_FX_STATIC = _REPO / "tests" / "forms-static"


def _copy_fx(src: Path) -> Path:
    d = Path(tempfile.mkdtemp(prefix="ib-forms-")) / src.name
    _shutil.copytree(src, d, ignore=_shutil.ignore_patterns("target", ".bbtg"))
    return d


def _ib(*args) -> tuple:
    """inspect-batch CLI 서브프로세스 → (rc, stdout JSON 또는 {}, stderr)."""
    p = _subprocess.run([sys.executable, str(_SKILL / "cli.py")] + list(args), capture_output=True, text=True, timeout=300)
    try:
        data = _json.JSONDecoder().raw_decode(p.stdout.lstrip())[0] if p.stdout.strip() else {}
    except ValueError:
        data = {}
    return p.returncode, data, p.stderr


def _rows(path: Path) -> dict:
    """--list 행을 이름 → 행 dict 로."""
    _rc, data, _err = _ib("--path", str(path), "--list", "--no-save")
    return {e["name"]: e for e in data.get("entry_points", [])}
```

`skills/run-batch-job/selftest.py`(Task 11 Step 1) — 기존 Java 블록(`_cls` 컴파일 직후) 안에 둔다:

```python
    def _dry(props: dict, tid: str, *app_args) -> list:
        """BatchLauncher --dry-run 을 -D 프로퍼티와 함께 실행 → 토큰 목록 (stderr 가 있으면 끝에 'ERR:<첫 줄>')."""
        argv = [JAVA, "-Dfile.encoding=UTF-8", "-Dsun.stdout.encoding=UTF-8", "-Dsun.stderr.encoding=UTF-8"] + ["-D%s=%s" % (k, v) for k, v in props.items()] + ["-cp", str(_cls), "BatchLauncher", "--dry-run", tid] + list(app_args)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        toks = [t for t in r.stdout.split("\n") if t]
        return toks + (["ERR:" + r.stderr.strip().splitlines()[0]] if r.returncode != 0 and r.stderr.strip() else [])
```

`skills/generate-scheduled-tests/selftest.py`(Task 13 Step 1) — `LauncherProbe` 블록 뒤에 둔다:

```python
    def _resident(scenario, extra_env=None, bm=None):
        """ResidentProbe <scenario> <batch-map.json> 를 가짜 docker 로 실행 → (rc, stdout, stderr, docker 로그 줄)."""
        plog = Path(tempfile.mkdtemp()) / "docker.log"
        env = {"FAKE_DOCKER_LOG": str(plog), **(extra_env or {})}
        rr = java([PKG + ".ResidentProbe", scenario, str(bm or bm_resident)], env=env, timeout=120, props=props_res)
        return rr.returncode, rr.stdout, rr.stderr, (plog.read_text(encoding="utf-8").splitlines() if plog.exists() else [])
```

## Review Focus

spec이 명시하지 않았지만 사용자가 실제로 만날 입력과 조건, 그리고 그것을 고정하는 테스트다.

1. **`&`·`?`가 든 JDBC URL**(`jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC&useSSL=false`)과 **공백이 든 값** — 사용자는 앞의 것이 그대로 SUT에 전달되고, 뒤의 것은 JVM이 공백으로 쪼개 다른 옵션으로 오인하기 전에 거부되길 기대한다 → Task 11 selftest `REQ-523a`(`&` URL 통과, 공백 값 거부, 거부 메시지에 비밀 값 없음).
2. **`@`·`%`가 든 테스트 DB 비밀번호** — 허용 문자 안이라 전달은 되지만 run record·실행 명령 로그·`Picked up JAVA_TOOL_OPTIONS` 줄 어디에도 평문이 남으면 안 된다 → Task 11 selftest `REQ-523a … (Review Focus 2)`(JSON `jvm-props` 마스킹, `Picked up` 줄 마스킹, `overlay-files` 불투명 처리).
3. **overlay 디렉터리 삭제 실패**(상위 디렉터리 읽기 전용) — 사용자는 조용히 넘어가지 않고 누수로 드러나길 기대한다 → Task 11 selftest `REQ-524a`(`removeOverlay`가 false + run record `leak:true`, `run-batch-job`의 `overlay_leaks`가 그 디렉터리를 보고).
4. **기동 직후 바로 죽는 상주 SUT**(DB 자격 오류) — 사용자는 관측 창(60초)을 다 기다리지 않고 "SUT exited before effect"로 즉시 실패하길 기대한다 → Task 13 selftest `REQ-553a`(가짜 `docker inspect`가 `exited 1`이면 첫 폴링에서 실패, 경과 < 5초).
5. **루프가 2단계 깊은 헬퍼에 있는 Runner** — 사용자는 잘못된 F6a 테스트가 생기지 않고 기존 종료형 Runner(F1r)로 남길 기대한다(spec §14) → Task 9 selftest `REQ-513c`(깊은 헬퍼 Runner는 `kind=runner`, `form=F1r`, `lifecycle=terminating`, `resident_loop` 행 없음).
6. **같은 `--run-id`로 프로브를 두 번 겹쳐 실행**(사용자가 RUN_ID를 재사용하거나 CI 잡이 같은 값을 씀) — 한쪽의 정리가 다른 쪽이 쓰는 스키마·계정을 지우면 안 된다 → Task 12 selftest `REQ-595a … (Review Focus 6)`(같은 RUN_ID 두 번 → 서로 다른 nonce 이름, 정리는 자기 레지스트리 항목만).

## 파일 구조

| 경로 | 책임 | 변경 |
|---|---|---|
| `tests/forms_golden.py`, `tests/golden/forms-baseline/<fixture>/{inspect,prepare-test-env}.json` | REQ-594·526c 골든 채취·비교 | 신설(Task 0) |
| `tests/e2e/forms/run_e2e.py`, `tests/e2e/forms/README.md` | E2E-F1·F2·F6·F11·F12·F13 + `--self-check` | 신설(Task 1) |
| `tests/spring-batch-plain/` | F2 fixture(Spring 6.1 + Batch 5.1, `shaded` 프로파일) | 신설(Task 2) |
| `tests/springboot-resident/` | F6a fixture(Boot 3.2.5) | 신설(Task 3) |
| `tests/forms-static/<app>/`(11개) | 정적 음성 앱 + `plain-java` | 신설(Task 4) |
| `tests/validate-fixtures/{resident-valid,resident-invalid,forms-batch-valid,forms-batch-invalid}/` | R-F1·R-F2 양성·음성 | 신설(Task 3·4) |
| `tests/run_tests.py` | 하네스 20케이스(golden 2, plain 7, resident 8, static 3) | 수정(Task 0·2·3·4) |
| `skills/common_lib/runtime_adapters/{__init__,base,boot,spring,plain,registry,lint}.py` | 런타임 어댑터·classify·classpath 전략·lint 2종 | 신설(Task 5) |
| `skills/common_lib/forms.py` | 형태 레지스트리·신호 리터럴·사유 접두·`annotate` | 신설(Task 6) |
| `skills/common_lib/config_sources.py` | 비 Boot 설정 출처 6종·역할·`overrides` | 신설(Task 6) |
| `skills/common_lib/entry_point.py` | kind `resident_loop` → `StartMethod(role="resident")` | 수정(Task 7) |
| `skills/inspect-batch/cli.py`, `render.py` | runtime/form 주석, `kinds.resident_loop`, `--resident`, forms-probe 소비, F2·F6a 배선 | 수정(Task 7·8·9) |
| `skills/inspect-batch/detect_plain_batch.py` | F2 탐지 | 신설(Task 8) |
| `skills/inspect-batch/detect_resident.py` | F6a 탐지·차단 그래프·관측 대상·동거 | 신설(Task 9) |
| `skills/prepare-test-env/render_plain.py`, `cli.py` | 비 Boot Dockerfile·compose·샌드박스, `--resolve-classpath`, `runtime.json` | 신설·수정(Task 10) |
| `skills/common_lib/coverage_tools.py`, `startup_probe.py` | `package_command(build, runtime)`, `find_app_jar`의 `original-*` 제외, JSON 비밀 마스킹, `leak_check(..., graceful)`·`install_signal_cleanup(..., graceful)` | 수정(Task 5·11·13) |
| `skills/generate-batch-tests/templates/BatchLauncher.java` | `jvm-props` 병합·검증, overlay 쓰기·마운트·삭제, `forced`·`leak` | 수정(Task 11) |
| `skills/run-batch-job/cli.py`, `probe_forms.py`, `selftest.py`(가짜 compose 실행기는 selftest 안 `FakeOps`) | forms sys props, `forms_precheck`(build·방언·`probe.verified`·샌드박스·jar 해시), `--jvm-prop`, overlay 누수 검사, `--probe-forms` | 수정·신설(Task 11·12) |
| `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`, `selftest_support/{ResidentProbe.java,FakeDocker.sh}` | `startResident`·`awaitEffect`·`baseline`·`forced`·`leak` | 수정·신설(Task 13) |
| `skills/run-scheduled-job/cli.py` | 상주형 클래스만 고르면 주입 precheck 생략 | 수정(Task 13) |
| `skills/plan-tests/cli.py`, `dependency-map/cli.py`, `scan-test-assets/cli.py`, `derive-test-data/cli.py` | `resident_loop` 소비, 미지원 진입점 건너뜀 보고, `_batch_focal`의 XML Job 소스 루트 | 수정(Task 14) |
| `skills/check-test-code/cli.py`, `skills/troubleshoot-failures/cli.py` | R-F1·R-F2, 형태별 실패 분류 규칙 | 수정(Task 15) |
| `commands/create.md`, `commands/run.md`, `skills/{generate-batch-tests,generate-scheduled-tests,prepare-test-env,run-batch-job,inspect-batch}/SKILL.md` | 라우팅 표(form·runtime 열), 4a 절 | 수정(Task 16) |
| `examples/forms/f2/`, `examples/forms/f6a/` | 고정 산출물 | 신설(Task 17) |
| `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`, `docs/batch-forms.md`, `tests/e2e/{batch,scheduled,listener,dbjob}/run_e2e.py`, 요구사항명세 매트릭스 | 문서·1.6.0·수치·추적 | 수정·신설(Task 18) |

**구현자 모델 권장**: Task 5·8·9·12·13은 opus(교차 모듈 계약·정적 해석·정리 경로 정확성). 나머지는 sonnet.

---

### Task 0: REQ-594 골든 기준선 — 기존 4 fixture 산출 동결

**REQ-IDs:** REQ-594a, REQ-594b, REQ-526c, REQ-521b

**Files:**
- Create: `tests/forms_golden.py`
- Create(생성 후 커밋): `tests/golden/forms-baseline/{springboot-batch,springboot-scheduled,springboot-listener,springboot-dbjob}/{inspect,prepare-test-env}.json`
- Modify: `tests/run_tests.py` (FIXTURES `golden` + 2케이스)

**Interfaces:**
- Produces:
  - `tests/forms_golden.py` CLI: `--capture`(최초 1회, `--force` 없이 기존 파일을 덮지 않음), `--compare inspect`, `--compare env`. 통과하면 stdout `GOLDEN OK <mode>` + exit 0, 아니면 `GOLDEN FAIL …` + exit 1.
  - 상수 `EXCLUDED_TOP = ("runtime", "runtime_evidence", "form", "lifecycle", "effects", "readiness", "overrides", "observe", "cohabitants", "cohabitants_uncontrolled", "classpath", "probe")`, `EXCLUDED_NESTED = (("launch", "runtime_main"),)`, `VERDICT_PATHS`. 제외는 **진입점 최상위와 `--list` 행 최상위에만** 적용한다(`trigger.overrides`처럼 같은 이름의 중첩 키를 가리지 않기 위해서다).
  - 하네스 id `inspect-batch(forms-golden)`, `prepare-test-env(forms-golden)`.

- [ ] **Step 1: 골든 스크립트 작성** — `tests/forms_golden.py`:

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""REQ-594·REQ-526c 골든: 기존 4 fixture 의 inspect-batch 산출(--list + 진입점별 분석)과 prepare-test-env 산출을
4a 변경 전후로 비교한다. 입력은 커밋된 fixture 만 쓴다(임시 사본, .bbtg-fixture/*-startup.json 은 test-env 로 복사).

  python3 tests/forms_golden.py --capture [--force]   기준선 채취(Task 0, 결과 커밋)
  python3 tests/forms_golden.py --compare inspect      REQ-594a·b
  python3 tests/forms_golden.py --compare env          REQ-526c (Boot 산출 불변)
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
SKILLS = REPO / "skills"
GOLDEN = TESTS / "golden" / "forms-baseline"
FIXTURES = ("springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob")
# 4차가 추가하는 필드 — 진입점·--list 행의 최상위에서만 뺀다 (REQ-594a 목록 ∪ spec §6.1)
EXCLUDED_TOP = ("runtime", "runtime_evidence", "form", "lifecycle", "effects", "readiness", "overrides", "observe",
                "cohabitants", "cohabitants_uncontrolled", "classpath", "probe")
EXCLUDED_NESTED = (("launch", "runtime_main"),)
# REQ-594b: 판정 필드는 따로 단언한다 (점 경로)
VERDICT_PATHS = ("trigger.kind", "trigger.mode", "trigger.unsupported_reason", "isolation.mode", "parallel_safety.verdict",
                 "external_isolation.mode", "generation", "generation_reasons")
FLAG_BY_KIND = {"batch_job": "--job", "runner": "--runner", "scheduled_method": "--scheduled", "quartz_job": "--quartz",
                "message_listener": "--listener", "db_job": "--dbjob"}


def _copy(name: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="bbtg-golden-")) / name
    shutil.copytree(TESTS / name, d, ignore=shutil.ignore_patterns("target", ".bbtg"))
    fx = d / ".bbtg-fixture"
    if fx.is_dir():
        env = d / ".bbtg" / "artifacts" / "test-env"
        env.mkdir(parents=True, exist_ok=True)
        for f in sorted(fx.glob("*-startup.json")):
            shutil.copy(f, env / f.name)
    return d


def _norm(obj, root: Path):
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    for needle, token in ((str(root.resolve()), "<ROOT>"), (str(root), "<ROOT>"), (str(Path.home()), "<HOME>")):
        text = text.replace(needle, token)
    return json.loads(text)


def _run(cmd: list) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        raise RuntimeError("rc=%d %s\n%s" % (p.returncode, " ".join(cmd[1:4]), (p.stderr or p.stdout)[-800:]))
    return p.stdout


def _ib(root: Path, *args) -> dict:
    out = _run([sys.executable, str(SKILLS / "inspect-batch" / "cli.py"), "--path", str(root), "--no-save"] + list(args))
    return json.JSONDecoder().raw_decode(out.lstrip())[0]


def snapshot_inspect(name: str) -> dict:
    root = _copy(name)
    try:
        lst = _ib(root, "--list")
        jobs = []
        for row in lst["entry_points"]:
            flag = FLAG_BY_KIND.get(row["kind"])
            if flag is None:
                continue                      # 기존 fixture 에 새 kind 가 생기면 --list 비교에서 드러난다
            key = row.get("fqn") if row["kind"] == "runner" else row["name"]
            jobs.append(("%s %s" % (flag, key), flag, key))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda j: (j[0], _ib(root, j[1], j[2])), jobs))
        return {"list": _norm(lst, root), "entries": _norm(dict(results), root)}
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)


def snapshot_env(name: str) -> dict:
    root = _copy(name)
    try:
        out = _run([sys.executable, str(SKILLS / "prepare-test-env" / "cli.py"), "--path", str(root)])
        data = json.JSONDecoder().raw_decode(out.lstrip())[0]
        data.pop("analysis_meta", None)
        return _norm(data, root)
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)


def strip_entry(d: dict) -> dict:
    out = {k: v for k, v in d.items() if k not in EXCLUDED_TOP}
    for parent, child in EXCLUDED_NESTED:
        if isinstance(out.get(parent), dict):
            out[parent] = {k: v for k, v in out[parent].items() if k != child}
    return out


def strip_inspect(snap: dict) -> dict:
    lst = dict(snap["list"])
    lst["entry_points"] = [strip_entry(r) for r in lst["entry_points"]]
    return {"list": lst, "entries": {k: strip_entry(v) for k, v in snap["entries"].items()}}


def _dig(d, path: str):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return "<absent>"
        cur = cur[part]
    return cur


def verdicts(snap: dict) -> dict:
    return {k: {p: _dig(v, p) for p in VERDICT_PATHS} for k, v in snap["entries"].items()}


def excluded_present(snap: dict) -> list:
    """기준선에 이미 있는 제외 키 — 있으면 제외가 기존 데이터의 변화를 가린다(채취 거부)."""
    hits = []
    for label, d in [("list[%d]" % i, r) for i, r in enumerate(snap["list"]["entry_points"])] + list(snap["entries"].items()):
        # 3b db_job 의 기존 최상위 form(선언 형식 annotation/builder/subclass)은 4a form 과 이름만 같다 — 히트로 세지 않는다 (spec E-11)
        hits += ["%s.%s" % (label, k) for k in EXCLUDED_TOP if k in d and not (k == "form" and d.get("kind") == "db_job")]
        if d.get("kind") == "db_job" and d.get("form") not in ("annotation", "builder", "subclass", None):
            hits.append("%s.form=%r (3b 선언 형식 값이 아님)" % (label, d.get("form")))
        hits += ["%s.%s.%s" % (label, p, c) for p, c in EXCLUDED_NESTED if isinstance(d.get(p), dict) and c in d[p]]
    return hits


def diff(a, b, path="$", out=None, limit=6) -> list:
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append("%s.%s: %s" % (path, k, "added" if k not in a else "removed"))
            else:
                diff(a[k], b[k], "%s.%s" % (path, k), out, limit)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, "%s[%d]" % (path, i), out, limit)
    elif a != b:
        out.append("%s: %r -> %r" % (path, a if not isinstance(a, (dict, list)) else "…", b if not isinstance(b, (dict, list)) else "…"))
    return out


def capture(force: bool) -> int:
    for name in FIXTURES:
        target = GOLDEN / name
        if (target / "inspect.json").exists() and not force:
            print("GOLDEN FAIL %s 기준선이 이미 있음 (--force 로만 덮는다)" % name)
            return 1
        first, second = snapshot_inspect(name), snapshot_inspect(name)
        if first != second:
            print("GOLDEN FAIL %s inspect 산출이 비결정적: %s" % (name, diff(first, second)))
            return 1
        hits = excluded_present(first)
        if hits:
            print("GOLDEN FAIL %s 기준선에 제외 키 존재: %s" % (name, hits))
            return 1
        env = snapshot_env(name)
        if env != snapshot_env(name):
            print("GOLDEN FAIL %s prepare-test-env 산출이 비결정적" % name)
            return 1
        target.mkdir(parents=True, exist_ok=True)
        (target / "inspect.json").write_text(json.dumps(first, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        (target / "prepare-test-env.json").write_text(json.dumps(env, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print("captured %s: %d entries" % (name, len(first["entries"])))
    print("GOLDEN OK capture")
    return 0


def compare(mode: str) -> int:
    errs = []
    for name in FIXTURES:
        base_path = GOLDEN / name / ("inspect.json" if mode == "inspect" else "prepare-test-env.json")
        base = json.loads(base_path.read_text(encoding="utf-8"))
        if mode == "inspect":
            now = snapshot_inspect(name)
            if verdicts(now) != verdicts(base):
                errs.append("REQ-594b %s 판정 필드 변경: %s" % (name, diff(verdicts(base), verdicts(now))))
            if strip_inspect(now) != strip_inspect(base):
                errs.append("REQ-594a %s: %s" % (name, diff(strip_inspect(base), strip_inspect(now))))
        else:
            now = snapshot_env(name)
            if now != base:
                errs.append("REQ-526c %s prepare-test-env 산출 변경: %s" % (name, diff(base, now)))
    if errs:
        print("GOLDEN FAIL %s\n%s" % (mode, "\n".join(errs)))
        return 1
    print("GOLDEN OK %s" % mode)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--compare", choices=["inspect", "env"])
    a = ap.parse_args(argv)
    if a.capture:
        return capture(a.force)
    if a.compare:
        return compare(a.compare)
    ap.error("--capture 또는 --compare 가 필요합니다")
    return 2


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: 하네스 케이스 추가(이 task에서 green)** — `tests/run_tests.py`의 `FIXTURES["springboot-dbjob"] = {…}` 블록 바로 뒤에:

```python
# ─── 배치 실행 형태 4a: 기존 4 fixture 골든 (REQ-594, REQ-526c) ───
def _chk_golden(output, fixture):
    return [] if "GOLDEN OK" in output else [output[-1200:]]


GOLDEN_PRE_CASES = [
    {"id": "inspect-batch(forms-golden)", "cmd": lambda s, p, f: [sys.executable, str(TESTS / "forms_golden.py"), "--compare", "inspect"], "check": _chk_golden},
    {"id": "prepare-test-env(forms-golden)", "cmd": lambda s, p, f: [sys.executable, str(TESTS / "forms_golden.py"), "--compare", "env"], "check": _chk_golden},
]
FIXTURES["golden"] = {
    "build_system": "-", "framework": "golden(4a 전후 비교)", "orm": "-", "src_root": "-",
    "skills": [], "pre_cases": GOLDEN_PRE_CASES, "extra_cases": [],
}
```

- [ ] **Step 3: 기준선 채취** — `python3 tests/forms_golden.py --capture` → `captured …` 4줄 + `GOLDEN OK capture`. 산출 위치는 `tests/golden/forms-baseline/<fixture>/{inspect,prepare-test-env}.json` 8개 파일이다(`GOLDEN` 상수). 실패(비결정적·제외 키 존재)면 원인을 고친 뒤 다시 채취한다(제외 목록을 넓혀 우회하지 않는다).
- [ ] **Step 4: 비교 통과·소요 확인** — `time python3 tests/forms_golden.py --compare inspect` → `GOLDEN OK inspect`, 실측 60초 이하(하네스 케이스 한도 120초). `python3 tests/forms_golden.py --compare env` → `GOLDEN OK env`.
- [ ] **Step 5: 회귀** — `python3 tests/run_tests.py` → `72/72`. 이어서 `python3 tests/run_selftests.py` → 21/21, 기준선 수 불변.
- [ ] **Step 6: 커밋**

```bash
git add tests/forms_golden.py tests/golden/forms-baseline tests/run_tests.py
git commit -m "test(forms): REQ-594 golden baseline of existing 4 fixtures

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 1: E2E 외부 루프 `tests/e2e/forms/run_e2e.py` (red)

**REQ-IDs:** REQ-595a, REQ-596a (구현), E2E 라벨 작성: REQ-501a, REQ-501b, REQ-501c, REQ-502a, REQ-503a, REQ-504a, REQ-505a, REQ-510a, REQ-510b, REQ-513a, REQ-521a, REQ-522a, REQ-522b, REQ-523a, REQ-523b, REQ-524a, REQ-525a, REQ-525c, REQ-525d, REQ-526a, REQ-526d, REQ-530a, REQ-530b, REQ-532a, REQ-532b, REQ-532c, REQ-535a, REQ-540a, REQ-540d, REQ-541a, REQ-542a, REQ-550a, REQ-551a, REQ-551b, REQ-552a, REQ-552b, REQ-553a, REQ-570a, REQ-570b, REQ-571a, REQ-580a, REQ-580b, REQ-581a, REQ-590a, REQ-591a, REQ-592a, REQ-593a, REQ-594a

**Files:**
- Create: `tests/e2e/forms/run_e2e.py`, `tests/e2e/forms/README.md`

**Interfaces:**
- Consumes: 1·2·3a·3b E2E와 같은 헬퍼 모양(`log`, `sh`, `java_env`, `extract_json`, `dig`, `leaked_containers`, `project_leaks`)을 **복사**한다(다른 E2E 모듈 import 금지). `tests/forms_golden.py`는 서브프로세스로만 부른다.
- Produces: `--case <id>`(반복; `E2E-F1`, `E2E-F2`(F2b 포함), `E2E-F6`, `E2E-F11`, `E2E-F12`(= `docs_check`), `E2E-F13`), `--all`(F1·F2·F6·F11·F12), `--regression`(F13), `--self-check`(Docker 불필요), `--keep`. 각 단언은 `log([REQ…], "E2E-Fn", msg, "PASS"|"FAIL …")`. 결과 JSON은 `.bbtg/artifacts/e2e/forms-<ts>.json`.
- 이후 task가 맞춰야 하는 계약(이 task가 정본): 아래 상수·클래스 이름·실패 메시지 정규식·고정 산출물 위치.

- [ ] **Step 1: 머리·상수·헬퍼 작성** — `tests/e2e/forms/run_e2e.py` 앞부분:

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""배치 실행 형태 확장 4a E2E 수용 테스트 (spec §12.3: E2E-F1·F2·F6·F11·F12·F13).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. 케이스마다 자기 compose 프로젝트를 올리고 모든 종료 경로에서
`down -v --remove-orphans` 로 내린다. 각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식이다.
외부 루프 테스트이므로 구현 전에는 FAIL(red)이 정상이다 — 단언을 약화하지 않는다.

모드: --all (F1 F2 F6 F11 F12) / --regression (F13) / --case <id> (반복) / --self-check (Docker 불필요)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILLS = REPO / "skills"
PLAIN = REPO / "tests" / "spring-batch-plain"
RESIDENT = REPO / "tests" / "springboot-resident"
STATIC = REPO / "tests" / "forms-static"
EX_F2 = REPO / "examples" / "forms" / "f2"
EX_F6A = REPO / "examples" / "forms" / "f6a"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
PROJECT = {"f2": "bbtg-e2e-f2-" + RUN_ID, "f6": "bbtg-e2e-f6-" + RUN_ID}
COMPOSE_FILE = "docker/docker-compose.yml"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
WIREMOCK = "http://localhost:9091"
PLAIN_DB = ("jdbc:mysql://localhost:13307/plaindb?connectionTimeZone=UTC", "plain_user", "plain_pass", "plaindb")
RES_DB = ("jdbc:mysql://localhost:13307/residentdb?connectionTimeZone=UTC", "resident_user", "resident_pass", "residentdb")
JAVA_HOME_CANDIDATE = "/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home"
BUDGET = 1800                                                 # REQ-596a: --all(F1 F2 F6 F11 F12) 상한
CASE_BUDGET = {"f1": 300, "f2": 800, "f6": 760, "f11": 300, "f12": 60}
# ↑ 케이스별 참고 상한 — 강제하지 않는다(3b 와 같음, 결과는 INFO 줄). 강제는 BUDGET(REQ-596, --all 합계) 하나뿐.
#   부분 단계 시한은 sh() 가 자기 케이스 상한으로 자른다. Task 17 Step 5b 가 첫 green --all 실측의 약 1.5배로 다시 정한다.
EXISTING = ("springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob")
EXISTING_FORMS = {"springboot-batch": {"batch_job": ("F1", "terminating"), "runner": ("F1r", "terminating")},
                  "springboot-scheduled": {"quartz_job": ("F4", "resident"), "scheduled_method": (("F6b", "F6c"), "resident"),
                                           "batch_job": ("F1", "terminating"), "runner": ("F1r", "terminating")},
                  "springboot-listener": {"message_listener": ("ext", "resident"),
                                          "scheduled_method": (("F6b", "F6c"), "resident")},     # OutboxPublisher#publishPending
                  "springboot-dbjob": {"db_job": ("ext", "resident")}}
PL = "com.example.plain."
CLJR = "org.springframework.batch.core.launch.support.CommandLineJobRunner"
F2_EXPECT = {   # 진입점 → (form, launch.runtime_main.main, args_format, via 집합, generation, 사유 접두)
    "settle": ("F2", PL + "SettleMain", "<jobName> k=v...", {"jvm_sysprop"}, "supported", None),
    "archiveJob": ("F2", CLJR, "<xml> <jobId> k=v...", {"jvm_sysprop"}, "supported", None),
    "legacyExport": ("F2", PL + "LegacyMain", "k=v...", {"overlay_file"}, "supported", None),
    "strictExport": ("F2", PL + "StrictMain", "k=v...", {"jvm_sysprop"}, "supported", None),       # 정적 판정 — 프로브 후 override_unverified
    "fixedMain": ("F2", PL + "FixedMain", "k=v...", {"jvm_sysprop"}, "unsupported", "trigger_unavailable:"),
}
F2_CLASSES = ("SettleBatchBlackBoxTest", "ArchiveJobBatchBlackBoxTest", "LegacyExportBatchBlackBoxTest")
RP = "com.example.resident.loop."
F6A_EXPECT = {  # 진입점 → (observe.target, hook, threading)
    RP + "HeartbeatRunner#run": ({"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}, "runner", "threaded"),
    RP + "OutboxPoller#start": ({"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}, "post_construct", "threaded"),
    RP + "MetricsReporter#onReady": ({"kind": "db_write", "table": "metrics_snapshot", "access": "insert", "predicate": None}, "ready", "inline"),
}
F6A_CLASSES = ("HeartbeatRunnerRunScheduledBlackBoxTest", "OutboxPollerStartScheduledBlackBoxTest", "MetricsReporterOnReadyScheduledBlackBoxTest")
F6A_METHODS = {"HeartbeatRunnerRunScheduledBlackBoxTest": {"happyPath_run_observed", "periodShrink_run_twice"},
               "OutboxPollerStartScheduledBlackBoxTest": {"happyPath_start_observed"},
               "MetricsReporterOnReadyScheduledBlackBoxTest": {"happyPath_onReady_observed"}}
CLEANUP = "com.example.resident.schedule.CleanupScheduler#purge"
STATIC_EXPECT = {   # forms-static 앱 → (대상 진입점 이름 또는 "*"(모든 진입점), 사유 접두)
    "runtime-conflict": ("*", "runtime_unknown:"),
    "remote-config": ("*", "config_source_dynamic:"),
    "overlap-loops": ("*", "coexisting_conflict:"),
    "runner-inline": ("com.example.st.TickerListener#onReady", "trigger_unavailable:"),
    "postconstruct-inline": ("*", "trigger_unavailable:"),
    "ready-ready-unordered": ("*", "trigger_unavailable:"),
    "job-operator": ("*", "form_unknown:"),
    "hardcoded-jdbc": ("*", "jdbc_url_hardcoded:"),
    "fs-config": ("*", "config_source_dynamic:"),
    "read-only-loop": ("*", "trigger_unavailable:"),
}
NOT_OBSERVED_RX = re.compile(r"resident effect not observed within \d+s")
EXITED_RX = re.compile(r"SUT exited before effect \(exit \d+\)")
RESULTS = []
CURRENT = {"case": None}                                   # sh() 시한 상한용 — main 루프가 케이스마다 바꾼다
SESSION_RUN_IDS = {RUN_ID}
SESSION_PROJECTS = set()
CASE_TIMES = {}
DOCKER_USED = {"on": False}


def log(req_ids, case, msg, status):
    line = "%s: %s %s ... %s" % (",".join(req_ids), case, msg, status)
    print(line, flush=True)
    RESULTS.append({"reqs": req_ids, "case": case, "msg": msg, "status": status})


def verdict(errs):
    return "PASS" if not errs else "FAIL %s" % errs


def sh(cmd, cwd, timeout=1800, env=None, input_text=None):
    timeout = min(timeout, CASE_BUDGET.get(CURRENT["case"], timeout))   # 부분 단계 시한 ≤ 케이스 상한 (F13 등 상한 없는 케이스는 그대로)
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})}, input=input_text)


def java_env():
    home = os.environ.get("BBTG_E2E_JAVA_HOME") or (JAVA_HOME_CANDIDATE if Path(JAVA_HOME_CANDIDATE).exists() else "")
    return {"JAVA_HOME": home, "PATH": home + "/bin:" + os.environ.get("PATH", "")} if home else {}


def extract_json(text):
    i = (text or "").find("{")
    if i < 0:
        return {}
    try:
        return json.JSONDecoder().raw_decode(text[i:])[0]
    except ValueError:
        return {}


def dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def ib(path, *args):
    p = sh([sys.executable, SKILLS / "inspect-batch" / "cli.py", "--path", path] + list(args), REPO, timeout=300)
    return p.returncode, extract_json(p.stdout), p.stdout + p.stderr


def reasons_of(row):
    return list(row.get("generation_reasons") or [])


def prepare_workspace(kind: str) -> Path:
    """fixture + 고정 산출물 → 스크래치 git 저장소 (clean). kind = 'f2' | 'f6'."""
    fixture, example = (PLAIN, EX_F2) if kind == "f2" else (RESIDENT, EX_F6A)
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-%s-%s" % (kind, RUN_ID))
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree(fixture, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for sub in ("docker", "src/test", ".bbtg"):
        if (example / sub).exists():
            shutil.copytree(example / sub, ws / sub, dirs_exist_ok=True)
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-*\ndocker/bbtg-overlay/\n.bbtg/artifacts/\n", encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fixture + frozen artifacts"]):
        r = sh(g + args, ws)
        if r.returncode != 0:
            raise RuntimeError("git %s: %s" % (args[0], r.stderr[-400:]))
    r = sh(["mvn", "-q", "-B", "-DskipTests", "package"], ws, timeout=1200, env=java_env())
    if r.returncode != 0:
        raise RuntimeError("mvn package: %s" % (r.stdout + r.stderr)[-1500:])
    return ws


def compose(ws, kind, *args, timeout=900, input_text=None):
    SESSION_PROJECTS.add(PROJECT[kind])
    DOCKER_USED["on"] = True
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", PROJECT[kind]] + list(args), ws, timeout=timeout, input_text=input_text)


def down(ws, kind):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", PROJECT[kind], "down", "-v", "--remove-orphans"], ws, timeout=300)


def leaked_containers(rid):
    p = subprocess.run(["docker", "ps", "-aq", "--filter", "label=bbtg.run=%s" % rid], capture_output=True, text=True, timeout=60)
    return p.stdout.split()


def project_leaks():
    p = subprocess.run(["docker", "compose", "ls", "-a", "--format", "json"], capture_output=True, text=True, timeout=120)
    names = [x.get("Name", "") for x in json.loads(p.stdout or "[]")] if p.returncode == 0 else []
    return [n for n in names if n in SESSION_PROJECTS]


def source_unchanged(ws) -> list:
    """REQ-535a: fixture 의 src/main·pom.xml·resources 가 그대로인가 (src/test·docker·.bbtg·target 은 제외)."""
    r = sh(["git", "status", "--porcelain", "--", "src/main", "pom.xml", "build.gradle", "build.gradle.kts"], ws)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def surefire(ws) -> dict:
    """target/surefire-reports/TEST-*.xml → {(class 단순명, method): (status, message)} (status: pass|fail|error|skip)."""
    out = {}
    for f in sorted((ws / "target" / "surefire-reports").glob("TEST-*.xml")):
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue
        for tc in root.iter("testcase"):
            cls = (tc.get("classname") or "").rsplit(".", 1)[-1]
            status, msg = "pass", ""
            for tag in ("failure", "error", "skipped"):
                el = tc.find(tag)
                if el is not None:
                    status = {"failure": "fail", "error": "error", "skipped": "skip"}[tag]
                    msg = (el.get("message") or "") + "\n" + (el.text or "")
            out[(cls, tc.get("name"))] = (status, msg)
    return out


def clear_reports(ws):
    shutil.rmtree(ws / "target" / "surefire-reports", ignore_errors=True)


def overlay_residue(ws) -> list:
    d = ws / "docker" / "bbtg-overlay"
    return sorted(p.name for p in d.iterdir() if p.is_dir() and (p.name.startswith("T" + RUN_ID) or p.name.startswith("PROBE-"))) if d.is_dir() else []


def java_bin():
    home = java_env().get("JAVA_HOME")
    return str(Path(home) / "bin" / "java") if home else "java"


def load_rbj():
    """run-batch-job cli 모듈(스킬 코드 — 다른 E2E 모듈이 아니다). forms_sys_props 로 실제 실행과 같은 sys props 를 얻는다."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_rbj", SKILLS / "run-batch-job" / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mysql(ws, kind, sql, db=""):
    return compose(ws, kind, "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, "-N", "-B", "-e", sql, *([db] if db else []), timeout=120)
```

- [ ] **Step 2: E2E-F1(분류, Docker 불필요)** — 이어서:

```python
def case_f1(_ws=None):
    # 기존 4 fixture: 골든(REQ-594a) + form·lifecycle 기대값(REQ-502a)
    g = sh([sys.executable, REPO / "tests" / "forms_golden.py", "--compare", "inspect"], REPO, timeout=600)
    log(["REQ-594a", "REQ-594b"], "E2E-F1", "existing 4 fixtures golden (new fields stripped)", verdict([] if g.returncode == 0 else [g.stdout[-800:]]))
    for name in EXISTING:
        _rc, d, _out = ib(REPO / "tests" / name, "--list", "--no-save")
        errs = []
        for row in d.get("entry_points", []):
            want = EXISTING_FORMS[name].get(row["kind"])
            if want is None:
                errs.append("unexpected kind %s" % row["kind"])
                continue
            forms_ok = row.get("form") in (want[0] if isinstance(want[0], tuple) else (want[0],))
            if not forms_ok or row.get("lifecycle") != want[1] or row.get("runtime") != "boot":
                errs.append("%s: %s/%s/%s" % (row["name"], row.get("runtime"), row.get("form"), row.get("lifecycle")))
        log(["REQ-502a", "REQ-501a", "REQ-513b"], "E2E-F1", "%s form/lifecycle/runtime" % name, verdict(errs))
    # spring-batch-plain (REQ-501b, 502a, 504a·b, 505a, 510a·b, 521a)
    _rc, d, out = ib(PLAIN, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == sorted(F2_EXPECT) else ["entries=%s" % sorted(rows)]
    for name, (form, main, fmt, vias, gen, prefix) in F2_EXPECT.items():
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"), dig(e, "launch", "runtime_main", "main"),
               dig(e, "launch", "runtime_main", "args_format"), {o.get("via") for o in e.get("overrides") or []}, e.get("generation"))
        if got != ("spring", form, "batch_job", "terminating", main, fmt, vias, gen):
            errs.append("%s: %s" % (name, got))
        if prefix and not any(r.startswith(prefix) for r in reasons_of(e)):
            errs.append("%s reasons=%s" % (name, reasons_of(e)))
    log(["REQ-501b", "REQ-502a", "REQ-504a", "REQ-504b", "REQ-505a", "REQ-510a", "REQ-510b", "REQ-521a"], "E2E-F1", "spring-batch-plain F2 rows", verdict(errs))
    # springboot-resident (REQ-501a, 502a, 505a, 513a)
    _rc, d, out = ib(RESIDENT, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = []
    for name, (target, hook, threading) in F6A_EXPECT.items():
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"), dig(e, "observe", "target"), dig(e, "loop", "hook"),
               dig(e, "loop", "threading"), e.get("generation"))
        if got != ("boot", "F6a", "resident_loop", "resident", target, hook, threading, "supported"):
            errs.append("%s: %s" % (name, got))
    c = rows.get(CLEANUP) or {}
    if (c.get("form"), c.get("lifecycle")) != ("F6b", "resident"):
        errs.append("CleanupScheduler: %s/%s" % (c.get("form"), c.get("lifecycle")))
    if any(e.get("kind") == "runner" for e in rows.values()):
        errs.append("runner rows remain: %s" % [n for n, e in rows.items() if e.get("kind") == "runner"])
    log(["REQ-501a", "REQ-502a", "REQ-505a", "REQ-513a", "REQ-513b"], "E2E-F1", "springboot-resident F6a rows", verdict(errs))
    # forms-static 10 앱 (REQ-503a) + plain-java (REQ-501c)
    errs = []
    for app, (target, prefix) in STATIC_EXPECT.items():
        rc, d, out = ib(STATIC / app, "--list", "--no-save")
        rows = d.get("entry_points", [])
        pick = rows if target == "*" else [r for r in rows if r["name"] == target]
        if not pick or any(r.get("generation") != "unsupported" or not any(x.startswith(prefix) for x in reasons_of(r)) for r in pick):
            errs.append("%s: %s" % (app, [(r["name"], r.get("generation"), reasons_of(r)) for r in rows]))
    log(["REQ-503a"], "E2E-F1", "forms-static unsupported reasons", verdict(errs))
    rc, _d, out = ib(STATIC / "plain-java", "--list", "--no-save")
    log(["REQ-501c"], "E2E-F1", "plain-java runtime=plain (no entry point)", verdict([] if rc == 2 and "runtime=plain" in out else ["rc=%s %s" % (rc, out[-300:])]))
```

- [ ] **Step 3: E2E-F2(F2 실행 + F2b)** — 이어서. 실행기는 Task 11·12의 CLI 계약(`run-batch-job --probe-forms`, `--db-admin-user/--db-admin-password`)을 쓴다:

```python
def run_batch_job(ws, classes, extra=(), timeout=1800):
    cmd = [sys.executable, SKILLS / "run-batch-job" / "cli.py", "--project-dir", ".", "--docker-compose", COMPOSE_FILE,
           "--project-name", PROJECT["f2"], "--base-package", "com.example.plain", "--db-url", PLAIN_DB[0], "--db-user", PLAIN_DB[1],
           "--db-password", PLAIN_DB[2], "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--skip-package"]
    if classes:
        cmd += ["--test-classes", classes]
    return sh(cmd + list(extra), ws, timeout=timeout, env=java_env())


def case_f2(ws):
    errs = []
    p = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt = json.loads((ws / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8")) if (ws / ".bbtg/artifacts/test-env/runtime.json").exists() else {}
    env_out = extract_json(p.stdout)
    frozen_compose = (ws / COMPOSE_FILE).read_text(encoding="utf-8") if (ws / COMPOSE_FILE).exists() else ""
    frozen_docker = (ws / "docker/Dockerfile").read_text(encoding="utf-8") if (ws / "docker/Dockerfile").exists() else ""
    errs = [] if (p.returncode, rt.get("runtime"), rt.get("strategy"), (ws / "target/bbtg-lib").is_dir()) == (0, "spring", "copy_dependencies", True) else \
        ["rc=%s runtime.json=%s" % (p.returncode, rt)]
    if dig(env_out, "recipes", "compose_batch_plain") != frozen_compose or dig(env_out, "recipes", "dockerfile_batch_plain") != frozen_docker:
        errs.append("recipe != frozen docker files")
    log(["REQ-526a", "REQ-526b"], "E2E-F2", "prepare-test-env --resolve-classpath copy_dependencies + recipe == frozen", verdict(errs))
    for name in F2_EXPECT:
        ib(ws, "--job", name)
    up = compose(ws, "f2", "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    pr = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS])
    probe = json.loads((ws / ".bbtg/artifacts/test-env/forms-probe.json").read_text(encoding="utf-8")) if (ws / ".bbtg/artifacts/test-env/forms-probe.json").exists() else {}
    got = {k: dig(probe, "entries", k, "verified") for k in ("settle", "archiveJob", "legacyExport", "strictExport")}
    log(["REQ-525a", "REQ-525c", "REQ-540d"], "E2E-F2", "forms-probe verified settle/archive/legacy true, strict false, exit 1 (one unverified), jar sha256 recorded",
        verdict([] if got == {"settle": True, "archiveJob": True, "legacyExport": True, "strictExport": False} and pr.returncode == 1
                and len(probe.get("jar_sha256") or "") == 64 else ["rc=%s %s %s" % (pr.returncode, got, pr.stdout[-800:])]))
    left = mysql(ws, "f2", "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME LIKE 'bbtg\\_probe\\_%'; SELECT COUNT(*) FROM mysql.user WHERE user LIKE 'bbtg\\_probe\\_%'")
    reg = sorted(p.name for p in (ws / ".bbtg/artifacts/test-env/probe-resources").glob("*.json"))
    log(["REQ-595a"], "E2E-F2", "probe schema/account removed + cleanup registry empty + no PROBE-* overlay",
        verdict(([] if left.stdout.split() == ["0", "0"] else [left.stdout + left.stderr]) + reg + [x for x in overlay_residue(ws) if x.startswith("PROBE-")]))
    _rc, d, out = ib(ws, "--list")
    strict = next((e for e in d.get("entry_points", []) if e["name"] == "strictExport"), {})
    log(["REQ-525d"], "E2E-F2", "strictExport → override_unverified on re-run --list",
        verdict([] if strict.get("generation") == "unsupported" and any(r.startswith("override_unverified:") for r in reasons_of(strict)) else [reasons_of(strict)]))
    for name in F2_EXPECT:
        ib(ws, "--job", name)                                    # 프로브 반영 batch-map 저장
    clear_reports(ws)
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID
    r = run_batch_job(ws, ",".join(F2_CLASSES))
    res = surefire(ws)
    expect = {("SettleBatchBlackBoxTest", "happyPath_settle_completes"), ("ArchiveJobBatchBlackBoxTest", "happyPath_archiveJob_completes"),
              ("ArchiveJobBatchBlackBoxTest", "errorPath_archiveJob_badRow_failed"), ("LegacyExportBatchBlackBoxTest", "happyPath_legacyExport_completes")}
    bad = sorted("%s#%s=%s" % (k[0], k[1], res.get(k, ("missing",))[0]) for k in expect if res.get(k, ("missing",))[0] != "pass")
    log(["REQ-530a", "REQ-526a", "REQ-551a", "REQ-550a", "REQ-540a"], "E2E-F2", "F2 tests green (different mains on one batch service)",
        verdict(bad + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1200:])])))
    log(["REQ-530b", "REQ-553a"], "E2E-F2", "archiveJob failure scenario observes exit 1 + STATUS=FAILED",
        verdict([] if res.get(("ArchiveJobBatchBlackBoxTest", "errorPath_archiveJob_badRow_failed"), ("missing",))[0] == "pass" else ["archive failure test not green"]))
    records = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []
    rec_errs = [] if records and all({"tid", "exit_code", "started_at", "ended_at", "state", "forced", "leak"} <= set(x) for x in records) else ["records=%d" % len(records)]
    log(["REQ-551b"], "E2E-F2", "run records keep 1~3b format + forced/leak", verdict(rec_errs))
    blob = "\n".join(f.read_text(encoding="utf-8") for f in run_dir.glob("*.json")) + r.stdout + r.stderr if run_dir.is_dir() else r.stdout
    log(["REQ-523a"], "E2E-F2", "test DB password never in plain text (run records + runner output)", verdict([] if PLAIN_DB[2] not in blob else ["plain_pass leaked"]))
    execs = list((ws / "docker/jacoco-output").glob("batch-T%s*.exec" % RUN_ID))
    log(["REQ-523b"], "E2E-F2", "JaCoCo exec created alongside -D props", verdict([] if execs else ["no exec"]))
    log(["REQ-524a", "REQ-552b"], "E2E-F2", "legacyExport overlay dir removed", verdict(overlay_residue(ws)))
    wm = subprocess.run(["curl", "-s", WIREMOCK + "/__admin/requests"], capture_output=True, text=True, timeout=60)
    urls = [x.get("request", {}).get("url", "") for x in (extract_json(wm.stdout).get("requests") or [])]
    log(["REQ-541a", "REQ-525c"], "E2E-F2", "all WireMock requests under /t/<tid>/",
        verdict([] if urls and all(u.startswith("/t/T" + RUN_ID) for u in urls) else ["urls=%s" % urls[:5]]))
    # JVM 옵션 위치(REQ-523a): BatchLauncher 가 실제로 조립한 명령을 본다 — run-batch-job.forms_sys_props 가 만든 sys props 그대로 dry-run
    fprops, ferrs = load_rbj().forms_sys_props(ws, ws / "docker", RUN_ID, [])
    dtid = "T%sDRY1" % RUN_ID
    dry = sh([java_bin()] + fprops + ["-Dtest.run.id=" + RUN_ID, "-cp", ws / "target" / "test-classes", "com.example.plain.blackbox.BatchLauncher",
              "--dry-run", dtid, PL + "SettleMain", "settle", "bbtg.tid=" + dtid], ws, timeout=120)
    toks = [t for t in dry.stdout.split("\n") if t]
    jto = next((t for t in toks if t.startswith("JAVA_TOOL_OPTIONS=")), "")
    after = toks[toks.index("batch") + 1:] if "batch" in toks else []
    ok_cmd = not ferrs and "-Dbatch.db.url=jdbc:mysql://db:3306/" in jto and after == [PL + "SettleMain", "settle", "bbtg.tid=" + dtid] and not any(x.startswith("-D") for x in after)
    log(["REQ-523a"], "E2E-F2", "BatchLauncher-built command: -D only inside JAVA_TOOL_OPTIONS, app args = main + job + bbtg.tid",
        verdict([] if ok_cmd else ["errs=%s jto_has_db=%s after=%s rc=%s %s" % (ferrs, "-Dbatch.db.url=" in jto, after, dry.returncode, dry.stderr[-300:])]))
    net = subprocess.run(["docker", "network", "inspect", "-f", "{{.Internal}}", PROJECT["f2"] + "_bbtg-sandbox"], capture_output=True, text=True, timeout=60)
    def tcp(target):                                  # DNS 가 아니라 TCP 연결을 본다 (G-I3) — 1 = 연결 실패, 124 = 5초 시한, 0 = 연결됨
        return compose(ws, "f2", "run", "--rm", "--no-deps", "--label", "bbtg.run=" + RUN_ID, "--entrypoint", "bash", "batch", "-c",
                       "timeout 5 bash -c '</dev/tcp/%s'" % target, timeout=120).returncode
    egress, control = tcp("1.1.1.1/443"), tcp("db/3306")
    cfgp = sh(["docker", "compose", "-f", COMPOSE_FILE, "--profile", "batch", "config", "--format", "json"], ws, timeout=120)   # 실제 compose 모델 (I1)
    model = extract_json(cfgp.stdout)
    bnets = sorted(dig(model, "services", "batch", "networks") or {})
    log(["REQ-526d"], "E2E-F2", "real `docker compose --profile batch config`: batch only on internal bbtg-sandbox",
        verdict([] if cfgp.returncode == 0 and bnets == ["bbtg-sandbox"] and dig(model, "networks", "bbtg-sandbox", "internal") is True
                else ["rc=%s nets=%s %s" % (cfgp.returncode, bnets, cfgp.stderr[-300:])]))
    log(["REQ-526d"], "E2E-F2", "sandbox internal; TCP 1.1.1.1:443 fails (rc 1|124) while db:3306 connects (control); DNS not judged",
        verdict([] if net.stdout.strip() == "true" and egress in (1, 124) and control == 0 else ["internal=%s egress_rc=%s control_rc=%s" % (net.stdout.strip(), egress, control)]))
    log(["REQ-535a"], "E2E-F2", "fixture source untouched", verdict(source_unchanged(ws)))
    # F2b: -Pshaded → runnable_jar
    b = sh(["mvn", "-q", "-B", "-Pshaded", "-DskipTests", "package"], ws, timeout=1200, env=java_env())
    p2 = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt2 = json.loads((ws / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    (ws / "docker/Dockerfile").write_text(dig(extract_json(p2.stdout), "recipes", "dockerfile_batch_plain") or "", encoding="utf-8")
    (ws / COMPOSE_FILE).write_text(dig(extract_json(p2.stdout), "recipes", "compose_batch_plain") or "", encoding="utf-8")   # runnable_jar 엔트리포인트로 실제 실행 (#21)
    compose(ws, "f2", "build", "batch", timeout=900)
    stale = run_batch_job(ws, "SettleBatchBlackBoxTest")              # 재빌드로 jar 해시가 바뀜 → 이전 프로브 결과로는 실행하지 않는다 (S-I5)
    log(["REQ-525d"], "E2E-F2", "after rebuild, run-batch-job refuses stale forms-probe (exit 3, sha256 mismatch)",
        verdict([] if stale.returncode == 3 and "sha256" in stale.stdout else ["rc=%s %s" % (stale.returncode, stale.stdout[-600:])]))
    pr2 = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS])
    for name in F2_EXPECT:
        ib(ws, "--job", name)
    clear_reports(ws)
    r2 = run_batch_job(ws, "SettleBatchBlackBoxTest")
    ok = b.returncode == 0 and pr2.returncode == 1 and rt2.get("strategy") == "runnable_jar" and rt2.get("entrypoint") == ["java", "-cp", "/bbtg-overlay:/app/app.jar"] and surefire(ws).get(("SettleBatchBlackBoxTest", "happyPath_settle_completes"), ("x",))[0] == "pass"
    log(["REQ-526a"], "E2E-F2", "F2b -Pshaded → runnable_jar, settle green", verdict([] if ok else ["strategy=%s rc=%s %s" % (rt2.get("strategy"), r2.returncode, r2.stdout[-800:])]))
```

- [ ] **Step 4: E2E-F6(F6a 실행)** — 이어서:

```python
def run_scheduled_job(ws, classes, extra=(), timeout=1800):
    cmd = [sys.executable, SKILLS / "run-scheduled-job" / "cli.py", "--project-dir", ".", "--docker-compose", COMPOSE_FILE,
           "--project-name", PROJECT["f6"], "--base-package", "com.example.resident", "--db-url", RES_DB[0], "--db-user", RES_DB[1],
           "--db-password", RES_DB[2], "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK,
           "--run-id", RUN_ID, "--skip-package"]
    if classes:
        cmd += ["--test-classes", classes]
    return sh(cmd + list(extra), ws, timeout=timeout, env=java_env())


def independent_f6(ws) -> list:
    """S-I8: 생성 테스트와 독립된 관측. E2E 가 직접 스키마를 만들고 batch-map 의 인자로 SUT 를 띄워 동거 무력화(REQ-542a)와
    외부 호출 접두(REQ-525c·541a)를 DB·WireMock 에서 직접 센다 — 테스트가 통과했다는 사실을 다시 읽지 않는다."""
    schema, name, tid = "bbtg_e2e_obs_%s" % RUN_ID, "bbtg-%s-obs" % RUN_ID, "OBS%s" % RUN_ID
    bm = json.loads((ws / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").read_text(encoding="utf-8"))
    errs = []
    try:
        for sql in ("CREATE DATABASE `%s`" % schema, "GRANT ALL ON `%s`.* TO '%s'@'%%'" % (schema, RES_DB[1])):
            r = mysql(ws, "f6", sql)
            if r.returncode != 0:
                return ["obs schema: %s" % r.stderr[-300:]]
        ddl = (ws / "docker/init-db/00-init-schema.sql").read_text(encoding="utf-8")
        compose(ws, "f6", "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, schema, timeout=120, input_text=ddl)
        mysql(ws, "f6", "INSERT INTO purge_queue (created_at) VALUES (NOW(3) - INTERVAL 2 DAY), (NOW(3) - INTERVAL 3 DAY); "
                        "INSERT INTO outbox (payload, status) VALUES ('{\"id\":\"obs\"}', 'PENDING')", schema)
        args = list((bm.get("trigger") or {}).get("overrides") or []) + [
            "--spring.datasource.url=jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % schema, "--partner.base-url=http://wiremock:8080/t/%s" % tid]
        up = compose(ws, "f6", "run", "-d", "--name", name, "--label", "bbtg.run=" + RUN_ID, "scheduled", *args, timeout=300)
        if up.returncode != 0:
            return ["obs run: %s" % (up.stdout + up.stderr)[-400:]]
        time.sleep(30)                                  # cron */5 가 살아 있으면 30초 안에 purge_queue 를 비운다
        purge = mysql(ws, "f6", "SELECT COUNT(*) FROM purge_queue", schema).stdout.split()
        beats = mysql(ws, "f6", "SELECT COUNT(*) FROM heartbeat", schema).stdout.split()
        wm = subprocess.run(["curl", "-s", "-X", "POST", WIREMOCK + "/__admin/requests/count", "-H", "Content-Type: application/json",
                             "-d", json.dumps({"method": "POST", "urlPathPattern": "/t/%s/notify" % tid})], capture_output=True, text=True, timeout=60)
        notify = extract_json(wm.stdout).get("count", 0)
        if purge[-1:] != ["2"]:
            errs.append("purge_queue=%s (CleanupScheduler not disabled)" % purge)
        if not beats or not beats[-1].isdigit() or int(beats[-1]) < 1:
            errs.append("heartbeat=%s" % beats)
        if notify < 1:
            errs.append("WireMock POST /t/%s/notify count=%s" % (tid, notify))
    finally:
        subprocess.run(["docker", "stop", "-t", "10", name], capture_output=True, timeout=60)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        mysql(ws, "f6", "DROP DATABASE IF EXISTS `%s`" % schema)
    return errs


def case_f6(ws):
    up = compose(ws, "f6", "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    pre = [run_scheduled_job(ws, "", ["--build-override"]), run_scheduled_job(ws, "", ["--probe-startup"])]
    log(["REQ-532a"], "E2E-F6", "build-override + probe-startup", verdict(["rc=%s %s" % (x.returncode, x.stdout[-600:]) for x in pre if x.returncode != 0]))
    for name in F6A_EXPECT:
        ib(ws, "--resident", name)
    base_before = mysql(ws, "f6", "SELECT (SELECT COUNT(*) FROM heartbeat)+(SELECT COUNT(*) FROM outbox)+(SELECT COUNT(*) FROM metrics_snapshot)", RES_DB[3]).stdout.strip()
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(F6A_CLASSES))
    res = surefire(ws)
    bad = ["%s#%s=%s" % (c, m, res.get((c, m), ("missing",))[0]) for c, ms in F6A_METHODS.items() for m in sorted(ms) if res.get((c, m), ("missing",))[0] != "pass"]
    log(["REQ-532a", "REQ-532b", "REQ-550a", "REQ-551a"], "E2E-F6", "three resident loops observed (+period shrink ≥2)",
        verdict(bad + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1200:])])))
    log(["REQ-542a"], "E2E-F6", "CleanupScheduler effect 0 (asserted inside tests)",
        verdict([] if res.get(("HeartbeatRunnerRunScheduledBlackBoxTest", "periodShrink_run_twice"), ("x",))[0] == "pass" else ["periodShrink not green"]))
    base_after = mysql(ws, "f6", "SELECT (SELECT COUNT(*) FROM heartbeat)+(SELECT COUNT(*) FROM outbox)+(SELECT COUNT(*) FROM metrics_snapshot)", RES_DB[3]).stdout.strip()
    log(["REQ-525a", "REQ-540a", "REQ-540d"], "E2E-F6", "effects only in test schemas, base schema row counts unchanged",
        verdict([] if base_before == base_after and base_before != "" else ["before=%s after=%s" % (base_before, base_after)]))
    log(["REQ-525c", "REQ-541a"], "E2E-F6", "OutboxPoller external call under /t/<tid>/ (asserted inside test)",
        verdict([] if res.get(("OutboxPollerStartScheduledBlackBoxTest", "happyPath_start_observed"), ("x",))[0] == "pass" else ["outbox test not green"]))
    log(["REQ-542a", "REQ-525c", "REQ-541a"], "E2E-F6", "independent: purge_queue untouched (cohabitant disabled), heartbeat written, WireMock POST /t/<tid>/notify ≥ 1",
        verdict(independent_f6(ws)))
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID                  # run-scheduled-job RUNS_DIR (cli.py:42)
    recs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []
    log(["REQ-522a", "REQ-595a"], "E2E-F6", "no RUN_ID container left, every run record STOPPED",
        verdict(leaked_containers(RUN_ID) + ["%s=%s" % (x.get("tid"), x.get("state")) for x in recs if x.get("state") != "STOPPED"] + ([] if recs else ["no run records"])))
    for cls, rx, reqs in (("ResidentNotObservedDiagnosticTest", NOT_OBSERVED_RX, ["REQ-532c"]), ("ResidentExitDiagnosticTest", EXITED_RX, ["REQ-553a", "REQ-522b"])):
        clear_reports(ws)
        rr = run_scheduled_job(ws, cls, ["--include-tags", "diagnostic", "--no-coverage"])
        msgs = [v[1] for k, v in surefire(ws).items() if k[0] == cls and v[0] in ("fail", "error")]
        log(reqs, "E2E-F6", "%s fails with %s; no container left" % (cls, rx.pattern),
            verdict(([] if rr.returncode != 0 and any(rx.search(m) for m in msgs) else ["rc=%s msgs=%s" % (rr.returncode, [m[:200] for m in msgs])]) + leaked_containers(RUN_ID)))
    log(["REQ-535a"], "E2E-F6", "fixture source untouched", verdict(source_unchanged(ws)))
```

  `run-scheduled-job`의 run record 위치는 `skills/run-scheduled-job/cli.py:42`의 `RUNS_DIR = ".bbtg/artifacts/batch-runs"`다(2026-10-20 확인).

- [ ] **Step 5: E2E-F11·F12·F13·self-check·main** — 이어서:

```python
def _fresh_maps(src: Path, flag: str, names) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="bbtg-e2e-f11-")) / src.name
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for n in names:
        ib(tmp, flag, n)
    return tmp / ".bbtg" / "artifacts" / "batch-map"


def _test_methods(java: Path) -> set:
    text = java.read_text(encoding="utf-8")
    return set(re.findall(r"@Test\s+(?:@\w+(?:\([^)]*\))?\s+)*void\s+(\w+)\s*\(", text))


def case_f11(_ws=None):
    ctc = SKILLS / "check-test-code" / "cli.py"
    bm2 = _fresh_maps(PLAIN, "--job", F2_EXPECT)
    errs, classes = [], sorted(p.stem for p in (EX_F2 / "src/test/java").rglob("*BatchBlackBoxTest.java"))
    if classes != sorted(F2_CLASSES):
        errs.append("f2 classes=%s" % classes)
    for java in sorted((EX_F2 / "src/test/java").rglob("*BatchBlackBoxTest.java")):
        stem = {"SettleBatchBlackBoxTest": "settle", "ArchiveJobBatchBlackBoxTest": "archiveJob", "LegacyExportBatchBlackBoxTest": "legacyExport"}[java.stem]
        c = sh([sys.executable, ctc, "--profile", "batch", "--batch-map", bm2 / (stem + ".json"), "--java-file", java,
                "--wiremock-dir", EX_F2 / "src/test/resources/wiremock", "--internal-package", "com.example.plain"], REPO)
        if c.returncode != 0:
            errs.append("%s: %s" % (java.name, c.stdout[-400:]))
        plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "batch", "--batch-map", bm2 / (stem + ".json"),
                                "--output", tempfile.mkdtemp()], REPO, timeout=300).stdout)
        prefixes = {tc.get("prefix") for tc in plan.get("test_cases", [])}
        errs += ["%s#%s prefix not in plan %s" % (java.stem, m, sorted(prefixes)) for m in _test_methods(java) if m.split("_")[0] not in prefixes]
    bm6 = _fresh_maps(RESIDENT, "--resident", F6A_EXPECT)
    for java in sorted((EX_F6A / "src/test/java").rglob("*ScheduledBlackBoxTest.java")):
        stem = {"HeartbeatRunnerRunScheduledBlackBoxTest": "heartbeat-runner-run", "OutboxPollerStartScheduledBlackBoxTest": "outbox-poller-start",
                "MetricsReporterOnReadyScheduledBlackBoxTest": "metrics-reporter-on-ready"}.get(java.stem)
        if stem is None:
            errs.append("unexpected %s" % java.name)
            continue
        c = sh([sys.executable, ctc, "--profile", "scheduled", "--batch-map", bm6 / (stem + ".json"), "--java-file", java,
                "--internal-package", "com.example.resident"], REPO)
        if c.returncode != 0:
            errs.append("%s: %s" % (java.name, c.stdout[-400:]))
        plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "scheduled", "--batch-map", bm6 / (stem + ".json"),
                                "--output", tempfile.mkdtemp()], REPO, timeout=300).stdout)
        ids = {tc["id"] for tc in plan.get("test_cases", [])}
        if _test_methods(java) != ids or ids != F6A_METHODS[java.stem]:
            errs.append("%s methods=%s plan=%s" % (java.stem, sorted(_test_methods(java)), sorted(ids)))
    log(["REQ-571a", "REQ-552a", "REQ-552b", "REQ-550b"], "E2E-F11", "frozen examples pass check-test-code + match plan", verdict(errs))
    neg = []
    for profile, bm, java, tag in (("scheduled", bm6 / "heartbeat-runner-run.json", REPO / "tests/validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java", "[R-F1]"),
                                   ("batch", REPO / "tests/validate-fixtures/forms-batch-invalid/batch-map.json", REPO / "tests/validate-fixtures/forms-batch-invalid/BadOverlayBatchBlackBoxTest.java", "[R-F2]")):
        c = sh([sys.executable, ctc, "--profile", profile, "--batch-map", bm, "--java-file", java, "--internal-package", "com.example"], REPO)
        if c.returncode == 0 or tag not in c.stdout:
            neg.append("%s rc=%s" % (tag, c.returncode))
    log(["REQ-552a", "REQ-552b"], "E2E-F11", "R-F1/R-F2 negative copies report violations", verdict(neg))


def _table_rows(text: str, first_cell: str) -> dict:
    """README 표에서 첫 셀이 F코드인 행 → {F코드: [셀…]}."""
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and re.fullmatch(r"F\d[a-c]?", cells[0]) and first_cell in text:
            rows[cells[0]] = cells
    return rows


def case_f12(_ws=None):
    read = lambda rel: (REPO / rel).read_text(encoding="utf-8") if (REPO / rel).exists() else ""
    ko, en, ci = read("README.md"), read("README.en.md"), read(".github/workflows/ci.yml")
    plugin = json.loads(read(".claude-plugin/plugin.json") or "{}")
    kr, er = _table_rows(ko, "지원 배치 형태"), _table_rows(en, "Supported batch forms")
    cell_errs = [] if sorted(kr) == ["F1", "F2", "F3", "F4", "F5", "F6a", "F6b", "F6c", "F7", "F8", "F9"] and sorted(kr) == sorted(er) else ["codes ko=%s en=%s" % (sorted(kr), sorted(er))]
    for code in kr:
        k, e = kr[code], er.get(code, [])
        if len(e) != len(k) or (k[2], k[4], k[5]) != (e[2], e[4], e[5]):        # runtime·격리 모드·상태 셀
            cell_errs.append("%s ko=%s en=%s" % (code, k, e))
    log(["REQ-570a"], "E2E-F12", "README KO/EN supported-forms table cells match", verdict(cell_errs))
    nums = []
    nums += [] if plugin.get("version") == "1.6.0" else ["plugin version=%s" % plugin.get("version")]
    nums += ["%s missing %r" % (lab, s) for lab, txt, ss in (("README.md", ko, ["1.6.0", "90케이스", "21스위트", "스킬 29개"]),
                                                            ("README.en.md", en, ["1.6.0", "90 cases", "21 suites", "29 skills"]),
                                                            ("ci.yml", ci, ["90케이스", "21스위트"])) for s in ss if s not in txt]
    for e2e in ("batch", "scheduled", "listener", "dbjob"):
        t = read("tests/e2e/%s/run_e2e.py" % e2e)
        nums += ["%s E2E still expects %s" % (e2e, old) for old in ('"1.5.0"', "70/70", "70케이스") if old in t]
    log(["REQ-570b"], "E2E-F12", "version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)", verdict(nums))
    guide = read("docs/batch-forms.md")
    need = ["형태 레지스트리", "런타임 어댑터", "탐지기", "컨테이너화", "생성 패턴", "실행기", "fixture", "E2E", "python3 tests/run_tests.py",
            "python3 tests/run_selftests.py --skill common_lib", "python3 tests/e2e/forms/run_e2e.py --all"]
    log(["REQ-580a"], "E2E-F12", "docs/batch-forms.md steps + commands", verdict([n for n in need if n not in guide]))
    lint = sh([sys.executable, "-c", "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; "
               "print(lint.missing_targets('.')); print(lint.scan_runtime('.')); print(lint.scan_forms('.'))"], REPO)
    log(["REQ-580b", "REQ-581a"], "E2E-F12", "runtime/forms lint 0 hits + no missing targets",
        verdict([] if lint.returncode == 0 and lint.stdout.split("\n")[:3] == ["[]", "[]", "[]"] else [lint.stdout + lint.stderr]))
    create, run = read("commands/create.md"), read("commands/run.md")
    route = [n for n in ("resident_loop", "F2", "F6a", "runtime", "--probe-forms", "배치 → 스케줄 → 리스너 → db_job") if n not in create]
    route += [n for n in ("F2는 `*BatchBlackBoxTest`", "F6a는 `*ScheduledBlackBoxTest`", "*BatchBlackBoxTest", "*ScheduledBlackBoxTest") if n not in run]
    log(["REQ-550a", "REQ-551a"], "E2E-F12", "routing tables carry form/runtime", verdict(route))


def case_f13():
    p1 = sh([sys.executable, REPO / "tests" / "run_tests.py"], REPO, timeout=1800)
    log(["REQ-594a"], "E2E-F13", "run_tests 90/90", verdict([] if p1.returncode == 0 and "90/90" in p1.stdout else [p1.stdout[-600:]]))
    p2 = sh([sys.executable, REPO / "tests" / "run_selftests.py"], REPO, timeout=3600, env=java_env())
    log(["REQ-581b"], "E2E-F13", "run_selftests 21/21", verdict([] if p2.returncode == 0 and "21/21" in p2.stdout else [p2.stdout[-600:]]))
    p3 = sh([sys.executable, "-m", "compileall", "-q", "skills", "tests"], REPO)
    log(["REQ-590a"], "E2E-F13", "compileall", verdict([] if p3.returncode == 0 else [(p3.stdout + p3.stderr)[-400:]]))
    for name, req in (("listener", "REQ-592a"), ("scheduled", "REQ-591a"), ("batch", "REQ-590a"), ("dbjob", "REQ-593a")):
        rid = uuid.uuid4().hex[:6]
        SESSION_RUN_IDS.add(rid)
        r = subprocess.run([sys.executable, str(REPO / "tests/e2e" / name / "run_e2e.py"), "--case", "docs_check"], cwd=str(REPO),
                           capture_output=True, text=True, timeout=1200, env={**os.environ, "BBTG_E2E_RUN_ID": rid})
        log([req], "E2E-F13", "%s docs_check (quick subset)" % name, verdict([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-600:])]))


def self_check():
    """Docker 없이 도는 순수 함수 검사."""
    sample = ('<testsuite><testcase classname="a.b.X" name="ok"/><testcase classname="a.b.X" name="bad">'
              '<failure message="resident effect not observed within 20s (allowance 12s): observed=0"/></testcase></testsuite>')
    d = Path(tempfile.mkdtemp()) / "target" / "surefire-reports"
    d.mkdir(parents=True)
    (d / "TEST-a.b.X.xml").write_text(sample, encoding="utf-8")
    res = surefire(d.parent.parent)
    log(["SELF"], "SELF", "surefire parser", verdict([] if res.get(("X", "ok"), ("",))[0] == "pass" and NOT_OBSERVED_RX.search(res[("X", "bad")][1]) else [res]))
    log(["SELF"], "SELF", "STATIC_EXPECT covers 10 apps", verdict([] if len(STATIC_EXPECT) == 10 else [len(STATIC_EXPECT)]))
    kind_errs = []
    for name in EXISTING:                              # S-I2: 기대표가 실제 --list 의 kind 를 모두 덮는가 (Docker 불필요)
        rc, d, _o = ib(REPO / "tests" / name, "--list", "--no-save")
        extra = sorted({e["kind"] for e in d.get("entry_points", [])} - set(EXISTING_FORMS[name]))
        if rc != 0 or extra:
            kind_errs.append("%s rc=%s kinds not in EXISTING_FORMS: %s" % (name, rc, extra))
    log(["SELF"], "SELF", "EXISTING_FORMS covers every kind of the 4 existing fixtures (real --list)", verdict(kind_errs))
    table = "## 지원 배치 형태\n| 형태 | 내용 | runtime | 트리거 | 격리 | 상태 | 한계 |\n|---|---|---|---|---|---|---|\n| F2 | x | spring | y | 공유 DB + tid | 지원(4a) | z |\n"
    log(["SELF"], "SELF", "README table parser", verdict([] if _table_rows(table, "지원 배치 형태") == {"F2": ["F2", "x", "spring", "y", "공유 DB + tid", "지원(4a)", "z"]} else ["parser"]))
    return 1 if any(not r["status"].startswith("PASS") for r in RESULTS) else 0


STEPS = {"f1": case_f1, "f2": case_f2, "f6": case_f6, "f11": case_f11, "f12": case_f12, "f13": case_f13}
ORDER = ["f1", "f2", "f6", "f11", "f12"]
CASE_IDS = {"E2E-F1": ["f1"], "E2E-F2": ["f2"], "E2E-F6": ["f6"], "E2E-F11": ["f11"], "E2E-F12": ["f12"], "docs_check": ["f12"], "E2E-F13": ["f13"]}
NEEDS_WS = {"f2": "f2", "f6": "f6"}


def teardown_all(workspaces: dict, keep: bool):
    problems = []
    for kind, ws in workspaces.items():
        problems += ["overlay[%s]=%s" % (kind, x) for x in overlay_residue(ws)]
        problems += ["probe-registry[%s]=%s" % (kind, p.name) for p in sorted((ws / ".bbtg/artifacts/test-env/probe-resources").glob("*.json"))]   # (#11)
        down(ws, kind)
        if not keep:
            shutil.rmtree(ws, ignore_errors=True)
    if DOCKER_USED["on"]:
        for rid in sorted(SESSION_RUN_IDS):
            left = leaked_containers(rid)
            if left:
                problems.append("containers[%s]=%s" % (rid, left))
                subprocess.run(["docker", "rm", "-f"] + left, capture_output=True)
        problems += ["project=%s" % p for p in project_leaks()]
    log(["REQ-595a"], "teardown", "leak check (RUN_ID %s / projects %s): containers·projects·overlay·probe registry 0" % (sorted(SESSION_RUN_IDS), sorted(SESSION_PROJECTS)),
        verdict(problems))


def main():
    signal.signal(signal.SIGTERM, lambda s, f: sys.exit(143))
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--regression", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        sys.exit(self_check())
    ids = list(a.case) + (["E2E-F1", "E2E-F2", "E2E-F6", "E2E-F11", "E2E-F12"] if a.all else []) + (["E2E-F13"] if a.regression else [])
    if not ids:
        ap.error("--all, --regression, --case, --self-check 중 하나가 필요합니다")
    unknown = [c for c in ids if c not in CASE_IDS]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    steps = sorted({s for c in ids for s in CASE_IDS[c]}, key=lambda s: ORDER.index(s) if s in ORDER else 99)
    start, workspaces = time.time(), {}
    try:
        for s in steps:
            t0 = time.time()
            CURRENT["case"] = s
            try:
                if s in NEEDS_WS:
                    if not (EX_F2 if s == "f2" else EX_F6A).exists():
                        log(["REQ-571a"], "E2E-" + s.upper(), "frozen examples missing (examples/forms/…)", "FAIL")
                        continue
                    workspaces[s] = prepare_workspace(s)
                    try:
                        STEPS[s](workspaces[s])
                    finally:
                        down(workspaces[s], s)                    # 다음 케이스가 같은 호스트 포트를 쓴다
                else:
                    STEPS[s]()
            except Exception as exc:  # noqa: BLE001
                log(["?"], "E2E-" + s.upper(), "exception", "FAIL %s" % exc)
            CASE_TIMES[s] = time.time() - t0
            log(["REQ-596a"], "E2E-" + s.upper(), "elapsed %.0fs (budget %ss)" % (CASE_TIMES[s], CASE_BUDGET.get(s, "-")), "INFO")
    finally:
        teardown_all(workspaces, a.keep)
        if a.all:
            total = time.time() - start
            log(["REQ-596a"], "E2E-ALL", "total %.0fs (limit %ds): %s" % (total, BUDGET, ", ".join("%s %.0f" % (k, v) for k, v in CASE_TIMES.items())),
                "PASS" if total <= BUDGET else "FAIL")
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("forms-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(1 if any(not r["status"].startswith(("PASS", "INFO")) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
```

- [ ] **Step 6: self-check green 확인** — `python3 tests/e2e/forms/run_e2e.py --self-check` → SELF 4줄 PASS, exit 0(4번째 줄은 기존 4 fixture의 실제 `--list` kind가 `EXISTING_FORMS`에 모두 있는지 본다 — 구현 전에도 green).
- [ ] **Step 7: red 확인** — `python3 tests/e2e/forms/run_e2e.py --case E2E-F1` → 골든은 PASS, 나머지 FAIL(새 fixture·필드 없음 — red가 정상). `--case E2E-F12` → FAIL(문서·lint 없음).
- [ ] **Step 8: README** — `tests/e2e/forms/README.md`(한국어): 전제(Docker·JDK17·Maven, 호스트 포트 13307·9091, 다른 E2E와 동시 실행 금지), 실행 명령(`--all`, `--regression`, `--case`, `--self-check`, `--keep`), 케이스 표(F1·F2(F2b 포함)·F6·F11·F12·F13 ↔ REQ), 예산표(`CASE_BUDGET`은 참고값이고 강제는 `--all` 합계 1800초뿐, Task 17 Step 5b의 실측 소요 표), 정리 범위(RUN_ID 라벨·이 세션 compose 프로젝트·`bbtg_probe_<run12>_<nonce>`와 정리 레지스트리·overlay 디렉터리 `T<RUN_ID>*`·`PROBE-*`·독립 관측 스키마 `bbtg_e2e_obs_<RUN_ID>`), 실패 판정 방법(surefire 보고서의 실패 메시지 정규식).
- [ ] **Step 9: 커밋**

```bash
git add tests/e2e/forms
git commit -m "test(forms): E2E outer loop F1-F13 + self-check (red)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---
### Task 2: fixture `tests/spring-batch-plain` (+ `shaded` 프로파일) + 하네스 7케이스(red)

**REQ-IDs:** REQ-501b, REQ-502a, REQ-502b, REQ-504a, REQ-504b, REQ-504d1, REQ-505a, REQ-510a, REQ-510b, REQ-510c, REQ-521a, REQ-525d, REQ-526a, REQ-526b, REQ-526d (하네스 케이스 작성 — green은 Task 8·10)

**Files:**
- Create: `tests/spring-batch-plain/pom.xml`, `db/init-schema.sql`, `.bbtg-fixture/forms-probe.json`
- Create: `tests/spring-batch-plain/src/main/resources/{batch.properties,legacy-db.properties,strict.properties,jobs/archive-job.xml}`
- Create: `tests/spring-batch-plain/src/main/java/com/example/plain/{SettleMain,LegacyMain,StrictMain,FixedMain}.java`, `config/{InfraConfig,SettleJobConfig,LegacyJobConfig,StrictJobConfig,FixedJobConfig}.java`, `tasklet/{SettleTasklet,ArchiveTasklet,LegacyTasklet,StrictTasklet,FixedTasklet}.java`, `partner/PartnerClient.java`
- Modify: `tests/run_tests.py` (`import tempfile`, FIXTURES `spring-batch-plain` + 7케이스)

**Interfaces:**
- Produces(이후 task·E2E가 쓰는 사실):
  - Job 이름 = `@Bean(name = …)` 이름: `settle`, `legacyExport`, `strictExport`, `fixedMain`(JavaConfig), `archiveJob`(XML `jobs/archive-job.xml`).
  - `main`: `com.example.plain.SettleMain`(`getBean(args[0], Job.class)` + `k=v` 전달), `LegacyMain`·`StrictMain`(리터럴 Job + `k=v` 전달), `FixedMain`(고정 키만), XML은 `CommandLineJobRunner`.
  - 설정 키: `batch.db.{url,user,password}`·`partner.base-url`(`batch.properties`, `@PropertySource` + XML placeholder), `legacy.db.*`(`legacy-db.properties`, `getResourceAsStream`), `strict.db.*`(`strict.properties`, `setLocalOverride(true)`).
  - 컨테이너 DB: `plaindb` / `plain_user` / `plain_pass`(원래 URL `jdbc:mysql://localhost:3306/plaindb?connectionTimeZone=UTC`를 prepare-test-env가 `db:3306`으로 바꾼다).
  - 빌드 산출물 `target/plain-batch-1.0.0-SNAPSHOT.jar`. `-Pshaded`면 같은 이름의 실행 jar + `target/original-plain-batch-1.0.0-SNAPSHOT.jar`.
  - 하네스 id: `inspect-batch(forms-plain-list)`, `inspect-batch(forms-settle)`, `inspect-batch(forms-archive)`, `inspect-batch(forms-legacy)`, `inspect-batch(forms-strict-probe)`, `inspect-batch(forms-fixed)`, `prepare-test-env(forms-plain)`.

- [ ] **Step 1: `pom.xml`**

```xml
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example</groupId>
    <artifactId>plain-batch</artifactId>
    <version>1.0.0-SNAPSHOT</version>
    <packaging>jar</packaging>
    <properties>
        <java.version>17</java.version>
        <maven.compiler.release>17</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
        <spring.version>6.1.14</spring.version>
        <spring-batch.version>5.1.1</spring-batch.version>
        <micrometer.version>1.12.11</micrometer.version>
        <hikaricp.version>5.1.0</hikaricp.version>
        <mysql.driver.version>8.0.33</mysql.driver.version>
        <junit.version>5.10.2</junit.version>
    </properties>
    <dependencyManagement>
        <dependencies>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-core</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-jcl</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-beans</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-aop</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-expression</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-context</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-tx</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>org.springframework</groupId><artifactId>spring-jdbc</artifactId><version>${spring.version}</version></dependency>
            <dependency><groupId>io.micrometer</groupId><artifactId>micrometer-observation</artifactId><version>${micrometer.version}</version></dependency>
            <dependency><groupId>io.micrometer</groupId><artifactId>micrometer-commons</artifactId><version>${micrometer.version}</version></dependency>
        </dependencies>
    </dependencyManagement>
    <dependencies>
        <dependency><groupId>org.springframework</groupId><artifactId>spring-context</artifactId></dependency>
        <dependency><groupId>org.springframework</groupId><artifactId>spring-jdbc</artifactId></dependency>
        <dependency><groupId>org.springframework.batch</groupId><artifactId>spring-batch-core</artifactId><version>${spring-batch.version}</version></dependency>
        <dependency><groupId>com.zaxxer</groupId><artifactId>HikariCP</artifactId><version>${hikaricp.version}</version></dependency>
        <dependency><groupId>com.mysql</groupId><artifactId>mysql-connector-j</artifactId><version>${mysql.driver.version}</version></dependency>
        <dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId><version>${junit.version}</version><scope>test</scope></dependency>
    </dependencies>
    <build>
        <plugins>
            <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-compiler-plugin</artifactId><version>3.13.0</version></plugin>
            <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-surefire-plugin</artifactId><version>3.2.5</version></plugin>
            <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-jar-plugin</artifactId><version>3.3.0</version></plugin>
        </plugins>
    </build>
    <profiles>
        <!-- 실행 jar 경로(F2b): mvn -Pshaded package → classpath.strategy=runnable_jar -->
        <profile>
            <id>shaded</id>
            <build>
                <plugins>
                    <plugin>
                        <groupId>org.apache.maven.plugins</groupId>
                        <artifactId>maven-shade-plugin</artifactId>
                        <version>3.5.2</version>
                        <executions>
                            <execution>
                                <phase>package</phase>
                                <goals><goal>shade</goal></goals>
                                <configuration>
                                    <transformers>
                                        <transformer implementation="org.apache.maven.plugins.shade.resource.ManifestResourceTransformer">
                                            <mainClass>com.example.plain.SettleMain</mainClass>
                                        </transformer>
                                        <transformer implementation="org.apache.maven.plugins.shade.resource.AppendingTransformer">
                                            <resource>META-INF/spring.handlers</resource>
                                        </transformer>
                                        <transformer implementation="org.apache.maven.plugins.shade.resource.AppendingTransformer">
                                            <resource>META-INF/spring.schemas</resource>
                                        </transformer>
                                        <transformer implementation="org.apache.maven.plugins.shade.resource.ServicesResourceTransformer"/>
                                    </transformers>
                                    <filters>
                                        <filter>
                                            <artifact>*:*</artifact>
                                            <excludes><exclude>META-INF/*.SF</exclude><exclude>META-INF/*.DSA</exclude><exclude>META-INF/*.RSA</exclude></excludes>
                                        </filter>
                                    </filters>
                                </configuration>
                            </execution>
                        </executions>
                    </plugin>
                </plugins>
            </build>
        </profile>
    </profiles>
</project>
```

- [ ] **Step 2: 업무 DDL·설정 파일**

`db/init-schema.sql`:

```sql
CREATE TABLE settle_source (id BIGINT AUTO_INCREMENT PRIMARY KEY, batch_key VARCHAR(40) NOT NULL, amount DECIMAL(15,2) NOT NULL, status VARCHAR(10) NOT NULL);
CREATE TABLE settle_result (id BIGINT AUTO_INCREMENT PRIMARY KEY, source_id BIGINT NOT NULL, batch_key VARCHAR(40) NOT NULL, amount DECIMAL(15,2) NOT NULL);
CREATE TABLE archive_source (id BIGINT AUTO_INCREMENT PRIMARY KEY, batch_key VARCHAR(40) NOT NULL, payload VARCHAR(200) NOT NULL, status VARCHAR(10) NOT NULL);
CREATE TABLE archive_target (id BIGINT AUTO_INCREMENT PRIMARY KEY, source_id BIGINT NOT NULL, batch_key VARCHAR(40) NOT NULL, payload VARCHAR(200) NOT NULL);
CREATE TABLE legacy_source (id BIGINT AUTO_INCREMENT PRIMARY KEY, batch_key VARCHAR(40) NOT NULL, name VARCHAR(100) NOT NULL);
CREATE TABLE legacy_export (id BIGINT AUTO_INCREMENT PRIMARY KEY, source_id BIGINT NOT NULL, batch_key VARCHAR(40) NOT NULL, name VARCHAR(100) NOT NULL);
CREATE TABLE strict_export (id BIGINT AUTO_INCREMENT PRIMARY KEY, batch_key VARCHAR(40) NOT NULL);
CREATE TABLE fixed_log (id BIGINT AUTO_INCREMENT PRIMARY KEY, run_date VARCHAR(20) NOT NULL);
```

`src/main/resources/batch.properties`:

```properties
batch.db.url=jdbc:mysql://localhost:3306/plaindb?connectionTimeZone=UTC
batch.db.user=plain_user
batch.db.password=plain_pass
partner.base-url=https://partner.example.com
```

`src/main/resources/legacy-db.properties`:

```properties
legacy.db.url=jdbc:mysql://localhost:3306/plaindb?connectionTimeZone=UTC
legacy.db.user=plain_user
legacy.db.password=plain_pass
```

`src/main/resources/strict.properties`:

```properties
strict.db.url=jdbc:mysql://localhost:3306/plaindb?connectionTimeZone=UTC
strict.db.user=plain_user
strict.db.password=plain_pass
```

`src/main/resources/jobs/archive-job.xml`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:batch="http://www.springframework.org/schema/batch"
       xmlns:context="http://www.springframework.org/schema/context"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans https://www.springframework.org/schema/beans/spring-beans.xsd
                           http://www.springframework.org/schema/batch https://www.springframework.org/schema/batch/spring-batch.xsd
                           http://www.springframework.org/schema/context https://www.springframework.org/schema/context/spring-context.xsd">
    <context:property-placeholder location="classpath:batch.properties"/>
    <bean id="dataSource" class="com.zaxxer.hikari.HikariDataSource" destroy-method="close">
        <property name="jdbcUrl" value="${batch.db.url}"/>
        <property name="username" value="${batch.db.user}"/>
        <property name="password" value="${batch.db.password}"/>
    </bean>
    <bean id="transactionManager" class="org.springframework.jdbc.support.JdbcTransactionManager">
        <constructor-arg ref="dataSource"/>
    </bean>
    <batch:job-repository id="jobRepository" data-source="dataSource" transaction-manager="transactionManager"/>
    <bean id="jobLauncher" class="org.springframework.batch.core.launch.support.TaskExecutorJobLauncher">
        <property name="jobRepository" ref="jobRepository"/>
    </bean>
    <bean id="archiveTasklet" class="com.example.plain.tasklet.ArchiveTasklet">
        <constructor-arg ref="dataSource"/>
    </bean>
    <batch:job id="archiveJob" job-repository="jobRepository">
        <batch:step id="archiveStep">
            <batch:tasklet ref="archiveTasklet" transaction-manager="transactionManager"/>
        </batch:step>
    </batch:job>
</beans>
```

- [ ] **Step 3: Java 소스** (패키지 `com.example.plain`, Boot 의존성 없음)

`config/InfraConfig.java`:

```java
package com.example.plain.config;

import com.zaxxer.hikari.HikariDataSource;
import javax.sql.DataSource;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.transaction.PlatformTransactionManager;

/** 공용 배치 인프라 — JobRepository·JobLauncher 는 @EnableBatchProcessing 이 dataSource·transactionManager 로 만든다. */
@Configuration
@PropertySource("classpath:batch.properties")
@EnableBatchProcessing(dataSourceRef = "dataSource", transactionManagerRef = "transactionManager")
public class InfraConfig {
    @Bean
    public static PropertySourcesPlaceholderConfigurer placeholders() {
        return new PropertySourcesPlaceholderConfigurer();          // localOverride=false — 시스템 프로퍼티(-D)가 파일 값을 이긴다
    }

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(@Value("${batch.db.url}") String url, @Value("${batch.db.user}") String user,
                                       @Value("${batch.db.password}") String password) {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl(url);
        dataSource.setUsername(user);
        dataSource.setPassword(password);
        dataSource.setMaximumPoolSize(4);
        return dataSource;
    }

    @Bean
    public PlatformTransactionManager transactionManager(DataSource dataSource) {
        return new JdbcTransactionManager(dataSource);
    }

    @Bean
    public JdbcTemplate jdbcTemplate(DataSource dataSource) {
        return new JdbcTemplate(dataSource);
    }
}
```

`config/SettleJobConfig.java`:

```java
package com.example.plain.config;

import com.example.plain.partner.PartnerClient;
import com.example.plain.tasklet.SettleTasklet;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@Import(InfraConfig.class)
public class SettleJobConfig {
    @Bean
    public PartnerClient partnerClient(@Value("${partner.base-url}") String baseUrl) {
        return new PartnerClient(baseUrl);
    }

    @Bean
    public SettleTasklet settleTasklet(JdbcTemplate jdbcTemplate, PartnerClient partnerClient) {
        return new SettleTasklet(jdbcTemplate, partnerClient);
    }

    @Bean
    public Step settleStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, SettleTasklet settleTasklet) {
        return new StepBuilder("settleStep", jobRepository).tasklet(settleTasklet, transactionManager).build();
    }

    @Bean(name = "settle")
    public Job settleJob(JobRepository jobRepository, Step settleStep) {
        return new JobBuilder("settle", jobRepository).start(settleStep).build();
    }
}
```

`config/LegacyJobConfig.java` (자체 인프라 — 키는 `legacy-db.properties`에서 온다):

```java
package com.example.plain.config;

import com.example.plain.tasklet.LegacyTasklet;
import com.zaxxer.hikari.HikariDataSource;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@EnableBatchProcessing(dataSourceRef = "dataSource", transactionManagerRef = "transactionManager")
public class LegacyJobConfig {
    @Bean
    public static PropertySourcesPlaceholderConfigurer legacyPlaceholders() {
        return new PropertySourcesPlaceholderConfigurer();
    }

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(@Value("${legacy.db.url}") String url, @Value("${legacy.db.user}") String user,
                                       @Value("${legacy.db.password}") String password) {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl(url);
        dataSource.setUsername(user);
        dataSource.setPassword(password);
        return dataSource;
    }

    @Bean
    public PlatformTransactionManager transactionManager(DataSource dataSource) {
        return new JdbcTransactionManager(dataSource);
    }

    @Bean
    public LegacyTasklet legacyTasklet(DataSource dataSource) {
        return new LegacyTasklet(new JdbcTemplate(dataSource));
    }

    @Bean
    public Step legacyStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, LegacyTasklet legacyTasklet) {
        return new StepBuilder("legacyStep", jobRepository).tasklet(legacyTasklet, transactionManager).build();
    }

    @Bean(name = "legacyExport")
    public Job legacyExportJob(JobRepository jobRepository, Step legacyStep) {
        return new JobBuilder("legacyExport", jobRepository).start(legacyStep).build();
    }
}
```

`config/StrictJobConfig.java` (음성: 로컬 파일이 `-D`를 이긴다):

```java
package com.example.plain.config;

import com.example.plain.tasklet.StrictTasklet;
import com.zaxxer.hikari.HikariDataSource;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@PropertySource("classpath:strict.properties")
@EnableBatchProcessing(dataSourceRef = "dataSource", transactionManagerRef = "transactionManager")
public class StrictJobConfig {
    @Bean
    public static PropertySourcesPlaceholderConfigurer strictPlaceholders() {
        PropertySourcesPlaceholderConfigurer configurer = new PropertySourcesPlaceholderConfigurer();
        configurer.setLocation(new ClassPathResource("strict.properties"));
        configurer.setLocalOverride(true);                          // 로컬 파일이 시스템 프로퍼티를 이긴다 → -D 재정의 무시 (프로브 음성)
        return configurer;
    }

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(@Value("${strict.db.url}") String url, @Value("${strict.db.user}") String user,
                                       @Value("${strict.db.password}") String password) {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl(url);
        dataSource.setUsername(user);
        dataSource.setPassword(password);
        return dataSource;
    }

    @Bean
    public PlatformTransactionManager transactionManager(DataSource dataSource) {
        return new JdbcTransactionManager(dataSource);
    }

    @Bean
    public StrictTasklet strictTasklet(DataSource dataSource) {
        return new StrictTasklet(new JdbcTemplate(dataSource));
    }

    @Bean
    public Step strictStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, StrictTasklet strictTasklet) {
        return new StepBuilder("strictStep", jobRepository).tasklet(strictTasklet, transactionManager).build();
    }

    @Bean(name = "strictExport")
    public Job strictExportJob(JobRepository jobRepository, Step strictStep) {
        return new JobBuilder("strictExport", jobRepository).start(strictStep).build();
    }
}
```

`config/FixedJobConfig.java`:

```java
package com.example.plain.config;

import com.example.plain.tasklet.FixedTasklet;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@Import(InfraConfig.class)
public class FixedJobConfig {
    @Bean
    public FixedTasklet fixedTasklet(JdbcTemplate jdbcTemplate) {
        return new FixedTasklet(jdbcTemplate);
    }

    @Bean
    public Step fixedStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, FixedTasklet fixedTasklet) {
        return new StepBuilder("fixedStep", jobRepository).tasklet(fixedTasklet, transactionManager).build();
    }

    @Bean(name = "fixedMain")
    public Job fixedMainJob(JobRepository jobRepository, Step fixedStep) {
        return new JobBuilder("fixedMain", jobRepository).start(fixedStep).build();
    }
}
```

`SettleMain.java`:

```java
package com.example.plain;

import com.example.plain.config.SettleJobConfig;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

/** 사용법: SettleMain <jobName> [key=value ...] — key=value 는 식별 파라미터(String)로 옮긴다. */
public class SettleMain {
    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("usage: SettleMain <jobName> [key=value ...]");
            System.exit(2);
        }
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(SettleJobConfig.class)) {
            Job job = ctx.getBean(args[0], Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (int i = 1; i < args.length; i++) {
                int eq = args[i].indexOf('=');
                if (eq > 0) {
                    params.addString(args[i].substring(0, eq), args[i].substring(eq + 1));
                }
            }
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
```

`LegacyMain.java`:

```java
package com.example.plain;

import com.example.plain.config.LegacyJobConfig;
import java.io.InputStream;
import java.util.Properties;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.PropertiesPropertySource;

/** classpath 의 legacy-db.properties 를 직접 읽어 Environment 맨 앞에 둔다 — -D 로는 덮을 수 없고 overlay 파일로만 바뀐다. */
public class LegacyMain {
    public static void main(String[] args) throws Exception {
        Properties legacy = new Properties();
        try (InputStream in = LegacyMain.class.getClassLoader().getResourceAsStream("legacy-db.properties")) {
            legacy.load(in);
        }
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext()) {
            ctx.getEnvironment().getPropertySources().addFirst(new PropertiesPropertySource("legacy", legacy));
            ctx.register(LegacyJobConfig.class);
            ctx.refresh();
            Job job = ctx.getBean("legacyExport", Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (String arg : args) {
                int eq = arg.indexOf('=');
                if (eq > 0) {
                    params.addString(arg.substring(0, eq), arg.substring(eq + 1));
                }
            }
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
```

`StrictMain.java`:

```java
package com.example.plain;

import com.example.plain.config.StrictJobConfig;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class StrictMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(StrictJobConfig.class)) {
            Job job = ctx.getBean("strictExport", Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (String arg : args) {
                int eq = arg.indexOf('=');
                if (eq > 0) {
                    params.addString(arg.substring(0, eq), arg.substring(eq + 1));
                }
            }
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
```

`FixedMain.java` (고정 키만 — `bbtg.tid`를 실을 수 없다):

```java
package com.example.plain;

import com.example.plain.config.FixedJobConfig;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParameters;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class FixedMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(FixedJobConfig.class)) {
            Job job = ctx.getBean("fixedMain", Job.class);
            JobParameters params = new JobParametersBuilder().addString("runDate", "2026-01-01").toJobParameters();
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params);
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
```

`partner/PartnerClient.java`:

```java
package com.example.plain.partner;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

public class PartnerClient {
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
    private final String baseUrl;

    public PartnerClient(String baseUrl) {
        this.baseUrl = baseUrl;
    }

    public boolean notify(String json) {
        try {
            HttpResponse<Void> response = http.send(HttpRequest.newBuilder(URI.create(baseUrl + "/notify")).timeout(Duration.ofSeconds(5))
                    .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(json)).build(),
                    HttpResponse.BodyHandlers.discarding());
            return response.statusCode() / 100 == 2;
        } catch (IOException e) {
            return false;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        }
    }
}
```

`tasklet/SettleTasklet.java`:

```java
package com.example.plain.tasklet;

import com.example.plain.partner.PartnerClient;
import java.util.List;
import java.util.Map;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class SettleTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;
    private final PartnerClient partnerClient;

    public SettleTasklet(JdbcTemplate jdbcTemplate, PartnerClient partnerClient) {
        this.jdbcTemplate = jdbcTemplate;
        this.partnerClient = partnerClient;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        List<Map<String, Object>> rows = jdbcTemplate.queryForList(
                "SELECT id, amount FROM settle_source WHERE batch_key = ? AND status = 'NEW'", batchKey);
        for (Map<String, Object> row : rows) {
            partnerClient.notify("{\"sourceId\":" + row.get("id") + "}");
            jdbcTemplate.update("INSERT INTO settle_result (source_id, batch_key, amount) VALUES (?, ?, ?)",
                    row.get("id"), batchKey, row.get("amount"));
        }
        return RepeatStatus.FINISHED;
    }
}
```

`tasklet/ArchiveTasklet.java` (`BAD` 행이면 예외 → 롤백 → `FAILED`, exit 1):

```java
package com.example.plain.tasklet;

import java.util.Map;
import javax.sql.DataSource;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class ArchiveTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public ArchiveTasklet(DataSource dataSource) {
        this.jdbcTemplate = new JdbcTemplate(dataSource);
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        for (Map<String, Object> row : jdbcTemplate.queryForList(
                "SELECT id, payload, status FROM archive_source WHERE batch_key = ? ORDER BY id", batchKey)) {
            if ("BAD".equals(row.get("status"))) {
                throw new IllegalStateException("archive_source " + row.get("id") + " is BAD");
            }
            jdbcTemplate.update("INSERT INTO archive_target (source_id, batch_key, payload) VALUES (?, ?, ?)",
                    row.get("id"), batchKey, row.get("payload"));
        }
        return RepeatStatus.FINISHED;
    }
}
```

`tasklet/LegacyTasklet.java`:

```java
package com.example.plain.tasklet;

import java.util.Map;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class LegacyTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public LegacyTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        for (Map<String, Object> row : jdbcTemplate.queryForList("SELECT id, name FROM legacy_source WHERE batch_key = ?", batchKey)) {
            jdbcTemplate.update("INSERT INTO legacy_export (source_id, batch_key, name) VALUES (?, ?, ?)", row.get("id"), batchKey, row.get("name"));
        }
        return RepeatStatus.FINISHED;
    }
}
```

`tasklet/StrictTasklet.java`:

```java
package com.example.plain.tasklet;

import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class StrictTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public StrictTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        jdbcTemplate.update("INSERT INTO strict_export (batch_key) VALUES (?)", batchKey);
        return RepeatStatus.FINISHED;
    }
}
```

`tasklet/FixedTasklet.java`:

```java
package com.example.plain.tasklet;

import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class FixedTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public FixedTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String runDate = (String) chunkContext.getStepContext().getJobParameters().get("runDate");
        jdbcTemplate.update("INSERT INTO fixed_log (run_date) VALUES (?)", runDate);
        return RepeatStatus.FINISHED;
    }
}
```

`.bbtg-fixture/forms-probe.json`(하네스 `forms-strict-probe` 입력이자 프로브 결과 모양의 정본):

```json
{
  "jar_sha256": null,
  "resources": {"schema": "bbtg_probe_fixture_000000", "user": "bbtg_probe_fixture_000000", "nonce": "000000"},
  "entries": {
    "settle": {"verified": true, "exit_code": 0, "external_checked": false, "class_error": false, "tid_requests": 0, "log_tail": "", "classpath_strategy": "copy_dependencies"},
    "archiveJob": {"verified": true, "exit_code": 0, "external_checked": false, "class_error": false, "tid_requests": 0, "log_tail": "", "classpath_strategy": "copy_dependencies"},
    "legacyExport": {"verified": true, "exit_code": 0, "external_checked": false, "class_error": false, "tid_requests": 0, "log_tail": "", "classpath_strategy": "copy_dependencies"},
    "strictExport": {"verified": false, "exit_code": 1, "external_checked": false, "class_error": false, "tid_requests": 0, "log_tail": "Communications link failure", "classpath_strategy": "copy_dependencies"}
  }
}
```

  (`jar_sha256: null` — 하네스 사본에는 `runtime.json`·jar가 없어 현재 해시도 None이므로 stale이 아니다. 형식의 정본은 Task 12 `main_from_cli`.)

- [ ] **Step 4: 빌드 확인** — `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH" mvn -q -B -f tests/spring-batch-plain/pom.xml -DskipTests package` → exit 0, `target/plain-batch-1.0.0-SNAPSHOT.jar`(매니페스트에 `Main-Class` 없음). 이어서 같은 접두로 `mvn -q -B -f tests/spring-batch-plain/pom.xml -Pshaded -DskipTests package` → exit 0, `unzip -p tests/spring-batch-plain/target/plain-batch-1.0.0-SNAPSHOT.jar META-INF/spring.handlers | grep -c schema/batch` ≥ 1, `unzip -p tests/spring-batch-plain/target/plain-batch-1.0.0-SNAPSHOT.jar META-INF/MANIFEST.MF | grep Main-Class` = `Main-Class: com.example.plain.SettleMain`, `tests/spring-batch-plain/target/original-plain-batch-1.0.0-SNAPSHOT.jar` 존재. 또한 `jdeps --multi-release 17 -summary -include 'com\.example\.plain\..*' tests/spring-batch-plain/target/plain-batch-1.0.0-SNAPSHOT.jar` 출력에 `not found`가 없음을 확인한다(Task 5 `runnable_jar` 판정의 실측 근거 — 있으면 Task 5 착수 전에 보고). 확인 뒤 `rm -rf tests/spring-batch-plain/target`(커밋 대상 아님).
- [ ] **Step 5: 사용법 스모크** — 같은 JDK 접두로 `mvn -q -B -f tests/spring-batch-plain/pom.xml -DskipTests package dependency:build-classpath -Dmdep.outputFile=target/cp.txt` 뒤 `java -cp "tests/spring-batch-plain/target/classes:$(cat tests/spring-batch-plain/target/cp.txt)" com.example.plain.SettleMain` → exit 2 + `usage: SettleMain`(DB 없이 `main` 진입만). 확인 뒤 `rm -rf tests/spring-batch-plain/target`.
- [ ] **Step 6: 하네스 7케이스(red)** — `tests/run_tests.py` 맨 위 import 목록에 `import tempfile` 추가, `FIXTURES["golden"]` 블록 뒤에:

```python
# ─── 배치 실행 형태 4a: spring-batch-plain (F2) — 구현 전 CLI 계약으로 먼저 작성(red) ───
_PL = "com.example.plain."
_CLJR = "org.springframework.batch.core.launch.support.CommandLineJobRunner"
_P_NAMES = ["archiveJob", "fixedMain", "legacyExport", "settle", "strictExport"]
_BATCH_KEYS = {"batch.db.url": "jvm_sysprop", "batch.db.user": "jvm_sysprop", "batch.db.password": "jvm_sysprop"}


def _vias(d):
    return {o.get("key"): o.get("via") for o in d.get("overrides") or []}


def _chk_p_list(output, fixture):            # REQ-501b, 502a·b, 505a, 510a·b
    d = _extract_json(output) or {}
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == _P_NAMES else ["entries: %s" % sorted(rows)]
    for name in _P_NAMES:
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"))
        if got != ("spring", "F2", "batch_job", "terminating"):
            errs.append("%s: %s" % (name, got))
    if (rows.get("fixedMain") or {}).get("generation") != "unsupported":
        errs.append("fixedMain generation: %s" % (rows.get("fixedMain") or {}).get("generation"))
    return errs


def _chk_p_settle(output, fixture):          # REQ-510a·c, 504a, 521a
    d = _extract_json(output) or {}
    e = []
    rm = _l_dig(d, "launch", "runtime_main") or {}
    if rm != {"main": _PL + "SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"}:
        e.append("runtime_main: %s" % rm)
    if _vias(d) != dict(_BATCH_KEYS, **{"partner.base-url": "jvm_sysprop"}):
        e.append("overrides: %s" % d.get("overrides"))
    if {(o.get("source") or {}).get("kind") for o in d.get("overrides") or []} != {"property_source"}:
        e.append("source kinds: %s" % d.get("overrides"))
    if "batchKey" not in (_l_dig(d, "launch", "job_parameters") or []):
        e.append("job_parameters: %s" % _l_dig(d, "launch", "job_parameters"))
    if (d.get("generation"), d.get("probe")) != ("supported", {"required": True, "verified": None}):
        e.append("generation/probe: %s %s" % (d.get("generation"), d.get("probe")))
    if _l_dig(d, "exit_code", "mapping") != {"COMPLETED": 0, "otherwise": 1}:
        e.append("exit_code: %s" % d.get("exit_code"))
    if (d.get("runtime"), d.get("form"), _l_dig(d, "launch", "identity_param", "name")) != ("spring", "F2", "bbtg.tid"):
        e.append("runtime/form/identity: %s %s %s" % (d.get("runtime"), d.get("form"), _l_dig(d, "launch", "identity_param")))
    return e


def _chk_p_archive(output, fixture):         # REQ-510b·c, 504b
    d = _extract_json(output) or {}
    e = []
    rm = _l_dig(d, "launch", "runtime_main") or {}
    if rm != {"main": _CLJR, "style": "command_line_job_runner", "args_format": "<xml> <jobId> k=v...", "job_arg": "archiveJob", "xml": "jobs/archive-job.xml"}:
        e.append("runtime_main: %s" % rm)
    if _vias(d) != _BATCH_KEYS or {(o.get("source") or {}).get("kind") for o in d.get("overrides") or []} != {"placeholder"}:
        e.append("overrides: %s" % d.get("overrides"))
    if _l_dig(d, "exit_code", "mapping") != {"COMPLETED": 0, "FAILED": 1, "JOB_NOT_PROVIDED": 2, "NO_SUCH_JOB": 2, "default": 1}:
        e.append("exit_code: %s" % d.get("exit_code"))
    if "batchKey" not in (_l_dig(d, "launch", "job_parameters") or []):
        e.append("job_parameters: %s" % _l_dig(d, "launch", "job_parameters"))
    if [s.get("name") for s in d.get("steps", [])] != ["archiveStep"]:
        e.append("steps: %s" % d.get("steps"))
    return e


def _chk_p_legacy(output, fixture):          # REQ-504d1, 521a(classpath 파일 → overlay_file)
    d = _extract_json(output) or {}
    e = []
    if _vias(d) != {"legacy.db.url": "overlay_file", "legacy.db.user": "overlay_file", "legacy.db.password": "overlay_file"}:
        e.append("overrides: %s" % d.get("overrides"))
    if {(o.get("source") or {}).get("file") for o in d.get("overrides") or []} != {"legacy-db.properties"}:
        e.append("source files: %s" % d.get("overrides"))
    if _l_dig(d, "launch", "runtime_main", "main") != _PL + "LegacyMain" or _l_dig(d, "launch", "runtime_main", "args_format") != "k=v...":
        e.append("runtime_main: %s" % _l_dig(d, "launch", "runtime_main"))
    return e


def _chk_p_strict(output, fixture):          # REQ-525d (프로브 결과 소비)
    d = _extract_json(output) or {}
    e = []
    if _vias(d) != {"strict.db.url": "jvm_sysprop", "strict.db.user": "jvm_sysprop", "strict.db.password": "jvm_sysprop"}:
        e.append("static vias: %s" % d.get("overrides"))
    if d.get("generation") != "unsupported" or not any(r.startswith("override_unverified:") for r in d.get("generation_reasons") or []):
        e.append("generation: %s %s" % (d.get("generation"), d.get("generation_reasons")))
    if d.get("probe") != {"required": True, "verified": False}:
        e.append("probe: %s" % d.get("probe"))
    return e


def _chk_p_fixed(output, fixture):           # REQ-510a(고정 키 → bbtg.tid 를 실을 수 없음)
    d = _extract_json(output) or {}
    ok = d.get("generation") == "unsupported" and any(r.startswith("trigger_unavailable:") for r in d.get("generation_reasons") or [])
    return [] if ok else ["fixedMain: %s %s" % (d.get("generation"), d.get("generation_reasons"))]


def _chk_p_env(output, fixture):             # REQ-526a·b·d
    d = _extract_json(output) or {}
    rt = d.get("runtime") or {}
    compose = (d.get("recipes") or {}).get("compose_batch_plain") or ""
    docker = (d.get("recipes") or {}).get("dockerfile_batch_plain") or ""
    e = []
    if (rt.get("runtime"), rt.get("adapter"), rt.get("strategy"), (rt.get("checks") or {}).get("resolved")) != ("spring", "spring6", "copy_dependencies", False):
        e.append("runtime: %s" % rt)
    if rt.get("container_db") != {"url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "user": "plain_user", "password": "plain_pass"}:
        e.append("container_db: %s" % rt.get("container_db"))
    need = ['entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]', "    networks: [bbtg-sandbox]\n",
            "  bbtg-sandbox: { internal: true }", "JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}", "profiles: [batch]",
            '"./jacoco-agent:/jacoco"', '"./jacoco-output:/jacoco-output"']
    e += ["compose missing %r" % n for n in need if n not in compose]
    if compose.count("    networks: [default, bbtg-sandbox]\n") != 2:
        e.append("db/wiremock must join default + bbtg-sandbox")
    if any(t in compose for t in ("BOOT-INF", "-jar", "PropertiesLauncher")):
        e.append("Boot loader literal in non-Boot compose")
    if docker != "FROM eclipse-temurin:17-jre\nCOPY target/plain-batch-1.0.0-SNAPSHOT.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n":
        e.append("Dockerfile: %r" % docker)
    return e


def _p_strict_cmd(skills_dir, project_dir, fixture):
    """커밋된 forms-probe.json 을 임시 사본의 test-env 로 복사해 판정한다 (fixture 디렉터리를 오염시키지 않는다)."""
    tmp = Path(tempfile.mkdtemp(prefix="rt-forms-")) / "p"
    shutil.copytree(project_dir, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
    (tmp / ".bbtg/artifacts/test-env").mkdir(parents=True)
    shutil.copy(project_dir / ".bbtg-fixture/forms-probe.json", tmp / ".bbtg/artifacts/test-env/forms-probe.json")
    return _ib(skills_dir, "--path", str(tmp), "--job", "strictExport", "--no-save")


PLAIN_PRE_CASES = [
    {"id": "inspect-batch(forms-plain-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_p_list},
    {"id": "inspect-batch(forms-settle)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "settle"), "check": _chk_p_settle},
    {"id": "inspect-batch(forms-archive)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "archiveJob"), "check": _chk_p_archive},
    {"id": "inspect-batch(forms-legacy)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "legacyExport"), "check": _chk_p_legacy},
    {"id": "inspect-batch(forms-strict-probe)", "cmd": _p_strict_cmd, "check": _chk_p_strict},
    {"id": "inspect-batch(forms-fixed)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "fixedMain"), "check": _chk_p_fixed},
    {"id": "prepare-test-env(forms-plain)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_p_env},
]
FIXTURES["spring-batch-plain"] = {
    "build_system": "maven", "framework": "spring-framework + spring-batch (F2)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.plain", "skills": [], "pre_cases": PLAIN_PRE_CASES, "extra_cases": [],
}
```

- [ ] **Step 7: red 확인** — `python3 tests/run_tests.py --fixture spring-batch-plain` → 7케이스 FAIL(새 필드 없음, `--job settle`은 Boot 경로로 분석됨). `python3 tests/run_tests.py` → `72/79`(기존 72 green 유지).
- [ ] **Step 8: 커밋**

```bash
git add tests/spring-batch-plain tests/run_tests.py
git commit -m "test(forms): spring-batch-plain F2 fixture + shaded profile + 7 harness cases (red)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 3: fixture `tests/springboot-resident` + R-F1 검증 사본 + 하네스 8케이스(red)

**REQ-IDs:** REQ-501a, REQ-502b, REQ-505a, REQ-505b, REQ-513a, REQ-513b, REQ-513d, REQ-513e, REQ-542c, REQ-552a (하네스 케이스 작성 — green은 Task 9·14·15)

**Files:**
- Create: `tests/springboot-resident/pom.xml`, `db/init-schema.sql`, `src/main/resources/application.yml`
- Create: `tests/springboot-resident/src/main/java/com/example/resident/{ResidentApplication.java,loop/HeartbeatRunner.java,loop/OutboxPoller.java,loop/MetricsReporter.java,loop/OutboxRepository.java,partner/PartnerClient.java,schedule/CleanupScheduler.java}`
- Create: `tests/validate-fixtures/resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java`, `tests/validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java`
- Modify: `tests/run_tests.py` (FIXTURES `springboot-resident` + 8케이스)

**Interfaces:**
- Produces: 진입점 이름 `com.example.resident.loop.HeartbeatRunner#run`(Runner, threaded, `heartbeat` INSERT, 주기 키 `app.heartbeat.period-ms`), `…OutboxPoller#start`(`@PostConstruct` + `executor.submit`, `outbox` `status = 'SENT'` UPDATE, 외부 `partner.base-url` POST `/notify`), `…MetricsReporter#onReady`(Ready 리스너, inline, `metrics_snapshot` INSERT), `com.example.resident.schedule.CleanupScheduler#purge`(`@Scheduled(cron = "${app.cleanup.cron}")`, `purge_queue` DELETE). DB `residentdb`/`resident_user`/`resident_pass`. 테이블 이름은 SQL에 쓴 그대로(소문자) `observe.target.table`에 남는다(Linux MySQL은 테이블 이름 대소문자를 구분한다). 하네스 id `inspect-batch(resident-list)`, `inspect-batch(resident-heartbeat)`, `inspect-batch(resident-outbox)`, `inspect-batch(resident-metrics)`, `plan-tests(resident)`, `dependency-map(resident)`, `check-test-code(resident-valid)`, `check-test-code(resident-invalid)`.

- [ ] **Step 1: `pom.xml`·DDL·설정**

```xml
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>3.2.5</version>
    </parent>
    <groupId>com.example</groupId>
    <artifactId>resident-app</artifactId>
    <version>1.0.0-SNAPSHOT</version>
    <packaging>jar</packaging>
    <properties>
        <java.version>17</java.version>
        <mysql.driver.version>8.0.33</mysql.driver.version>
    </properties>
    <dependencies>
        <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-jdbc</artifactId></dependency>
        <dependency><groupId>com.mysql</groupId><artifactId>mysql-connector-j</artifactId><version>${mysql.driver.version}</version></dependency>
        <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-test</artifactId><scope>test</scope></dependency>
    </dependencies>
    <build>
        <plugins>
            <plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin>
        </plugins>
    </build>
</project>
```

`db/init-schema.sql`:

```sql
CREATE TABLE heartbeat (id BIGINT AUTO_INCREMENT PRIMARY KEY, node_name VARCHAR(40) NOT NULL, beat_at DATETIME(3) NOT NULL);
CREATE TABLE outbox (id BIGINT AUTO_INCREMENT PRIMARY KEY, payload VARCHAR(200) NOT NULL, status VARCHAR(10) NOT NULL, sent_at DATETIME(3) NULL);
CREATE TABLE metrics_snapshot (id BIGINT AUTO_INCREMENT PRIMARY KEY, taken_at DATETIME(3) NOT NULL, heap_used BIGINT NOT NULL);
CREATE TABLE purge_queue (id BIGINT AUTO_INCREMENT PRIMARY KEY, created_at DATETIME(3) NOT NULL);
```

`src/main/resources/application.yml`:

```yaml
spring:
  datasource:
    url: jdbc:mysql://localhost:3306/residentdb?connectionTimeZone=UTC
    username: resident_user
    password: resident_pass
app:
  node-name: node-1
  heartbeat:
    period-ms: 120000      # 관측 창(60초)보다 길다 — 재정의 없이는 창 안에 2회가 불가능해 periodShrink 가 실패할 수 있다 (S-I3)
  cleanup:
    cron: "*/5 * * * * *"
partner:
  base-url: https://partner.example.com
```

- [ ] **Step 2: Java 소스**

`ResidentApplication.java`:

```java
package com.example.resident;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
public class ResidentApplication {
    public static void main(String[] args) {
        SpringApplication.run(ResidentApplication.class, args);
    }
}
```

`loop/HeartbeatRunner.java` (Runner → 새 스레드 → 메서드 참조 루프):

```java
package com.example.resident.loop;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class HeartbeatRunner implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    @Value("${app.heartbeat.period-ms:120000}")
    private long periodMs;

    @Value("${app.node-name:node-1}")
    private String nodeName;

    public HeartbeatRunner(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) {
        Thread worker = new Thread(this::beat, "heartbeat");
        worker.start();
    }

    private void beat() {
        while (!Thread.currentThread().isInterrupted()) {
            jdbcTemplate.update("INSERT INTO heartbeat (node_name, beat_at) VALUES (?, NOW(3))", nodeName);
            try {
                Thread.sleep(periodMs);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
```

`loop/OutboxRepository.java`:

```java
package com.example.resident.loop;

import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class OutboxRepository {
    private final JdbcTemplate jdbcTemplate;

    public OutboxRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    public List<Map<String, Object>> pending() {
        return jdbcTemplate.queryForList("SELECT id, payload FROM outbox WHERE status = 'PENDING' ORDER BY id LIMIT 10");
    }

    public void markSent(Object id) {
        jdbcTemplate.update("UPDATE outbox SET status = 'SENT', sent_at = NOW(3) WHERE id = ?", id);
    }
}
```

`partner/PartnerClient.java`:

```java
package com.example.resident.partner;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class PartnerClient {
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

    @Value("${partner.base-url}")
    private String baseUrl;

    public boolean notify(String payload) {
        try {
            HttpResponse<Void> response = http.send(HttpRequest.newBuilder(URI.create(baseUrl + "/notify")).timeout(Duration.ofSeconds(5))
                    .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(payload)).build(),
                    HttpResponse.BodyHandlers.discarding());
            return response.statusCode() / 100 == 2;
        } catch (IOException e) {
            return false;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        }
    }
}
```

`loop/OutboxPoller.java` (`@PostConstruct` → `executor.submit` 람다 루프. 람다 본문에서 1단계 호출로 테이블과 외부 호출이 보인다):

```java
package com.example.resident.loop;

import com.example.resident.partner.PartnerClient;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.springframework.stereotype.Component;

@Component
public class OutboxPoller {
    private final OutboxRepository outboxRepository;
    private final PartnerClient partnerClient;
    private final ExecutorService executor = Executors.newSingleThreadExecutor();

    public OutboxPoller(OutboxRepository outboxRepository, PartnerClient partnerClient) {
        this.outboxRepository = outboxRepository;
        this.partnerClient = partnerClient;
    }

    @PostConstruct
    public void start() {
        executor.submit(() -> {
            while (true) {
                for (Map<String, Object> row : outboxRepository.pending()) {
                    if (partnerClient.notify(String.valueOf(row.get("payload")))) {
                        outboxRepository.markSent(row.get("id"));
                    }
                }
                try {
                    Thread.sleep(2000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        });
    }

    @PreDestroy
    public void stop() {
        executor.shutdownNow();
    }
}
```

`loop/MetricsReporter.java` (Ready 리스너 안에서 메인 스레드가 직접 도는 inline 루프. 첫 INSERT가 실패하면 예외가 `SpringApplication.run`까지 올라가 프로세스가 exit 1로 끝난다 — E2E 음성 하위 실행 2의 근거):

```java
package com.example.resident.loop;

import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class MetricsReporter {
    private final JdbcTemplate jdbcTemplate;

    public MetricsReporter(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void onReady() throws InterruptedException {
        while (true) {
            long used = Runtime.getRuntime().totalMemory() - Runtime.getRuntime().freeMemory();
            jdbcTemplate.update("INSERT INTO metrics_snapshot (taken_at, heap_used) VALUES (NOW(3), ?)", used);
            Thread.sleep(3000);
        }
    }
}
```

`schedule/CleanupScheduler.java`:

```java
package com.example.resident.schedule;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class CleanupScheduler {
    private final JdbcTemplate jdbcTemplate;

    public CleanupScheduler(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Scheduled(cron = "${app.cleanup.cron}")
    public void purge() {
        jdbcTemplate.update("DELETE FROM purge_queue WHERE created_at < NOW() - INTERVAL 1 DAY");
    }
}
```

- [ ] **Step 3: R-F1 검증 사본** — `tests/validate-fixtures/resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java`(Task 17 고정 예제의 `happyPath_run_observed` 한 메서드짜리, 패키지 `com.example.resident.blackbox`):

```java
package com.example.resident.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HeartbeatRunnerRunScheduledBlackBoxTest {
    private static final String ENTRY = "heartbeat-runner-run";
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("heartbeat", null);

    @Test
    void happyPath_run_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM heartbeat");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/heartbeat-runner-run-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "heartbeat 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat WHERE node_name = 'node-1'") >= 1, "효과 행 내용");
            }
            assertEquals(2, schema.db().count("SELECT COUNT(*) FROM purge_queue"), "CleanupScheduler 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM heartbeat"), "기본 스키마 행 수 불변");
    }
}
```

  `tests/validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java` — `startResident` 결과를 try-with-resources 자원이 아닌 지역 변수로 받고 `finally` 밖에서 `stop()`한다(R-F1만 위반 — 나머지는 양성과 같다):

```java
package com.example.resident.blackbox;

import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** R-F1 음성 — 양성(HeartbeatRunnerRunScheduledBlackBoxTest)과 같고 정지만 다르다: startResident 결과를 지역 변수로 받고
 *  stop() 을 finally 밖에서 부른다(예외·타임아웃이면 컨테이너가 남는다). R-F1 만 위반해야 한다 — SB 규칙은 통과(S-I13). */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class BadResidentScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("heartbeat", null);

    @Test
    void happyPath_run_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "heartbeat-runner-run", schema, TARGET, List.of());
            long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
            assertTrue(seen - sut.baseline() >= 1, "heartbeat 증가분");
            assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat WHERE node_name = 'node-1'") >= 1, "효과 행 내용");
            sut.stop();
        }
    }
}
```

- [ ] **Step 4: 빌드 확인** — JDK17 접두로 `mvn -q -B -f tests/springboot-resident/pom.xml -DskipTests package` → exit 0(Boot fat jar). 확인 뒤 `rm -rf tests/springboot-resident/target`.
- [ ] **Step 5: 하네스 8케이스(red)** — `FIXTURES["spring-batch-plain"]` 블록 뒤에:

```python
# ─── 배치 실행 형태 4a: springboot-resident (F6a) — 구현 전 CLI 계약(--resident)으로 먼저 작성(red) ───
_RP = "com.example.resident.loop."
_R_LOOPS = [_RP + "HeartbeatRunner#run", _RP + "MetricsReporter#onReady", _RP + "OutboxPoller#start"]
_R_CLEANUP = "com.example.resident.schedule.CleanupScheduler#purge"


def _chk_r_list(output, fixture):            # REQ-501a, 502b, 505a, 513a·b
    d = _extract_json(output) or {}
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == sorted(_R_LOOPS + [_R_CLEANUP]) else ["entries: %s" % sorted(rows)]
    for name in _R_LOOPS:
        e = rows.get(name) or {}
        if (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle")) != ("boot", "F6a", "resident_loop", "resident"):
            errs.append("%s: %s" % (name, {k: e.get(k) for k in ("runtime", "form", "kind", "lifecycle")}))
    c = rows.get(_R_CLEANUP) or {}
    if (c.get("form"), c.get("lifecycle"), c.get("kind")) != ("F6b", "resident", "scheduled_method"):
        errs.append("cleanup: %s" % {k: c.get(k) for k in ("form", "lifecycle", "kind")})
    index_path = Path(fixture["_project_dir"]) / ".bbtg/artifacts/batch-map/index.json"
    kinds = (json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else d).get("kinds") or {}
    if kinds.get("resident_loop") != 3 or kinds.get("runner") != 0:
        errs.append("kinds: %s" % kinds)
    return errs


def _chk_r_heartbeat(output, fixture):       # REQ-513a·d·e, 542c
    d = _extract_json(output) or {}
    e = []
    if _l_dig(d, "observe", "target") != {"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}:
        e.append("target: %s" % _l_dig(d, "observe", "target"))
    if (_l_dig(d, "observe", "window_s"), _l_dig(d, "observe", "min_effects")) != (60, 1):
        e.append("observe: %s" % d.get("observe"))
    if (_l_dig(d, "loop", "hook"), _l_dig(d, "loop", "threading"), _l_dig(d, "loop", "period", "source", "key")) != ("runner", "threaded", "app.heartbeat.period-ms"):
        e.append("loop: %s" % d.get("loop"))
    if sorted(d.get("cohabitants_uncontrolled") or []) != [_RP + "MetricsReporter#onReady", _RP + "OutboxPoller#start"]:
        e.append("uncontrolled: %s" % d.get("cohabitants_uncontrolled"))
    cleanup = next((c for c in d.get("cohabitants") or [] if c.get("name") == _R_CLEANUP), {})
    if (cleanup.get("controllable"), cleanup.get("disable_args")) != (True, ["--app.cleanup.cron=-"]):
        e.append("cleanup cohabitant: %s" % cleanup)
    if "--app.cleanup.cron=-" not in (_l_dig(d, "trigger", "overrides") or []):
        e.append("trigger.overrides: %s" % _l_dig(d, "trigger", "overrides"))
    if (d.get("file_stem"), d.get("pascal_name"), d.get("generation"), _l_dig(d, "isolation", "mode")) != ("heartbeat-runner-run", "HeartbeatRunnerRun", "supported", "db_per_test"):
        e.append("stem/gen/iso: %s %s %s %s" % (d.get("file_stem"), d.get("pascal_name"), d.get("generation"), _l_dig(d, "isolation", "mode")))
    return e


def _chk_r_outbox(output, fixture):          # REQ-513e, 541a
    d = _extract_json(output) or {}
    e = []
    if _l_dig(d, "observe", "target") != {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}:
        e.append("target: %s" % _l_dig(d, "observe", "target"))
    if _l_dig(d, "effects", "url_properties") != ["partner.base-url"] or _l_dig(d, "external_isolation", "mode") != "url_prefix":
        e.append("effects/external: %s %s" % (d.get("effects"), d.get("external_isolation")))
    if (_l_dig(d, "loop", "hook"), _l_dig(d, "loop", "threading")) != ("post_construct", "threaded"):
        e.append("loop: %s" % d.get("loop"))
    return e


def _chk_r_metrics(output, fixture):         # REQ-513a (Ready inline)
    d = _extract_json(output) or {}
    ok = (_l_dig(d, "loop", "hook"), _l_dig(d, "loop", "threading"), _l_dig(d, "observe", "target", "table"), d.get("generation")) == \
        ("ready", "inline", "metrics_snapshot", "supported")
    return [] if ok else ["metrics: %s %s %s" % (d.get("loop"), d.get("observe"), d.get("generation"))]


def _chk_r_plan(output, fixture):            # REQ-505b (주기 키 → 주기 축소 케이스)
    d = _extract_json(output) or {}
    ids = sorted(tc["id"] for tc in d.get("test_cases", []))
    return [] if ids == ["happyPath_run_observed", "periodShrink_run_twice"] else ["plan ids: %s" % ids]


def _chk_r_depmap(output, fixture):          # REQ-505b
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime) if d.exists() else []
    text = files[-1].read_text(encoding="utf-8") if files else ""
    return [] if "[Resident]" in text and "[Table] HEARTBEAT" in text else ["dependency-map: %s" % text[:300]]


def _chk_r_ctc_valid(output, fixture):       # REQ-552a (valid)
    return [] if '"valid": true' in output else ["resident-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_r_ctc_invalid(output, fixture):     # REQ-552a (invalid)
    return [] if "[R-F1]" in output else ["R-F1 위반 미검출: %s" % output[-400:]]


RESIDENT_PRE_CASES = [
    {"id": "inspect-batch(resident-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_r_list},
    {"id": "inspect-batch(resident-heartbeat)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--resident", _RP + "HeartbeatRunner#run"), "check": _chk_r_heartbeat},
    {"id": "inspect-batch(resident-outbox)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--resident", _RP + "OutboxPoller#start"), "check": _chk_r_outbox},
    {"id": "inspect-batch(resident-metrics)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--resident", _RP + "MetricsReporter#onReady"), "check": _chk_r_metrics},
    {"id": "plan-tests(resident)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_r_plan},
    {"id": "dependency-map(resident)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_r_depmap},
    {"id": "check-test-code(resident-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java"), "--internal-package", "com.example.resident"], "check": _chk_r_ctc_valid},
    {"id": "check-test-code(resident-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java"), "--internal-package", "com.example.resident"], "check": _chk_r_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-resident"] = {
    "build_system": "maven", "framework": "spring-boot (F6a resident loops)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.resident", "skills": [],
    "batch_map": ".bbtg/artifacts/batch-map/heartbeat-runner-run.json", "entry_kind": "scheduled",
    "pre_cases": RESIDENT_PRE_CASES, "extra_cases": [],
}
```

- [ ] **Step 6: red 확인** — `python3 tests/run_tests.py --fixture springboot-resident` → 8케이스 FAIL(`--resident` 미지원). `python3 tests/run_tests.py` → `72/87`.
- [ ] **Step 7: 커밋**

```bash
git add tests/springboot-resident tests/validate-fixtures/resident-valid tests/validate-fixtures/resident-invalid tests/run_tests.py
git commit -m "test(forms): springboot-resident F6a fixture + R-F1 copies + 8 harness cases (red)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 4: fixture `tests/forms-static`(11앱) + R-F2 검증 사본 + 하네스 3케이스(red)

**REQ-IDs:** REQ-501c, REQ-501d, REQ-502c, REQ-503a, REQ-504c, REQ-510d, REQ-513c, REQ-540c, REQ-542b, REQ-552b (하네스·정적 앱 작성 — green은 Task 6·8·9·15)

**Files:**
- Create: `tests/forms-static/<app>/pom.xml` + `src/main/java/com/example/st/*.java` — 앱 11개: `runtime-conflict`, `remote-config`, `overlap-loops`, `runner-inline`, `postconstruct-inline`, `ready-ready-unordered`, `job-operator`, `hardcoded-jdbc`, `fs-config`, `read-only-loop`, `plain-java`
- Create: `tests/validate-fixtures/forms-batch-valid/{LegacyExportBatchBlackBoxTest.java,batch-map.json}`, `tests/validate-fixtures/forms-batch-invalid/{BadOverlayBatchBlackBoxTest.java,batch-map.json}`
- Modify: `tests/run_tests.py` (FIXTURES `forms-static` + 3케이스)

**Interfaces:**
- Produces: 정적 앱별 기대 사유(아래 표 — E2E `STATIC_EXPECT`·하네스 `_STATIC_EXPECT`와 같은 정본). 앱은 빌드하지 않는다(정적 분석 전용 — `pom.xml`은 런타임 분류의 근거로만 쓴다).

| 앱 | 구성(핵심) | 기대 |
|---|---|---|
| `runtime-conflict` | `BootMain`(`@SpringBootApplication` + `SpringApplication.run`) + `XmlMain`(`new ClassPathXmlApplicationContext("ctx.xml")`) + `JobConfig`(`@Bean Job conflictJob`) | 모든 진입점 `runtime_unknown:` |
| `remote-config` | Spring 6 + `RemoteMain`(`getBean(args[0], Job.class)` + 전달) + `RemoteJobConfig`의 `ConfigServicePropertySourceLocator` 빈 | `config_source_dynamic:` |
| `overlap-loops` | Boot + `LedgerRunnerA`·`LedgerRunnerB`(threaded, 둘 다 `INSERT INTO ledger`) | 둘 다 `coexisting_conflict:` |
| `runner-inline` | Boot + `@Order(1) PumpRunner`(inline `while (true)` INSERT `pump_log`) + `TickerListener.onReady`(inline Ready 루프 INSERT `ticker_log`) | `TickerListener#onReady` `trigger_unavailable:` |
| `postconstruct-inline` | Boot + `BootLogger.init`(`@PostConstruct` inline 루프 INSERT `boot_log`) + `TickScheduler.tick`(`@Scheduled(fixedDelayString = "${app.delay}")`) | 모든 진입점 `trigger_unavailable:` |
| `ready-ready-unordered` | Boot + `AlphaListener.onReady`·`BetaListener.onReady`(둘 다 inline, `@Order` 없음) | 둘 다 `trigger_unavailable:` |
| `job-operator` | Spring 6 + `OpMain`(`ctx.getBean(JobOperator.class).start("opJob", "k=v")`) + `OpJobConfig` | `form_unknown:` |
| `hardcoded-jdbc` | Spring 6 + `HardMain`(전달) + `HardJobConfig`(`setJdbcUrl("jdbc:mysql://prod-db:3306/app")`) | `jdbc_url_hardcoded:` |
| `fs-config` | Spring 6 + `FsMain`(`new FileInputStream("/etc/app/db.properties")` → `load`) + `FsJobConfig`(`@Value("${fs.db.url}")`) | `config_source_dynamic:` |
| `read-only-loop` | Boot + `WatchRunner`(threaded 루프, `SELECT COUNT(*) FROM watch_target`만) | `trigger_unavailable:`("no observable effect") |
| `plain-java` | Spring 의존성 없음 + `Tool.main` | `runtime=plain`, `--list` exit 2 |

- [ ] **Step 1: `pom.xml`** — Boot 앱(`overlap-loops`, `runner-inline`, `postconstruct-inline`, `ready-ready-unordered`, `read-only-loop`) 공통(artifactId만 `st-<앱>`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>
    <groupId>com.example</groupId><artifactId>st-overlap-loops</artifactId><version>1.0.0</version>
    <dependencies>
        <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-jdbc</artifactId></dependency>
    </dependencies>
    <build><plugins><plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>
</project>
```

  Spring 6 앱(`remote-config`, `job-operator`, `hardcoded-jdbc`, `fs-config`) 공통(artifactId만 `st-<앱>`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example</groupId><artifactId>st-job-operator</artifactId><version>1.0.0</version>
    <properties><spring.version>6.1.14</spring.version></properties>
    <dependencies>
        <dependency><groupId>org.springframework</groupId><artifactId>spring-context</artifactId><version>${spring.version}</version></dependency>
        <dependency><groupId>org.springframework.batch</groupId><artifactId>spring-batch-core</artifactId><version>5.1.1</version></dependency>
    </dependencies>
</project>
```

  `runtime-conflict/pom.xml`은 Boot parent + `spring-boot-starter-batch` 의존성. `plain-java/pom.xml`은 의존성 없는 `<project>`(groupId `com.example`, artifactId `st-plain-java`).

- [ ] **Step 2: Boot 앱 소스** — 각 Boot 앱은 `src/main/java/com/example/st/App.java`를 둔다:

```java
package com.example.st;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class App {
    public static void main(String[] args) {
        SpringApplication.run(App.class, args);
    }
}
```

`overlap-loops/…/LedgerRunnerA.java`(`LedgerRunnerB.java`는 클래스 이름·스레드 이름 `ledger-b`·리터럴 `'B'`만 다르다):

```java
package com.example.st;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class LedgerRunnerA implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    public LedgerRunnerA(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) {
        new Thread(this::loop, "ledger-a").start();
    }

    private void loop() {
        while (true) {
            jdbcTemplate.update("INSERT INTO ledger (source, at) VALUES ('A', NOW(3))");
            try {
                Thread.sleep(1000);
            } catch (InterruptedException e) {
                return;
            }
        }
    }
}
```

`runner-inline/…/PumpRunner.java`:

```java
package com.example.st;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@Order(1)
public class PumpRunner implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    public PumpRunner(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) throws InterruptedException {
        while (true) {
            jdbcTemplate.update("INSERT INTO pump_log (at) VALUES (NOW(3))");
            Thread.sleep(1000);
        }
    }
}
```

`runner-inline/…/TickerListener.java`(`ready-ready-unordered`의 `AlphaListener`·`BetaListener`는 같은 모양에 클래스 이름과 테이블 `alpha_log`·`beta_log`만 다르다):

```java
package com.example.st;

import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class TickerListener {
    private final JdbcTemplate jdbcTemplate;

    public TickerListener(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void onReady() throws InterruptedException {
        while (true) {
            jdbcTemplate.update("INSERT INTO ticker_log (at) VALUES (NOW(3))");
            Thread.sleep(1000);
        }
    }
}
```

`postconstruct-inline/…/BootLogger.java`:

```java
package com.example.st;

import jakarta.annotation.PostConstruct;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class BootLogger {
    private final JdbcTemplate jdbcTemplate;

    public BootLogger(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void init() throws InterruptedException {
        while (true) {
            jdbcTemplate.update("INSERT INTO boot_log (at) VALUES (NOW(3))");
            Thread.sleep(1000);
        }
    }
}
```

`postconstruct-inline/…/TickScheduler.java`:

```java
package com.example.st;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
@EnableScheduling
public class TickScheduler {
    private final JdbcTemplate jdbcTemplate;

    public TickScheduler(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Scheduled(fixedDelayString = "${app.delay}")
    public void tick() {
        jdbcTemplate.update("INSERT INTO tick_log (at) VALUES (NOW(3))");
    }
}
```

`read-only-loop/…/WatchRunner.java`:

```java
package com.example.st;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class WatchRunner implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    public WatchRunner(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) {
        new Thread(this::watch, "watch").start();
    }

    private void watch() {
        while (!Thread.currentThread().isInterrupted()) {
            jdbcTemplate.queryForObject("SELECT COUNT(*) FROM watch_target", Long.class);
            try {
                Thread.sleep(1000);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
```

- [ ] **Step 3: Spring 6·충돌·plain 앱 소스**

`runtime-conflict/…/BootMain.java`:

```java
package com.example.st;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class BootMain {
    public static void main(String[] args) {
        SpringApplication.run(BootMain.class, args);
    }
}
```

`runtime-conflict/…/XmlMain.java`:

```java
package com.example.st;

import org.springframework.context.support.ClassPathXmlApplicationContext;

public class XmlMain {
    public static void main(String[] args) {
        try (ClassPathXmlApplicationContext ctx = new ClassPathXmlApplicationContext("ctx.xml")) {
            System.out.println(ctx.getBeanDefinitionCount());
        }
    }
}
```

`runtime-conflict/…/JobConfig.java`(`job-operator`의 `OpJobConfig`은 같은 모양에 `@EnableBatchProcessing`과 Job 이름 `opJob`, `remote-config`·`fs-config`·`hardcoded-jdbc`의 Job 설정은 아래 각 파일):

```java
package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class JobConfig {
    @Bean(name = "conflictJob")
    public Job conflictJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("conflictJob", jobRepository).start(step).build();
    }
}
```

`job-operator/…/OpMain.java`:

```java
package com.example.st;

import org.springframework.batch.core.launch.JobOperator;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class OpMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(OpJobConfig.class)) {
            ctx.getBean(JobOperator.class).start("opJob", "k=v");
        }
    }
}
```

`hardcoded-jdbc/…/HardJobConfig.java`:

```java
package com.example.st;

import com.zaxxer.hikari.HikariDataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableBatchProcessing
public class HardJobConfig {
    @Bean
    public HikariDataSource dataSource() {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl("jdbc:mysql://prod-db:3306/app");
        dataSource.setUsername("app");
        return dataSource;
    }

    @Bean(name = "hardJob")
    public Job hardJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("hardJob", jobRepository).start(step).build();
    }
}
```

`hardcoded-jdbc/…/HardMain.java`(`remote-config/…/RemoteMain.java`는 컨텍스트 클래스만 `RemoteJobConfig.class`로 바꾼 같은 파일):

```java
package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class HardMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(HardJobConfig.class)) {
            Job job = ctx.getBean(args[0], Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (int i = 1; i < args.length; i++) {
                int eq = args[i].indexOf('=');
                if (eq > 0) {
                    params.addString(args[i].substring(0, eq), args[i].substring(eq + 1));
                }
            }
            ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
        }
    }
}
```

`remote-config/…/RemoteJobConfig.java`:

```java
package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.cloud.config.client.ConfigClientProperties;
import org.springframework.cloud.config.client.ConfigServicePropertySourceLocator;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableBatchProcessing
public class RemoteJobConfig {
    @Bean
    public ConfigServicePropertySourceLocator remoteConfig(ConfigClientProperties properties) {
        return new ConfigServicePropertySourceLocator(properties);
    }

    @Bean(name = "remoteJob")
    public Job remoteJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("remoteJob", jobRepository).start(step).build();
    }
}
```

`fs-config/…/FsMain.java`:

```java
package com.example.st;

import java.io.FileInputStream;
import java.io.InputStream;
import java.util.Properties;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.PropertiesPropertySource;

public class FsMain {
    public static void main(String[] args) throws Exception {
        Properties props = new Properties();
        try (InputStream in = new FileInputStream("/etc/app/db.properties")) {
            props.load(in);
        }
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext()) {
            ctx.getEnvironment().getPropertySources().addFirst(new PropertiesPropertySource("fs", props));
            ctx.register(FsJobConfig.class);
            ctx.refresh();
            JobParametersBuilder params = new JobParametersBuilder();
            for (String arg : args) {
                int eq = arg.indexOf('=');
                if (eq > 0) {
                    params.addString(arg.substring(0, eq), arg.substring(eq + 1));
                }
            }
            ctx.getBean(JobLauncher.class).run(ctx.getBean("fsJob", Job.class), params.toJobParameters());
        }
    }
}
```

`fs-config/…/FsJobConfig.java`:

```java
package com.example.st;

import com.zaxxer.hikari.HikariDataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableBatchProcessing
public class FsJobConfig {
    @Bean
    public HikariDataSource dataSource(@Value("${fs.db.url}") String url) {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl(url);
        return dataSource;
    }

    @Bean(name = "fsJob")
    public Job fsJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("fsJob", jobRepository).start(step).build();
    }
}
```

`plain-java/…/Tool.java`:

```java
package com.example.st;

public class Tool {
    public static void main(String[] args) {
        System.out.println("tool");
    }
}
```

- [ ] **Step 4: R-F2 검증 사본** — `tests/validate-fixtures/forms-batch-valid/batch-map.json`(BB4 락 판정 입력. `forms-batch-invalid/batch-map.json`도 같은 내용):

```json
{"kind": "batch_job", "name": "legacyExport", "runtime": "spring", "form": "F2", "lifecycle": "terminating",
 "file_stem": "legacyExport", "pascal_name": "LegacyExport",
 "launch": {"property": null, "identity_param": {"name": "bbtg.tid", "injected": true, "java_type": "String"},
            "runtime_main": {"main": "com.example.plain.LegacyMain", "style": "annotation_context", "args_format": "k=v...", "job_arg": "legacyExport"}},
 "overrides": [{"key": "legacy.db.url", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}, "via": "overlay_file", "role": "db_url"}],
 "parallel_safety": {"verdict": "unknown", "partition_keys": [], "tables": [{"name": "LEGACY_EXPORT", "access": "read_write"}, {"name": "LEGACY_SOURCE", "access": "read_write"}], "reasons": [], "override": null},
 "external_isolation": {"mode": "none", "url_properties": [], "source": null},
 "exit_code": {"generator": "System.exit", "mapping": {"COMPLETED": 0, "otherwise": 1}}, "steps": [], "input_axes": [], "warnings": []}
```

  `forms-batch-valid/LegacyExportBatchBlackBoxTest.java`(패키지 `com.example.plain.blackbox`):

```java
package com.example.plain.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import java.nio.file.Files;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:LEGACY_EXPORT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:LEGACY_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class LegacyExportBatchBlackBoxTest {
    @Test
    void happyPath_legacyExport_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/legacy-export-setup.sql"), Map.of("BATCH_KEY", batchKey));
        try {
            BatchLauncher.writeOverlay(tid, "legacy-db.properties");
            BatchLauncher.Result r = BatchLauncher.launch(tid, List.of("com.example.plain.LegacyMain", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = BatchMeta.findExecutionByParam("legacyExport", "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM legacy_export WHERE batch_key = ?", batchKey));
        } finally {
            BatchLauncher.removeOverlay(tid);
            Db.execute(Db.resource("sql/legacy-export-teardown.sql"), Map.of("BATCH_KEY", batchKey));
        }
        assertFalse(Files.exists(BatchLauncher.overlayDir(tid)), "overlay 디렉터리 삭제");
    }
}
```

  `forms-batch-invalid/BadOverlayBatchBlackBoxTest.java` — `removeOverlay` 호출이 없다(R-F2 위반):

```java
package com.example.plain.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Tag("blackbox")
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:LEGACY_EXPORT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:LEGACY_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class BadOverlayBatchBlackBoxTest {
    @Test
    void happyPath_legacyExport_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        BatchLauncher.writeOverlay(tid, "legacy-db.properties");
        BatchLauncher.Result r = BatchLauncher.launch(tid, List.of("com.example.plain.LegacyMain", "bbtg.tid=" + tid), Duration.ofMinutes(3));
        assertEquals("COMPLETED", BatchMeta.findExecutionByParam("legacyExport", "bbtg.tid", tid).status());
        assertEquals(0, r.exitCode());
    }
}
```

- [ ] **Step 5: 하네스 3케이스(red)** — `FIXTURES["springboot-resident"]` 블록 뒤에:

```python
# ─── 배치 실행 형태 4a: forms-static (정적 음성 앱 10 + plain-java) + R-F2 ───
_STATIC_EXPECT = {
    "runtime-conflict": ("*", "runtime_unknown:"), "remote-config": ("*", "config_source_dynamic:"),
    "overlap-loops": ("*", "coexisting_conflict:"), "runner-inline": ("com.example.st.TickerListener#onReady", "trigger_unavailable:"),
    "postconstruct-inline": ("*", "trigger_unavailable:"), "ready-ready-unordered": ("*", "trigger_unavailable:"),
    "job-operator": ("*", "form_unknown:"), "hardcoded-jdbc": ("*", "jdbc_url_hardcoded:"),
    "fs-config": ("*", "config_source_dynamic:"), "read-only-loop": ("*", "trigger_unavailable:"),
}


def _static_cmd(skills_dir, project_dir, fixture):
    """앱마다 `--list --no-save` 를 차례로 실행 — 구분선 `@@APP <name> rc=<rc>` 앞이 그 앱의 출력이다."""
    parts = []
    for app in sorted(_STATIC_EXPECT) + ["plain-java"]:
        argv = _ib(skills_dir, "--path", str(project_dir / app), "--list", "--no-save")
        parts.append("%s 2>&1; echo \"@@APP %s rc=$?\"" % (" ".join(shlex.quote(a) for a in argv), app))
    return ["bash", "-c", "; ".join(parts)]


def _chk_static(output, fixture):            # REQ-501c·d, 502c, 503a, 504c, 510d, 540c, 542b
    errs, seg, start = [], {}, 0
    for m in re.finditer(r"@@APP (\S+) rc=(\d+)", output):
        seg[m.group(1)] = (int(m.group(2)), output[start:m.start()])
        start = m.end()
    for app, (target, prefix) in _STATIC_EXPECT.items():
        rc, text = seg.get(app, (None, ""))
        rows = (_extract_json(text) or {}).get("entry_points", [])
        pick = rows if target == "*" else [r for r in rows if r.get("name") == target]
        if rc != 0 or not pick or any(r.get("generation") != "unsupported"
                                     or not any(x.startswith(prefix) for x in r.get("generation_reasons") or []) for r in pick):
            errs.append("%s rc=%s: %s" % (app, rc, [(r.get("name"), r.get("generation_reasons")) for r in rows]))
    rc, text = seg.get("plain-java", (None, ""))
    if rc != 2 or "runtime=plain" not in text:
        errs.append("plain-java rc=%s: %s" % (rc, text[-200:]))
    return errs


def _chk_fb_valid(output, fixture):          # REQ-552b (valid)
    return [] if '"valid": true' in output else ["forms-batch-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_fb_invalid(output, fixture):        # REQ-552b (invalid)
    return [] if "[R-F2]" in output else ["R-F2 위반 미검출: %s" % output[-400:]]


_FBV, _FBI = TESTS / "validate-fixtures/forms-batch-valid", TESTS / "validate-fixtures/forms-batch-invalid"
STATIC_PRE_CASES = [
    {"id": "inspect-batch(forms-static)", "cmd": _static_cmd, "check": _chk_static},
    {"id": "check-test-code(forms-batch-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "batch", "--batch-map", str(_FBV / "batch-map.json"), "--java-file", str(_FBV / "LegacyExportBatchBlackBoxTest.java"), "--internal-package", "com.example.plain"], "check": _chk_fb_valid},
    {"id": "check-test-code(forms-batch-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "batch", "--batch-map", str(_FBI / "batch-map.json"), "--java-file", str(_FBI / "BadOverlayBatchBlackBoxTest.java"), "--internal-package", "com.example.plain"], "check": _chk_fb_invalid, "expect_exit_nonzero": True},
]
FIXTURES["forms-static"] = {
    "build_system": "maven", "framework": "static negative apps (4a)", "orm": "-", "src_root": "-",
    "skills": [], "pre_cases": STATIC_PRE_CASES, "extra_cases": [],
}
```

- [ ] **Step 6: red 확인** — `python3 tests/run_tests.py --fixture forms-static` → `inspect-batch(forms-static)`·`check-test-code(forms-batch-invalid)` FAIL. `check-test-code(forms-batch-valid)`는 기존 BB 규칙만으로 이미 통과할 수 있다(정상 — R-F2 음성이 red다). `python3 tests/run_tests.py` → 총 90케이스, 기존 72 green 유지.
- [ ] **Step 7: 커밋**

```bash
git add tests/forms-static tests/validate-fixtures/forms-batch-valid tests/validate-fixtures/forms-batch-invalid tests/run_tests.py
git commit -m "test(forms): forms-static negative apps + R-F2 copies + 3 harness cases (red)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 5: 런타임 어댑터 `skills/common_lib/runtime_adapters/` + `package_command`·`find_app_jar` — opus

**REQ-IDs:** REQ-501a, REQ-501b, REQ-501c, REQ-501d, REQ-526a, REQ-526b, REQ-526c, REQ-521b, REQ-581a, REQ-581b

**Files:**
- Create: `skills/common_lib/runtime_adapters/__init__.py`, `base.py`, `boot.py`, `spring.py`, `plain.py`, `registry.py`, `lint.py`, `skills/common_lib/forms.py`(레지스트리 골격 — 사유·`annotate`는 Task 6)
- Modify: `skills/common_lib/coverage_tools.py`의 `package_command`(약 891행 — 시그니처를 `package_command(build, runtime="boot")`로), `skills/common_lib/startup_probe.py`의 `find_app_jar`(약 66행 — `original-*.jar` 제외)
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Consumes: `common_lib.dbjob_adapters.base.mask_java(src, strings=True)`(주석·문자열 마스킹 — 여기서는 `strings=False`로 주석만 지운다), `common_lib.dbjob_adapters.lint._mask(text, suffix)`(.py 주석·.java 주석·.md `text` 펜스 마스킹).
- Produces:
  - `base`: `Evidence(score:int, reasons:tuple)`, `MainInfo(main, style, args_format, job_arg=None, xml=None)` + `.to_json()`, `AmbiguousMain(candidates)`, `ClasspathError`, `Classpath(strategy, jar, lib_dir, runtime_path, checks)` + `.to_json()`, `JavaMain(fqn, path, body)`, `Project(root, build_text, classes, files, xml, mains)` + `.resolve(simple, context_fqn) -> str|None`, `match_brace(text, open_idx) -> int`, `scan_project(root) -> Project`, `base_package(project) -> str`, `default_runner(cmd, cwd, timeout) -> (rc, out)`, `jar_checks(project, jar, runner, jdeps) -> dict`, `runnable(checks) -> bool`, `resolve_nonboot_classpath(project, jar, resolve=True, force=None, runner=default_runner, jdeps="auto") -> Classpath`, `RuntimeAdapter`(ABC), `NonBootAdapter`.
  - `boot.Boot3Adapter`(id `boot3`), `spring.Spring6Adapter`(id `spring6`) + `spring.import_closure(project, fqn) -> set`, `spring.context_closure(project, main) -> set`, `spring.xml_job_ids(project) -> dict`, `plain.PlainJava17Adapter`(id `plain_java17`).
  - `registry`: `ADAPTERS`(클래스 목록), `register(cls)`, `unregister(id)`, `by_id(id)`, `by_runtime(runtime)`, `classify(project) -> {"runtime", "adapter", "score", "reasons", "candidates", "reason"}`. 점수는 근거 가중치의 **최댓값**이다(합이 아니다 — 서로 다른 런타임 `main`이 함께 있으면 둘 다 10이 되어 동점, spec §4.2).
  - `lint`: `RUNTIME_TARGETS`, `FORMS_TARGETS`, `missing_targets(repo) -> list`, `scan_runtime(repo) -> [(rel, line, token)]`, `scan_forms(repo) -> [(rel, line, token)]`, `forms_tokens() -> list`.
  - `coverage_tools.package_command(build, runtime="boot")`(기본값이면 기존과 같은 결과).

- [ ] **Step 1: 공통 헬퍼 + 실패하는 selftest** — "공통 selftest 헬퍼"의 `common_lib` 블록(`_FX_PLAIN`, `_FX_RES`, `_FX_STATIC`, `_tmp_app`)을 추가하고, 이어서:

```python
# ─── 4a 런타임 어댑터 (REQ-501, REQ-526, REQ-581) ───
import time as _time  # noqa: E402
import zipfile as _zip  # noqa: E402
from common_lib.runtime_adapters import registry as _rreg, lint as _rlint  # noqa: E402
from common_lib.runtime_adapters.base import (scan_project as _scan, resolve_nonboot_classpath as _resolve_cp, AmbiguousMain as _Amb,  # noqa: E402
                                               ClasspathError as _CpErr, RuntimeAdapter as _RA, Evidence as _Ev, Classpath as _Cp)
from common_lib.startup_probe import find_app_jar as _find_jar  # noqa: E402
from common_lib.coverage_tools import package_command as _pkg_cmd  # noqa: E402


def _rt(path):
    return _rreg.classify(_scan(path))


check("REQ-501a: springboot-batch → boot (boot3)", (_rt(_REPO / "tests/springboot-batch")["runtime"], _rt(_REPO / "tests/springboot-batch")["adapter"]), ("boot", "boot3"))
check("REQ-501a: springboot-resident → boot", _rt(_FX_RES)["runtime"], "boot")
check("REQ-501b: spring-batch-plain → spring (spring6)", (_rt(_FX_PLAIN)["runtime"], _rt(_FX_PLAIN)["adapter"]), ("spring", "spring6"))
check("REQ-501c: plain-java → plain", _rt(_FX_STATIC / "plain-java")["runtime"], "plain")
_conf = _rt(_FX_STATIC / "runtime-conflict")
check("REQ-501d: 서로 다른 런타임의 main 동점 → runtime_unknown:", (_conf["runtime"], (_conf["reason"] or "").startswith("runtime_unknown:"),
      sorted(c["adapter"] for c in _conf["candidates"])), (None, True, ["boot3", "spring6"]))
_bootdep = _tmp_app({
    "pom.xml": "<project><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>"
               "<build><plugins><plugin><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>",
    "src/main/java/a/M.java": "package a;\nimport org.springframework.context.support.ClassPathXmlApplicationContext;\n"
                              "public class M { public static void main(String[] args) { new ClassPathXmlApplicationContext(\"x.xml\"); } }\n"})
check("REQ-501d: Boot 의존성이 있어도 main 이 ClassPathXmlApplicationContext → spring + 근거 기록",
      (_rt(_bootdep)["runtime"], any("ClassPathXmlApplicationContext" in r for r in _rt(_bootdep)["reasons"])), ("spring", True))
_m_src = ("package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
          "public class %s { public static void main(String[] args) { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(Cfg.class); "
          "ctx.getBean(args[0], Job.class); } }\n")
_amb = _tmp_app({"src/main/java/a/Cfg.java": "package a;\n@Configuration\npublic class Cfg { @Bean(name = \"j\") public Job j(JobRepository r) { return new JobBuilder(\"j\", r).build(); } }\n",
                 "src/main/java/a/M1.java": _m_src % "M1", "src/main/java/a/M2.java": _m_src % "M2"})
_sp6 = _rreg.by_id("spring6")()
try:
    _sp6.entry_main(_scan(_amb), {"name": "j", "job_arg": "j", "config_class": "a.Cfg"})
    _amb_r = None
except _Amb as _exc:
    _amb_r = _exc.candidates
check("REQ-501d: 한 Job 을 실행하는 main 2개 → AmbiguousMain(후보)", _amb_r, ["a.M1", "a.M2"])
check("REQ-510a: entry_main — JavaConfig getBean(args[0])", _sp6.entry_main(_scan(_FX_PLAIN), {"name": "settle", "job_arg": "settle", "config_class": "com.example.plain.config.SettleJobConfig"}).to_json(),
      {"main": "com.example.plain.SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"})
check("REQ-510a: entry_main — 리터럴 getBean", _sp6.entry_main(_scan(_FX_PLAIN), {"name": "legacyExport", "job_arg": "legacyExport", "config_class": "com.example.plain.config.LegacyJobConfig"}).to_json(),
      {"main": "com.example.plain.LegacyMain", "style": "annotation_context", "args_format": "k=v...", "job_arg": "legacyExport"})
check("REQ-510b: entry_main — XML → CommandLineJobRunner", _sp6.entry_main(_scan(_FX_PLAIN), {"name": "archiveJob", "job_arg": "archiveJob", "xml": "jobs/archive-job.xml"}).to_json(),
      {"main": "org.springframework.batch.core.launch.support.CommandLineJobRunner", "style": "command_line_job_runner", "args_format": "<xml> <jobId> k=v...",
       "job_arg": "archiveJob", "xml": "jobs/archive-job.xml"})
check("REQ-510b: job_launch_args(XML)", _sp6.job_launch_args({"launch": {"runtime_main": {"main": "C", "style": "command_line_job_runner", "args_format": "<xml> <jobId> k=v...", "job_arg": "archiveJob", "xml": "jobs/a.xml"}}}),
      ["C", "jobs/a.xml", "archiveJob"])
check("REQ-510a: job_launch_args(args[0]·리터럴)", ([_sp6.job_launch_args({"launch": {"runtime_main": {"main": "S", "style": "annotation_context", "args_format": f, "job_arg": "settle"}}})
                                                 for f in ("<jobName> k=v...", "k=v...")]), [["S", "settle"], ["S"]])


class _FakeRt(_RA):
    id, runtime = "fake_rt", "fake"

    def matches(self, project):
        return _Ev(99, ("marker",)) if (project.root / "FAKE_RUNTIME").exists() else None

    def package_command(self, build):
        return ["true"]

    def classpath_strategy(self, project, jar, **kw):
        return _Cp("fake", None, None, "/x", {})

    def compose_entrypoint(self, cp):
        return ["fake"]

    def override_via(self, source):
        return "fake_via"

    def startup_signal(self):
        return "none"


_fk = _tmp_app({"FAKE_RUNTIME": "", "src/main/java/a/M.java": "package a;\npublic class M { public static void main(String[] a) {} }\n"})
_rreg.register(_FakeRt)
try:
    _fk_r = _rt(_fk)
finally:
    _rreg.unregister("fake_rt")
check("REQ-581b: 가짜 런타임 어댑터 등록만으로 선택 (판정 코드 수정 없음)", (_fk_r["runtime"], _fk_r["adapter"], _rreg.by_id("fake_rt")), ("fake", "fake_rt", None))
for _cls in _rreg.ADAPTERS:
    _a = _cls()
    check("REQ-581b: 계약 %s" % _a.id, (bool(_a.id), _a.runtime in ("boot", "spring", "plain"), isinstance(_a.package_command("maven"), list),
                                     _a.startup_signal() in ("started_log", "none")), (True, True, True, True))
check("REQ-526a: 비 Boot 엔트리포인트 = java -cp /bbtg-overlay:<classpath> (main 없음)",
      _sp6.compose_entrypoint(_Cp("copy_dependencies", None, "target/bbtg-lib", "/app/app.jar:/app/lib/*")), ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"])
check("REQ-526c: Boot 엔트리포인트 불변", _rreg.by_id("boot3")().compose_entrypoint(None), ["java", "-jar", "/app/app.jar"])
check("REQ-521b: Boot via = cli_arg, 비 Boot via 표", (_rreg.by_id("boot3")().override_via({"kind": "boot_property"}),
      [_sp6.override_via({"kind": k}) for k in ("property_source", "placeholder", "sysprop", "classpath_file", "fs_file")]),
      ("cli_arg", ["jvm_sysprop", "jvm_sysprop", "jvm_sysprop", "overlay_file", None]))


def _jar(path, main=None, handlers=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _zip.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n" + ("Main-Class: %s\n" % main if main else ""))
        if handlers:
            z.writestr("META-INF/spring.handlers", handlers)
            z.writestr("META-INF/spring.schemas", handlers.replace("=", "/spring-batch.xsd="))
    return path


_cp_calls = []


def _cp_runner(rc_jdeps=0, out_jdeps="", rc_mvn=0):
    def run(cmd, cwd, timeout=900):
        _cp_calls.append(list(cmd))
        if str(cmd[0]).endswith("jdeps"):
            return rc_jdeps, out_jdeps
        return rc_mvn, ("[ERROR] BUILD FAILURE\n" if rc_mvn else "")
    return run


_plainp = _scan(_FX_PLAIN)
_HANDLERS = "http\\://www.springframework.org/schema/batch=org.example.Handler\n"
_j1 = _jar(Path(_tf.mkdtemp()) / "target" / "plain-batch-1.0.0-SNAPSHOT.jar")
_c1 = _resolve_cp(_plainp, _j1, runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: Main-Class 없는 일반 jar → copy_dependencies + mvn dependency:copy-dependencies",
      (_c1.strategy, _c1.runtime_path, _c1.lib_dir, _cp_calls[-1]),
      ("copy_dependencies", "/app/app.jar:/app/lib/*", "target/bbtg-lib", ["mvn", "-q", "dependency:copy-dependencies", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"]))
_j2 = _jar(Path(_tf.mkdtemp()) / "target" / "plain-batch-1.0.0-SNAPSHOT.jar", "com.example.plain.SettleMain", _HANDLERS)
_c2 = _resolve_cp(_plainp, _j2, runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: shade + Main-Class + batch 네임스페이스 + jdeps ok → runnable_jar", (_c2.strategy, _c2.runtime_path, _c2.checks["jdeps"]), ("runnable_jar", "/app/app.jar", "ok"))
check("REQ-526a: jdeps 는 앱 패키지만 검사(-include) — Spring 선택 의존성의 not found 를 피한다",
      next(c for c in _cp_calls if c[0] == "jdeps")[:6], ["jdeps", "--multi-release", "17", "-summary", "-include", "com\\.example\\.plain\\..*"])
_j3 = _jar(Path(_tf.mkdtemp()) / "target" / "plain-batch-1.0.0-SNAPSHOT.jar", "com.example.plain.SettleMain", "http\\://www.springframework.org/schema/context=x\n")
check("REQ-526a: XML Job 이 있는데 jar 에 batch 네임스페이스 없음 → 폴백", (lambda c: (c.strategy, c.checks["xml_namespaces"]))(_resolve_cp(_plainp, _j3, runner=_cp_runner(), jdeps="jdeps")),
      ("copy_dependencies", False))
check("REQ-526a: jdeps 출력에 not found → 폴백", _resolve_cp(_plainp, _j2, runner=_cp_runner(out_jdeps="plain.jar -> not found"), jdeps="jdeps").strategy, "copy_dependencies")
check("REQ-526a: jdeps 없음(JRE) → 폴백", _resolve_cp(_plainp, _j2, runner=_cp_runner(), jdeps=None).checks["jdeps"], "unavailable")
_j4 = _jar(Path(_tf.mkdtemp()) / "target" / "original-plain-batch-1.0.0-SNAPSHOT.jar", "com.example.plain.SettleMain", _HANDLERS)
check("REQ-526a: original-*.jar 는 실행 jar 가 아니다", _resolve_cp(_plainp, _j4, runner=_cp_runner(), jdeps="jdeps").strategy, "copy_dependencies")
try:
    _resolve_cp(_plainp, _j1, runner=_cp_runner(rc_mvn=1), jdeps="jdeps")
    _cp_err = None
except _CpErr as _exc:
    _cp_err = str(_exc)
check("REQ-526a: copy-dependencies 실패 → ClasspathError(출력 꼬리)", _cp_err, "[ERROR] BUILD FAILURE")
check("REQ-526a: 프로브 폴백 강제 → runtime_fallback", _resolve_cp(_plainp, _j2, runner=_cp_runner(), jdeps="jdeps", force="copy_dependencies").checks.get("runtime_fallback"), True)
_st = _resolve_cp(_plainp, None, resolve=False)
check("REQ-526a: 빌드 전 정적 예측 = copy_dependencies, resolved=false", (_st.strategy, _st.checks["resolved"], _st.checks["packager"]), ("copy_dependencies", False, "shade"))
_aj = Path(_tf.mkdtemp())
_jar(_aj / "target" / "x-1.0.jar")
_time.sleep(0.05)
_jar(_aj / "target" / "original-x-1.0.jar")
check("REQ-526a: find_app_jar 는 더 최근이어도 original-*.jar 를 고르지 않는다", _find_jar(_aj).name, "x-1.0.jar")
check("REQ-526c: package_command 기본(boot) 불변", (_pkg_cmd("maven"), _pkg_cmd("gradle")), (["mvn", "-q", "-DskipTests", "package"], ["./gradlew", "-q", "bootJar"]))
check("REQ-526a: package_command(runtime=spring) = 어댑터 명령", (_pkg_cmd("maven", "spring"), _pkg_cmd("gradle", "spring")), (["mvn", "-q", "-DskipTests", "package"], ["./gradlew", "-q", "jar"]))
_lr = Path(_tf.mkdtemp())
(_lr / "skills/common_lib").mkdir(parents=True)
(_lr / "skills/common_lib/forms.py").write_text("X = 'BOOT-INF/classes'\n# BOOT-INF in comment\nimport jakarta.x\n", encoding="utf-8")
(_lr / "skills/generate-batch-tests").mkdir(parents=True)
(_lr / "skills/generate-batch-tests/SKILL.md").write_text("BOOT-INF outside\n<!-- forms:begin -->\nuse PropertiesLauncher\n```text\nBOOT-INF example\n```\n<!-- forms:end -->\n", encoding="utf-8")
check("REQ-581a: 런타임 lint — 코드의 Boot 리터럴·jakarta. 접두 검출, 주석·표식 밖·text 펜스는 무시",
      sorted((h[0].rsplit("/", 1)[-1], h[1], h[2]) for h in _rlint.scan_runtime(_lr)),
      [("SKILL.md", 3, "PropertiesLauncher"), ("forms.py", 1, "BOOT-INF"), ("forms.py", 3, "jakarta.")])
check("REQ-581a: missing_targets — 없는 대상과 표식 없는 SKILL.md 를 보고", ("skills/inspect-batch/detect_plain_batch.py" in _rlint.missing_targets(_lr),
      "skills/generate-scheduled-tests/SKILL.md" in _rlint.missing_targets(_lr), "skills/generate-batch-tests/SKILL.md" in _rlint.missing_targets(_lr)), (True, True, False))
```

- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → `ModuleNotFoundError: common_lib.runtime_adapters`.
- [ ] **Step 3: `base.py`**

```python
"""런타임 어댑터 계약과 런타임 중립 헬퍼 (spec §4.1·§7.1).

런타임별 사실(기동 근거, 패키징 명령, classpath 전략, 엔트리포인트, 설정 주입 수단)은 이 패키지의 어댑터 클래스에만 둔다.
판정기·실행기는 계약 메서드만 부른다(REQ-581). Python 3.9 호환.
"""
from __future__ import annotations

import abc
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from common_lib.dbjob_adapters.base import mask_java


@dataclass(frozen=True)
class Evidence:
    score: int
    reasons: tuple


@dataclass(frozen=True)
class MainInfo:
    main: str
    style: str               # spring_application | annotation_context | xml_context | command_line_job_runner | plain
    args_format: str
    job_arg: Optional[str] = None
    xml: Optional[str] = None

    def to_json(self) -> dict:
        out = {"main": self.main, "style": self.style, "args_format": self.args_format}
        if self.job_arg is not None:
            out["job_arg"] = self.job_arg
        if self.xml is not None:
            out["xml"] = self.xml
        return out


class AmbiguousMain(Exception):
    """한 Job 을 실행하는 main 이 둘 이상 — 그 진입점만 runtime_unknown: (spec §4.2)."""

    def __init__(self, candidates):
        self.candidates = sorted(candidates)
        super().__init__("main 후보 %d개: %s" % (len(self.candidates), ", ".join(self.candidates)))


class ClasspathError(Exception):
    """copy-dependencies 실패 — prepare-test-env 는 exit 2 + 출력 마지막 30줄 (spec §11)."""


@dataclass
class Classpath:
    strategy: str            # boot_fat_jar | runnable_jar | copy_dependencies
    jar: Optional[str]
    lib_dir: Optional[str]
    runtime_path: str
    checks: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"strategy": self.strategy, "jar": self.jar, "lib_dir": self.lib_dir, "runtime_path": self.runtime_path, "checks": dict(self.checks)}


@dataclass
class JavaMain:
    fqn: str
    path: Path
    body: str


@dataclass
class Project:
    root: Path
    build_text: str
    classes: dict = field(default_factory=dict)   # FQN -> 주석을 지운 소스(문자열은 유지)
    files: dict = field(default_factory=dict)     # FQN -> 파일 Path
    xml: dict = field(default_factory=dict)       # classpath 상대 경로 -> 주석을 지운 XML
    mains: list = field(default_factory=list)     # [JavaMain]

    def resolve(self, simple: str, context_fqn: str) -> Optional[str]:
        """단순명(또는 FQN) → 이 프로젝트의 FQN (context 파일 import → 같은 패키지 순). 없으면 None."""
        if simple in self.classes:
            return simple
        text = self.classes.get(context_fqn, "")
        imp = re.search(r"^\s*import\s+([\w.]+\.%s)\s*;" % re.escape(simple), text, re.M)
        if imp and imp.group(1) in self.classes:
            return imp.group(1)
        pkg = context_fqn.rsplit(".", 1)[0] if "." in context_fqn else ""
        cand = ("%s.%s" % (pkg, simple)) if pkg else simple
        return cand if cand in self.classes else None


def match_brace(text: str, open_idx: int) -> int:
    """text[open_idx] 의 `{` 또는 `(` 에 맞는 닫는 위치. 문자열·문자 리터럴 안은 건너뛴다. 없으면 len(text)."""
    opening = text[open_idx]
    closing = {"{": "}", "(": ")"}[opening]
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            j = i + 1
            while j < n and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if ch == opening:
            depth += 1
        elif ch == closing:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


_PKG = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)
_TYPE = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Z]\w*)")
_MAIN = re.compile(r"\bpublic\s+static\s+void\s+main\s*\(\s*(?:final\s+)?String\s*(?:\[\s*\]\s*\w+|\.\.\.\s*\w+|\w+\s*\[\s*\])\s*\)[^{;]*\{")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def build_text(root: Path) -> str:
    return "".join(re.sub(r"<!--.*?-->", "", _read(root / n), flags=re.S)
                   for n in ("pom.xml", "build.gradle", "build.gradle.kts") if (root / n).exists())


def scan_project(root) -> Project:
    root = Path(root)
    proj = Project(root=root, build_text=build_text(root))
    src = root / "src" / "main" / "java"
    for f in (sorted(src.rglob("*.java")) if src.is_dir() else []):
        text = mask_java(_read(f), strings=False)
        pkg, typ = _PKG.search(text), _TYPE.search(text)
        if not typ:
            continue
        fqn = ("%s.%s" % (pkg.group(1), typ.group(1))) if pkg else typ.group(1)
        proj.classes[fqn], proj.files[fqn] = text, f
        m = _MAIN.search(text)
        if m:
            proj.mains.append(JavaMain(fqn, f, text[m.end():match_brace(text, m.end() - 1)]))
    res = root / "src" / "main" / "resources"
    for f in (sorted(res.rglob("*.xml")) if res.is_dir() else []):
        proj.xml[f.relative_to(res).as_posix()] = re.sub(r"<!--.*?-->", "", _read(f), flags=re.S)
    return proj


def base_package(project: Project) -> str:
    pkgs = [m.fqn.rsplit(".", 1)[0].split(".") for m in project.mains if "." in m.fqn] or \
           [f.rsplit(".", 1)[0].split(".") for f in project.classes if "." in f]
    if not pkgs:
        return ""
    common = pkgs[0]
    for p in pkgs[1:]:
        n = 0
        while n < min(len(common), len(p)) and common[n] == p[n]:
            n += 1
        common = common[:n]
    return ".".join(common)


def default_runner(cmd: list, cwd: Path, timeout: int = 900) -> tuple:
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def find_jdeps() -> Optional[str]:
    home = os.environ.get("JAVA_HOME", "")
    cand = Path(home) / "bin" / "jdeps" if home else None
    return str(cand) if cand is not None and cand.exists() else shutil.which("jdeps")


_XML_JOB_ANY = re.compile(r"<(?:batch:)?job\s+[^>]*\bid\s*=\s*\"[^\"]+\"")


def jar_checks(project: Project, jar, runner=default_runner, jdeps="auto") -> dict:
    """실행 jar 판정 근거 (spec §7.1): 패키저, Main-Class, XML 네임스페이스 항목, jdeps 폐포."""
    jar = Path(jar) if jar else None
    checks = {"packager": None, "jar": jar.name if jar else None, "main_class": None, "xml_namespaces": None, "jdeps": None}
    b = project.build_text
    if "maven-shade-plugin" in b:
        checks["packager"] = "shade"
    elif "maven-assembly-plugin" in b and "jar-with-dependencies" in b:
        checks["packager"] = "assembly"
    if jar is None or not jar.is_file():
        return checks
    try:
        with zipfile.ZipFile(jar) as zf:
            names = set(zf.namelist())

            def read(n):
                return zf.read(n).decode("utf-8", "replace") if n in names else ""
            manifest, handlers, schemas = read("META-INF/MANIFEST.MF"), read("META-INF/spring.handlers"), read("META-INF/spring.schemas")
    except (OSError, zipfile.BadZipFile) as exc:
        checks["error"] = str(exc)
        return checks
    mc = re.search(r"^Main-Class:\s*(\S+)", manifest, re.M)
    checks["main_class"] = mc.group(1) if mc else None
    if any(_XML_JOB_ANY.search(t) for t in project.xml.values()):
        flat = lambda s: s.replace("\\", "")  # noqa: E731
        checks["xml_namespaces"] = ("www.springframework.org/schema/batch=" in flat(handlers)
                                    and "www.springframework.org/schema/batch/" in flat(schemas))
    tool = find_jdeps() if jdeps == "auto" else jdeps
    if not tool:
        checks["jdeps"] = "unavailable"
    else:
        pkg = base_package(project)
        cmd = [tool, "--multi-release", "17", "-summary"] + (["-include", re.escape(pkg) + r"\..*"] if pkg else []) + [str(jar)]
        rc, out = runner(cmd, project.root, 300)
        checks["jdeps"] = "ok" if rc == 0 and "not found" not in out else "not_found"
    return checks


def runnable(checks: dict) -> bool:
    return bool(checks.get("packager") and checks.get("jar") and not str(checks["jar"]).startswith("original-")
                and checks.get("main_class") and checks.get("xml_namespaces") in (None, True) and checks.get("jdeps") == "ok")


COPY_DEPS = ["mvn", "-q", "dependency:copy-dependencies", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"]


def resolve_nonboot_classpath(project: Project, jar, resolve=True, force=None, runner=default_runner, jdeps="auto") -> Classpath:
    """비 Boot classpath 전략 (spec §7.1). resolve=False 는 빌드 전 정적 예측(copy_dependencies, resolved=false).
    force="copy_dependencies" 는 프로브가 NoClassDefFoundError 를 본 뒤의 폴백(runtime_fallback=true)."""
    jar = Path(jar) if jar else None
    rel = None
    if jar is not None:
        try:
            rel = jar.resolve().relative_to(project.root.resolve()).as_posix()
        except ValueError:
            rel = str(jar)
    if not resolve:
        checks = jar_checks(project, None)
        checks.update({"resolved": False, "jar": jar.name if jar else None})
        return Classpath("copy_dependencies", rel, "target/bbtg-lib", "/app/app.jar:/app/lib/*", checks)
    checks = jar_checks(project, jar, runner, jdeps) if force is None else {"forced": force}
    checks["resolved"] = True
    if force is None and runnable(checks):
        return Classpath("runnable_jar", rel, None, "/app/app.jar", checks)
    rc, out = runner(COPY_DEPS, project.root, 900)
    if rc != 0:
        raise ClasspathError("\n".join(out.splitlines()[-30:]))
    if force is not None:
        checks["runtime_fallback"] = True
    return Classpath("copy_dependencies", rel, "target/bbtg-lib", "/app/app.jar:/app/lib/*", checks)


class RuntimeAdapter(abc.ABC):
    """런타임 어댑터 계약 (spec §4.1). 판정기·실행기는 이 메서드만 부른다."""
    id = ""
    runtime = ""

    @abc.abstractmethod
    def matches(self, project: Project) -> Optional[Evidence]:
        """앱이 이 런타임이라는 근거. 점수는 근거 가중치의 최댓값."""

    def entry_main(self, project: Project, entry: dict) -> Optional[MainInfo]:
        return None

    @abc.abstractmethod
    def package_command(self, build: str) -> list:
        """compose build 전 실행 jar 를 만드는 명령."""

    @abc.abstractmethod
    def classpath_strategy(self, project: Project, jar, **kw) -> Classpath:
        """§7.1 classpath 전략."""

    @abc.abstractmethod
    def compose_entrypoint(self, cp) -> list:
        """compose 서비스 entrypoint — main 을 넣지 않는다(실행기가 앱 인자 맨 앞에 둔다)."""

    @abc.abstractmethod
    def override_via(self, source: dict) -> Optional[str]:
        """설정 출처 → 주입 수단 (요구사항 REQ-521 표). None = 재정의 수단 없음."""

    def job_launch_args(self, entry: dict) -> list:
        return []

    @abc.abstractmethod
    def startup_signal(self) -> str:
        """started_log | none (4b 에서 확장)."""


_VIA_NONBOOT = {"property_source": "jvm_sysprop", "placeholder": "jvm_sysprop", "sysprop": "jvm_sysprop", "classpath_file": "overlay_file"}


class NonBootAdapter(RuntimeAdapter):
    """spring·plain 공통: `java -cp /bbtg-overlay:<classpath>` 엔트리포인트, -D·overlay 주입, §7.1 classpath 전략."""

    def package_command(self, build):
        return ["./gradlew", "-q", "jar"] if build == "gradle" else ["mvn", "-q", "-DskipTests", "package"]

    def classpath_strategy(self, project, jar, **kw):
        return resolve_nonboot_classpath(project, jar, **kw)

    def compose_entrypoint(self, cp):
        return ["java", "-cp", "/bbtg-overlay:" + cp.runtime_path]

    def override_via(self, source):
        return _VIA_NONBOOT.get((source or {}).get("kind"))

    def job_launch_args(self, entry):
        rm = ((entry.get("launch") or {}).get("runtime_main")) or {}
        if not rm.get("main"):
            return []
        if rm.get("style") == "command_line_job_runner":
            return [rm["main"], rm.get("xml") or "", rm.get("job_arg") or entry.get("name", "")]
        if str(rm.get("args_format", "")).startswith("<jobName>"):
            return [rm["main"], rm.get("job_arg") or entry.get("name", "")]
        return [rm["main"]]

    def startup_signal(self):
        return "none"
```

- [ ] **Step 4: `boot.py`·`spring.py`·`plain.py`·`registry.py`·`__init__.py`**

`__init__.py`:

```python
"""런타임 어댑터 (spec §4) — 새 런타임·버전은 어댑터 파일 추가 + registry.ADAPTERS 등록으로 붙인다(REQ-581)."""
```

`boot.py`:

```python
"""Spring Boot 3 런타임 — 현행 bbtg 실행 경로(java -jar, --key=value, Started 로그)를 계약으로 옮긴 것."""
from __future__ import annotations

import re

from common_lib.runtime_adapters.base import Classpath, Evidence, RuntimeAdapter

_RUN = re.compile(r"\bSpringApplication\s*\.\s*run\s*\(|\bnew\s+SpringApplicationBuilder\s*\(")


class Boot3Adapter(RuntimeAdapter):
    id = "boot3"
    runtime = "boot"

    def matches(self, project):
        reasons, score = [], 0
        for m in project.mains:
            if _RUN.search(m.body):
                reasons.append("main %s → SpringApplication.run" % m.fqn)
                score = max(score, 10)
        if any("@SpringBootApplication" in t for t in project.classes.values()):
            reasons.append("@SpringBootApplication")
            score = max(score, 5)
        if "spring-boot-maven-plugin" in project.build_text:
            reasons.append("spring-boot-maven-plugin")
            score = max(score, 2)
        if re.search(r"spring-boot-(?:starter-parent|dependencies)</artifactId>\s*<version>3\.", project.build_text):
            reasons.append("Boot 3.x parent/BOM")
            score = max(score, 1)
        return Evidence(score, tuple(reasons)) if score else None

    def package_command(self, build):
        return ["./gradlew", "-q", "bootJar"] if build == "gradle" else ["mvn", "-q", "-DskipTests", "package"]

    def classpath_strategy(self, project, jar, **kw):
        return Classpath("boot_fat_jar", str(jar) if jar else None, None, "/app/app.jar", {})

    def compose_entrypoint(self, cp):
        return ["java", "-jar", "/app/app.jar"]

    def override_via(self, source):
        return "cli_arg"

    def job_launch_args(self, entry):
        return ["--spring.batch.job.name=%s" % entry["name"]]

    def startup_signal(self):
        return "started_log"
```

`spring.py`:

```python
"""Boot 없이 Spring 컨텍스트를 직접 띄우는 런타임 (Spring Framework 6) — F2 의 main 해석과 classpath 전략."""
from __future__ import annotations

import re

from common_lib import forms
from common_lib.runtime_adapters.base import AmbiguousMain, Evidence, MainInfo, NonBootAdapter, match_brace

_CTX_NEW = re.compile(r"\bnew\s+(AnnotationConfigApplicationContext|ClassPathXmlApplicationContext|GenericXmlApplicationContext)\s*\(")
_CTX_ARGS = re.compile(r"\bnew\s+AnnotationConfigApplicationContext\s*\(|\.\s*register\s*\(")
_CLASS_LIT = re.compile(r"([\w.]+)\s*\.\s*class\b")
_IMPORT_ANN = re.compile(r"@Import\s*\(\s*(?:value\s*=\s*)?\{?([^)}]*)\}?\s*\)")
_GETBEAN_LIT = re.compile(r"getBean\s*\(\s*\"([^\"]+)\"\s*,\s*Job\s*\.\s*class\s*\)")
_GETBEAN_ARG0 = re.compile(r"getBean\s*\(\s*args\s*\[\s*0\s*\]\s*,\s*Job\s*\.\s*class\s*\)")


def xml_job_ids(project) -> dict:
    """{job id: classpath 상대 XML 경로} — 태그는 forms 레지스트리의 F2 신호."""
    tags = "|".join(re.escape(t) for t in forms.signal("F2", "xml_job_tags"))
    rx = re.compile(r"<(?:%s)\s+[^>]*\bid\s*=\s*\"([^\"]+)\"" % tags)
    out = {}
    for rel, text in sorted(project.xml.items()):
        for jid in rx.findall(text):
            out.setdefault(jid, rel)
    return out


def import_closure(project, fqn) -> set:
    """설정 클래스 + @Import 로 따라간 설정 클래스 FQN 집합."""
    todo, seen = [fqn], set()
    while todo:
        cur = todo.pop()
        if not cur or cur in seen or cur not in project.classes:
            continue
        seen.add(cur)
        for grp in _IMPORT_ANN.findall(project.classes[cur]):
            todo += [project.resolve(n, cur) for n in _CLASS_LIT.findall(grp)]
    return seen


def context_closure(project, main) -> set:
    """main 이 컨텍스트에 등록하는 설정 클래스(생성자·register 인자)와 그 @Import 폐포."""
    out = set()
    for m in _CTX_ARGS.finditer(main.body):
        args = main.body[m.end():match_brace(main.body, m.end() - 1)]
        for name in _CLASS_LIT.findall(args):
            out |= import_closure(project, project.resolve(name, main.fqn))
    return out


def _spring6_dep(build: str) -> bool:
    if "spring-context" not in build and "spring-batch-core" not in build:
        return False
    return bool(re.search(r"<spring(?:-framework)?\.version>\s*6\.", build) or re.search(r"spring-context</artifactId>\s*<version>\s*6\.", build))


class Spring6Adapter(NonBootAdapter):
    id = "spring6"
    runtime = "spring"

    def matches(self, project):
        reasons, score = [], 0
        for m in project.mains:
            c = _CTX_NEW.search(m.body)
            if c:
                reasons.append("main %s → new %s" % (m.fqn, c.group(1)))
                score = max(score, 10)
        if xml_job_ids(project) and "spring-batch-core" in project.build_text:
            reasons.append("XML Job + spring-batch-core (CommandLineJobRunner)")
            score = max(score, 8)
        if _spring6_dep(project.build_text):
            reasons.append("spring-context 6.x")
            score = max(score, 1)
        return Evidence(score, tuple(reasons)) if score else None

    def entry_main(self, project, entry):
        """F2 진입점의 실행 main (spec §6.2). XML → CommandLineJobRunner. JavaConfig → 그 설정을 컨텍스트에 올리고
        getBean("<이름>"|args[0], Job.class) 로 Job 을 꺼내는 main. 둘 이상이면 AmbiguousMain, 없으면 None."""
        job_arg = entry.get("job_arg") or entry["name"]
        if entry.get("xml"):
            return MainInfo(forms.signal("F2", "launcher_main"), "command_line_job_runner", "<xml> <jobId> k=v...", job_arg, entry["xml"])
        cands = []
        for m in project.mains:
            if entry.get("config_class") not in context_closure(project, m):
                continue
            lits = _GETBEAN_LIT.findall(m.body)
            if job_arg in lits:
                cands.append(MainInfo(m.fqn, "annotation_context", "k=v...", job_arg))
            elif not lits and _GETBEAN_ARG0.search(m.body):
                cands.append(MainInfo(m.fqn, "annotation_context", "<jobName> k=v...", job_arg))
        if len(cands) > 1:
            raise AmbiguousMain([c.main for c in cands])
        return cands[0] if cands else None
```

`plain.py`:

```python
"""Spring 없는 순수 Java 런타임 — 4a 는 분류(REQ-501c)만 쓴다. F5·F8·F9 는 4b·4c 가 이 어댑터에 붙인다."""
from __future__ import annotations

from common_lib.runtime_adapters.base import Evidence, NonBootAdapter


class PlainJava17Adapter(NonBootAdapter):
    id = "plain_java17"
    runtime = "plain"

    def matches(self, project):
        spring = "org.springframework" in project.build_text or any("org.springframework" in t for t in project.classes.values())
        if project.mains and not spring:
            return Evidence(10, ("main %s, Spring 의존성 없음" % project.mains[0].fqn,))
        return None
```

`registry.py`:

```python
"""런타임 어댑터 레지스트리와 앱 단위 분류 (spec §4.1). ADAPTERS 는 클래스 목록이고 제자리에서 바뀐다(selftest 가 가짜를 끼운다)."""
from __future__ import annotations

from common_lib.runtime_adapters.boot import Boot3Adapter
from common_lib.runtime_adapters.plain import PlainJava17Adapter
from common_lib.runtime_adapters.spring import Spring6Adapter

ADAPTERS: list = [Boot3Adapter, Spring6Adapter, PlainJava17Adapter]


def register(adapter_cls):
    existing = by_id(adapter_cls.id)
    if existing is adapter_cls:
        return
    if existing is not None:
        raise ValueError("런타임 어댑터 id 중복: %s" % adapter_cls.id)
    ADAPTERS.append(adapter_cls)


def unregister(adapter_id: str):
    ADAPTERS[:] = [c for c in ADAPTERS if c.id != adapter_id]


def by_id(adapter_id: str):
    return next((c for c in ADAPTERS if c.id == adapter_id), None)


def by_runtime(runtime: str):
    return next((c for c in ADAPTERS if c.runtime == runtime), None)


def classify(project) -> dict:
    """최고 점수 어댑터 하나. 동점이 둘 이상이거나 근거가 없으면 runtime=None + reason=runtime_unknown:… (REQ-501d)."""
    scored = []
    for cls in ADAPTERS:
        ev = cls().matches(project)
        if ev is not None:
            scored.append((ev.score, cls, ev))
    cands = [{"adapter": c.id, "score": s} for s, c, _e in sorted(scored, key=lambda x: (-x[0], x[1].id))]
    if not scored:
        return {"runtime": None, "adapter": None, "score": 0, "reasons": [], "candidates": [], "reason": "runtime_unknown: no startup path (main) found"}
    top = max(s for s, _c, _e in scored)
    best = [(c, e) for s, c, e in scored if s == top]
    if len(best) > 1:
        return {"runtime": None, "adapter": None, "score": top, "reasons": [r for _c, e in best for r in e.reasons], "candidates": cands,
                "reason": "runtime_unknown: tie between %s" % ", ".join(sorted(c.id for c, _e in best))}
    cls, ev = best[0]
    return {"runtime": cls.runtime, "adapter": cls.id, "score": ev.score, "reasons": list(ev.reasons), "candidates": cands, "reason": None}
```

- [ ] **Step 5: `lint.py`**

```python
"""런타임·형태 리터럴 lint (spec §4.3, REQ-580b·581a).

- 런타임 lint: Boot 로더·패키징 리터럴과 javax./jakarta. 접두가 런타임 어댑터 모듈 밖(대상 목록)에 없음을 검사한다.
- 형태 lint: forms 레지스트리 신호 리터럴(6자 이상)이 탐지기·실행기 코드에 없음을 검사한다(형태별 사실은 레지스트리 한 곳).
마스킹은 3b dbjob lint 와 같다(.py·.java 주석, .md 는 ```text 펜스). SKILL.md 는 <!-- forms:begin/end --> 사이만 본다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from common_lib.dbjob_adapters import lint as _dlint

RUNTIME_TARGETS = ["skills/inspect-batch/detect_plain_batch.py", "skills/inspect-batch/detect_resident.py", "skills/common_lib/forms.py",
                   "skills/common_lib/config_sources.py", "skills/prepare-test-env/render_plain.py", "skills/run-batch-job/probe_forms.py",
                   "skills/generate-batch-tests/SKILL.md", "skills/generate-scheduled-tests/SKILL.md"]
FORMS_TARGETS = ["skills/inspect-batch/detect_plain_batch.py", "skills/inspect-batch/detect_resident.py", "skills/run-batch-job/cli.py",
                 "skills/run-batch-job/probe_forms.py", "skills/run-scheduled-job/cli.py", "skills/prepare-test-env/render_plain.py",
                 "skills/generate-batch-tests/templates/BatchLauncher.java", "skills/generate-scheduled-tests/templates/ScheduledLauncher.java"]
SECTION_TARGETS = ("skills/generate-batch-tests/SKILL.md", "skills/generate-scheduled-tests/SKILL.md")
RUNTIME_TOKENS = ("bootJar", "BOOT-INF", "PropertiesLauncher", "JarLauncher", "spring-boot-maven-plugin")
RUNTIME_PREFIXES = ("javax.", "jakarta.")
BEGIN, END = "<!-- forms:begin -->", "<!-- forms:end -->"


def _target_text(repo, rel) -> Optional[str]:
    p = Path(repo) / rel
    if not p.is_file():
        return None
    text = p.read_text(encoding="utf-8")
    if rel in SECTION_TARGETS:
        if BEGIN not in text or END not in text:
            return None
        out, inside = [], False
        for line in text.splitlines():
            if BEGIN in line:
                inside = True
                out.append("")
            elif END in line:
                inside = False
                out.append("")
            else:
                out.append(line if inside else "")
        text = "\n".join(out) + "\n"
    return _dlint._mask(text, p.suffix)


def missing_targets(repo) -> list:
    return [rel for rel in dict.fromkeys(RUNTIME_TARGETS + FORMS_TARGETS) if _target_text(repo, rel) is None]


def _hits(repo, targets, tokens, prefixes=()) -> list:
    out = []
    for rel in targets:
        text = _target_text(repo, rel)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for t in tokens:
                if re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(t), line):
                    out.append((rel, n, t))
            for p in prefixes:
                if re.search(r"(?<![A-Za-z0-9_.])%s[a-z]" % re.escape(p), line):
                    out.append((rel, n, p))
    return out


def scan_runtime(repo) -> list:
    return _hits(repo, RUNTIME_TARGETS, RUNTIME_TOKENS, RUNTIME_PREFIXES)


def forms_tokens() -> list:
    from common_lib import forms                         # 순환 import 회피 — forms 는 이 모듈을 import 하지 않는다
    toks = set()
    for f in forms.FORMS.values():
        for v in f.signals.values():
            for x in (v if isinstance(v, (tuple, list)) else [v]):
                if isinstance(x, str) and len(x) >= 6:
                    toks.add(x)
    return sorted(toks)


def scan_forms(repo) -> list:
    return _hits(repo, FORMS_TARGETS, forms_tokens())
```

- [ ] **Step 5b: `forms.py` 레지스트리 골격** — `spring.py`(XML 태그·`CommandLineJobRunner` FQN)와 `lint.forms_tokens()`가 형태 신호를 읽으므로 레지스트리 부분을 이 task에서 만든다. Task 6이 같은 파일에 사유 접두·`form_of`·`annotate`를 덧붙인다:

```python
"""형태 레지스트리 (spec §5) — 형태별 kind·수명·런타임·탐지 신호 리터럴과 미지원 사유 접두.

4b·4c 가 형태를 추가할 때 고칠 곳은 FORMS 한 곳이다(REQ-580b). 탐지기·실행기는 신호 리터럴을 여기서만 읽는다(형태 lint).
batch-map 에는 runtime·runtime_evidence·form·lifecycle 만 쓴다(family 는 레지스트리 속성 — 기존 판정 골든을 바꾸지 않는다).
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Form:
    kind: str
    lifecycle: str
    family: str
    runtimes: tuple
    signals: dict = field(default_factory=dict)


_F2_SIGNALS = {
    "enable": ("@EnableBatchProcessing", "DefaultBatchConfiguration"),
    "contexts": ("AnnotationConfigApplicationContext", "ClassPathXmlApplicationContext", "GenericXmlApplicationContext"),
    "launcher_main": "org.springframework.batch.core.launch.support.CommandLineJobRunner",
    "launcher_simple": "CommandLineJobRunner",
    "unsupported_starters": ("JobOperator", "JobRegistry"),
    "xml_job_tags": ("batch:job", "job"),
}
_F6A_SIGNALS = {
    "post_construct": "PostConstruct",
    "runners": ("ApplicationRunner", "CommandLineRunner"),
    "ready_event": "ApplicationReadyEvent",
    "event_listener": "EventListener",
    "app_listener": "ApplicationListener",
    "pre_destroy": "PreDestroy",
    "order": "Order",
}
FORMS = {
    "F1": Form("batch_job", "terminating", "batch", ("boot",)),
    "F1r": Form("runner", "terminating", "batch", ("boot",)),
    "F2": Form("batch_job", "terminating", "batch", ("spring",), _F2_SIGNALS),
    "F4": Form("quartz_job", "resident", "scheduled", ("boot",)),
    "F6a": Form("resident_loop", "resident", "scheduled", ("boot",), _F6A_SIGNALS),
    "F6b": Form("scheduled_method", "resident", "scheduled", ("boot",)),
    "F6c": Form("scheduled_method", "resident", "scheduled", ("boot",)),
    # 4b·4c 가 F3·F5·F7·F8·F9 를 추가한다.
}
EXT_KINDS = ("message_listener", "db_job")
RESIDENT_KINDS = ("scheduled_method", "quartz_job", "resident_loop")


def signal(code: str, key: str):
    return FORMS[code].signals[key]
```

- [ ] **Step 6: `coverage_tools.package_command`·`startup_probe.find_app_jar`** — `coverage_tools.package_command` 함수 전체(약 891행)를 다음으로 바꾼다:

```python
def package_command(build: str, runtime: str = "boot") -> list:
    """compose build 전에 Dockerfile 이 COPY 할 jar 를 만드는 명령 — 런타임 어댑터의 package_command (기본 boot: 현행 그대로)."""
    from common_lib.runtime_adapters import registry          # 지연 import: coverage_tools 는 여러 실행기가 먼저 불러온다
    cls = registry.by_runtime(runtime) or registry.by_runtime("boot")
    return cls().package_command(build)
```

  `startup_probe.find_app_jar`(약 66행)의 파일 필터에 `original-` 접두를 더한다(docstring의 ".original"을 "original-*.jar(shade 원본)"으로 고친다):

```python
def find_app_jar(project_root):
    """target/(Maven) 또는 build/libs/(Gradle) 의 실행 가능 jar 중 가장 최근에 수정된 1개(-plain·-sources·-javadoc·original-*(shade 원본) 제외). 없으면 None."""
    for sub in ("target", "build/libs"):
        jars = [j for j in (Path(project_root) / sub).glob("*.jar")
                if not j.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar")) and not j.name.startswith("original-")]
        if jars:
            return max(jars, key=lambda j: (j.stat().st_mtime, j.name))
    return None
```

- [ ] **Step 7: 통과 확인** — `JAVA_HOME=… PATH="$JAVA_HOME/bin:$PATH" python3 skills/common_lib/selftest.py` → 전부 PASS(기준 441 + 신규). `python3 tests/run_selftests.py --skill run-batch-job` → 67/67(`package_command` 기존 단언 불변). `python3 tests/forms_golden.py --compare inspect` → `GOLDEN OK inspect`.
- [ ] **Step 8: 커밋**

```bash
git add skills/common_lib/runtime_adapters skills/common_lib/forms.py skills/common_lib/coverage_tools.py skills/common_lib/startup_probe.py skills/common_lib/selftest.py
git commit -m "feat(common_lib): runtime adapters (boot3/spring6/plain_java17), classify, classpath strategy, lint

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 6: 형태 레지스트리 `forms.py` + 비 Boot 설정 출처 `config_sources.py`

**REQ-IDs:** REQ-502a, REQ-502c, REQ-503a, REQ-503b, REQ-504a, REQ-504b, REQ-504c, REQ-504d1, REQ-504e1, REQ-513b, REQ-521a, REQ-524a, REQ-540c, REQ-541a, REQ-580b

**Files:**
- Modify: `skills/common_lib/forms.py`(Task 5 골격에 사유·`form_of`·`annotate` 추가)
- **선행 조건**: Task 5 Step 5b의 `forms.py` 골격(`Form`·`FORMS`·`signal()`)이 커밋돼 있어야 한다. 골격 없이 이 task를 시작하지 않는다 — 없으면 Task 5를 먼저 끝낸다.
- Create: `skills/common_lib/config_sources.py`
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Consumes: `forms` 레지스트리 골격·`runtime_adapters.base.Project`(Task 5), `skills/inspect-batch/dbjob_judge.py`의 `REASON_PREFIXES` 리터럴(ast로 읽는다 — import하지 않는다).
- Produces:
  - `forms`: `SUPPORTED_DIALECTS`, `SUPPORTED_BUILDS`, `scope_reasons(build, dialect) -> list`(범위 사유 문구 정본, #15), `Form(kind, lifecycle, family, runtimes, signals)`, `FORMS`(`F1`·`F1r`·`F2`·`F4`·`F6a`·`F6b`·`F6c`), `EXT_KINDS`, `RESIDENT_KINDS`, `REASON_PREFIXES_FORMS`, `dbjob_prefixes() -> tuple`, `all_prefixes() -> tuple`, `check_reason(reason) -> str`(밖이면 `ValueError`), `add_reason(entry, reason) -> entry`(`generation="unsupported"`, 중복 없음), `signal(code, key)`, `form_of(entry, runtime) -> str`, `annotate(entry, rt) -> entry`(`runtime`·`runtime_evidence`·`form`·`lifecycle`만 쓴다. 사유가 생길 때만 `generation`·`generation_reasons`).
  - `config_sources.overlay_content(src_text, kv) -> str`, `overlay_files(overrides, values, project_dir) -> {파일: 내용}` — overlay 내용 규칙의 정본(run-batch-job·`--probe-forms` 공용, #9).
  - `config_sources`: `scan(project) -> {"sources": [...], "dynamic": [...], "hardcoded_jdbc": [...], "hardcoded_http": [...]}`, `all_origins(index) -> set`, `resolve(index, key, origins) -> {"key","value","source"}|None`, `keys_used(texts) -> list`, `role_of(key) -> "db_url"|"db_user"|"db_password"|"base_url"|None`, `overrides(index, keys, adapter, origins) -> [{"key","source","via","role"}]`, `entry_reasons(index, origins, overrides) -> [reason]`. origin은 Java 파일 경로 문자열 또는 `"xml:<classpath 상대 경로>"`.

- [ ] **Step 1: 실패하는 selftest** — `skills/common_lib/selftest.py`의 Task 5 블록 뒤에:

```python
# ─── 4a 형태 레지스트리·설정 출처 (REQ-502~504, 521, 540c, 580b) ───
from common_lib import forms as _forms, config_sources as _cfg  # noqa: E402

check("REQ-503b: 4차 사유 접두 닫힌 집합", _forms.REASON_PREFIXES_FORMS,
      ("runtime_unknown:", "form_unknown:", "config_source_dynamic:", "override_unverified:", "trigger_unavailable:", "jdbc_url_hardcoded:",
       "quartz_sched_ambiguous:", "readiness_unknown:", "build_unsupported:", "dialect_unsupported:", "external_url_hardcoded:"))
check("REQ-503b: 4차 집합과 3b 집합은 서로소, coexisting_conflict: 는 3b 것",
      (set(_forms.REASON_PREFIXES_FORMS) & set(_forms.dbjob_prefixes()), "coexisting_conflict:" in _forms.dbjob_prefixes()), (set(), True))


def _raises(fn, *a):
    try:
        fn(*a)
        return False
    except ValueError:
        return True


check("REQ-503b: 표에 없는 접두 → ValueError, 표에 있으면 통과", (_raises(_forms.check_reason, "made_up: x"), _raises(_forms.check_reason, "trigger_unavailable: x"),
      _raises(_forms.check_reason, "coexisting_conflict: x")), (True, False, False))
_e = {"kind": "batch_job"}
_forms.add_reason(_e, "form_unknown: x")
_forms.add_reason(_e, "form_unknown: x")
check("REQ-503a: add_reason → generation unsupported, 중복 없음", (_e["generation"], _e["generation_reasons"]), ("unsupported", ["form_unknown: x"]))
check("REQ-503a: 범위 사유 문구 정본 — Maven·MySQL/MariaDB 밖만 (#15)",
      (_forms.scope_reasons("maven", "mysql"), [r.split(":")[0] for r in _forms.scope_reasons("gradle", "postgresql")], _forms.SUPPORTED_DIALECTS),
      ([], ["build_unsupported", "dialect_unsupported"], ("mysql", "mariadb")))
_BOOT = {"runtime": "boot", "adapter": "boot3", "score": 10, "reasons": ["r"], "reason": None}
_SPR = dict(_BOOT, runtime="spring", adapter="spring6")
_cases = [({"kind": "batch_job"}, _BOOT, ("F1", "terminating")), ({"kind": "runner"}, _BOOT, ("F1r", "terminating")),
          ({"kind": "batch_job"}, _SPR, ("F2", "terminating")), ({"kind": "quartz_job"}, _BOOT, ("F4", "resident")),
          ({"kind": "resident_loop"}, _BOOT, ("F6a", "resident")),
          ({"kind": "scheduled_method", "trigger_kind": "scheduled.externalized"}, _BOOT, ("F6b", "resident")),
          ({"kind": "scheduled_method", "trigger": {"kind": "scheduled.hardcoded"}}, _BOOT, ("F6c", "resident")),
          ({"kind": "message_listener"}, _BOOT, ("ext", "resident")), ({"kind": "db_job"}, _BOOT, ("ext", "resident"))]
check("REQ-502a·REQ-513b: form/lifecycle 매핑 9종", [(lambda d: (d["form"], d["lifecycle"]))(_forms.annotate(dict(e), rt)) for e, rt, _w in _cases],
      [w for _e2, _r2, w in _cases])
_ps = _forms.annotate({"kind": "scheduled_method", "trigger_kind": "scheduled.externalized"}, dict(_BOOT, runtime="plain", adapter="plain_java17"))
check("REQ-502c: 지원 목록 밖(plain 런타임의 @Scheduled) → unknown + form_unknown:", (_ps["form"], _ps["generation_reasons"][0].startswith("form_unknown:")), ("unknown", True))
_unk = _forms.annotate({"kind": "batch_job"}, {"runtime": None, "adapter": None, "score": 10, "reasons": [], "reason": "runtime_unknown: tie between boot3, spring6"})
check("REQ-501d: runtime 미정 → runtime=unknown + runtime_unknown: 만 (form_unknown 중복 없음)", (_unk["runtime"], _unk["form"], _unk["generation_reasons"]),
      ("unknown", "unknown", ["runtime_unknown: tie between boot3, spring6"]))
_ok = _forms.annotate({"kind": "batch_job", "name": "x"}, _BOOT)
check("REQ-594a: 지원 진입점에 generation·family 키를 붙이지 않는다", sorted(k for k in _ok if k not in ("kind", "name")), ["form", "lifecycle", "runtime", "runtime_evidence"])
check("REQ-580b: 레지스트리 7형태 + 신호 정본", (sorted(_forms.FORMS), _forms.signal("F2", "launcher_main"), _forms.signal("F6a", "ready_event")),
      (["F1", "F1r", "F2", "F4", "F6a", "F6b", "F6c"], "org.springframework.batch.core.launch.support.CommandLineJobRunner", "ApplicationReadyEvent"))
_fr = Path(_tf.mkdtemp())
(_fr / "skills/run-batch-job").mkdir(parents=True)
(_fr / "skills/run-batch-job/cli.py").write_text("X = 'CommandLineJobRunner'\nY = 'ok'  # ApplicationReadyEvent in comment\n", encoding="utf-8")
check("REQ-580b: 형태 lint — 실행기의 형태 리터럴 검출, 주석은 무시", [(h[1], h[2]) for h in _rlint.scan_forms(_fr)], [(1, "CommandLineJobRunner")])
_cfg_app = _tmp_app({
    "src/main/resources/a.properties": "a.db.url=jdbc:mysql://localhost:3306/x\na.db.user=u\na.db.password=p\npartner.base-url=https://p\n",
    "src/main/resources/b.properties": "b.db.url=jdbc:mysql://localhost:3306/y\n",
    "src/main/resources/c.properties": "c.db.url=jdbc:mysql://localhost:3306/z\n",
    "src/main/resources/ctx.xml": '<beans><context:property-placeholder location="classpath:b.properties"/><bean><property name="url" value="${b.db.url}"/></bean></beans>',
    "src/main/java/a/A.java": 'package a;\n@PropertySource("classpath:a.properties")\npublic class A { @Value("${a.db.url}") String u; }\n',
    "src/main/java/a/S.java": 'package a;\npublic class S { String u = System.getProperty("s.db.url", "jdbc:mysql://localhost/s"); }\n',
    "src/main/java/a/C.java": 'package a;\npublic class C { void m() throws Exception { java.util.Properties p = new java.util.Properties(); '
                              'p.load(C.class.getClassLoader().getResourceAsStream("c.properties")); } }\n',
    "src/main/java/a/F.java": 'package a;\npublic class F { void m() throws Exception { new java.util.Properties().load(new java.io.FileInputStream("/etc/f.properties")); } }\n',
    "src/main/java/a/R.java": 'package a;\npublic class R { org.springframework.cloud.config.client.ConfigServicePropertySourceLocator l; }\n',
    "src/main/java/a/H.java": 'package a;\npublic class H { String u = "jdbc:mysql://prod:3306/app"; }\n',
    "src/main/java/a/U.java": 'package a;\npublic class U { String u = "https://partner.example.com/api"; String d = System.getProperty("u.base-url", "http://default"); }\n'})
_idx = _cfg.scan(_scan(_cfg_app))
_all = _cfg.all_origins(_idx)
_src = lambda k: (_cfg.resolve(_idx, k, _all) or {}).get("source")  # noqa: E731
check("REQ-504a: @PropertySource 파일 키", _src("a.db.url"), {"kind": "property_source", "file": "a.properties"})
check("REQ-504b: XML property-placeholder 파일 키", _src("b.db.url"), {"kind": "placeholder", "file": "b.properties"})
check("REQ-504d1: classpath getResourceAsStream + load → classpath_file", _src("c.db.url"), {"kind": "classpath_file", "file": "c.properties"})
check("REQ-504e1: System.getProperty 키·기본값", (_src("s.db.url"), (_cfg.resolve(_idx, "s.db.url", _all) or {}).get("value")),
      ({"kind": "sysprop", "default": "jdbc:mysql://localhost/s"}, "jdbc:mysql://localhost/s"))
check("REQ-504c: 파일 시스템 경로·원격 설정 → config_source_dynamic: 2건", sorted(d["reason"].split(":")[0] for d in _idx["dynamic"]),
      ["config_source_dynamic", "config_source_dynamic"])
check("REQ-540c: JDBC URL 리터럴 탐지 (System.getProperty 기본값은 제외)", [h["url"] for h in _idx["hardcoded_jdbc"]], ["jdbc:mysql://prod:3306/app"])
check("REQ-521a: role_of", [_cfg.role_of(k) for k in ("batch.db.url", "batch.db.user", "batch.db.password", "partner.base-url", "app.cleanup.cron", "spring.datasource.url")],
      ["db_url", "db_user", "db_password", "base_url", None, "db_url"])
check("REQ-521a: via 표 (spring 어댑터)", [o["via"] for o in _cfg.overrides(_idx, ["a.db.url", "b.db.url", "c.db.url", "s.db.url"], _sp6, _all)],
      ["jvm_sysprop", "jvm_sysprop", "overlay_file", "jvm_sysprop"])
check("REQ-504c: entry_reasons — 진입점 범위(origin)의 동적 출처만", [r.split(":")[0] for r in _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/F.java")}, [])],
      ["config_source_dynamic"])
check("REQ-540c: db_url 재정의 없음 + 범위 안 리터럴 → jdbc_url_hardcoded:", _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/H.java")}, [])[0].split(":")[0],
      "jdbc_url_hardcoded")
check("REQ-503a: HTTP URL 리터럴 탐지 (System.getProperty 기본값은 제외)", [h["url"] for h in _idx["hardcoded_http"]], ["https://partner.example.com/api"])
check("REQ-503a: base_url 재정의 없음 + 범위 안 HTTP 리터럴 → external_url_hardcoded:",
      [r.split(":")[0] for r in _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/U.java")}, [{"key": "u.db.url", "role": "db_url", "via": "jvm_sysprop"}])],
      ["external_url_hardcoded"])
check("REQ-541a: base_url 재정의가 있으면 HTTP 리터럴은 사유가 아니다",
      _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/U.java")}, [{"key": "u.db.url", "role": "db_url", "via": "jvm_sysprop"},
                                                                       {"key": "u.base-url", "role": "base_url", "via": "jvm_sysprop"}]), [])
check("REQ-504c: 재정의 수단 없는 출처(via None) → config_source_dynamic:",
      _cfg.entry_reasons(_idx, set(), [{"key": "k.db.url", "source": {"kind": "fs_file"}, "via": None, "role": "db_url"}]),
      ["config_source_dynamic: no override path for k.db.url (source fs_file)"])
check("REQ-524a: overlay 내용 — 주석 줄 보존, 키 값 교체, 없는 키는 끝에 추가 (#9)",
      _cfg.overlay_content("# a.db.url=old\na.db.url=old\nx=1\n", {"a.db.url": "new", "a.db.user": "u"}), "# a.db.url=old\na.db.url=new\nx=1\na.db.user=u\n")
check("REQ-524a: overlay_files — overlay_file 만, 진입점 하나", sorted(_cfg.overlay_files([{"key": "c.db.url", "via": "overlay_file", "role": "db_url", "source": {"file": "c.properties"}},
      {"key": "a.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"file": "a.properties"}}], {"db_url": "jdbc:mysql://db:3306/x"}, _cfg_app)), ["c.properties"])
```

- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → `ImportError`(forms·config_sources 없음).
- [ ] **Step 3: `forms.py`에 사유 접두·`form_of`·`annotate` 추가** — Task 5 Step 5b 골격의 `signal()` 정의 뒤에 덧붙인다:

```python
REASON_PREFIXES_FORMS = ("runtime_unknown:", "form_unknown:", "config_source_dynamic:", "override_unverified:",
                         "trigger_unavailable:", "jdbc_url_hardcoded:", "quartz_sched_ambiguous:", "readiness_unknown:",
                         "build_unsupported:", "dialect_unsupported:", "external_url_hardcoded:")   # 마지막 3개: 4a 범위(Maven·MySQL/MariaDB·base URL 프로퍼티)
_DBJOB_JUDGE = Path(__file__).resolve().parent.parent / "inspect-batch" / "dbjob_judge.py"


def dbjob_prefixes() -> tuple:
    """3b dbjob_judge.REASON_PREFIXES — 모듈을 import 하지 않고 소스의 튜플 리터럴을 읽는다(부작용·순환 없음)."""
    tree = ast.parse(_DBJOB_JUDGE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "REASON_PREFIXES" for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise RuntimeError("dbjob_judge.REASON_PREFIXES 를 찾지 못함")


def all_prefixes() -> tuple:
    return REASON_PREFIXES_FORMS + dbjob_prefixes()


def check_reason(reason: str) -> str:
    if not isinstance(reason, str) or not reason.startswith(all_prefixes()):
        raise ValueError("닫힌 집합 밖의 사유 접두: %r" % (reason,))
    return reason


def add_reason(entry: dict, reason: str) -> dict:
    check_reason(reason)
    reasons = entry.setdefault("generation_reasons", [])
    if reason not in reasons:
        reasons.append(reason)
    entry["generation"] = "unsupported"
    return entry


SUPPORTED_DIALECTS = ("mysql", "mariadb")             # 4a F2 프로브·실행 범위 (spec E-7)
SUPPORTED_BUILDS = ("maven",)


def scope_reasons(build, dialect) -> list:
    """4a 범위 밖 사유 — 문구의 정본(inspect-batch·prepare-test-env·run-batch-job·--probe-forms 공용, #15). None 이면 그 축은 보지 않는다."""
    out = []
    if build is not None and build not in SUPPORTED_BUILDS:
        out.append("build_unsupported: %s build (4a F2 supports Maven only)" % build)
    if dialect is not None and dialect not in SUPPORTED_DIALECTS:
        out.append("dialect_unsupported: %s (4a F2 probe supports MySQL/MariaDB only)" % dialect)
    return out


def form_of(entry: dict, runtime) -> str:
    kind = entry.get("kind")
    if kind in EXT_KINDS:
        return "ext"
    if runtime is None:
        return "unknown"
    if kind == "scheduled_method":
        tk = entry.get("trigger_kind") or (entry.get("trigger") or {}).get("kind")
        code = "F6b" if tk == "scheduled.externalized" else "F6c"
        return code if runtime in FORMS[code].runtimes else "unknown"
    return next((c for c, f in FORMS.items() if f.kind == kind and runtime in f.runtimes), "unknown")


def annotate(entry: dict, rt: dict) -> dict:
    """runtime·runtime_evidence·form·lifecycle 을 기록한다(REQ-501·502). 판정 필드는 바꾸지 않는다(REQ-594)."""
    runtime = rt.get("runtime")
    entry["runtime"] = runtime or "unknown"
    entry["runtime_evidence"] = {"adapter": rt.get("adapter"), "score": rt.get("score", 0), "reasons": list(rt.get("reasons") or [])}
    form = form_of(entry, runtime)
    entry["form"] = form
    if form in FORMS:
        entry["lifecycle"] = FORMS[form].lifecycle
    else:
        entry["lifecycle"] = "resident" if form == "ext" or entry.get("kind") in RESIDENT_KINDS else "terminating"
    if rt.get("reason"):
        add_reason(entry, rt["reason"])
    elif form == "unknown":
        add_reason(entry, "form_unknown: kind %s is not supported on runtime %s" % (entry.get("kind"), runtime))
    return entry
```


- [ ] **Step 4: `config_sources.py`**

```python
"""비 Boot 설정 출처 해석 (spec §6.4) — Boot application.* 는 spring_props.py 가 맡고, 이 모듈은 다음 6종만 본다:
@PropertySource(classpath:) · XML <context:property-placeholder> · System.getProperty · classpath Properties.load(getResourceAsStream)
· 파일 시스템 Properties.load(→ config_source_dynamic:) · 원격 설정(→ config_source_dynamic:).
origin = 그 출처를 선언한 Java 파일 경로 문자열 또는 "xml:<classpath 상대 경로>" — 진입점은 자기 폐포의 origin 만 본다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_PROP_SOURCE = re.compile(r'@PropertySource\s*\(\s*(?:value\s*=\s*)?\{?\s*"classpath:([^"]+)"')
_PLACEHOLDER_XML = re.compile(r'<context:property-placeholder\s+[^>]*\blocation\s*=\s*"classpath:([^"]+)"')
_SYSPROP = re.compile(r'System\s*\.\s*getProperty\s*\(\s*"([^"]+)"\s*(?:,\s*"([^"]*)")?\s*\)')
_RES_STREAM = re.compile(r'getResourceAsStream\s*\(\s*"/?([^"]+\.properties)"\s*\)')
_FS_STREAM = re.compile(r'new\s+(?:[\w.]+\.)?(?:FileInputStream|FileReader)\s*\(\s*"([^"]+)"|(?:[\w.]+\.)?Files\s*\.\s*new(?:InputStream|BufferedReader)\s*\(\s*(?:[\w.]+\.)?(?:Path\s*\.\s*of|Paths\s*\.\s*get)\s*\(\s*"([^"]+)"')   # 패키지 한정 이름 허용 (#2)
_LOAD = re.compile(r'\.\s*load\s*\(')
_DYNAMIC = re.compile(r'\b(ConfigServicePropertySourceLocator|ConfigClientProperties)\b|\.\s*load\s*\(\s*new\s+URL\s*\(')
_VALUE_KEY = re.compile(r'\$\{([^}:]+)(?::([^}]*))?\}')
_JDBC_JAVA = re.compile(r'"(jdbc:[a-z0-9]+:[^"]+)"')
_JDBC_XML = re.compile(r'value\s*=\s*"(jdbc:[a-z0-9]+:[^"$]+)"')
_HTTP_JAVA = re.compile(r'"(https?://[^"\s]+)"')                      # ${…:http…} 기본값은 "${ 로 시작하므로 걸리지 않는다
_HTTP_XML = re.compile(r'<property\s+[^>]*\bvalue\s*=\s*"(https?://[^"$]+)"')   # xmlns·schemaLocation 은 property 값이 아니다
_PRIORITY = {"classpath_file": 0, "property_source": 1, "placeholder": 2, "sysprop": 3}


def _read_properties(path: Path) -> dict:
    out = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        s = line.strip()
        if not s or s.startswith(("#", "!")):
            continue
        m = re.match(r"([^=:\s]+)\s*[=:]\s*(.*)$", s)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def scan(project) -> dict:
    res = Path(project.root) / "src" / "main" / "resources"
    sources, dynamic, hardcoded, http = [], [], [], []

    def file_source(rel, kind, origin):
        sources.append({"kind": kind, "file": rel, "origin": origin, "values": _read_properties(res / rel)})

    for fqn, text in sorted(project.classes.items()):
        origin = str(project.files[fqn])
        for rel in _PROP_SOURCE.findall(text):
            file_source(rel, "property_source", origin)
        for key, default in _SYSPROP.findall(text):
            sources.append({"kind": "sysprop", "origin": origin, "values": {key: default or None}})
        if _LOAD.search(text):
            for rel in _RES_STREAM.findall(text):
                file_source(rel, "classpath_file", origin)
            for a, b in _FS_STREAM.findall(text):
                dynamic.append({"origin": origin, "reason": "config_source_dynamic: file system config %s" % (a or b)})
        m = _DYNAMIC.search(text)
        if m:
            dynamic.append({"origin": origin, "reason": "config_source_dynamic: remote config (%s)" % (m.group(1) or "URL")})
        for lit in _JDBC_JAVA.findall(_SYSPROP.sub("", text)):          # System.getProperty 의 기본값은 하드코딩으로 보지 않는다
            hardcoded.append({"origin": origin, "url": lit})
        for lit in _HTTP_JAVA.findall(_SYSPROP.sub("", text)):
            http.append({"origin": origin, "url": lit})
    for rel, text in sorted(project.xml.items()):
        for f in _PLACEHOLDER_XML.findall(text):
            file_source(f, "placeholder", "xml:" + rel)
        for lit in _JDBC_XML.findall(text):
            hardcoded.append({"origin": "xml:" + rel, "url": lit})
        for lit in _HTTP_XML.findall(text):
            http.append({"origin": "xml:" + rel, "url": lit})
    sources.sort(key=lambda s: _PRIORITY.get(s["kind"], 9))
    return {"sources": sources, "dynamic": dynamic, "hardcoded_jdbc": hardcoded, "hardcoded_http": http}


def all_origins(index: dict) -> set:
    return ({s["origin"] for s in index["sources"]} | {d["origin"] for d in index["dynamic"]} | {h["origin"] for h in index["hardcoded_jdbc"]}
            | {h["origin"] for h in index.get("hardcoded_http", [])})


def resolve(index: dict, key: str, origins) -> Optional[dict]:
    for s in index["sources"]:
        if s["origin"] in origins and key in s["values"]:
            src = {"kind": s["kind"]}
            if "file" in s:
                src["file"] = s["file"]
            if s["kind"] == "sysprop":
                src["default"] = s["values"][key]
            return {"key": key, "value": s["values"][key], "source": src}
    return None


def keys_used(texts) -> list:
    keys = []
    for t in texts:
        for k, _d in _VALUE_KEY.findall(t or ""):
            if k not in keys:
                keys.append(k)
        for k, _d in _SYSPROP.findall(t or ""):
            if k not in keys:
                keys.append(k)
    return keys


def role_of(key: str):
    k = key.lower()
    dbish = any(t in k for t in ("db", "datasource", "jdbc"))
    if dbish and re.search(r"(?:^|[.\-_])(?:jdbc-?)?url$", k):
        return "db_url"
    if dbish and re.search(r"(?:^|[.\-_])(?:user|username)$", k):
        return "db_user"
    if dbish and re.search(r"(?:^|[.\-_])(?:password|pass|pwd)$", k):
        return "db_password"
    if re.search(r"(?:base-?url|baseurl|endpoint|[.\-]url)$", k):
        return "base_url"
    return None


def overrides(index: dict, keys, adapter, origins) -> list:
    """역할이 있는 키마다 {key, source, via, role} — via 는 런타임 어댑터가 정한다(요구사항 REQ-521 표)."""
    out = []
    for key in sorted(keys):
        role = role_of(key)
        info = resolve(index, key, origins) if role else None
        if info is None:
            continue
        out.append({"key": key, "source": info["source"], "via": adapter.override_via(info["source"]), "role": role})
    return out


def entry_reasons(index: dict, origins, ovs: list) -> list:
    out = [d["reason"] for d in index["dynamic"] if d["origin"] in origins]
    if not any(o.get("role") == "db_url" for o in ovs):
        lits = sorted({Path(h["origin"]).name for h in index["hardcoded_jdbc"] if h["origin"] in origins})
        if lits:
            out.append("jdbc_url_hardcoded: JDBC URL literal in %s" % ", ".join(lits))
        elif not out and ovs is not None and origins:
            out.append("config_source_dynamic: DB URL source not resolved statically")
    if not any(o.get("role") == "base_url" for o in ovs):          # S-I10: 재정의할 base URL 프로퍼티 없이 코드에 박힌 외부 URL → 격리 불가
        https = sorted({Path(h["origin"]).name for h in index.get("hardcoded_http", []) if h["origin"] in origins})
        if https:
            out.append("external_url_hardcoded: HTTP URL literal in %s (no overridable base URL property)" % ", ".join(https))
    out += ["config_source_dynamic: no override path for %s (source %s)" % (o["key"], (o.get("source") or {}).get("kind")) for o in ovs if o.get("via") is None]
    return out

def overlay_content(src_text: str, kv: dict) -> str:
    """overlay 파일 내용 (spec §9.2) — 원본 줄을 보존하고 kv 키 줄만 값 교체(주석 줄은 그대로), 원본에 없는 키는 끝에 덧붙인다."""
    out, seen = [], set()
    for line in (src_text or "").splitlines():
        key = line.split("=", 1)[0].strip()
        if key in kv and not line.lstrip().startswith(("#", "!")):
            out.append("%s=%s" % (key, kv[key]))
            seen.add(key)
        else:
            out.append(line)
    out += ["%s=%s" % (k, v) for k, v in kv.items() if k not in seen]
    return "\n".join(out) + "\n"


def overlay_files(overrides, values: dict, project_dir) -> dict:
    """진입점 하나의 overlay_file overrides → {classpath 파일: 내용}. run-batch-job 실행기와 --probe-forms 가 함께 쓰는 규칙의 정본 (사전 점검 #9)."""
    by_file = {}
    for o in overrides or []:
        rel = (o.get("source") or {}).get("file")
        if o.get("via") == "overlay_file" and rel and values.get(o.get("role")):
            by_file.setdefault(rel, {})[o["key"]] = values[o["role"]]
    files = {}
    for rel, kv in by_file.items():
        src = Path(project_dir) / "src/main/resources" / rel
        files[rel] = overlay_content(src.read_text(encoding="utf-8") if src.is_file() else "", kv)
    return files
```

- [ ] **Step 5: 통과 확인** — `python3 skills/common_lib/selftest.py` 전부 PASS. `python3 tests/forms_golden.py --compare inspect` → OK(아직 inspect-batch가 이 모듈을 쓰지 않는다).
- [ ] **Step 6: 커밋**

```bash
git add skills/common_lib/forms.py skills/common_lib/config_sources.py skills/common_lib/selftest.py
git commit -m "feat(common_lib): forms registry + reason prefixes + non-Boot config sources

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 7: `entry_point` kind `resident_loop` + inspect-batch 배선(runtime·form 주석, forms-probe 소비)

**REQ-IDs:** REQ-501a, REQ-501c, REQ-502a, REQ-503a, REQ-505a, REQ-505b, REQ-513b, REQ-513c, REQ-525d, REQ-594a, REQ-594b

**Files:**
- Modify: `skills/common_lib/entry_point.py`(`StartMethod.role`·`EntryPoint.kind` 주석(약 26~37행), `load_batch_map`의 kind 분기(약 105~140행)에 `resident_loop` 분기)
- Modify: `skills/common_lib/runtime_adapters/base.py`(`artifact_sha256(root)` 추가 — forms-probe 무효화용, S-I5)
- Modify: `skills/inspect-batch/cli.py`(import, `_runtime_info`, `_load_probe`, `_finish`, `--list` 주석·없음 메시지, 진입점별 주석)
- Test: `skills/common_lib/selftest.py`, `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: `forms.annotate`, `forms.add_reason`, `runtime_adapters.registry.classify`, `runtime_adapters.base.scan_project`.
- Produces:
  - `entry_point.load_batch_map`: `kind == "resident_loop"`이면 `StartMethod(start_method.class, start_method.method, "resident")` + (`start_method.loop_method`가 다르면) `StartMethod(class, loop_method, "resident")`.
  - `runtime_adapters.base.RUNTIME_JSON`·`PROBE_JSON`(경로 상수 정본, #15), `artifact_sha256(root) -> str|None`: `runtime.json`의 `jar` 파일 sha256(없으면 None).
  - `inspect-batch/cli.py`: `PROBE_JSON = Path(".bbtg/artifacts/test-env/forms-probe.json")`, `_runtime_info(root) -> dict`, `_load_probe(root) -> {"entries": {...}, "stale": bool}`(forms-probe.json 형식 = `{"jar_sha256", "resources", "entries": {이름: 결과}}`, Task 12), `_finish(entry, rt, probe) -> entry`(annotate → 진입점에 `probe` dict가 있을 때만 `probe.verified` 채움. 결과가 `verified: false`이거나 `stale`(프로브 뒤 jar가 바뀜)이면 `verified=false` + `override_unverified:`). `--list`에 진입점이 없으면 stderr 첫 줄에 `(runtime=<runtime>)`.

- [ ] **Step 1: 공통 헬퍼 + 실패하는 selftest** — `skills/inspect-batch/selftest.py`에 "공통 selftest 헬퍼"의 inspect-batch 블록을 추가하고:

```python
# ─── 4a: runtime·form 주석 (REQ-501·502·513b·c·594) ───
_rows_b = _rows(_REPO / "tests" / "springboot-batch")
check("REQ-502a: 1차 fixture 행에 runtime/form/lifecycle", sorted({(r["kind"], r.get("runtime"), r.get("form"), r.get("lifecycle")) for r in _rows_b.values()}),
      [("batch_job", "boot", "F1", "terminating"), ("runner", "boot", "F1r", "terminating")])
check("REQ-513c: 종료형 Runner(PurgeRunner)는 terminating", _rows_b["PurgeRunner"].get("lifecycle"), "terminating")
check("REQ-594a: 기존 행에 generation 키를 붙이지 않는다", any("generation" in r for r in _rows_b.values()), False)
_rc, _purge, _e = _ib("--path", str(_REPO / "tests/springboot-batch"), "--runner", "com.example.settle.runner.PurgeRunner", "--no-save")
check("REQ-502a: 진입점 분석에도 form/runtime (generation 없음)", (_purge.get("form"), _purge.get("runtime"), "generation" in _purge), ("F1r", "boot", False))
_rows_s = _rows(_REPO / "tests" / "springboot-scheduled")
check("REQ-513b: @Scheduled·Quartz 는 resident (form 불변)",
      sorted({(r["kind"], r.get("lifecycle")) for r in _rows_s.values() if r["kind"] in ("scheduled_method", "quartz_job")}),
      [("quartz_job", "resident"), ("scheduled_method", "resident")])
_rows_d = _rows(_REPO / "tests" / "springboot-dbjob")
check("REQ-502a: 3b 진입점은 form=ext, lifecycle=resident", sorted({(r.get("form"), r.get("lifecycle")) for r in _rows_d.values()}), [("ext", "resident")])
_rc, _dj, _e = _ib("--path", str(_REPO / "tests/springboot-dbjob"), "--dbjob", next(iter(_rows_d.values()))["name"], "--no-save")
check("REQ-502a: --dbjob 진입점 분석도 3b 선언 형식 form 을 4a form=ext 로 덮는다 (spec E-11)", _dj.get("form"), "ext")
_rc, _d, _err = _ib("--path", str(_FX_STATIC / "plain-java"), "--list", "--no-save")
check("REQ-501c: 진입점 없는 plain 앱 → exit 2 + runtime=plain", (_rc, "runtime=plain" in _err), (2, True))
```

  `skills/common_lib/selftest.py` entry_point 블록 끝에:

```python
with _tf.TemporaryDirectory() as _d:
    _p = Path(_d) / "r.json"
    _p.write_text(_json.dumps({"kind": "resident_loop", "name": "a.HeartbeatRunner#run", "source_file": "x", "file_stem": "heartbeat-runner-run",
                               "pascal_name": "HeartbeatRunnerRun", "start_method": {"class": "a.HeartbeatRunner", "method": "run", "loop_method": "beat"}}), encoding="utf-8")
    _ep = load_batch_map(_p)
    check("REQ-505b: resident_loop → StartMethod(role=resident) 훅 + 루프 메서드",
          [(s.class_fqn, s.method_name, s.role) for s in _ep.start_methods], [("a.HeartbeatRunner", "run", "resident"), ("a.HeartbeatRunner", "beat", "resident")])
    check("REQ-505b: resident_loop file_stem 은 scheduled_file_stem 규칙", (_ep.file_stem(), scheduled_file_stem("a.HeartbeatRunner", "run")),
          ("heartbeat-runner-run", "heartbeat-runner-run"))
```

  (`scheduled_file_stem`이 이 파일 위쪽에서 import되지 않았다면 `from common_lib.entry_point import scheduled_file_stem`을 같은 블록에 둔다.)

- [ ] **Step 2: 실패 확인** — `python3 skills/inspect-batch/selftest.py` → REQ-502a 등 FAIL(필드 없음). `python3 skills/common_lib/selftest.py` → REQ-505b FAIL.
- [ ] **Step 3: `entry_point.py`·`runtime_adapters/base.py`** — `runtime_adapters/base.py` 끝에(상단 import에 `hashlib`·`json`이 없으면 더한다):

```python
RUNTIME_JSON = ".bbtg/artifacts/test-env/runtime.json"      # 경로 상수 정본 — inspect-batch·run-batch-job·--probe-forms 가 import 한다 (#15)
PROBE_JSON = ".bbtg/artifacts/test-env/forms-probe.json"


def artifact_sha256(root):
    """runtime.json 의 jar 파일 sha256 — runtime.json·jar 가 없으면 None. forms-probe 결과가 지금 jar 에 대한 것인지 가른다(S-I5)."""
    p = Path(root) / RUNTIME_JSON
    try:
        jar = json.loads(p.read_text(encoding="utf-8")).get("jar") if p.is_file() else None
    except (OSError, ValueError):
        return None
    f = Path(root) / jar if jar else None
    return hashlib.sha256(f.read_bytes()).hexdigest() if f is not None and f.is_file() else None
```

  `entry_point.py`: `StartMethod.role` 주석 끝에 `| resident`, `EntryPoint.kind` 주석 끝에 `| resident_loop`. `load_batch_map`의 `elif kind == "db_job":` 블록 뒤에:

```python
    elif kind == "resident_loop":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "resident"))
            if sm.get("loop_method") and sm["loop_method"] != sm["method"]:
                starts.append(StartMethod(sm["class"], sm["loop_method"], "resident"))
```

- [ ] **Step 4: `inspect-batch/cli.py` 배선** — import 뒤에:

```python
from common_lib import forms  # noqa: E402
from common_lib.runtime_adapters import registry as runtime_registry  # noqa: E402
from common_lib.runtime_adapters.base import PROBE_JSON as _PROBE_REL, artifact_sha256, scan_project  # noqa: E402

PROBE_JSON = Path(_PROBE_REL)                                  # 경로 상수 정본은 runtime_adapters.base (#15)


def _runtime_info(root: Path) -> dict:
    """앱 단위 런타임 분류 (spec §4) — 모든 진입점에 같은 값을 복사한다."""
    return runtime_registry.classify(scan_project(root))


def _load_probe(root: Path) -> dict:
    """forms-probe.json → {"entries": {...}, "stale": bool}. 기록된 jar 해시가 지금 jar 와 다르면 stale (S-I5: 프로브 뒤 재빌드)."""
    p = root / PROBE_JSON
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return {}
    return {"entries": data["entries"], "stale": data.get("jar_sha256") != artifact_sha256(root)}


def _finish(entry: dict, rt: dict, probe: dict) -> dict:
    """runtime·form·lifecycle 주석(REQ-501·502) + forms-probe 결과 소비(REQ-525d)."""
    forms.annotate(entry, rt)
    result = (probe.get("entries") or {}).get(entry.get("name"))
    if isinstance(entry.get("probe"), dict) and isinstance(result, dict) and probe.get("stale"):
        entry["probe"]["verified"] = False
        forms.add_reason(entry, "override_unverified: application jar changed since forms-probe — re-run run-batch-job --probe-forms")
    elif isinstance(entry.get("probe"), dict) and isinstance(result, dict):
        entry["probe"]["verified"] = bool(result.get("verified"))
        if not result.get("verified"):
            forms.add_reason(entry, "override_unverified: forms-probe did not confirm overrides (exit %s, external_checked=%s)"
                             % (result.get("exit_code"), result.get("external_checked")))
    return entry
```

  `main()`에서 `root = Path(a.path).resolve()` 뒤에 `rt, probe = _runtime_info(root), _load_probe(root)`. `--list` 블록의 `kinds = …` 줄 **앞**에 `eps = [_finish(e, rt, probe) for e in eps]`. 진입점 없음 메시지를 다음으로 바꾼다(기존 문구는 그대로 두고 runtime만 덧붙인다 — 하네스 `_chk_none`은 "배치 진입점 없음" 부분 문자열만 본다):

```python
        if not eps:
            print("배치 진입점 없음 (runtime=%s): %s 아래에 JobBuilder(5.x) Bean, CommandLineRunner/ApplicationRunner 구현, @Scheduled 메서드, Quartz JobDetail 빈, 메시지 리스너, JobRunr @Recurring / db-scheduler Tasks 가 없습니다"
                  % (rt.get("runtime") or "unknown", src_root), file=sys.stderr)
            sys.exit(2)
```

  진입점별 분석의 `try:` 블록 바로 뒤(`prev = out_dir / …` 앞)에 `_finish(job, rt, probe)`.
- [ ] **Step 5: 통과 확인** — `python3 skills/inspect-batch/selftest.py`, `python3 skills/common_lib/selftest.py` 전부 PASS. **골든**: `python3 tests/forms_golden.py --compare inspect` → `GOLDEN OK inspect`(새 키는 모두 제외 목록 안). `python3 tests/run_tests.py` → 기존 72 green 유지(새 20케이스 중 `inspect-batch(forms-static)`의 plain-java 부분만 진전, 나머지 red).
- [ ] **Step 6: 커밋**

```bash
git add skills/common_lib/entry_point.py skills/common_lib/runtime_adapters/base.py skills/common_lib/selftest.py skills/inspect-batch/cli.py skills/inspect-batch/selftest.py
git commit -m "feat(inspect-batch): annotate runtime/form/lifecycle on every entry, consume forms-probe, resident_loop kind

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 8: F2 탐지 `detect_plain_batch.py` + inspect-batch 배선 — opus

**REQ-IDs:** REQ-501b, REQ-501d, REQ-503a, REQ-504a, REQ-504b, REQ-504c, REQ-504d1, REQ-505a, REQ-510a, REQ-510b, REQ-510c, REQ-510d, REQ-521a, REQ-525d, REQ-540a, REQ-540c, REQ-541a, REQ-594a

**Files:**
- Create: `skills/inspect-batch/detect_plain_batch.py`
- Modify: `skills/inspect-batch/cli.py`(`detect_plain_batch` 로드, `--list`의 spring 분기, `--job`의 spring 분기)
- Test: `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: `detect.analyze_job(job_name, src_root, parser, build_content)`, `detect._safety()`, `detect._user_class_source(fqn, src_root)`, `detect._source_tables(src, src_root)`, `detect._START_METHOD`, `detect._JOBPARAM_CTX`, `detect._batch_version(build)`, `detect.JobNotFound`(이상 `skills/inspect-batch/detect.py` 기존 API), `runtime_adapters.spring.import_closure`, `Spring6Adapter.entry_main`, `config_sources.scan/keys_used/overrides/entry_reasons`, `forms.add_reason`.
- Produces:
  - `detect_plain_batch.xml_jobs(project) -> {job_id: {"xml", "body", "text"}}`, `xml_rows(project) -> [row]`, `analyze_plain_job(name, src_root, parser, build, root, rt) -> dict`, `list_row(job) -> dict`, `LAST_WARNINGS`.
  - 범위 사유(G-I1·G-I2): `detect_build_system(root) != "maven"` → `build_unsupported:`, `db_url` 역할 값의 JDBC 방언이 mysql·mariadb 밖 → `dialect_unsupported:`. 외부 URL 리터럴(S-I10)은 `config_sources.entry_reasons`가 `external_url_hardcoded:`로 낸다.
  - F2 batch-map 필드: `launch.property = null`, `launch.runtime_main = {main, style, args_format, job_arg[, xml]}`, `launch.job_parameters = [이름]`, `overrides = [{key, source, via, role}]`, `probe = {"required": true, "verified": null}`, `classpath = {strategy, jar, lib_dir, checks}`(runtime.json이 있을 때 복사), `exit_code = {generator, mapping, note}`, `external_isolation = url_prefix`(base_url 역할 키가 있을 때), `generation`·`generation_reasons`.

- [ ] **Step 1: 실패하는 selftest** — `skills/inspect-batch/selftest.py` Task 7 블록 뒤에:

```python
# ─── 4a F2 탐지 (REQ-510, 503, 504, 521, 525d, 540c, 541a, 594) ───
_pl = _copy_fx(_FX_PLAIN)
_rc, _settle, _e = _ib("--path", str(_pl), "--job", "settle", "--no-save")
check("REQ-510a: settle — main·인자 형식·job_arg", (_settle.get("launch") or {}).get("runtime_main"),
      {"main": "com.example.plain.SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"})
check("REQ-510c: settle — Job 파라미터 이름 목록", (_settle.get("launch") or {}).get("job_parameters"), ["batchKey"])
check("REQ-510a: settle — 종료 코드 매핑·식별 파라미터·스텝", ((_settle.get("exit_code") or {}).get("mapping"), ((_settle.get("launch") or {}).get("identity_param") or {}).get("name"),
      [s["name"] for s in _settle.get("steps", [])]), ({"COMPLETED": 0, "otherwise": 1}, "bbtg.tid", ["settleStep"]))
check("REQ-541a: settle — partner.base-url 재정의 → url_prefix", ((_settle.get("external_isolation") or {}).get("mode"), (_settle.get("external_isolation") or {}).get("url_properties")),
      ("url_prefix", ["partner.base-url"]))
check("REQ-540a: F2 는 1차 공유 DB + bbtg.tid 모델 (db_per_test 필드 없음)", ("isolation" in _settle, (_settle.get("parallel_safety") or {}).get("verdict")), (False, "unknown"))
_rc, _arch, _e = _ib("--path", str(_pl), "--job", "archiveJob", "--no-save")
_arm = (_arch.get("launch") or {}).get("runtime_main") or {}
check("REQ-510b: archiveJob — XML·CommandLineJobRunner·이름 규칙", (_arm.get("style"), _arm.get("xml"), _arch.get("file_stem"), _arch.get("pascal_name")),
      ("command_line_job_runner", "jobs/archive-job.xml", "archiveJob", "ArchiveJob"))
check("REQ-510b: archiveJob — tasklet 클래스·테이블", ([(s.get("tasklet") or {}).get("class") for s in _arch.get("steps", [])],
      sorted(t["name"] for t in (_arch.get("parallel_safety") or {}).get("tables", []))), (["com.example.plain.tasklet.ArchiveTasklet"], ["ARCHIVE_SOURCE", "ARCHIVE_TARGET"]))
_rc, _leg, _e = _ib("--path", str(_pl), "--job", "legacyExport", "--no-save")
check("REQ-521a: legacyExport — classpath 파일 → overlay_file", sorted((o["key"], o["via"], o["role"]) for o in _leg.get("overrides", [])),
      [("legacy.db.password", "overlay_file", "db_password"), ("legacy.db.url", "overlay_file", "db_url"), ("legacy.db.user", "overlay_file", "db_user")])
_rc, _fix, _e = _ib("--path", str(_pl), "--job", "fixedMain", "--no-save")
check("REQ-510a: fixedMain — 고정 키만 → trigger_unavailable:", (_fix.get("generation"), [r.split(":")[0] for r in _fix.get("generation_reasons", [])]),
      ("unsupported", ["trigger_unavailable"]))
_rc, _none, _e = _ib("--path", str(_pl), "--job", "noSuchJob", "--no-save")
check("REQ-510a: 없는 Job → exit 1", _rc, 1)
(_pl / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_pl / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": None, "resources": {},   # runtime.json·jar 없음 → 지금 해시도 None (stale 아님)
                                                                            "entries": {"settle": {"verified": True, "exit_code": 0},
                                                                                        "strictExport": {"verified": False, "exit_code": 1}}}), encoding="utf-8")
_rc, _s2, _e = _ib("--path", str(_pl), "--job", "settle", "--no-save")
_rc, _x2, _e = _ib("--path", str(_pl), "--job", "strictExport", "--no-save")
check("REQ-525d: forms-probe 소비 — verified true 는 유지, false 는 override_unverified:",
      (_s2.get("probe"), _s2.get("generation"), _x2.get("probe"), [r.split(":")[0] for r in _x2.get("generation_reasons", [])]),
      ({"required": True, "verified": True}, "supported", {"required": True, "verified": False}, ["override_unverified"]))
check("REQ-525d: --list 도 프로브를 반영", _rows(_pl)["strictExport"].get("generation"), "unsupported")
_st = _copy_fx(_FX_PLAIN)
(_st / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_st / "target").mkdir(exist_ok=True)
(_st / "target/app.jar").write_bytes(b"rebuilt")
(_st / ".bbtg/artifacts/test-env/runtime.json").write_text(_json.dumps({"runtime": "spring", "jar": "target/app.jar"}), encoding="utf-8")
(_st / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": "0" * 64, "resources": {},
                                                                            "entries": {"settle": {"verified": True, "exit_code": 0}}}), encoding="utf-8")
_rc, _s3, _e = _ib("--path", str(_st), "--job", "settle", "--no-save")
check("REQ-525d: 프로브 뒤 jar 가 바뀌면(sha256 불일치) verified=false + override_unverified: (S-I5)",
      ((_s3.get("probe") or {}).get("verified"), any("jar changed since forms-probe" in r for r in _s3.get("generation_reasons", []))), (False, True))
_gr = _copy_fx(_FX_PLAIN)
(_gr / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
_rc, _gj, _e = _ib("--path", str(_gr), "--job", "settle", "--no-save")
check("REQ-503a: Gradle 빌드 F2 → build_unsupported: (G-I1)", [r.split(":")[0] for r in _gj.get("generation_reasons", []) if r.startswith("build_")], ["build_unsupported"])
_pd = _copy_fx(_FX_PLAIN)
_bp = _pd / "src/main/resources/batch.properties"
_bp.write_text(_bp.read_text(encoding="utf-8").replace("jdbc:mysql://localhost:3306/plaindb?connectionTimeZone=UTC", "jdbc:postgresql://localhost:5432/plaindb"), encoding="utf-8")
_rc, _pj, _e = _ib("--path", str(_pd), "--job", "settle", "--no-save")
check("REQ-503a: PostgreSQL F2 → dialect_unsupported: (G-I2)", [r.split(":")[0] for r in _pj.get("generation_reasons", []) if r.startswith("dialect_")], ["dialect_unsupported"])
for _app, _prefix in (("job-operator", "form_unknown"), ("hardcoded-jdbc", "jdbc_url_hardcoded"), ("fs-config", "config_source_dynamic"),
                      ("remote-config", "config_source_dynamic"), ("runtime-conflict", "runtime_unknown")):
    _r = list(_rows(_FX_STATIC / _app).values())
    check("REQ-503a: %s → %s:" % (_app, _prefix), sorted({(x.get("generation"), any(g.startswith(_prefix + ":") for g in x.get("generation_reasons", []))) for x in _r}),
          [("unsupported", True)])
_amb = Path(tempfile.mkdtemp()) / "amb"
_main_t = ("package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
           "public class %s { public static void main(String[] args) throws Exception { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(Cfg.class); "
           "ctx.getBean(args[0], Job.class); for (int i = 1; i < args.length; i++) { b.addString(args[i], args[i]); } } }\n")
for _rel, _body in {"pom.xml": "<project><properties><spring.version>6.1.14</spring.version></properties><dependencies><dependency><artifactId>spring-context</artifactId>"
                               "</dependency><dependency><artifactId>spring-batch-core</artifactId></dependency></dependencies></project>",
                    "src/main/java/a/Cfg.java": "package a;\nimport org.springframework.context.annotation.*;\n@Configuration\npublic class Cfg {\n"
                                                "  @Bean(name = \"j\")\n  public Job j(JobRepository r) { return new JobBuilder(\"j\", r).build(); }\n}\n",
                    "src/main/java/a/M1.java": _main_t % "M1", "src/main/java/a/M2.java": _main_t % "M2"}.items():
    (_amb / _rel).parent.mkdir(parents=True, exist_ok=True)
    (_amb / _rel).write_text(_body, encoding="utf-8")
_rc, _ambj, _e = _ib("--path", str(_amb), "--job", "j", "--no-save")
check("REQ-501d: 같은 Job 을 실행하는 main 2개 → 그 진입점만 runtime_unknown:", [r.split(":")[0] for r in _ambj.get("generation_reasons", [])], ["runtime_unknown"])
_rc, _sj, _e = _ib("--path", str(_REPO / "tests/springboot-batch"), "--job", "settlementJob", "--no-save")
check("REQ-594a: Boot Job 은 F2 필드를 갖지 않고 launch.property 불변", ("runtime_main" in (_sj.get("launch") or {}), "overrides" in _sj, "probe" in _sj,
      (_sj.get("launch") or {}).get("property")), (False, False, False, "spring.batch.job.name"))
```

- [ ] **Step 2: 실패 확인** — `python3 skills/inspect-batch/selftest.py` → REQ-510a 등 FAIL(`--job settle`이 Boot 경로).
- [ ] **Step 3: `detect_plain_batch.py`**

```python
#!/usr/bin/env python3
"""F2 — Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch 진입점 탐지 (spec §6.2).

JavaConfig Job 은 1차 detect.analyze_job 으로 스텝·테이블을 분석하고, 실행 main·인자 형식·종료 코드·설정 주입 수단을 덧붙인다.
XML Job 은 <step>/<tasklet ref>/<chunk> 의 빈 참조를 <bean id class> 로 풀어 같은 모양의 batch-map 을 만든다.
형태 리터럴(XML 태그·런처·미지원 시작 API)은 common_lib.forms 의 F2 신호에서만 읽는다(형태 lint).
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import config_sources, forms  # noqa: E402
from common_lib.coverage_tools import detect_build_system  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import AmbiguousMain, match_brace, scan_project  # noqa: E402
from common_lib.runtime_adapters.spring import import_closure  # noqa: E402

LAST_WARNINGS: list = []

_detect = sys.modules.get("ib_detect")          # cli.py 가 먼저 로드한다; 단독 import 시 아래에서 로드
if _detect is None:
    _spec = importlib.util.spec_from_file_location("ib_detect", Path(__file__).with_name("detect.py"))
    _detect = importlib.util.module_from_spec(_spec)
    sys.modules["ib_detect"] = _detect
    _spec.loader.exec_module(_detect)

_SIG = forms.FORMS["F2"].signals
_TAGS = "|".join(re.escape(t) for t in _SIG["xml_job_tags"])
_XML_JOB = re.compile(r"<(%s)\s+([^>]*?\bid\s*=\s*\"([^\"]+)\"[^>]*)>(.*?)</\1\s*>" % _TAGS, re.S)
_XML_STEP = re.compile(r"<(?:batch:)?step\s+[^>]*\bid\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</(?:batch:)?step\s*>", re.S)
_XML_TASKLET_REF = re.compile(r"<(?:batch:)?tasklet\s+[^>]*\bref\s*=\s*\"([^\"]+)\"")
_XML_CHUNK = re.compile(r"<(?:batch:)?chunk\s+([^>]*?)/?>")
_XML_ATTR = re.compile(r"([\w-]+)\s*=\s*\"([^\"]*)\"")
_XML_BEAN = re.compile(r"<bean\s+([^>]*)>")
_XML_PARAM = re.compile(r"#\{jobParameters\['([^']+)'\]\}")
_BEAN_ANN = r"@Bean\s*\(([^)]*)\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|protected\s+)?[\w<>.,\s]+?\s+%s\s*\("
_BEAN_NAME = re.compile(r"\"([^\"]+)\"")
_EXIT_MAP = re.compile(r"System\s*\.\s*exit\s*\(\s*\w+\s*\.\s*getStatus\s*\(\s*\)\s*==\s*BatchStatus\s*\.\s*COMPLETED\s*\?\s*0\s*:\s*1\s*\)")
_ADD_PARAM = re.compile(r"\.\s*add(?:String|Long|Double|Date|LocalDate|LocalDateTime|JobParameter)\s*\(")
_TABLE_PREFIX = re.compile(r"setTablePrefix\s*\(|table-prefix\s*=")
_STARTERS = re.compile(r"\b(?:%s)\b" % "|".join(re.escape(s) for s in _SIG["unsupported_starters"]))
_CLJR_EXIT = {"COMPLETED": 0, "FAILED": 1, "JOB_NOT_PROVIDED": 2, "NO_SUCH_JOB": 2, "default": 1}
_LIST_KEYS = ("kind", "name", "bean_method", "source_file", "launch", "overrides", "probe", "generation", "generation_reasons")


def xml_jobs(project) -> dict:
    out = {}
    for rel, text in sorted(project.xml.items()):
        for m in _XML_JOB.finditer(text):
            out.setdefault(m.group(3), {"xml": rel, "body": m.group(4), "text": text})
    return out


def xml_rows(project) -> list:
    res = Path(project.root) / "src" / "main" / "resources"
    return [{"kind": "batch_job", "name": jid, "xml": info["xml"], "source_file": str(res / info["xml"])} for jid, info in sorted(xml_jobs(project).items())]


def _forwards_args(body: str) -> bool:
    """main 이 args 를 도는 for 루프 안에서 JobParametersBuilder.addX 를 부르면 k=v 를 전달한다고 본다 (spec §6.2)."""
    for m in re.finditer(r"\bfor\s*\(", body):
        close = match_brace(body, m.end() - 1)
        if not re.search(r"\bargs\b", body[m.end():close]):
            continue
        brace = body.find("{", close)
        if brace >= 0 and _ADD_PARAM.search(body[brace:match_brace(body, brace) + 1]):
            return True
    return False


def _config_and_bean_name(project, job: dict):
    src = Path(job["source_file"]).resolve()
    cfg = next((fqn for fqn, f in project.files.items() if Path(f).resolve() == src), None)
    m = re.search(_BEAN_ANN % re.escape(job.get("bean_method") or "__none__"), project.classes.get(cfg, "") if cfg else "")
    name = _BEAN_NAME.search(m.group(1)) if m else None
    return cfg, (name.group(1) if name else (job.get("bean_method") or job["name"]))


def _xml_beans(text: str) -> dict:
    beans = {}
    for m in _XML_BEAN.finditer(text):
        attrs = dict(_XML_ATTR.findall(m.group(1)))
        if attrs.get("id") and attrs.get("class"):
            beans[attrs["id"]] = attrs["class"]
    return beans


def _analyze_xml_job(name: str, info: dict, project, src_root: Path) -> dict:
    S = _detect._safety()
    beans = _xml_beans(info["text"])
    steps, tables_access, issues, axes = [], {}, [], []

    def axis(pname, typ, evidence):
        if not any(a["name"] == pname for a in axes):
            axes.append({"axis": "job_parameter", "name": pname, "java_type": typ or "", "evidence": evidence})

    for sid, sbody in _XML_STEP.findall(info["body"]):
        step = {"name": sid, "type": "tasklet", "chunk_size": None}
        chunk, ref = _XML_CHUNK.search(sbody), _XML_TASKLET_REF.search(sbody)
        if chunk:
            attrs = dict(_XML_ATTR.findall(chunk.group(1)))
            step["type"] = "chunk"
            step["chunk_size"] = int(attrs["commit-interval"]) if attrs.get("commit-interval", "").isdigit() else None
            for role in ("reader", "processor", "writer"):
                cls = beans.get(attrs.get(role, ""), "")
                if not cls:
                    continue
                src = _detect._user_class_source(cls, src_root)
                step[role] = {"class": cls, "start_method": _detect._START_METHOD[role] if src else None, "bean_method": None,
                              "source_tables": _detect._source_tables(src, src_root) if src else []}
                for t in step[role]["source_tables"]:
                    tables_access[t] = "read_write"
                for typ, pname in _detect._JOBPARAM_CTX.findall(src or ""):
                    axis(pname, typ, "%s getJobParameters().get" % cls)
            issues.append("Step %s: XML chunk — 테이블 접근을 정적으로 판정하지 않음" % sid)
        elif ref:
            cls = beans.get(ref.group(1), "")
            src = _detect._user_class_source(cls, src_root)
            step["tasklet"] = {"class": cls, "start_method": "execute", "bean_method": None, "source": "",
                               "source_tables": _detect._source_tables(src, src_root) if src else []}
            for t in step["tasklet"]["source_tables"]:
                tables_access[t] = "read_write"
            for typ, pname in _detect._JOBPARAM_CTX.findall(src or ""):
                axis(pname, typ, "%s getJobParameters().get" % cls)
            issues.append("Step %s: 사용자 Tasklet %s — 테이블 접근을 정적으로 판정하지 않음" % (sid, cls or "?"))
        else:
            issues.append("Step %s: tasklet/chunk 를 해석하지 못함" % sid)
        steps.append(step)
    for pname in _XML_PARAM.findall(info["text"]):
        axis(pname, "", "%s SpEL" % info["xml"])
    if not steps:
        issues.append("Job %s 에서 Step 을 하나도 해석하지 못함" % name)
    ep = EntryPoint(kind="batch_job", name=name, source_file=str(Path(project.root) / "src" / "main" / "resources" / info["xml"]))
    job = {"kind": "batch_job", "name": name, "bean_method": None, "source_file": ep.source_file, "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(),
           "spring_batch_version": _detect._batch_version(project.build_text),
           "launch": {"property": None, "parameters_contract": {"validator": None, "required": [], "optional": [], "rejects_unknown": False}, "identity_param": None},
           "steps": steps, "parallel_hint": False, "input_axes": axes, "parallel_safety": {},
           "external_isolation": {"mode": "pending", "url_properties": [], "source": None}, "exit_code": {}, "warnings": []}
    job["parallel_safety"] = S.judge_parallel_safety(job, tables_access, issues)
    job["launch"]["identity_param"] = S.choose_identity_param(job)
    return job


def _classpath(root) -> dict:
    p = Path(root) / ".bbtg" / "artifacts" / "test-env" / "runtime.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        data = {}
    return {k: data.get(k) for k in ("strategy", "jar", "lib_dir", "checks")}


def _dialect(index: dict, ovs: list, origins) -> str:
    """db_url 역할 값의 JDBC 방언 (없으면 None)."""
    for o in ovs:
        if o.get("role") == "db_url":
            m = re.match(r"jdbc:(\w+):", (config_sources.resolve(index, o["key"], origins) or {}).get("value") or "")
            if m:
                return m.group(1)
    return None


def list_row(job: dict) -> dict:
    row = {k: job[k] for k in _LIST_KEYS if job.get(k) is not None}
    if "launch" in row:
        row["launch"] = {"runtime_main": job["launch"]["runtime_main"]} if job["launch"].get("runtime_main") else {}
    return row


def analyze_plain_job(name: str, src_root: Path, parser, build: str, root, rt: dict) -> dict:
    """F2 진입점 batch-map (spec §6.1·§6.2). 없는 Job 이면 detect.JobNotFound (cli 가 exit 1)."""
    LAST_WARNINGS.clear()
    project = scan_project(root)
    adapter = (registry.by_runtime(rt.get("runtime") or "spring") or registry.by_runtime("spring"))()
    xmls = xml_jobs(project)
    if name in xmls:
        job = _analyze_xml_job(name, xmls[name], project, src_root)
        entry = {"name": name, "job_arg": name, "xml": xmls[name]["xml"]}
        origins, texts = {"xml:" + xmls[name]["xml"]}, [xmls[name]["text"]]
    else:
        job = _detect.analyze_job(name, src_root, parser, build)
        job["launch"]["property"] = None
        cfg, job_arg = _config_and_bean_name(project, job)
        entry = {"name": name, "job_arg": job_arg, "config_class": cfg}
        closure = import_closure(project, cfg) if cfg else set()
        origins = {str(project.files[c]) for c in closure}
        texts = [project.classes[c] for c in sorted(closure)]
    job["launch"]["job_parameters"] = sorted({a["name"] for a in job.get("input_axes", []) if a.get("axis") == "job_parameter"})
    job.setdefault("generation", "supported")
    job.setdefault("generation_reasons", [])
    job["probe"] = {"required": True, "verified": None}
    job["exit_code"] = {"generator": "none", "note": "main 이 종료 코드를 BatchStatus 에 매핑하지 않음 — 비0 exit 를 기대하지 않는다"}
    job["classpath"] = _classpath(root)
    for reason in forms.scope_reasons(detect_build_system(Path(root)), None):   # G-I1: 4a 의 classpath 수집·패키징은 Maven 전용 (문구 정본 forms, #15)
        forms.add_reason(job, reason)
    try:
        main = adapter.entry_main(project, entry)
    except AmbiguousMain as exc:
        forms.add_reason(job, "runtime_unknown: %s" % exc)
        return job
    if main is None:
        starters = sorted(m.fqn for m in project.mains if _STARTERS.search(m.body))
        why = ("launched only via %s (%s)" % ("/".join(_SIG["unsupported_starters"]), ", ".join(starters))) if starters else "no main launches job %s" % name
        forms.add_reason(job, "form_unknown: " + why)
        return job
    job["launch"]["runtime_main"] = main.to_json()
    main_src = next((m for m in project.mains if m.fqn == main.main), None)
    if main_src is not None:
        origins.add(str(main_src.path))
        texts.append(project.classes.get(main.main, ""))
    if main.style == "command_line_job_runner":
        job["exit_code"] = {"generator": _SIG["launcher_simple"], "mapping": dict(_CLJR_EXIT),
                            "note": "SimpleJvmExitCodeMapper (spring-batch-core 5.1) — exit 1 이 FAILED 인지 기동 실패인지는 상관 행 유무로 가른다"}
    elif main_src is not None and _EXIT_MAP.search(main_src.body):
        job["exit_code"] = {"generator": "System.exit", "mapping": {"COMPLETED": 0, "otherwise": 1}, "note": "main 의 System.exit(status == COMPLETED ? 0 : 1)"}
    if main.style != "command_line_job_runner" and (main_src is None or not _forwards_args(main_src.body)):
        forms.add_reason(job, "trigger_unavailable: main does not forward key=value args to JobParameters (%s)" % main.main)
    index = config_sources.scan(project)
    ovs = config_sources.overrides(index, config_sources.keys_used(texts), adapter, origins)
    job["overrides"] = ovs
    for reason in config_sources.entry_reasons(index, origins, ovs):
        forms.add_reason(job, reason)
    for reason in forms.scope_reasons(None, _dialect(index, ovs, origins)):   # G-I2: 프로브·메타 DDL 이 MySQL 계열 전용
        forms.add_reason(job, reason)
    urls = [o["key"] for o in ovs if o["role"] == "base_url"]
    if urls:
        job["external_isolation"] = {"mode": "url_prefix", "url_properties": urls, "source": "config_sources"}
    if any(_TABLE_PREFIX.search(t or "") for t in texts):
        job["warnings"].append("Spring Batch 메타 테이블 접두 변경(tablePrefix)은 지원하지 않는다 — 기본 BATCH_ 테이블로 판정한다")
    return job
```

- [ ] **Step 4: `cli.py` 배선** — `_load` 목록에 `detect_plain_batch = _load("detect_plain_batch")`. `main()`의 `--list` 블록에서 `eps = [_finish(…)]` **앞**에:

```python
        if rt.get("runtime") == "spring":          # F2: JavaConfig Job 행을 F2 판정 행으로 바꾸고 XML Job 행을 더한다 (Boot 출력은 그대로)
            rows = [detect_plain_batch.list_row(detect_plain_batch.analyze_plain_job(e["name"], src_root, parser, build, root, rt))
                    if e["kind"] == "batch_job" else e for e in eps]
            rows += [detect_plain_batch.list_row(detect_plain_batch.analyze_plain_job(x["name"], src_root, parser, build, root, rt))
                     for x in detect_plain_batch.xml_rows(scan_project(root))]
            eps = rows
```

  진입점별 분석의 마지막 `else:` 줄을 다음으로 바꾼다:

```python
        elif a.job and rt.get("runtime") == "spring":
            job = detect_plain_batch.analyze_plain_job(a.job, src_root, parser, build, root, rt)
        else:
            job = detect.analyze_job(a.job, src_root, parser, build) if a.job else detect.analyze_runner(a.runner, src_root, parser)
```

  `rt = _runtime_info(root)`는 Task 7에서 `--list` 분기 앞에 이미 계산된다. `--list`의 `warnings`에 `list(detect_plain_batch.LAST_WARNINGS)`를 더한다.
- [ ] **Step 5: 통과 확인** — `python3 skills/inspect-batch/selftest.py` 전부 PASS. `python3 tests/forms_golden.py --compare inspect` → OK. 형태 lint(S-I11): `python3 -c "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; print([h for h in lint.scan_forms('.') if 'detect_plain_batch' in h[0]])"` → `[]`(형태 리터럴은 처음부터 `_SIG[...]`로만 쓴다 — 히트가 있으면 이 task에서 고친다). `python3 tests/run_tests.py --fixture spring-batch-plain` → `inspect-batch(forms-*)` 6케이스 PASS(`prepare-test-env(forms-plain)`는 Task 10). `python3 tests/run_tests.py --fixture forms-static` → `inspect-batch(forms-static)`은 F6a 앱(Task 9) 때문에 아직 FAIL — 출력에서 Spring 앱 5개(runtime-conflict·remote-config·job-operator·hardcoded-jdbc·fs-config)와 plain-java가 기대 사유를 내는지 눈으로 확인한다.
- [ ] **Step 6: 커밋**

```bash
git add skills/inspect-batch/detect_plain_batch.py skills/inspect-batch/cli.py skills/inspect-batch/selftest.py
git commit -m "feat(inspect-batch): F2 non-Boot Spring Batch detection (JavaConfig main + XML CommandLineJobRunner)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 9: F6a 탐지 `detect_resident.py` + `--resident` + render — opus

**REQ-IDs:** REQ-501a, REQ-502a, REQ-502b, REQ-503a, REQ-505a, REQ-513a, REQ-513b, REQ-513c, REQ-513d, REQ-513e, REQ-540a, REQ-540b, REQ-541a, REQ-542a, REQ-542b, REQ-542c

**Files:**
- Create: `skills/inspect-batch/detect_resident.py`
- Modify: `skills/inspect-batch/cli.py`(`--resident`, `--list`의 boot 분기·runner 행 대체·차단 사유, `kinds.resident_loop`), `skills/inspect-batch/render.py`(`_resident_markdown`)
- Test: `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: `detect_sched._index(src_root, parser) -> [_Cls]`(`_Cls.fqn/name/path/src/masked/annots/implements/jc/method(name)`, 메서드 dict `name/annotations/params/ret/signature/body`), `detect_sched._FIELD_TYPE`, `_load_props(root)`, `_quartz_jobs(classes, src_root)`, `_injection(root, build, warnings)`, `_coexisting_scheduled(classes, skip_key)`, `_coexisting_quartz(jobs, props, skip_key)`, `_disable_overrides(pub, internal)`, `_method_tables(cls, method, classes, src_root)`, `_isolation(root, classes, props, build, target_cls, shedlock_ds, quartz_present, forced, warnings)`, `_parallel_safety(tables)`, `_pascal(text)`, `detect_sched._detect`(= `ib_detect`: `_resolve_type`, `_sql_literals`, `_DB_CALL`, `JobNotFound`), `entry_point.scheduled_file_stem`, `config_sources.role_of`, `forms.add_reason`.
- Produces:
  - `detect_resident.analyze_resident(name, src_root, parser, build, root, isolation=None) -> dict`, `scan_resident(src_root, parser, root, build, batch_jobs=()) -> {"rows": [...], "blocked": {key: reason}, "runner_fqns": set}`, `apply_blocking(rows, blocked)`(앱 전체 사유는 `resident_loop`·`runner`·`scheduled_method`·`batch_job`·`quartz_job`에), `list_row(job)`, `blocking(loops, classes, batch_jobs=()) -> dict`(키 `"*"` = 앱 전체(inline 초기화 메서드 루프), `"runner:<fqn>"`, `"batch_job:<name>"`(순서 0 Batch 자동 실행 노드 — S-I4 옵션 (a)), 그 밖은 진입점 이름).
  - F6a batch-map(spec §6.1·§6.3): `kind="resident_loop"`, `name="<FQN>#<method>"`, `file_stem`, `pascal_name`, `start_method{class, method, loop_method, signature, async, transactional}`, `loop{hook: runner|post_construct|ready, threading: threaded|inline, pattern, order, period{source{key, default}|null, literal_ms}}`, `observe{target, others, window_s=60, min_effects=1}`, `effects{tables[{name(원래 대소문자), access}], url_properties}`, `trigger{kind="resident.loop", paths=["property"], prefer="property", property_path="supported", overrides=[무력화 인자…], service, period_override}`, `cohabitants[{name, form, controllable, disable_args?, effects, blocked_by}]`, `cohabitants_uncontrolled[이름]`, `coexisting`(2차 가드 입력), `injection`, `isolation`(2차 `_isolation`), `parallel_safety`(대문자 테이블), `external_isolation`, `overrides[{key, source, via="cli_arg", role}]`, `generation`, `generation_reasons`, `warnings`.

- [ ] **Step 1: 실패하는 selftest** — `skills/inspect-batch/selftest.py` Task 8 블록 뒤에:

```python
# ─── 4a F6a 탐지 (REQ-513, 540, 541a, 542) ───
_RP = "com.example.resident.loop."
_res = _copy_fx(_FX_RES)
_rc, _hb, _e = _ib("--path", str(_res), "--resident", _RP + "HeartbeatRunner#run", "--no-save")
check("REQ-513a: HeartbeatRunner — Runner threaded 루프, heartbeat INSERT", ((_hb.get("loop") or {}).get("hook"), (_hb.get("loop") or {}).get("threading"),
      (_hb.get("start_method") or {}).get("loop_method"), (_hb.get("observe") or {}).get("target")),
      ("runner", "threaded", "beat", {"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}))
check("REQ-513d: 주기 = @Value 키", ((_hb.get("loop") or {}).get("period") or {}).get("source"), {"key": "app.heartbeat.period-ms", "default": "120000"})
check("REQ-542c: 무력화 불가·효과 안 겹침 → cohabitants_uncontrolled 기록, generation supported",
      (sorted(_hb.get("cohabitants_uncontrolled") or []), _hb.get("generation")), ([_RP + "MetricsReporter#onReady", _RP + "OutboxPoller#start"], "supported"))
check("REQ-542a: 외부화 @Scheduled 동거 → 무력화 인자 + trigger.overrides", ([(c.get("controllable"), c.get("disable_args")) for c in _hb.get("cohabitants", [])
      if c["name"].endswith("CleanupScheduler#purge")], "--app.cleanup.cron=-" in ((_hb.get("trigger") or {}).get("overrides") or [])), ([(True, ["--app.cleanup.cron=-"])], True))
check("REQ-540a: 상주형 = 테스트별 스키마(db_per_test)", ((_hb.get("isolation") or {}).get("mode"), _hb.get("file_stem"), _hb.get("pascal_name")),
      ("db_per_test", "heartbeat-runner-run", "HeartbeatRunnerRun"))
_rc, _ob, _e = _ib("--path", str(_res), "--resident", _RP + "OutboxPoller#start", "--no-save")
check("REQ-513e: OutboxPoller — @PostConstruct+submit, UPDATE 상수 조건, 외부 URL 프로퍼티",
      ((_ob.get("loop") or {}).get("hook"), (_ob.get("loop") or {}).get("threading"), (_ob.get("observe") or {}).get("target"), (_ob.get("effects") or {}).get("url_properties")),
      ("post_construct", "threaded", {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}, ["partner.base-url"]))
check("REQ-541a: F6a 외부 URL → url_prefix + cli_arg 재정의", ((_ob.get("external_isolation") or {}).get("mode"),
      sorted((o["key"], o["via"]) for o in _ob.get("overrides", []))), ("url_prefix", [("partner.base-url", "cli_arg"), ("spring.datasource.url", "cli_arg")]))
_rc, _mr, _e = _ib("--path", str(_res), "--resident", _RP + "MetricsReporter#onReady", "--no-save")
check("REQ-513a: MetricsReporter — Ready inline 루프", ((_mr.get("loop") or {}).get("hook"), (_mr.get("loop") or {}).get("threading"), (_mr.get("observe") or {}).get("target", {}).get("table")),
      ("ready", "inline", "metrics_snapshot"))
_rr = _rows(_res)
check("REQ-505a·REQ-502b: --list — F6a 3 + F6b 1, runner 행 없음", sorted((r["kind"], r.get("form")) for r in _rr.values()),
      [("resident_loop", "F6a"), ("resident_loop", "F6a"), ("resident_loop", "F6a"), ("scheduled_method", "F6b")])
_rc, _rl, _e = _ib("--path", str(_res), "--list", "--no-save")
check("REQ-505a: kinds.resident_loop = 3, runner = 0", ((_rl.get("kinds") or {}).get("resident_loop"), (_rl.get("kinds") or {}).get("runner")), (3, 0))
for _app, _target, _prefix in (("overlap-loops", "*", "coexisting_conflict"), ("runner-inline", "com.example.st.TickerListener#onReady", "trigger_unavailable"),
                               ("postconstruct-inline", "*", "trigger_unavailable"), ("ready-ready-unordered", "*", "trigger_unavailable"),
                               ("read-only-loop", "*", "trigger_unavailable")):
    _r = _rows(_FX_STATIC / _app)
    _pick = list(_r.values()) if _target == "*" else [_r.get(_target, {})]
    check("REQ-503a·REQ-542b: %s → %s:" % (_app, _prefix), sorted({(x.get("generation"), any(g.startswith(_prefix + ":") for g in x.get("generation_reasons", []))) for x in _pick}),
          [("unsupported", True)])
check("REQ-513a: runner-inline — 앞선 inline Runner 자신은 지원", _rows(_FX_STATIC / "runner-inline").get("com.example.st.PumpRunner#run", {}).get("generation"), "supported")
_deep = Path(tempfile.mkdtemp()) / "deep"
for _rel, _body in {"pom.xml": "<project><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent></project>",
                    "src/main/java/a/App.java": "package a;\n@SpringBootApplication\npublic class App { public static void main(String[] args) { SpringApplication.run(App.class, args); } }\n",
                    "src/main/java/a/DeepRunner.java": "package a;\n@Component\npublic class DeepRunner implements ApplicationRunner {\n"
                    "  private final JdbcTemplate jdbcTemplate;\n  public DeepRunner(JdbcTemplate j) { this.jdbcTemplate = j; }\n"
                    "  @Override public void run(ApplicationArguments args) { helper(); }\n  private void helper() { deeper(); }\n"
                    "  private void deeper() { while (true) { jdbcTemplate.update(\"INSERT INTO t (x) VALUES (1)\"); } }\n}\n",
                    "src/main/java/a/Ticker.java": "package a;\n@Component\npublic class Ticker implements ApplicationRunner {\n"
                    "  private final JdbcTemplate jdbcTemplate;\n  public Ticker(JdbcTemplate j) { this.jdbcTemplate = j; }\n"
                    "  @Override public void run(ApplicationArguments args) { new Thread(this::tick).start(); }\n"
                    "  private void tick() { while (true) { jdbcTemplate.update(\"INSERT INTO tick_log (x) VALUES (1)\"); try { Thread.sleep(2000); } catch (InterruptedException e) { return; } } }\n}\n"}.items():
    (_deep / _rel).parent.mkdir(parents=True, exist_ok=True)
    (_deep / _rel).write_text(_body, encoding="utf-8")
_dr = _rows(_deep)
check("REQ-513c: 루프가 2단계 깊은 헬퍼에 있는 Runner 는 종료형 F1r 로 남는다 (Review Focus 5)",
      ((_dr.get("DeepRunner") or {}).get("kind"), (_dr.get("DeepRunner") or {}).get("form"), (_dr.get("DeepRunner") or {}).get("lifecycle"), "a.DeepRunner#run" in _dr),
      ("runner", "F1r", "terminating", False))
_rc, _tk, _e = _ib("--path", str(_deep), "--resident", "a.Ticker#run", "--no-save")
check("REQ-513d: 주기 하드코딩 → literal_ms", ((_tk.get("loop") or {}).get("period") or {}), {"source": None, "literal_ms": 2000})
_pg = _copy_fx(_FX_RES)
_yml = _pg / "src/main/resources/application.yml"
_yml.write_text(_yml.read_text(encoding="utf-8").replace("jdbc:mysql://localhost:3306/residentdb?connectionTimeZone=UTC", "jdbc:postgresql://localhost:5432/residentdb"), encoding="utf-8")
_rc, _pgj, _e = _ib("--path", str(_pg), "--resident", _RP + "HeartbeatRunner#run", "--no-save")
check("REQ-540b: PostgreSQL → lock 격리 + 사유 기록", ((_pgj.get("isolation") or {}).get("mode"), "postgresql" in ((_pgj.get("isolation") or {}).get("reason") or "")), ("lock", True))
_inj = _copy_fx(_FX_RES)
_cs = _inj / "src/main/java/com/example/resident/schedule/CleanupScheduler.java"
_cs.write_text(_cs.read_text(encoding="utf-8").replace('@Scheduled(cron = "${app.cleanup.cron}")', '@Scheduled(cron = "0 0 3 * * *")'), encoding="utf-8")
(_inj / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_inj / ".bbtg/artifacts/test-env/scheduled-startup.json").write_text(_json.dumps({"injection_ok": True, "launcher_class": "x.L", "loader_path": "/bbtg"}), encoding="utf-8")
_rc, _ij, _e = _ib("--path", str(_inj), "--resident", _RP + "HeartbeatRunner#run", "--no-save")
check("REQ-542a: 하드코딩 @Scheduled 동거 + 주입 가능 → controllable, scheduled-inject 로 기동",
      ([c.get("controllable") for c in _ij.get("cohabitants", []) if c["name"].endswith("CleanupScheduler#purge")], (_ij.get("trigger") or {}).get("service")), ([True], "scheduled-inject"))
_BLK = ('package com.example.settle;\nimport org.springframework.boot.ApplicationArguments;\nimport org.springframework.boot.ApplicationRunner;\n'
        'import org.springframework.core.annotation.Order;\nimport org.springframework.jdbc.core.JdbcTemplate;\nimport org.springframework.stereotype.Component;\n'
        '@Component\n%s\npublic class BlockerRunner implements ApplicationRunner {\n  private final JdbcTemplate jdbcTemplate;\n'
        '  public BlockerRunner(JdbcTemplate j) { this.jdbcTemplate = j; }\n'
        '  @Override public void run(ApplicationArguments args) { while (true) { jdbcTemplate.update("INSERT INTO blocker_log (x) VALUES (1)"); } }\n}\n')
_bo = _copy_fx(_REPO / "tests/springboot-batch")
(_bo / "src/main/java/com/example/settle/BlockerRunner.java").write_text(_BLK % "@Order(-1)", encoding="utf-8")
_bor = [r for r in _rows(_bo).values() if r["kind"] == "batch_job"]
check("REQ-513a·REQ-503a: 순서 -1 inline Runner 루프 → 순서 0 Batch 자동 실행이 막혀 batch_job 전부 trigger_unavailable: (S-I4)",
      (bool(_bor), all(r.get("generation") == "unsupported" and any("blocked by inline runner loop" in g for g in r.get("generation_reasons", [])) for r in _bor)),
      (True, True))
_rc, _boj, _e = _ib("--path", str(_bo), "--job", _bor[0]["name"] if _bor else "x", "--no-save")
check("REQ-503a: 진입점 분석(--job)도 같은 차단 사유", any("blocked by inline runner loop" in g for g in _boj.get("generation_reasons", [])), True)
_bl = _copy_fx(_REPO / "tests/springboot-batch")
(_bl / "src/main/java/com/example/settle/BlockerRunner.java").write_text(_BLK % "", encoding="utf-8")
check("REQ-513a: @Order 없는(최저 순서) inline Runner 루프는 순서 0 Batch 자동 실행을 막지 않는다",
      sorted({r.get("generation", "supported") for r in _rows(_bl).values() if r["kind"] == "batch_job"}), ["supported"])   # 지원 행에는 generation 키가 없다 (T7 규칙, #3)
_INIT = ('package %s;\nimport jakarta.annotation.PostConstruct;\nimport org.springframework.jdbc.core.JdbcTemplate;\nimport org.springframework.stereotype.Component;\n'
         '@Component\npublic class InitLoop {\n  private final JdbcTemplate jdbcTemplate;\n  public InitLoop(JdbcTemplate j) { this.jdbcTemplate = j; }\n'
         '  @PostConstruct void init() { while (true) { jdbcTemplate.update("INSERT INTO init_log (x) VALUES (1)"); } }\n}\n')


def _with_init_loop(fixture: str) -> dict:
    """기존 fixture 사본 + inline 초기화 메서드 루프 클래스 하나 → --list 행 (원본 fixture·골든은 그대로)."""
    d = _copy_fx(_REPO / "tests" / fixture)
    pkg_dir = next(p for p in (d / "src/main/java").rglob("*.java")).parent
    (pkg_dir / "InitLoop.java").write_text(_INIT % pkg_dir.relative_to(d / "src/main/java").as_posix().replace("/", "."), encoding="utf-8")
    return _rows(d)


check("REQ-503a: inline 초기화 메서드 루프 → quartz_job·scheduled_method 전부 trigger_unavailable: (S-I4, 사전 점검 #4)",
      sorted({(r["kind"], r.get("generation")) for r in _with_init_loop("springboot-scheduled").values() if r["kind"] in ("quartz_job", "scheduled_method")}),
      [("quartz_job", "unsupported"), ("scheduled_method", "unsupported")])
check("REQ-503a: inline 초기화 메서드 루프 → batch_job·runner(F1·F1r)도 trigger_unavailable: (spec E-4)",
      sorted({(r["kind"], r.get("generation")) for r in _with_init_loop("springboot-batch").values() if r["kind"] in ("batch_job", "runner")}),
      [("batch_job", "unsupported"), ("runner", "unsupported")])
_rc, _b0, _e = _ib("--path", str(_REPO / "tests/springboot-batch"), "--list", "--no-save")
check("REQ-594a: 기존 Boot fixture 에 resident_loop 키·행 없음", ("resident_loop" in (_b0.get("kinds") or {}), any(r["kind"] == "resident_loop" for r in _b0.get("entry_points", []))), (False, False))
```

- [ ] **Step 2: 실패 확인** — `python3 skills/inspect-batch/selftest.py` → `--resident` 인자 오류(exit 2)로 FAIL.
- [ ] **Step 3: `detect_resident.py`**

```python
#!/usr/bin/env python3
"""F6a — Boot 앱이 기동 직후 시작해 스스로 끝나지 않는 루프 (spec §6.3).

후보(초기화 메서드 · Runner.run · Ready 리스너) → 루프(본문, 또는 스레드 인계 람다·메서드 참조. 1단계 호출까지)
→ 기동 차단 그래프 → 관측 대상(observe.target) → 동거 작업(무력화 가능 여부·효과 겹침).
형태 리터럴(어노테이션·인터페이스·이벤트 이름)은 common_lib.forms 의 F6a 신호에서만 읽는다(형태 lint).
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import config_sources, entry_point, forms  # noqa: E402
from common_lib.runtime_adapters.base import match_brace  # noqa: E402

LAST_WARNINGS: list = []
WINDOW_S, MIN_EFFECTS = 60, 1
LOWEST = 2 ** 31 - 1                 # @Order 없음 = Ordered.LOWEST_PRECEDENCE
_SIG = forms.FORMS["F6a"].signals


def _load_ds():
    mod = sys.modules.get("ib_detect_sched")             # cli.py 가 먼저 로드한다; 단독 import 시 여기서
    if mod is None:
        spec = importlib.util.spec_from_file_location("ib_detect_sched", Path(__file__).with_name("detect_sched.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["ib_detect_sched"] = mod
        spec.loader.exec_module(mod)
    return mod


_ds = _load_ds()
_detect = _ds._detect


def _ann(name: str):
    return re.compile(r"@(?:[\w.]+\.)?%s\b" % re.escape(name))


_POST = _ann(_SIG["post_construct"])
_PRE_DESTROY = _ann(_SIG["pre_destroy"])
_EVENT = re.compile(r"@(?:[\w.]+\.)?%s\s*\(\s*(?:classes\s*=\s*|value\s*=\s*)?\{?\s*(?:[\w.]+\.)?%s\s*\.\s*class"
                    % (re.escape(_SIG["event_listener"]), re.escape(_SIG["ready_event"])))
_APP_LISTENER = re.compile(r"\b%s\s*<\s*(?:[\w.]+\.)?%s\s*>" % (re.escape(_SIG["app_listener"]), re.escape(_SIG["ready_event"])))
_ORDER = re.compile(r"@(?:[\w.]+\.)?%s\s*\(\s*(?:value\s*=\s*)?(-?\d+)\s*\)" % re.escape(_SIG["order"]))
_LOOP = re.compile(r"\bwhile\s*\(\s*true\s*\)|\bfor\s*\(\s*;\s*;\s*\)"
                   r"|\bwhile\s*\(\s*!\s*Thread\s*\.\s*currentThread\s*\(\s*\)\s*\.\s*isInterrupted\s*\(\s*\)\s*\)|\bwhile\s*\(\s*(\w+)\s*\)")
_HANDOFF = re.compile(r"\bnew\s+Thread\s*\(|\.\s*(?:submit|execute)\s*\(|\bCompletableFuture\s*\.\s*runAsync\s*\(")
_SLEEP = re.compile(r"(?:Thread\s*\.\s*sleep|TimeUnit\s*\.\s*(\w+)\s*\.\s*sleep)\s*\(\s*([^()]+?)\s*\)")
_VALUE_FIELD = re.compile(r"@Value\s*\(\s*\"\$\{([^}:]+)(?::([^}]*))?\}\"\s*\)\s*(?:private\s+|protected\s+|public\s+)?(?:final\s+)?[\w<>]+\s+(\w+)")
_SQL_INSERT = re.compile(r"\bINSERT\s+(?:IGNORE\s+)?INTO\s+[`\"]?(\w+)", re.I)
_SQL_UPDATE = re.compile(r"\bUPDATE\s+[`\"]?(\w+)[`\"]?\s+SET\s+(.*?)(?:\bWHERE\b|$)", re.I | re.S)
_SQL_DELETE = re.compile(r"\bDELETE\s+FROM\s+[`\"]?(\w+)", re.I)
_SQL_FROM = re.compile(r"\bFROM\s+[`\"]?(\w+)", re.I)
_CONST_SET = re.compile(r"^\s*(\w+)\s*=\s*('(?:[^']|'')*'|-?\d+)\s*$")
_TS_SET = re.compile(r"^\s*(\w+)\s*=\s*(?:NOW|CURRENT_TIMESTAMP|SYSDATE|UTC_TIMESTAMP|LOCALTIMESTAMP)\b", re.I)
_URL_SUFFIX = re.compile(r"\b\w*(?:[Uu]rl|URL)\w*\s*\+\s*\"(/[^\"]*)\"")
_HTTP_VERB = re.compile(r"\.\s*(POST|PUT|PATCH|DELETE|GET)\s*\(|\b(post|put|patch|delete|get)For\w+\s*\(")
_LIST_KEYS = ("kind", "name", "source_file", "file_stem", "loop", "observe", "effects", "cohabitants_uncontrolled", "generation", "generation_reasons")


def _order(text: str):
    m = _ORDER.search(text or "")
    return int(m.group(1)) if m else None


def _candidates(classes) -> list:
    """(hook, cls, method, order): 초기화 메서드 · Runner.run · Ready 리스너 (spec §6.3). 어노테이션·인터페이스 이름은 _SIG 에서만 읽는다."""
    out = []
    for cls in classes:
        runner = bool(set(cls.implements) & set(_SIG["runners"]))
        cls_order = _order(cls.annots)
        for m in cls.methods:
            ann = " ".join(m["annotations"])
            if _POST.search(ann):
                out.append(("post_construct", cls, m, cls_order))
            elif runner and m["name"] == "run":
                out.append(("runner", cls, m, cls_order))
            elif _EVENT.search(ann):
                out.append(("ready", cls, m, _order(ann) if _order(ann) is not None else cls_order))
            elif m["name"] == "onApplicationEvent" and _APP_LISTENER.search(cls.src):
                out.append(("ready", cls, m, cls_order))
    return out


def _running_flag(var: str, cls) -> bool:
    if not re.search(r"\bboolean\s+%s\b" % re.escape(var), cls.masked):
        return False
    writers = [mm for mm in cls.methods if re.search(r"\b%s\s*=\s*false\b" % re.escape(var), mm["body"])]
    return all(_PRE_DESTROY.search(" ".join(mm["annotations"])) for mm in writers)


def _loop_pattern(text: str, cls):
    for m in _LOOP.finditer(text or ""):
        if m.group(1) is None:
            s = m.group(0)
            return "while_true" if "true" in s else ("for_ever" if s.startswith("for") else "while_not_interrupted")
        if _running_flag(m.group(1), cls):
            return "while_flag"
    return None


def _same_class_calls(text: str, cls, exclude) -> list:
    out = []
    for name in dict.fromkeys(re.findall(r"(?<![.\w])(\w+)\s*\(", text or "")):
        mm = cls.method(name)
        if mm is not None and mm is not exclude:
            out.append(mm)
    return out


def _handoffs(body: str, cls) -> list:
    """후보 본문의 스레드 인계 → [(인계된 코드, 루프 메서드 이름|None)]: 람다 본문 또는 this::m / X::m 메서드 본문."""
    out = []
    for h in _HANDOFF.finditer(body):
        open_idx = h.end() - 1
        args = body[open_idx + 1:match_brace(body, open_idx)]
        lam = re.search(r"->\s*\{", args)
        if lam:
            b = args.index("{", lam.start())
            out.append((args[b + 1:match_brace(args, b)], None))
            continue
        ref = re.search(r"\b\w+\s*::\s*(\w+)", args)
        if ref and cls.method(ref.group(1)) is not None:
            out.append((cls.method(ref.group(1))["body"], ref.group(1)))
    return out


def _find_loop(cls, m):
    """(threading, loop_method, scope, pattern) 또는 None — 인계된 코드·본문과 그 1단계 같은 클래스 호출까지만 본다(spec §14)."""
    for scope, label in _handoffs(m["body"], cls):
        pat = _loop_pattern(scope, cls)
        if pat:
            return "threaded", label or m["name"], scope, pat
        for callee in _same_class_calls(scope, cls, m):
            pat = _loop_pattern(callee["body"], cls)
            if pat:
                return "threaded", callee["name"], callee["body"], pat
    pat = _loop_pattern(m["body"], cls)
    if pat:
        return "inline", m["name"], m["body"], pat
    for callee in _same_class_calls(m["body"], cls, m):
        pat = _loop_pattern(callee["body"], cls)
        if pat:
            return "inline", callee["name"], callee["body"], pat
    return None


def _loops(classes) -> list:
    out = []
    for hook, cls, m, order in _candidates(classes):
        found = _find_loop(cls, m)
        if found is None:
            continue
        threading, loop_method, scope, pattern = found
        out.append({"name": "%s#%s" % (cls.fqn, m["name"]), "cls": cls, "method": m, "hook": hook, "order": order,
                    "threading": threading, "loop_method": loop_method, "scope": scope, "pattern": pattern})
    return out


def _scope_texts(scope: str, cls, classes, src_root) -> list:
    """루프 범위 + 1단계 호출(같은 클래스 메서드, 필드 타입 협력 객체의 메서드) → [(cls, text)]."""
    out = [(cls, scope)] + [(cls, mm["body"]) for mm in _same_class_calls(scope, cls, None)]
    field_types = {}
    for typ, var in _ds._FIELD_TYPE.findall(cls.masked):
        field_types.setdefault(var, typ)
    by_fqn = {c.fqn: c for c in classes}
    for var, called in dict.fromkeys(re.findall(r"\b(\w+)\s*\.\s*(\w+)\s*\(", scope or "")):
        typ = field_types.get(var)
        target = by_fqn.get(_detect._resolve_type(typ, cls.jc, src_root)) if typ else None
        if target is None or target is cls:
            continue
        mm = target.method(called)
        if mm is not None:
            out.append((target, mm["body"]))
    return out


def _split_set(clause: str) -> list:
    return [p for p in re.split(r",(?![^(]*\))", clause or "") if p.strip()]


def _effects(texts, src_root) -> dict:
    eff = {"order": [], "kinds": {}, "predicate": {}, "ts": {}, "db_calls": False}

    def add(t, kind):
        if t not in eff["kinds"]:
            eff["order"].append(t)
            eff["kinds"][t] = set()
        eff["kinds"][t].add(kind)

    for c, text in texts:
        if _detect._DB_CALL.search(text or ""):
            eff["db_calls"] = True
        for sql, verb in _detect._sql_literals(text):
            for t in _SQL_INSERT.findall(sql):
                add(t, "insert")
            for t, clause in _SQL_UPDATE.findall(sql):
                add(t, "update")
                for part in _split_set(clause):
                    const, ts = _CONST_SET.match(part), _TS_SET.match(part)
                    if const and t not in eff["predicate"]:
                        eff["predicate"][t] = "%s = %s" % (const.group(1), const.group(2))
                    if ts and t not in eff["ts"]:
                        eff["ts"][t] = ts.group(1)
            for t in _SQL_DELETE.findall(sql):
                add(t, "delete")
            if verb == "select":
                for t in _SQL_FROM.findall(sql):
                    add(t, "read")
        mapper_acc = {}                                        # MyBatis 매퍼 호출(2차 _direct_tables) — SQL 리터럴로 이미 잡힌 테이블은 건너뛴다
        _ds._direct_tables(text or "", c, src_root, mapper_acc)
        for t, a in mapper_acc.items():
            if t.lower() not in {x.lower() for x in eff["kinds"]}:
                add(t, {"read": "read", "insert": "insert"}.get(a, "update"))
    return eff


def _url_props(texts) -> list:
    keys = []
    for c, _t in texts:
        for k, _d, _f in _VALUE_FIELD.findall(c.src):
            if config_sources.role_of(k) == "base_url" and k not in keys:
                keys.append(k)
    return keys


def _url_call(texts):
    for _c, text in texts:
        suffix = _URL_SUFFIX.search(text or "")
        verb = _HTTP_VERB.search(text or "")
        if suffix or verb:
            return ((verb.group(1) or verb.group(2)).upper() if verb else "ANY"), (suffix.group(1) if suffix else "")
    return "ANY", ""


def _target(eff: dict, urls: list, url_call):
    writes = [t for t in eff["order"] if eff["kinds"][t] & {"insert", "update"}]
    inserts = [t for t in writes if "insert" in eff["kinds"][t]]
    if inserts:
        return {"kind": "db_write", "table": inserts[0], "access": "insert", "predicate": None}, [t for t in writes if t != inserts[0]]
    for t in writes:
        pred = eff["predicate"].get(t) or (("%s IS NOT NULL" % eff["ts"][t]) if t in eff["ts"] else None)
        if pred:
            return {"kind": "db_write", "table": t, "access": "update", "predicate": pred}, [x for x in writes if x != t]
    if urls:
        method, suffix = url_call
        return {"kind": "wiremock", "url_property": urls[0], "method": method, "path_suffix": suffix}, []
    return None, writes


def _period(scope: str, cls) -> dict:
    s = _SLEEP.search(scope or "")
    if not s:
        return {"source": None, "literal_ms": None}
    unit, expr = s.group(1), s.group(2).strip()
    if re.fullmatch(r"\d+L?", expr):
        return {"source": None, "literal_ms": int(expr.rstrip("L")) * _ds._UNIT_MS.get(unit or "MILLISECONDS", 1)}
    for k, d, f in _VALUE_FIELD.findall(cls.src):
        if f == expr:
            return {"source": {"key": k, "default": d or None}, "literal_ms": None}
    return {"source": None, "literal_ms": None}


def _effects_json(eff: dict, urls: list) -> dict:
    return {"tables": [{"name": t, "access": "+".join(sorted(eff["kinds"][t]))} for t in eff["order"]], "url_properties": urls}


def _ps_access(kinds: set) -> str:
    return "insert" if kinds == {"insert"} else ("read" if kinds == {"read"} else "read_write")


def _runner_nodes(classes, loops) -> list:
    by_cls = {l["cls"].fqn: l for l in loops if l["hook"] == "runner"}
    out = []
    for c in classes:
        if set(c.implements) & set(_SIG["runners"]):
            l = by_cls.get(c.fqn)
            out.append((l["name"] if l else "runner:" + c.fqn, l["order"] if l else _order(c.annots)))
    return out


BATCH_AUTORUN_ORDER = 0             # Boot Batch 자동 실행 Runner 의 순서 (spec §6.3 표 — 1차 F1 테스트는 실행 시 자동 실행을 켠다)


def blocking(loops, classes, batch_jobs=()) -> dict:
    """inline 루프가 막는 진입점 → 사유 (spec §6.3 표 + 정오표 E-4). "*" = 앱 전체(inline 초기화 메서드 루프 — batch_job·quartz_job 포함).
    batch_jobs: 앱의 Batch Job 이름 — 순서 0 의 Batch 자동 실행 Runner 노드("batch_job:<이름>")로 넣어, 순서가 그 앞(≤ 0)인 inline Runner 루프가 막는다."""
    blocked = {}
    inline = [l for l in loops if l["threading"] == "inline"]
    pc = sorted(l["name"] for l in inline if l["hook"] == "post_construct")
    if pc:
        blocked["*"] = "trigger_unavailable: inline @%s loop blocks context refresh: %s" % (_SIG["post_construct"], ", ".join(pc))
        return blocked
    runners = _runner_nodes(classes, loops) + [("batch_job:" + n, BATCH_AUTORUN_ORDER) for n in batch_jobs]
    readies = [(l["name"], l["order"]) for l in loops if l["hook"] == "ready"]
    for l in inline:
        mine = l["order"] if l["order"] is not None else LOWEST
        if l["hook"] == "runner":
            for key, order in runners:
                if key != l["name"] and (order if order is not None else LOWEST) >= mine:
                    blocked.setdefault(key, "trigger_unavailable: blocked by inline runner loop %s" % l["name"])
            for key, _o in readies:
                blocked.setdefault(key, "trigger_unavailable: blocked by inline runner loop %s" % l["name"])
        elif l["hook"] == "ready":
            for key, order in readies:
                if key != l["name"] and (order if order is not None else LOWEST) >= mine:
                    blocked.setdefault(key, "trigger_unavailable: blocked by inline ready-listener loop %s" % l["name"])
    return blocked


def _row_key(row: dict) -> str:
    kind = row.get("kind")
    if kind == "runner":
        return "runner:" + (row.get("fqn") or (row.get("runner") or {}).get("class") or row.get("name", ""))
    if kind == "batch_job":
        return "batch_job:" + row.get("name", "")
    return row.get("name", "")


def apply_blocking(rows: list, blocked: dict) -> None:
    app = blocked.get("*")
    for row in rows:
        reason = blocked.get(_row_key(row)) or (app if row.get("kind") in ("resident_loop", "runner", "scheduled_method", "batch_job", "quartz_job") else None)
        if reason:
            forms.add_reason(row, reason)


def _cohabitants(me, loops, classes, src_root, sched_internals, quartz_jobs, injection, blocked) -> tuple:
    coh, disable, service = [], [], "scheduled"
    for l in loops:
        if l is me:
            continue
        texts = _scope_texts(l["scope"], l["cls"], classes, src_root)
        eff, urls = _effects(texts, src_root), _url_props(texts)
        coh.append({"name": l["name"], "form": "F6a", "controllable": False, "effects": _effects_json(eff, urls), "blocked_by": blocked.get(l["name"]),
                    "_unknown": eff["db_calls"] and not eff["order"] and not urls})
    loop_runners = {l["cls"].fqn for l in loops if l["hook"] == "runner"}
    for c in classes:
        if set(c.implements) & set(_SIG["runners"]) and c.fqn not in loop_runners and c.method("run") is not None:
            texts = _scope_texts(c.method("run")["body"], c, classes, src_root)
            eff, urls = _effects(texts, src_root), _url_props(texts)
            coh.append({"name": "runner:" + c.fqn, "form": "F1r", "controllable": False, "effects": _effects_json(eff, urls),
                        "blocked_by": blocked.get("runner:" + c.fqn), "_unknown": eff["db_calls"] and not eff["order"] and not urls})
    by_fqn = {c.fqn: c for c in classes}
    for item in sched_internals:
        fqn, _h, mname = item["name"].partition("#")
        c = by_fqn.get(fqn)
        tables = _ds._method_tables(c, c.method(mname), classes, src_root) if c is not None and c.method(mname) is not None else []
        pub = item["triggers"][0][0]
        if pub["kind"] == "scheduled.externalized":
            args = list(dict.fromkeys(a for p, i in item["triggers"] for a in _ds._disable_overrides(p, i)))
            coh.append({"name": item["name"], "form": "F6b", "controllable": True, "disable_args": args,
                        "effects": {"tables": tables, "url_properties": []}, "blocked_by": None})
            disable += args
        else:
            ok = injection.get("supported") is True
            coh.append({"name": item["name"], "form": "F6c", "controllable": ok, "effects": {"tables": tables, "url_properties": []}, "blocked_by": None,
                        "_unknown": not tables})
            if ok:
                service = "scheduled-inject"
    for job in quartz_jobs:
        coh.append({"name": job["key"], "form": "F4", "controllable": True, "disable_args": ["--spring.quartz.auto-startup=false"],
                    "effects": {"tables": [], "url_properties": []}, "blocked_by": None})
    return coh, disable, service


def _overlaps(target: dict, coh: dict) -> bool:
    if coh.get("_unknown"):
        return True
    if target["kind"] == "db_write":
        return target["table"].lower() in {t["name"].lower() for t in coh["effects"]["tables"] if t.get("access") not in ("read", None)}
    return target.get("url_property") in coh["effects"]["url_properties"]


def _build(me, loops, classes, src_root, build, root, isolation, blocked) -> dict:
    cls, m = me["cls"], me["method"]
    warnings = []
    texts = _scope_texts(me["scope"], cls, classes, src_root)
    eff, urls = _effects(texts, src_root), _url_props(texts)
    target, others = _target(eff, urls, _url_call(texts))
    period = _period(me["scope"], cls)
    props = _ds._load_props(root)
    quartz_jobs = _ds._quartz_jobs(classes, src_root)
    injection = _ds._injection(root, build, warnings)
    sched_entries, sched_internals = _ds._coexisting_scheduled(classes, None)
    quartz_entries, _qi = _ds._coexisting_quartz(quartz_jobs, props, None)
    coh, disable, service = _cohabitants(me, loops, classes, src_root, sched_internals, quartz_jobs, injection, blocked)
    overrides = [{"key": "spring.datasource.url", "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "db_url"}]
    overrides += [{"key": u, "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "base_url"} for u in urls]
    if period.get("source"):
        overrides.append({"key": period["source"]["key"], "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "period"})
    trigger = {"kind": "resident.loop", "attribute": None, "value": None, "property": None, "default": None, "zone": None, "zone_property": None,
               "prefer": "property", "paths": ["property"], "property_path": "supported", "unsupported_reason": None, "alternatives": [],
               "extra_await_seconds": 0, "overrides": list(dict.fromkeys(disable + ["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"])),
               "service": service, "period_override": ("--%s=${PERIOD_MS}" % period["source"]["key"]) if period.get("source") else None}
    ps_tables = [{"name": t.upper(), "access": _ps_access(eff["kinds"][t])} for t in eff["order"]]
    job = {"kind": "resident_loop", "name": me["name"], "source_file": str(cls.path),
           "file_stem": entry_point.scheduled_file_stem(cls.name, m["name"]), "pascal_name": _ds._pascal(cls.name) + _ds._pascal(m["name"]),
           "start_method": {"class": cls.fqn, "method": m["name"], "loop_method": me["loop_method"], "signature": m["signature"], "async": False, "transactional": False},
           "loop": {"hook": me["hook"], "threading": me["threading"], "pattern": me["pattern"], "order": me["order"], "period": period},
           "observe": {"target": target, "others": others, "window_s": WINDOW_S, "min_effects": MIN_EFFECTS},
           "effects": _effects_json(eff, urls), "trigger": trigger,
           "cohabitants": [{k: v for k, v in c.items() if not k.startswith("_")} for c in coh],
           "cohabitants_uncontrolled": sorted(c["name"] for c in coh if not c["controllable"]),
           "coexisting": sched_entries + quartz_entries, "injection": injection,
           "isolation": _ds._isolation(root, classes, props, build, cls, None, bool(quartz_jobs) or "quartz" in (build or "").lower(), isolation, warnings),
           "parallel_safety": _ds._parallel_safety(ps_tables), "input_axes": [],
           "external_isolation": {"mode": "url_prefix" if urls else "none", "url_properties": urls, "source": "detect_resident"},
           "overrides": overrides, "generation": "supported", "generation_reasons": [], "warnings": warnings}
    reason = blocked.get(me["name"]) or blocked.get("*")
    if reason:
        forms.add_reason(job, reason)
    if target is None:
        forms.add_reason(job, "trigger_unavailable: no observable effect in loop %s (reads only, or no DB/HTTP write within 1 call level)" % me["name"])
    else:
        for c in coh:
            if not c["controllable"] and _overlaps(target, c):
                forms.add_reason(job, "coexisting_conflict: %s may write the same effect (%s)" % (c["name"], target.get("table") or target.get("url_property")))
    return job


def list_row(job: dict) -> dict:
    return {k: job[k] for k in _LIST_KEYS if k in job}


def analyze_resident(name: str, src_root: Path, parser, build: str, root, isolation=None) -> dict:
    LAST_WARNINGS.clear()
    classes = _ds._index(src_root, parser)
    loops = _loops(classes)
    me = next((l for l in loops if l["name"] == name or l["name"].endswith("." + name)), None)
    if me is None:
        raise _detect.JobNotFound("Resident loop not found: %s" % name)
    return _build(me, loops, classes, src_root, build, Path(root), isolation, blocking(loops, classes))


def scan_resident(src_root: Path, parser, root, build: str, batch_jobs=()) -> dict:
    LAST_WARNINGS.clear()
    classes = _ds._index(src_root, parser)
    loops = _loops(classes)
    blocked = blocking(loops, classes, batch_jobs)
    rows = [list_row(_build(l, loops, classes, src_root, build, Path(root), None, blocked)) for l in loops]
    return {"rows": rows, "blocked": blocked, "runner_fqns": {l["cls"].fqn for l in loops if l["hook"] == "runner"}}
```

  `_ds._direct_tables(body, cls, src_root, acc)`는 본문 SQL 리터럴과 매퍼 호출을 대문자 테이블 이름으로 `acc`에 모은다. 관측 대상은 SQL에 쓴 대소문자 그대로여야 하므로(Linux MySQL은 테이블 이름 대소문자를 구분한다) SQL 리터럴은 위 정규식으로 원래 대소문자를 얻고, 매퍼로만 보이는 테이블만 `_direct_tables` 결과로 덧붙인다.

- [ ] **Step 4: `cli.py` 배선** — `_load` 목록에 `detect_resident = _load("detect_resident")`. 상호 배타 그룹에 `g.add_argument("--resident", help="시작 시 무한루프 진입점 FQN#method (F6a)")`. `--list` 블록에서 `eps = [_finish(…)]` **앞**(spring 분기 다음)에:

```python
        if rt.get("runtime") == "boot":            # F6a: 루프 Runner 는 resident_loop 행으로 바꾸고, inline 루프가 막는 진입점에 사유를 단다
            res = detect_resident.scan_resident(src_root, parser, root, build, batch_jobs=[e["name"] for e in eps if e["kind"] == "batch_job"])
            eps = [e for e in eps if not (e["kind"] == "runner" and e.get("fqn") in res["runner_fqns"])] + res["rows"]
            detect_resident.apply_blocking(eps, res["blocked"])
```

  `kinds` 계산 뒤(메시지 리스너·db_job과 같은 방식):

```python
        residents = sum(1 for e in eps if e["kind"] == "resident_loop")
        if residents:                                   # 기존 fixture 의 kinds 에는 키가 없다 (REQ-594)
            kinds["resident_loop"] = residents
```

  진입점별 분석의 `if a.dbjob:` 앞에:

```python
        if a.resident:
            job = detect_resident.analyze_resident(a.resident, src_root, parser, build, root, isolation=a.isolation)
        elif a.dbjob:
```

  (기존 `if a.dbjob:`를 `elif`로 바꾼다.) 그리고 `_finish(job, rt, probe)` 바로 뒤에 Boot 앱의 Runner·`@Scheduled` 진입점도 차단 사유를 받도록:

```python
    if rt.get("runtime") == "boot" and job.get("kind") in ("runner", "scheduled_method", "batch_job", "quartz_job"):
        jobs = [job["name"]] if job.get("kind") == "batch_job" else []
        detect_resident.apply_blocking([job], detect_resident.scan_resident(src_root, parser, root, build, batch_jobs=jobs)["blocked"])
```

  `--list`의 `warnings`에 `list(detect_resident.LAST_WARNINGS)`.
- [ ] **Step 5: `render.py`** — `to_markdown`의 첫 분기 앞에 `if job.get("kind") == "resident_loop": return _resident_markdown(job)`, 그리고:

```python
def _resident_markdown(job: dict) -> str:
    """시작 시 무한루프 진입점 (kind resident_loop, F6a) — 트리거 대신 관측 대상·동거 작업을 보여 준다."""
    lp, ob, sm = job.get("loop") or {}, job.get("observe") or {}, job.get("start_method") or {}
    t = ob.get("target") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: resident_loop (F6a)", "- source_file: %s" % job.get("source_file"),
         "- file_stem: %s" % job.get("file_stem"), "- start_method: %s.%s (loop %s)" % (sm.get("class"), sm.get("method"), sm.get("loop_method")),
         "- loop: hook=%s, threading=%s, pattern=%s, period=%s" % (lp.get("hook"), lp.get("threading"), lp.get("pattern"), lp.get("period")),
         "- generation: %s%s" % (job.get("generation"), (" — " + "; ".join(job.get("generation_reasons") or [])) if job.get("generation_reasons") else ""), ""]
    L += ["## 관측 대상", ""]
    L += _table(["항목", "값"], [["kind", t.get("kind")], ["table", t.get("table")], ["access", t.get("access")], ["predicate", t.get("predicate")],
                               ["url_property", t.get("url_property")], ["window_s", ob.get("window_s")], ["min_effects", ob.get("min_effects")]])
    L += ["", "## 동거 작업", ""]
    L += _table(["name", "form", "controllable", "disable_args", "blocked_by"],
                [[c.get("name"), c.get("form"), c.get("controllable"), ", ".join(c.get("disable_args") or []), c.get("blocked_by")] for c in job.get("cohabitants", [])])
    L += ["", "프로퍼티 경로 overrides:", ""] + ["- `%s`" % o for o in (job.get("trigger") or {}).get("overrides", [])] + [""]
    return "\n".join(L) + "\n"
```

- [ ] **Step 6: 통과 확인** — `python3 skills/inspect-batch/selftest.py` 전부 PASS. 형태 lint(S-I11): `python3 -c "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; print([h for h in lint.scan_forms('.') if 'detect_resident' in h[0]])"` → `[]`. `python3 tests/forms_golden.py --compare inspect` → OK(S-I4의 Batch 자동 실행 노드는 inline 루프가 있을 때만 사유를 만들고, 기존 fixture에 루프가 없으므로 골든 불변 — 골든이 깨지면 그 fixture의 어떤 메서드가 후보·루프로 잡혔는지 보고 탐지 규칙을 고친다). `python3 tests/run_tests.py --fixture springboot-resident` → `inspect-batch(resident-*)` 4케이스 PASS. `python3 tests/run_tests.py --fixture forms-static` → `inspect-batch(forms-static)` PASS.
- [ ] **Step 7: 커밋**

```bash
git add skills/inspect-batch/detect_resident.py skills/inspect-batch/cli.py skills/inspect-batch/render.py skills/inspect-batch/selftest.py
git commit -m "feat(inspect-batch): F6a resident loop detection, startup blocking graph, observe target, cohabitants

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 10: `prepare-test-env` — 비 Boot 렌더링 `render_plain.py` + 샌드박스 네트워크 + `--resolve-classpath` + `runtime.json`

**REQ-IDs:** REQ-503a, REQ-526a, REQ-526b, REQ-526c, REQ-526d, REQ-523b, REQ-540a

**Files:**
- Create: `skills/prepare-test-env/render_plain.py`
- Modify: `skills/prepare-test-env/cli.py`(`TestEnvDetector.__init__`의 `resolve_classpath`·`cp_runner`, `detect_runtime`, `analyze`의 비 Boot 섹션, `save_runtime`, `__main__`의 `--resolve-classpath`·exit 2), `skills/inspect-batch/detect_sched.py`의 `_isolation`(약 743행 — `runtime.json`·`forms-probe.json`을 test-env 산출물로 세지 않게)
- Test: `skills/prepare-test-env/selftest.py`

**Interfaces:**
- Consumes: `runtime_adapters.registry.classify/by_id`, `NonBootAdapter.classpath_strategy(project, jar, resolve=…, runner=…)`, `compose_entrypoint`, `config_sources.scan/role_of`, `startup_probe.find_app_jar`, `cli._compose_head(db_type, launcher_class, db_name, db_user, db_password, publish_ports=True)`(기존).
- Produces:
  - `render_plain`: `SANDBOX = "bbtg-sandbox"`, `render_dockerfile(runtime: dict, artifact_file: str) -> str`, `render_batch_service(entrypoint: list) -> str`, `attach_sandbox(head: str) -> str`(db·wiremock 블록 두 곳에 `networks: [default, bbtg-sandbox]`, 못 찾으면 `ValueError`), `render_compose(head, entrypoint) -> str`.
  - prepare-test-env 출력(비 Boot 앱만): `runtime = {runtime, adapter, build, db_type, strategy, jar, lib_dir, runtime_path, checks{…, resolved}, container_db{url, user, password}, wiremock_url, entrypoint}`. 4a 범위 밖(Maven 아님·MySQL/MariaDB 아님)이면 `runtime = {runtime, adapter, build, db_type, unsupported: [build_unsupported:…, dialect_unsupported:…]}`만 쓰고 레시피·classpath 판정(mvn 실행)을 하지 않는다(G-I1·G-I2), `recipes.compose_batch_plain`, `recipes.dockerfile_batch_plain`, 파일 `.bbtg/artifacts/test-env/runtime.json`(= `runtime` 섹션). Boot 앱 출력은 바이트 단위로 그대로(REQ-526c).
  - CLI: `--resolve-classpath`(실제 jar 판정 + copy-dependencies). 실패(`ClasspathError`, 샌드박스 렌더링 `ValueError`) 또는 `runtime.unsupported` → stderr에 사유 + exit 2(`runtime.json`은 사유와 함께 저장 — run-batch-job·`--probe-forms`가 exit 3으로 읽는다).

- [ ] **Step 1: 실패하는 selftest** — `skills/prepare-test-env/selftest.py` 끝(요약 앞)에(cli 모듈은 이 파일 29행의 기존 별칭 `pte`):

```python
# ─── 4a 비 Boot 컨테이너화 (REQ-526) ───
import importlib.util as _ilu  # noqa: E402
_rp_spec = _ilu.spec_from_file_location("pte_render_plain", Path(__file__).resolve().parent / "render_plain.py")
render_plain = _ilu.module_from_spec(_rp_spec)
_rp_spec.loader.exec_module(render_plain)
_REPO = Path(__file__).resolve().parents[2]
_head = pte._compose_head("mysql", "", "plaindb", "plain_user", "plain_pass")
_cmp = render_plain.render_compose(_head, ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"])
check("REQ-526d: db·wiremock 은 default + bbtg-sandbox, batch 는 bbtg-sandbox 만, 네트워크는 internal",
      (_cmp.count("    networks: [default, bbtg-sandbox]\n"), "    networks: [bbtg-sandbox]\n" in _cmp, _cmp.endswith("networks:\n  bbtg-sandbox: { internal: true }\n")), (2, True, True))
check("REQ-526a: 엔트리포인트·JaCoCo 볼륨·JAVA_TOOL_OPTIONS 치환", ('entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]' in _cmp,
      '"./jacoco-agent:/jacoco"' in _cmp, "JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}" in _cmp, "profiles: [batch]" in _cmp), (True, True, True, True))
try:
    render_plain.attach_sandbox("services:\n  other:\n    image: x\n")
    _sb_err = False
except ValueError:
    _sb_err = True
check("REQ-526d: db·wiremock 없는 머리 → ValueError", _sb_err, True)
check("REQ-526a: Dockerfile — copy_dependencies 는 lib 복사, runnable_jar 는 jar 만",
      (render_plain.render_dockerfile({"strategy": "copy_dependencies"}, "plain-batch-1.0.0-SNAPSHOT.jar"), render_plain.render_dockerfile({"strategy": "runnable_jar"}, "p.jar")),
      ("FROM eclipse-temurin:17-jre\nCOPY target/plain-batch-1.0.0-SNAPSHOT.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n", "FROM eclipse-temurin:17-jre\nCOPY target/p.jar /app/app.jar\n"))
_pdet = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain")
_pout = _pdet.analyze()
check("REQ-526a: spring-batch-plain → runtime 섹션(정적 예측)", ((_pout.get("runtime") or {}).get("runtime"), (_pout.get("runtime") or {}).get("strategy"),
      ((_pout.get("runtime") or {}).get("checks") or {}).get("resolved"), (_pout.get("runtime") or {}).get("container_db")),
      ("spring", "copy_dependencies", False, {"url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "user": "plain_user", "password": "plain_pass"}))
check("REQ-526a: recipes.compose_batch_plain·dockerfile_batch_plain", ("bbtg-sandbox" in ((_pout.get("recipes") or {}).get("compose_batch_plain") or ""),
      (_pout.get("recipes") or {}).get("dockerfile_batch_plain")), (True, "FROM eclipse-temurin:17-jre\nCOPY target/plain-batch-1.0.0-SNAPSHOT.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n"))
check("REQ-526c: Boot fixture 출력에 runtime 키 없음", "runtime" in pte.TestEnvDetector(_REPO / "tests" / "springboot-batch").analyze(), False)
_gdet = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain")
_gdet.build_system = "gradle"
_gsec = _gdet.detect_runtime({"type": "mysql"})
check("REQ-526a: Gradle 비 Boot → unsupported build_unsupported:, classpath 판정 없음 (G-I1)",
      ([u.split(":")[0] for u in _gsec.get("unsupported", [])], "strategy" in _gsec), (["build_unsupported"], False))
_psec = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain").detect_runtime({"type": "postgresql"})
check("REQ-526a: PostgreSQL 비 Boot → unsupported dialect_unsupported: (G-I2)",
      ([u.split(":")[0] for u in _psec.get("unsupported", [])], _psec.get("db_type")), (["dialect_unsupported"], "postgresql"))
_calls = []


def _fake_cp_runner(cmd, cwd, timeout=900):
    _calls.append(cmd)
    return 0, ""


_pres = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain", resolve_classpath=True)
_pres.cp_runner = _fake_cp_runner
_rsec = _pres.detect_runtime({"type": "mysql"})
check("REQ-526a: --resolve-classpath — jar 없음 → copy-dependencies 실행, resolved=true", (_rsec["strategy"], _rsec["checks"]["resolved"], _calls[-1][:2]),
      ("copy_dependencies", True, ["mvn", "-q"]))
```

  (`TestEnvDetector(..., resolve_classpath=True)`의 `detect_runtime(db)`는 `cp_runner`가 있으면 그것을 `classpath_strategy(..., runner=…)`에 넘긴다.)

- [ ] **Step 2: 실패 확인** — `python3 skills/prepare-test-env/selftest.py` → `render_plain.py` 없음.
- [ ] **Step 3: `render_plain.py`**

```python
"""비 Boot batch 서비스·Dockerfile·샌드박스 네트워크 렌더링 (spec §7.2·§7.3).

이 모듈은 런타임 lint 대상이다 — Boot 로더·패키징 리터럴을 쓰지 않는다. db·wiremock 머리는 cli._compose_head 가 만든 것을 받는다.
비 Boot batch 서비스는 외부 송신이 막힌 bbtg-sandbox(internal) 네트워크에만 붙는다 — 설정 주입이 실패해도 원래 DB·실제 외부 시스템에 닿지 않는다.
/bbtg-overlay 는 classpath 맨 앞 항목이다. 기본 볼륨을 두지 않는다(JVM 은 없는 classpath 항목을 무시하고, 실행기가 run -v 로 테스트별 디렉터리를 붙인다).
"""
from __future__ import annotations

SANDBOX = "bbtg-sandbox"


def render_dockerfile(runtime: dict, artifact_file: str) -> str:
    lines = ["FROM eclipse-temurin:17-jre", "COPY target/%s /app/app.jar" % artifact_file]
    if runtime.get("strategy") == "copy_dependencies":
        lines.append("COPY target/bbtg-lib /app/lib")
    return "\n".join(lines) + "\n"


def _yaml_list(items) -> str:
    return "[" + ", ".join('"%s"' % x for x in items) + "]"


def render_batch_service(entrypoint: list) -> str:
    return ("  batch:\n"
            "    build: { context: .., dockerfile: docker/Dockerfile }\n"
            "    profiles: [batch]\n"
            "    restart: \"no\"\n"
            "    depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }\n"
            "    environment:\n"
            "      TZ: UTC\n"
            "      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n"
            "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n"
            "    networks: [%s]\n"
            "    entrypoint: %s\n" % (SANDBOX, _yaml_list(entrypoint)))


def attach_sandbox(head: str) -> str:
    out = []
    for line in head.splitlines(keepends=True):
        out.append(line)
        if line in ("  db:\n", "  wiremock:\n"):
            out.append("    networks: [default, %s]\n" % SANDBOX)
    text = "".join(out)
    if text.count("    networks: [default, %s]\n" % SANDBOX) != 2:
        raise ValueError("compose 머리에서 db·wiremock 서비스를 찾지 못함 — 샌드박스 네트워크를 붙일 수 없어 비 Boot 서비스를 만들지 않는다")
    return text


def render_compose(head: str, entrypoint: list) -> str:
    return attach_sandbox(head) + render_batch_service(entrypoint) + "networks:\n  %s: { internal: true }\n" % SANDBOX
```

- [ ] **Step 4: `cli.py` 변경** — 파일 상단 import 뒤에:

```python
from common_lib import config_sources, forms  # noqa: E402
from common_lib.runtime_adapters import registry as runtime_registry  # noqa: E402
from common_lib.runtime_adapters.base import ClasspathError, scan_project  # noqa: E402
from common_lib.startup_probe import find_app_jar  # noqa: E402
import importlib.util as _ilu  # noqa: E402
_rp_spec = _ilu.spec_from_file_location("pte_render_plain", Path(__file__).resolve().parent / "render_plain.py")
render_plain = _ilu.module_from_spec(_rp_spec)
_rp_spec.loader.exec_module(render_plain)


def container_url(url: str) -> str:
    """원래 JDBC URL 의 host:port 를 compose db 서비스로 바꾼다 (DB 이름·쿼리는 유지)."""
    m = re.match(r"(jdbc:(\w+)://)[^/]+(/.*)$", url or "")
    if not m:
        return url or ""
    return "%s%s%s" % (m.group(1), "db:5432" if m.group(2) == "postgresql" else "db:3306", m.group(3))
```

  `TestEnvDetector.__init__` 시그니처 끝에 `resolve_classpath: bool = False`를 더하고 본문에 `self.resolve_classpath = resolve_classpath`, `self.cp_runner = None`. 메서드 추가:

```python
    def detect_runtime(self, db: dict):
        """비 Boot 앱의 runtime 섹션 (spec §7.1·§7.3). Boot·미정이면 None (Boot 산출물은 바뀌지 않는다, REQ-526c).
        resolve_classpath=False 는 빌드 전 정적 예측, True 는 실제 jar 판정 + copy-dependencies (실패 시 ClasspathError)."""
        if self.build_system == "unknown":            # __init__ 기본값 — load() 전에 직접 불려도 실제 빌드 판정을 쓴다 (#5). 바깥에서 정한 값은 유지
            self.load()
        project = scan_project(self.root)
        rt = runtime_registry.classify(project)
        if rt["runtime"] in (None, "boot"):
            return None
        adapter = runtime_registry.by_id(rt["adapter"])()
        roles = {}
        for s in config_sources.scan(project)["sources"]:
            for k, v in s["values"].items():
                role = config_sources.role_of(k)
                if role in ("db_url", "db_user", "db_password") and role not in roles and v:
                    roles[role] = v
        m = re.match(r"jdbc:(\w+):", roles.get("db_url") or db.get("url") or "")
        dialect = db.get("type") or (m.group(1) if m else "mysql")
        section = {"runtime": rt["runtime"], "adapter": rt["adapter"], "build": self.build_system, "db_type": dialect}
        unsupported = forms.scope_reasons(self.build_system, dialect)   # G-I1·G-I2 — 범위·문구 정본은 forms (#15)
        if unsupported:
            section["unsupported"] = unsupported           # 레시피·classpath 판정(mvn 실행)을 하지 않는다
            return section
        kw = {"resolve": self.resolve_classpath}
        if self.cp_runner is not None:
            kw["runner"] = self.cp_runner
        cp = adapter.classpath_strategy(project, find_app_jar(self.root), **kw)
        section.update(cp.to_json())
        section.update({"container_db": {"url": container_url(db.get("url") or roles.get("db_url") or ""),
                                         "user": db.get("username") or roles.get("db_user"),
                                         "password": db.get("password") or roles.get("db_password")},
                        "wiremock_url": "http://wiremock:8080", "entrypoint": adapter.compose_entrypoint(cp)})
        return section
```

  `analyze()`의 `return result` 바로 앞에:

```python
        runtime = self.detect_runtime(db) if (result.get("batch") or {}).get("present") else None   # F2(배치가 있는 비 Boot 앱)에만 (#20)
        if runtime is not None:          # 비 Boot 앱에만 새 키 — Boot 산출물은 바이트 단위로 불변 (REQ-526c)
            result["runtime"] = runtime
        if runtime is not None and not runtime.get("unsupported"):     # 범위 밖이면 비 Boot 레시피를 만들지 않는다 (G-I1·G-I2)
            name = re.search(r"jdbc:\w+://[^/]+/(\w+)", runtime["container_db"]["url"] or "")
            head = _compose_head(db.get("type") or "mysql", "", name.group(1) if name else "appdb",
                                 runtime["container_db"]["user"] or "app_user", runtime["container_db"]["password"] or "app_pass")
            result.setdefault("recipes", {}).update({
                "compose_batch_plain": render_plain.render_compose(head, runtime["entrypoint"]),
                "dockerfile_batch_plain": render_plain.render_dockerfile(runtime, result["project"]["artifact_file"])})
```

  `save_artifact` 뒤에:

```python
def save_runtime(result: dict, project_root: Path):
    """비 Boot 앱이면 .bbtg/artifacts/test-env/runtime.json (run-batch-job·inspect-batch 가 읽는다)."""
    if "runtime" in result:
        path = project_root / ".bbtg/artifacts" / "test-env" / "runtime.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result["runtime"], indent=2, ensure_ascii=False), encoding="utf-8")
        print("[Runtime saved] %s" % path)
```

  `__main__`에 `parser.add_argument("--resolve-classpath", action="store_true", help="비 Boot 앱: 빌드된 jar 로 실행 jar 판정 + copy-dependencies 폴백 (먼저 mvn package)")`, 그리고 분석 호출을 감싼다:

```python
    detector = TestEnvDetector(root, args.kafka_host_port, args.rabbit_host_port, args.rabbit_mgmt_host_port, resolve_classpath=args.resolve_classpath)
    try:
        result = detector.analyze()
    except (ClasspathError, ValueError) as exc:          # copy-dependencies 실패·샌드박스 렌더링 불가 → 비 Boot 서비스를 만들지 않는다 (spec §7.3·§11)
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(2)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    save_artifact(result, root)
    save_runtime(result, root)
    if args.resolve_classpath and (result.get("runtime") or {}).get("unsupported"):
        print("ERROR: %s" % "; ".join(result["runtime"]["unsupported"]), file=sys.stderr)
        sys.exit(2)
```

  `detect_sched._isolation`(약 743행)의 `env_files` 제외 튜플에 `"runtime.json", "forms-probe.json"`을 더한다(test-env 산출물이 여럿이라고 오인하지 않게):

```python
    env_files = sorted(f for f in env_dir.glob("*.json") if f.name not in ("scheduled-startup.json", "listener-startup.json", "dbjob-startup.json",
                                                                          "runtime.json", "forms-probe.json")) if env_dir.is_dir() else []
```

  비 Boot 앱은 메타 스키마 자동 초기화가 없다 — `detect_batch(db)`가 만든 `batch.schema_init.provision_required`가 비 Boot에서 `true`인지 확인하고, 아니면 `analyze()`에서 `runtime is not None`일 때 `result["batch"]["schema_init"]["provision_required"] = True`로 둔다(spec §6.2 "배치 인프라").
- [ ] **Step 5: 통과 확인** — `python3 skills/prepare-test-env/selftest.py` PASS. `python3 tests/forms_golden.py --compare env` → `GOLDEN OK env`. `python3 tests/run_tests.py --fixture spring-batch-plain` → 7/7. `python3 tests/run_selftests.py --skill inspect-batch` → 기존 수 이상 PASS.
- [ ] **Step 6: 커밋**

```bash
git add skills/prepare-test-env/render_plain.py skills/prepare-test-env/cli.py skills/prepare-test-env/selftest.py skills/inspect-batch/detect_sched.py
git commit -m "feat(prepare-test-env): non-Boot batch service, sandbox network, classpath resolution, runtime.json

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 11: `BatchLauncher` jvm-props·overlay·비밀 마스킹·`forced`/`leak` + `run-batch-job` forms sys props·누수 검사

**REQ-IDs:** REQ-503a, REQ-521a, REQ-523a, REQ-523b, REQ-524a, REQ-525d, REQ-526c, REQ-526d, REQ-551b, REQ-552b, REQ-595a

**Files:**
- Modify: `skills/generate-batch-tests/templates/BatchLauncher.java`(`buildCommand`, `writeRunRecord` 9인자 + 7인자 위임, `parseJsonObject`, `jvmProps`, `overlayDir`/`writeOverlay`/`removeOverlay`/`markLeak`, `main`의 `--overlay`·`--remove-overlay`)
- Modify: `skills/common_lib/coverage_tools.py`(`redact_text`·`redact_sys_props`(약 553~576행): JSON 비밀 키 값, `test.batch.overlay-files` 불투명. 공용 허용 문자 검사 `JVM_KEY_RX`·`JVM_VALUE_RX`·`SECRET_KEY_RX`·`validate_jvm_props` — `--probe-forms`도 쓴다, S-I15)
- Modify: `skills/common_lib/shared_sut.py`(`compose_config`에 `profiles=()` — `--profile <p>`)
- Modify: `skills/run-batch-job/cli.py`(forms 헬퍼, `--jvm-prop`, forms sys props 병합·사전 검사, `package_command(build, runtime)`, overlay·run record 누수 검사)
- Test: `skills/run-batch-job/selftest.py`

**Interfaces:**
- Consumes: Task 8 batch-map `overrides[{key, via, role, source}]`, Task 10 `runtime.json`(`runtime`, `container_db`).
- Produces:
  - Java: sys prop `test.batch.jvm-props`(JSON 객체), `test.batch.overlay-dir`(절대 경로 — `<tid>` 하위 디렉터리를 붙인다), `test.batch.overlay-files`(JSON 객체 파일명 → 내용). `BatchLauncher.writeOverlay(String tid, String file) -> Path`, `removeOverlay(String tid) -> boolean`, `overlayDir(String tid) -> Path|null`, `writeRunRecord(tid, appArgs, exitCode, started, ended, stdoutTail, state, boolean forced, boolean leak)`(7인자 판은 `false, false`로 위임). run record JSON 키 = 기존 9개 + `forced`, `leak`.
  - Python(`coverage_tools`, 공용): `JVM_KEY_RX`, `JVM_VALUE_RX`, `SECRET_KEY_RX`, `validate_jvm_props(props, sample_tid) -> list`.
  - Python(`shared_sut`): `compose_config(compose_path, docker_cmd=("docker",), extra_files=(), profiles=())` — `profiles`의 각 값마다 `--profile <p>`를 `config` 앞에 붙인다. 기본값 없음이라 3a·3b 호출은 그대로(I1).
  - Python(run-batch-job): `sandbox_yaml_errors(text) -> list`(렌더된 compose YAML 원문의 두 번째 확인), `load_runtime(project_dir) -> dict`, `nonboot_maps(project_dir) -> list`(`generation: unsupported` 제외), `role_values(runtime) -> dict`, `jvm_props_for(maps, values, extra) -> dict`, `overlay_files_for(maps, values, project_dir) -> dict`, `probe_stale(project_dir) -> str`, `forms_precheck(project_dir, compose_path, build, docker_cmd=("docker",)) -> list`(G-I1·G-I2·S-I5: `runtime.unsupported`·Gradle·방언 밖·`probe.verified != true`·jar 해시 불일치·batch 서비스가 internal `bbtg-sandbox`에만 붙지 않음 → 오류), `forms_sys_props(project_dir, cdir, run_id, jvm_prop_args) -> (props, errors)`, `overlay_leaks(cdir, run_id) -> list`(`T<run>*`와 `PROBE-*`), `record_leaks(run_dir) -> list`.

- [ ] **Step 1: 공통 헬퍼 + 실패하는 selftest** — "공통 selftest 헬퍼"의 run-batch-job `_dry`를 추가하되 인코딩을 고정한다(`argv = [JAVA, "-Dfile.encoding=UTF-8", "-Dsun.stdout.encoding=UTF-8", "-Dsun.stderr.encoding=UTF-8"] + …`). 기존 `check("REQ-031: BatchLauncher 실행 기록 JSON 키", set(_rec), {…})`의 기대 집합에 `"forced", "leak"`을 더한다(spec §11: 기존 필드 불변 + 새 불리언 2개). 그리고 Java 블록(`_cls` 컴파일 뒤) 안에:

```python
    # ─── 4a: JAVA_TOOL_OPTIONS 병합·허용 문자·overlay·leak (REQ-523, 524a) ───
    _props = {"test.run.id": "R1", "test.batch.jacoco-opts": "-javaagent:/j.jar=destfile=/o/batch-${TID}.exec",
              "test.batch.jvm-props": json.dumps({"batch.db.url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC&useSSL=false",
                                                  "batch.db.password": "p@ss%1", "partner.base-url": "http://wiremock:8080/t/${TID}"})}
    _t = _dry(_props, "T9", "com.example.plain.SettleMain", "settle", "bbtg.tid=T9")
    check("REQ-523a·b: -D 는 JaCoCo 뒤 JAVA_TOOL_OPTIONS 로 병합, & ? 포함 URL 통과 (Review Focus 1)", next((x for x in _t if x.startswith("JAVA_TOOL_OPTIONS=")), ""),
          "JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T9.exec -Dbatch.db.url=jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC&useSSL=false"
          " -Dbatch.db.password=p@ss%1 -Dpartner.base-url=http://wiremock:8080/t/T9")
    _after = _t[_t.index("batch") + 1:] if "batch" in _t else []
    check("REQ-523a: 앱 인자 첫 항목 = main FQN, -D 는 앱 인자에 없다", (_after, any(x.startswith("-D") for x in _after)),
          (["com.example.plain.SettleMain", "settle", "bbtg.tid=T9"], False))
    check("REQ-526c: jvm-props 없을 때 기존 출력 불변", next((x for x in _dry({"test.batch.jacoco-opts": "-javaagent:/j.jar"}, "T9", "x") if x.startswith("JAVA_TOOL_OPTIONS=")), ""),
          "JAVA_TOOL_OPTIONS=-javaagent:/j.jar")
    _bad = _dry({"test.batch.jvm-props": json.dumps({"batch.db.password": "has space"})}, "T9", "x")
    check("REQ-523a: 공백 값 → IllegalArgumentException, 메시지에 비밀 값 없음 (Review Focus 1)",
          (bool(_bad) and _bad[-1].startswith("ERR:") and "허용 문자 밖" in _bad[-1], "has space" in " ".join(_bad)), (True, False))
    check("REQ-523a: 키 허용 문자 밖 → 거부", "키 허용 문자 밖" in (_dry({"test.batch.jvm-props": json.dumps({"bad key": "v"})}, "T9", "x") or ["ERR:"])[-1], True)
    _ov = Path(tempfile.mkdtemp())
    _ovp = {"test.batch.overlay-dir": str(_ov), "test.batch.overlay-files": json.dumps({"legacy-db.properties": "legacy.db.url=jdbc:mysql://db:3306/plaindb\nlegacy.db.base=http://wiremock:8080/t/${TID}\n"})}

    def _jrun(props, *args, run_dir=None):
        extra = ["-Dtest.batch.run-dir=" + str(run_dir)] if run_dir else []
        return subprocess.run([JAVA] + ["-D%s=%s" % kv for kv in props.items()] + extra + ["-cp", str(_cls), "BatchLauncher"] + list(args),
                              capture_output=True, text=True, timeout=60)

    _w = _jrun(_ovp, "--overlay", "T7", "legacy-db.properties")
    _ovf = _ov / "T7" / "legacy-db.properties"
    check("REQ-524a: overlay 파일을 <overlay-dir>/<tid>/ 에 ${TID} 치환해 쓴다", (_w.returncode, _ovf.read_text(encoding="utf-8") if _ovf.exists() else None),
          (0, "legacy.db.url=jdbc:mysql://db:3306/plaindb\nlegacy.db.base=http://wiremock:8080/t/T7\n"))
    _t7 = _dry(_ovp, "T7", "com.example.plain.LegacyMain")
    check("REQ-524a: overlay 디렉터리가 있으면 batch 앞에 -v <abs>:/bbtg-overlay:ro", _t7[_t7.index("batch") - 2:_t7.index("batch")] if "batch" in _t7 else _t7,
          ["-v", "%s:/bbtg-overlay:ro" % (_ov / "T7")])
    _rm = _jrun(_ovp, "--remove-overlay", "T7")
    check("REQ-524a: removeOverlay 성공 → 디렉터리 없음", ("REMOVED=true" in _rm.stdout, (_ov / "T7").exists()), (True, False))
    _lruns = Path(tempfile.mkdtemp())
    _jrun(_ovp, "--overlay", "T8", "legacy-db.properties")
    os.chmod(_ov / "T8", 0o555)
    try:
        _rm8 = _jrun(_ovp, "--remove-overlay", "T8", run_dir=_lruns)
    finally:
        os.chmod(_ov / "T8", 0o755)
    _lrec = json.loads((_lruns / "T8.json").read_text(encoding="utf-8")) if (_lruns / "T8.json").exists() else {}
    check("REQ-524a: overlay 삭제 실패 → false + run record leak:true (Review Focus 3)", ("REMOVED=false" in _rm8.stdout, _lrec.get("leak"), _lrec.get("state")), (True, True, "LEAK"))
    shutil.rmtree(_ov, ignore_errors=True)
```

  다음 블록은 Java 블록 **밖**(파일 끝 요약 앞, 모듈 수준)에 둔다 — JDK가 없는 CI(`compat-py39`)에서도 돌게 한다(사전 점검 #12):

```python
# ─── 4a forms_precheck (G-I1·G-I2·S-I5) — Java 불필요(모듈 수준, #12). 가짜 docker 의 FAKE_COMPOSE_JSON 으로 compose 모델을 준다 ───
import hashlib as _hl
_fp = Path(tempfile.mkdtemp())
for _sub in (".bbtg/artifacts/test-env", ".bbtg/artifacts/batch-map", "target"):
    (_fp / _sub).mkdir(parents=True)
(_fp / "target/app.jar").write_bytes(b"jar-v1")
_rtp, _fpp, _smp = _fp / ".bbtg/artifacts/test-env/runtime.json", _fp / ".bbtg/artifacts/test-env/forms-probe.json", _fp / ".bbtg/artifacts/batch-map/settle.json"
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}), encoding="utf-8")
_fpp.write_text(json.dumps({"jar_sha256": _hl.sha256(b"jar-v1").hexdigest(), "resources": {}, "entries": {}}), encoding="utf-8")
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True}}), encoding="utf-8")
(_fp / ".bbtg/artifacts/batch-map/fixed.json").write_text(json.dumps({"kind": "batch_job", "name": "fixedMain", "runtime": "spring", "generation": "unsupported",
                                                                   "probe": {"required": True, "verified": None}}), encoding="utf-8")
_YML = ('services:\n  db:\n    networks: [default, bbtg-sandbox]\n    image: mysql:8\n  wiremock:\n    networks: [default, bbtg-sandbox]\n'
        '    image: wiremock/wiremock:3.5.4\n  batch:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [batch]\n'
        '    networks: [bbtg-sandbox]\n    entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]\n'
        'networks:\n  bbtg-sandbox: { internal: true }\n')       # render_plain.render_compose 의 출력 모양
(_fp / "c.yml").write_text(_YML, encoding="utf-8")
_cfgf = Path(tempfile.mkdtemp()) / "cfg.json"
_SAND = {"services": {"batch": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}}

def _pre(cfg=_SAND, build="maven"):
    _cfgf.write_text(json.dumps(cfg), encoding="utf-8")
    os.environ["FAKE_COMPOSE_JSON"] = str(_cfgf)
    try:
        return rbj.forms_precheck(_fp, _fp / "c.yml", build, docker_cmd=(_fake,))
    finally:
        os.environ.pop("FAKE_COMPOSE_JSON", None)

check("REQ-526d: 비 Boot 사전 검사 통과 — verified·jar 해시 일치·batch 는 internal 샌드박스만 (미지원 batch-map 은 제외)", _pre(), [])
os.environ["FAKE_DOCKER_LOG"] = str(Path(tempfile.mkdtemp()) / "profile.log")
_pre()
check("REQ-526d: compose 모델은 --profile batch 로 읽는다 (batch 는 profiles: [batch])",
      "--profile batch" in Path(os.environ["FAKE_DOCKER_LOG"]).read_text(encoding="utf-8"), True)
(_fp / "c.yml").write_text(_YML.replace("    networks: [bbtg-sandbox]\n", "    networks: [default, bbtg-sandbox]\n"), encoding="utf-8")
check("REQ-526d: YAML 원문 검사 — batch 가 default 에도 붙으면 거부 (모델이 통과해도)", [e.split(":")[0] for e in _pre()], ["compose YAML"])
(_fp / "c.yml").write_text(_YML.replace("  bbtg-sandbox: { internal: true }\n", "  bbtg-sandbox: {}\n"), encoding="utf-8")
check("REQ-526d: YAML 원문 검사 — internal 없으면 거부", [e.split(":")[0] for e in _pre()], ["compose YAML"])
(_fp / "c.yml").write_text(_YML, encoding="utf-8")
check("REQ-526d: batch 가 default 네트워크에도 붙거나 샌드박스가 internal 이 아니면 거부 (S-I5)",
      (len(_pre({"services": {"batch": {"networks": {"default": None, "bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}})),
       len(_pre({"services": {"batch": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {}}}))), (1, 1))
check("REQ-503a: Gradle 빌드 → build_unsupported: (G-I1)", [e.split(":")[0] for e in _pre(build="gradle")], ["build_unsupported"])
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "postgresql"}), encoding="utf-8")
check("REQ-503a: 방언 밖 → dialect_unsupported: (G-I2)", [e.split(":")[0] for e in _pre()], ["dialect_unsupported"])
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}), encoding="utf-8")
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": None}}), encoding="utf-8")
check("REQ-525d: probe.verified != true 인 F2 batch-map → 실행 거부 (S-I5)", any("probe.verified != true" in e for e in _pre()), True)
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True}}), encoding="utf-8")
(_fp / "target/app.jar").write_bytes(b"jar-v2")
check("REQ-525d: 프로브 뒤 jar 재빌드(sha256 불일치) → 실행 거부 (S-I5)", any("sha256 불일치" in e for e in _pre()), True)
check("REQ-526c: Boot 프로젝트(runtime.json·비 Boot batch-map 없음) → 검사 없음", rbj.forms_precheck(Path(tempfile.mkdtemp()), Path("c.yml"), "gradle"), [])
```

  Java 블록 밖(Python 단위) 끝에:

```python
# ─── 4a: run-batch-job forms sys props·누수 (REQ-521a, 523, 524a, 595a) ───
_fp = Path(tempfile.mkdtemp())
for _rel in (".bbtg/artifacts/test-env", ".bbtg/artifacts/batch-map", "src/main/resources"):
    (_fp / _rel).mkdir(parents=True)
(_fp / "src/main/resources/legacy-db.properties").write_text("# legacy\nlegacy.db.url=jdbc:mysql://localhost:3306/plaindb\nlegacy.db.user=plain_user\n", encoding="utf-8")
(_fp / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "container_db": {
    "url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "user": "plain_user", "password": "plain_pass"}}), encoding="utf-8")
(_fp / ".bbtg/artifacts/batch-map/settle.json").write_text(json.dumps({"kind": "batch_job", "runtime": "spring", "overrides": [
    {"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
    {"key": "batch.db.password", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}},
    {"key": "partner.base-url", "via": "jvm_sysprop", "role": "base_url", "source": {"kind": "property_source"}}]}), encoding="utf-8")
(_fp / ".bbtg/artifacts/batch-map/legacyExport.json").write_text(json.dumps({"kind": "batch_job", "runtime": "spring", "overrides": [
    {"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}},
    {"key": "legacy.db.password", "via": "overlay_file", "role": "db_password", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}}]}), encoding="utf-8")
_fprops, _ferrs = rbj.forms_sys_props(_fp, _fp / "docker", "R1", [])
_fd = {p.split("=", 1)[0]: p.split("=", 1)[1] for p in _fprops}
check("REQ-521a: jvm_sysprop overrides → test.batch.jvm-props", (json.loads(_fd.get("-Dtest.batch.jvm-props", "{}")), _ferrs),
      ({"batch.db.password": "plain_pass", "batch.db.url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "partner.base-url": "http://wiremock:8080/t/${TID}"}, []))
check("REQ-524a: overlay_file overrides → 원본의 해당 키만 바꾼 내용", json.loads(_fd.get("-Dtest.batch.overlay-files", "{}")),
      {"legacy-db.properties": "# legacy\nlegacy.db.url=jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC\nlegacy.db.user=plain_user\nlegacy.db.password=plain_pass\n"})
check("REQ-524a: overlay-dir = <compose dir>/bbtg-overlay", _fd.get("-Dtest.batch.overlay-dir"), str(_fp / "docker" / "bbtg-overlay"))
check("REQ-523a: --jvm-prop 허용 문자 밖 → 사전 검사 오류", rbj.forms_sys_props(_fp, _fp / "docker", "R1", ["x.y=has space"])[1], ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: x.y=has space"])
check("REQ-523a: 비밀 키 값은 오류 메시지에서 가린다", rbj.validate_jvm_props({"db.password": "a b"}, "T"), ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: db.password=***"])
check("REQ-526c: Boot 프로젝트(runtime.json·비 Boot batch-map 없음) → 추가 sys prop 없음", rbj.forms_sys_props(Path(tempfile.mkdtemp()), Path("/x"), "R1", []), ([], []))
_cmd2 = ["mvn", "test", '-Dtest.batch.jvm-props={"batch.db.password":"p@ss%1","batch.db.url":"jdbc:mysql://db:3306/x"}',
         '-Dtest.batch.overlay-files={"legacy-db.properties":"legacy.db.password=s3cr3t\\n"}']
_red = " ".join(rbj.redact_sys_props(_cmd2))
check("REQ-523a: jvm-props JSON 비밀 키 값 마스킹, overlay-files 는 불투명 (Review Focus 2)",
      ("p@ss%1" in _red, "s3cr3t" in _red, '"batch.db.password":"***"' in _red, "-Dtest.batch.overlay-files=***" in _red, "jdbc:mysql://db:3306/x" in _red), (False, False, True, True, True))
check("REQ-523a: bash -c 원문 안의 overlay-files 도 불투명", "s3cr3t" in rbj.redact_text("bash -c 'mvn test' '-Dtest.batch.overlay-files={\"a\":\"legacy.db.password=s3cr3t\"}'"), False)
check("REQ-523a: 'Picked up JAVA_TOOL_OPTIONS' 줄 마스킹 (Review Focus 2)",
      rbj.redact_text("Picked up JAVA_TOOL_OPTIONS: -javaagent:/j.jar -Dbatch.db.password=p@ss%1 -Dx=1"), "Picked up JAVA_TOOL_OPTIONS: -javaagent:/j.jar -Dbatch.db.password=*** -Dx=1")
_cd = Path(tempfile.mkdtemp())
(_cd / "bbtg-overlay" / "TR1AAAA0001").mkdir(parents=True)
(_cd / "bbtg-overlay" / "TR2AAAA0001").mkdir(parents=True)
check("REQ-595a: overlay_leaks 는 이 RUN_ID 의 디렉터리만", [Path(x).name for x in rbj.overlay_leaks(_cd, "R1")], ["TR1AAAA0001"])
_rd2 = Path(tempfile.mkdtemp())
(_rd2 / "T1.json").write_text(json.dumps({"tid": "T1", "leak": True}), encoding="utf-8")
(_rd2 / "T2.json").write_text(json.dumps({"tid": "T2", "leak": False}), encoding="utf-8")
check("REQ-595a: record_leaks 는 leak:true 기록만", rbj.record_leaks(_rd2), ["T1"])
```

- [ ] **Step 2: 실패 확인** — JDK17 접두로 `python3 skills/run-batch-job/selftest.py` → `forms_sys_props` 없음 / `--overlay` 미지원으로 FAIL.
- [ ] **Step 3: `BatchLauncher.java`** — 필드·메서드 추가(기존 `SECRET` 패턴 아래):

```java
    private static final java.util.regex.Pattern JVM_KEY = java.util.regex.Pattern.compile("[A-Za-z0-9._-]+");
    private static final java.util.regex.Pattern JVM_VALUE = java.util.regex.Pattern.compile("[A-Za-z0-9._:/?&=%@+,-]+");
    private static final java.util.regex.Pattern SECRET_KEY = java.util.regex.Pattern.compile("(?i).*(password|passwd|secret|token).*");

    /** 마지막 실행 기록 — removeOverlay 실패 시 같은 기록을 leak:true 로 다시 쓴다 (spec §11). */
    private record Rec(List<String> args, int exitCode, Instant started, Instant ended, String tail, String state, boolean forced) {}
    private static final java.util.concurrent.ConcurrentHashMap<String, Rec> LAST = new java.util.concurrent.ConcurrentHashMap<>();

    /** JSON 객체(문자열 값만) → 삽입 순서 Map. parseJsonArray 의 문자열 토큰을 키·값 짝으로 읽는다. */
    static java.util.Map<String, String> parseJsonObject(String json) {
        List<String> toks = parseJsonArray(json == null ? "" : json);
        if (toks.size() % 2 != 0) throw new IllegalArgumentException("JSON 객체(문자열 값) 형식 오류");
        java.util.Map<String, String> out = new java.util.LinkedHashMap<>();
        for (int i = 0; i < toks.size(); i += 2) out.put(toks.get(i), toks.get(i + 1));
        return out;
    }

    /** test.batch.jvm-props → " -Dk=v…" (${TID} 치환 후 허용 문자 검사 — 밖이면 IllegalArgumentException, fail closed, spec §9.2). */
    static String jvmProps(String tid) {
        StringBuilder sb = new StringBuilder();
        for (java.util.Map.Entry<String, String> e : parseJsonObject(System.getProperty("test.batch.jvm-props", "{}")).entrySet()) {
            String key = e.getKey(), value = e.getValue().replace("${TID}", tid);
            if (!JVM_KEY.matcher(key).matches()) throw new IllegalArgumentException("JAVA_TOOL_OPTIONS 키 허용 문자 밖: " + key);
            if (!JVM_VALUE.matcher(value).matches())
                throw new IllegalArgumentException("JAVA_TOOL_OPTIONS 값 허용 문자 밖: " + key + "=" + (SECRET_KEY.matcher(key).matches() ? "***" : value));
            sb.append(" -D").append(key).append('=').append(value);
        }
        return sb.toString();
    }

    /** overlay_file 주입 디렉터리 <test.batch.overlay-dir>/<tid> (미설정이면 null). */
    static java.nio.file.Path overlayDir(String tid) {
        String base = System.getProperty("test.batch.overlay-dir", "");
        return base.isEmpty() ? null : java.nio.file.Paths.get(base, tid).toAbsolutePath();
    }

    /** test.batch.overlay-files 의 file 내용(${TID} 치환)을 overlay 디렉터리에 쓴다 — launch 가 /bbtg-overlay 로 마운트한다(classpath 맨 앞). */
    static java.nio.file.Path writeOverlay(String tid, String file) throws IOException {
        java.nio.file.Path dir = overlayDir(tid);
        if (dir == null) throw new IllegalStateException("test.batch.overlay-dir 미설정 — run-batch-job 으로 실행하세요");
        String content = parseJsonObject(System.getProperty("test.batch.overlay-files", "{}")).get(file);
        if (content == null) throw new IllegalStateException("test.batch.overlay-files 에 " + file + " 없음");
        java.nio.file.Path target = dir.resolve(file).normalize();
        if (!target.startsWith(dir)) throw new IllegalArgumentException("overlay 경로가 디렉터리 밖: " + file);
        java.nio.file.Files.createDirectories(target.getParent());
        java.nio.file.Files.writeString(target, content.replace("${TID}", tid), StandardCharsets.UTF_8);
        return target;
    }

    /** overlay 디렉터리 삭제. 실패하면 경고 + run record leak:true 를 남기고 false — 누수 게이트가 잔존을 다시 본다 (spec §11, REQ-524a). */
    static boolean removeOverlay(String tid) {
        java.nio.file.Path dir = overlayDir(tid);
        if (dir == null || !java.nio.file.Files.exists(dir)) return true;
        try (java.util.stream.Stream<java.nio.file.Path> walk = java.nio.file.Files.walk(dir)) {
            for (java.nio.file.Path p : walk.sorted(java.util.Comparator.reverseOrder()).toList()) java.nio.file.Files.delete(p);
            return true;
        } catch (IOException | RuntimeException e) {
            System.err.println("WARN overlay 삭제 실패 " + dir + ": " + e);
            try {
                markLeak(tid);
            } catch (IOException recordFailure) {
                System.err.println("WARN leak 기록 실패: " + recordFailure);
            }
            return false;
        }
    }

    static void markLeak(String tid) throws IOException {
        Rec r = LAST.get(tid);
        if (r == null) writeRunRecord(tid, List.of(), -1, Instant.now(), Instant.now(), "", "LEAK", false, true);
        else writeRunRecord(tid, r.args(), r.exitCode(), r.started(), r.ended(), r.tail(), r.state(), r.forced(), true);
    }
```

  `buildCommand`의 JaCoCo·`cmd.addAll(...)` 두 줄을 다음으로 바꾼다:

```java
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        String toolOptions = (jacoco + jvmProps(tid)).trim();                     // -D 는 JVM 옵션 자리 — 앱 인자에 넣지 않는다 (REQ-523a)
        cmd.addAll(List.of("--name", containerName(tid), "--label", "bbtg.run=" + runId(), "-e", "JAVA_TOOL_OPTIONS=" + toolOptions));
        java.nio.file.Path ov = overlayDir(tid);
        if (ov != null && java.nio.file.Files.isDirectory(ov)) cmd.addAll(List.of("-v", ov + ":/bbtg-overlay:ro"));
        cmd.add("batch");
```

  `writeRunRecord`는 기존 7인자 시그니처를 `writeRunRecord(tid, appArgs, exitCode, started, ended, stdoutTail, state, false, false)` 위임으로 바꾸고, 9인자 판에서 `LAST.put(tid, new Rec(List.copyOf(appArgs), exitCode, started, ended, stdoutTail, state, forced));`를 run-dir 검사 **앞**에 둔 뒤 기존 JSON 조립 끝(`state` 뒤)에 `.append(",\"forced\":").append(forced).append(",\"leak\":").append(leak)`를 더한다. `main`에:

```java
        if (args.length == 3 && "--overlay".equals(args[0])) {
            System.out.println(writeOverlay(args[1], args[2]));
            return;
        }
        if (args.length == 2 && "--remove-overlay".equals(args[0])) {
            System.out.println("REMOVED=" + removeOverlay(args[1]));
            return;
        }
```

- [ ] **Step 4: `coverage_tools.py` 마스킹** — `_SECRET_AUTHORITY` 정의 뒤에:

```python
_SECRET_JSON = re.compile(r'("[^"\\]*(?:password|passwd|secret|token)[^"\\]*"\s*:\s*")((?:[^"\\]|\\.)*)(")', re.I)   # jvm-props JSON 의 비밀 키 값
_OPAQUE_PROPS = ("-Dtest.batch.overlay-files=",)                                                                     # overlay 파일 내용은 로그에 남기지 않는다
_OPAQUE_EMBEDDED = re.compile(r"(-Dtest\.batch\.overlay-files=)('[^']*'|\S+)")
```

  `redact_text` 첫 줄에 `text = _OPAQUE_EMBEDDED.sub(r"\1***", text)`와 `text = _SECRET_JSON.sub(r"\1***\3", text)`를 더하고, `redact_sys_props`를 다음으로 바꾼다:

```python
def redact_sys_props(cmd: list) -> list:
    """로그 출력용 사본: 비밀번호/토큰류 -D 값, jvm-props JSON 의 비밀 키 값, overlay 파일 내용(전체)을 *** 로 가린다. 실제 argv 는 바꾸지 않는다."""
    out = []
    for tok in cmd:
        if tok.startswith(_OPAQUE_PROPS):
            out.append(tok.split("=", 1)[0] + "=***")
        elif _SECRET_TOKEN.match(tok):
            out.append(_SECRET_TOKEN.sub(r"\1***", tok))
        else:
            out.append(redact_text(tok))
    return out
```

- [ ] **Step 5: 공용 허용 문자 검사 + `run-batch-job/cli.py`** — `coverage_tools.py`의 `EXIT_*` 정의 뒤에(`--probe-forms`도 이 함수를 쓴다 — S-I15):

```python
JVM_KEY_RX = re.compile(r"[A-Za-z0-9._-]+\Z")
JVM_VALUE_RX = re.compile(r"[A-Za-z0-9._:/?&=%@+,-]+\Z")
SECRET_KEY_RX = re.compile(r"(?i)password|passwd|secret|token")


def validate_jvm_props(props: dict, sample_tid: str) -> list:
    """JAVA_TOOL_OPTIONS -D 키·값 허용 문자 검사 (spec §9.2) — 공백 등은 JVM 이 옵션을 쪼갠다. 비밀 키의 값은 메시지에 넣지 않는다."""
    errs = []
    for k, v in props.items():
        value = str(v).replace("${TID}", sample_tid)
        if not JVM_KEY_RX.match(k):
            errs.append("JAVA_TOOL_OPTIONS 키 허용 문자 밖: %r" % k)
        elif not JVM_VALUE_RX.match(value):
            errs.append("JAVA_TOOL_OPTIONS 값 허용 문자 밖: %s=%s" % (k, "***" if SECRET_KEY_RX.search(k) else value))
    return errs
```

  `common_lib/shared_sut.py`의 `compose_config`를 다음으로 바꾼다(기본값은 기존 호출과 같은 명령):

```python
def compose_config(compose_path: Path, docker_cmd=("docker",), extra_files=(), profiles=()) -> dict:
    files = []
    for f in [compose_path] + list(extra_files):
        files += ["-f", str(f)]
    prof = [x for p in profiles for x in ("--profile", p)]          # 버전에 따라 빠질 수 있는 프로필 서비스를 확실히 모델에 넣는다 (4a I1)
    try:
        p = subprocess.run(list(docker_cmd) + ["compose"] + files + prof + ["config", "--no-interpolate", "--format", "json"],
                           capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout) if p.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
```

  `run-batch-job/cli.py` — import에 `re`와 `from common_lib import config_sources, forms`, `from common_lib.coverage_tools import validate_jvm_props`, `from common_lib.runtime_adapters.base import PROBE_JSON, RUNTIME_JSON, artifact_sha256`, `from common_lib.shared_sut import compose_config`를 더하고(경로·범위 상수는 정의하지 않고 import한다 — #15) 상수·헬퍼(모듈 수준):

```python
WIREMOCK_TID = "http://wiremock:8080/t/${TID}"


def load_runtime(project_dir: Path) -> dict:
    p = project_dir / RUNTIME_JSON
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def nonboot_maps(project_dir: Path) -> list:
    out = []
    d = project_dir / ".bbtg/artifacts/batch-map"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        if f.name == "index.json":
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if m.get("kind") == "batch_job" and m.get("runtime") in ("spring", "plain") and m.get("generation") != "unsupported":
            out.append(m)
    return out


def role_values(runtime: dict) -> dict:
    db = runtime.get("container_db") or {}
    return {"db_url": db.get("url"), "db_user": db.get("user"), "db_password": db.get("password"), "base_url": WIREMOCK_TID}


def jvm_props_for(maps: list, values: dict, extra: dict) -> dict:
    props = {}
    for m in maps:
        for o in m.get("overrides") or []:
            if o.get("via") == "jvm_sysprop" and values.get(o.get("role")):
                props.setdefault(o["key"], values[o["role"]])
    props.update(extra)
    return props


def overlay_files_for(maps: list, values: dict, project_dir: Path) -> dict:
    """overlay_file overrides → {classpath 파일: 내용} (spec §9.2) — 규칙은 config_sources.overlay_files 하나(프로브와 공용, #9). 먼저 나온 진입점이 이긴다."""
    files = {}
    for m in maps:
        for rel, content in config_sources.overlay_files(m.get("overrides"), values, project_dir).items():
            files.setdefault(rel, content)
    return files


def probe_stale(project_dir: Path) -> str:
    """forms-probe.json 의 jar 해시가 지금 jar 와 다르면 사유 (S-I5) — 프로브 결과가 없으면 ''."""
    p = project_dir / PROBE_JSON
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and data.get("jar_sha256") != artifact_sha256(project_dir):
        return "forms-probe.json 이 지금 jar 와 다른 빌드의 결과입니다(sha256 불일치) — run-batch-job --probe-forms 와 inspect-batch --job 을 다시 실행하세요"
    return ""


def sandbox_yaml_errors(text: str) -> list:
    """렌더된 compose YAML 원문 검사 — compose 모델 검사와 별개의 두 번째 확인. 레시피 형식(render_plain)을 그대로 쓴다는 전제:
    batch 블록의 `networks: [bbtg-sandbox]` 한 항목, 최상위 `networks:` 아래 `bbtg-sandbox: { internal: true }`."""
    m = re.search(r"(?m)^  batch:\n((?:    .*\n|[ \t]*\n)*)", text)
    if not m:
        return ["compose YAML: batch 서비스 블록이 없습니다"]
    nets = re.findall(r"(?m)^    networks:\s*\[([^\]]*)\]", m.group(1))
    errs = []
    if [n.strip() for n in (nets[0].split(",") if nets else [])] != ["bbtg-sandbox"]:
        errs.append("compose YAML: batch networks=%s (bbtg-sandbox 하나여야 함)" % (nets[0] if nets else None))
    top = re.search(r"(?m)^networks:\n((?:  .*\n?)*)", text)
    if not top or not re.search(r"(?m)^  bbtg-sandbox:\s*\{\s*internal:\s*true\s*\}", top.group(1)):
        errs.append("compose YAML: 최상위 networks 에 bbtg-sandbox: { internal: true } 가 없습니다")
    return errs


def forms_precheck(project_dir: Path, compose_path: Path, build: str, docker_cmd=("docker",)) -> list:
    """비 Boot(F2) 실행 사전 검사 (G-I1·G-I2·S-I5) → 오류 목록(비면 통과). Boot 프로젝트면 [] (docker 호출 없음)."""
    runtime, maps = load_runtime(project_dir), nonboot_maps(project_dir)
    if runtime.get("runtime") not in ("spring", "plain") and not maps:
        return []
    errs = list(runtime.get("unsupported") or [])
    have = {e.split(":")[0] for e in errs}
    errs += [r for r in forms.scope_reasons(build, runtime.get("db_type") or "mysql") if r.split(":")[0] not in have]   # 문구 정본은 forms (#15)
    errs += ["%s: probe.verified != true — run-batch-job --probe-forms 뒤 inspect-batch --job %s 를 다시 실행하세요" % (m.get("name"), m.get("name"))
             for m in maps if (m.get("probe") or {}).get("required") and (m.get("probe") or {}).get("verified") is not True]
    stale = probe_stale(project_dir)
    if stale:
        errs.append(stale)
    cfg = compose_config(compose_path, docker_cmd=docker_cmd, profiles=("batch",))   # compose `config` 는 버전에 따라 프로필 서비스를 빼기도 하므로 명시한다(v5.6.0 은 포함 — 실측, #16)
    errs += sandbox_yaml_errors(compose_path.read_text(encoding="utf-8")) if compose_path.is_file() else ["compose 파일 없음: %s" % compose_path]
    nets = ((cfg.get("services") or {}).get("batch") or {}).get("networks") or {}
    names = sorted(nets) if isinstance(nets, (dict, list)) else []
    if names != ["bbtg-sandbox"] or ((cfg.get("networks") or {}).get("bbtg-sandbox") or {}).get("internal") is not True:
        errs.append("batch 서비스가 internal bbtg-sandbox 네트워크에만 붙어 있지 않습니다(networks=%s) — prepare-test-env 레시피를 그대로 쓰세요" % names)
    return errs


def forms_sys_props(project_dir: Path, cdir: Path, run_id: str, jvm_prop_args: list) -> tuple:
    """비 Boot(F2) 실행용 sys props → (props, errors). Boot 프로젝트면 ([], [])."""
    runtime, maps = load_runtime(project_dir), nonboot_maps(project_dir)
    if runtime.get("runtime") not in ("spring", "plain") and not maps:
        return [], []
    extra, errs = {}, []
    for item in jvm_prop_args or []:
        k, sep, v = item.partition("=")
        if not sep:
            errs.append("--jvm-prop 는 KEY=VALUE 형식: %r" % item)
            continue
        extra[k] = v
    values = role_values(runtime)
    props = jvm_props_for(maps, values, extra)
    errs += validate_jvm_props(props, "T%sAAAA0001" % run_id)
    out = ["-Dtest.batch.jvm-props=%s" % json.dumps(props, ensure_ascii=False, sort_keys=True)]
    files = overlay_files_for(maps, values, project_dir)
    if files:
        out += ["-Dtest.batch.overlay-dir=%s" % (cdir / "bbtg-overlay"), "-Dtest.batch.overlay-files=%s" % json.dumps(files, ensure_ascii=False, sort_keys=True)]
    return out, errs


def overlay_leaks(cdir: Path, run_id: str) -> list:
    d = cdir / "bbtg-overlay"
    found = list(d.glob("T%s*" % run_id)) + list(d.glob("PROBE-*")) if d.is_dir() else []      # S-I15: 프로브 overlay 잔존도 누수
    return sorted(str(p) for p in found if p.is_dir())


def record_leaks(run_dir: Path) -> list:
    out = []
    for f in (sorted(run_dir.glob("*.json")) if run_dir.is_dir() else []):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("leak") is True:
            out.append(d.get("tid") or f.stem)
    return out
```

  `main()`: `ap.add_argument("--jvm-prop", action="append", default=[], metavar="KEY=VALUE", help="비 Boot 실행에 -DKEY=VALUE 를 JAVA_TOOL_OPTIONS 로 추가 (허용 문자 검사)")`. `props = …` 조립 직후:

```python
    ferrs = forms_precheck(project_dir, compose_path, build)           # --probe-forms 분기는 이보다 앞(install_signal_cleanup 보다도 앞)에서 끝난다(Task 12, #7)
    fprops, ferrs2 = forms_sys_props(project_dir, cdir, run_id, a.jvm_prop)
    ferrs += ferrs2
    if ferrs:
        for e in ferrs: print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    props += fprops
```

  패키징 줄을 `pk = package_command(build, load_runtime(project_dir).get("runtime") or "boot")`로 바꾼다. 누수 검사(`leaked = leak_check(run_id)`) 뒤에:

```python
    ov_left, rec_left = overlay_leaks(cdir, run_id), record_leaks(run_dir)
    if ov_left or rec_left:
        print("❌ 누수 검출: overlay 디렉터리 %s, leak 기록 %s — 테스트의 finally/@AfterEach 에서 BatchLauncher.removeOverlay 를 확인하세요" % (ov_left, rec_left))
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
```

- [ ] **Step 6: 통과 확인** — JDK17 접두로 `python3 tests/run_selftests.py --skill run-batch-job` → 67 + 신규 PASS, SKIP 0. `python3 tests/run_selftests.py --skill common_lib` → PASS(마스킹 기존 단언 불변). `python3 tests/run_selftests.py --skill generate-scheduled-tests` → PASS(ScheduledLauncher가 7인자 `writeRunRecord`를 그대로 쓴다). 7인자 `writeRunRecord`의 다른 호출자(`ListenerEnv`·`ListenerLauncher`·`DbJobEnv`) 기록에도 `forced`·`leak`이 붙으므로 `python3 tests/run_selftests.py --skill generate-listener-tests`, `--skill run-listener-tests`, `--skill generate-dbjob-tests`, `--skill run-dbjob-tests`를 각각 따로 돌려 PASS를 확인한다(#13). `python3 tests/run_tests.py --fixture forms-static` → `check-test-code(forms-batch-valid)` PASS 유지.
- [ ] **Step 7: 커밋**

```bash
git add skills/generate-batch-tests/templates/BatchLauncher.java skills/common_lib/coverage_tools.py skills/common_lib/shared_sut.py skills/run-batch-job/cli.py skills/run-batch-job/selftest.py
git commit -m "feat(run-batch-job): JAVA_TOOL_OPTIONS jvm-props, overlay injection, secret masking, forced/leak records

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 12: `run-batch-job --probe-forms`(`probe_forms.py`) — 주입 실효 프로브 — opus

**REQ-IDs:** REQ-503a, REQ-523a, REQ-524a, REQ-525a, REQ-525c, REQ-525d, REQ-526a, REQ-526d, REQ-540d, REQ-541a, REQ-595a

**Files:**
- Create: `skills/run-batch-job/probe_forms.py`
- Modify: `skills/run-batch-job/cli.py`(`--probe-forms`, `--db-admin-user`, `--db-admin-password` → `probe_forms.main_from_cli`)
- Test: `skills/run-batch-job/selftest.py`

**Interfaces:**
- Consumes: Task 11 `coverage_tools.validate_jvm_props`(같은 허용 문자 검사 — S-I15), Task 7 `runtime_adapters.base.artifact_sha256`, `runtime_adapters.registry.by_runtime(...).job_launch_args(entry)`, `runtime_adapters.base.scan_project`·`classpath_strategy(..., force="copy_dependencies")`, `prepare-test-env/render_plain.render_dockerfile`(경로 로드), `common_lib.shared_sut.compose_config/service_env/literal`(기존 — db의 `MYSQL_ROOT_PASSWORD`), `coverage_tools.redact_text`·`EXIT_*`, Task 6 `config_sources.overlay_files`(overlay 내용 규칙 정본 — #9). `probe_forms`는 `rbj`를 import하지 않는다(순환 import 회피 — 공용 규칙은 `common_lib`에 있다).
- Produces:
  - `probe_forms.REGISTRY_DIR = ".bbtg/artifacts/test-env/probe-resources"`(경로 상수 `PROBE_JSON`·`RUNTIME_JSON`은 `runtime_adapters.base`, 범위 문구는 `forms.scope_reasons` — #15).
  - `probe_names(run_id, nonce) -> (schema, user)`(= `bbtg_probe_<run 영숫자 소문자 앞 12자>_<nonce>`, 둘 다 같은 값, 32자 이하 — G-I4), `probe_tid(nonce, n) -> "PROBE-<nonce>-<n>"`.
  - `setup_sql(schema, user, password) -> list`, `teardown_sql(schema, user) -> list`, `params_sql(schema, tid) -> str`, `container_url(url, schema) -> str`.
  - `judge(params_count, exit_code, tid_requests, log_text, has_base_url) -> {verified, external_checked, class_error, tid_requests}`.
  - `class Ops`(`compose(*args, input_text=None, timeout=900) -> (rc, out)`, `mysql(sql, db="", input_text=None)`, `wiremock_count(path_prefix) -> int`(`/__admin/requests/count` + `urlPathPattern` — 요청 기록을 읽기만 하고 지우지 않는다), `rm_label(selector)`).
  - `run_probe(ops, project_dir, maps, runtime, run_id, rebuild, nonce=None, cdir=None) -> {"resources": {schema, user, nonce}, "entries": {이름: 결과}, "leaks": [...]}`(`cdir` = compose 디렉터리 — overlay·`init-db`·`Dockerfile` 기준, 기본 `<project>/docker`, #14), `eligible(maps) -> list`, `exit_code_for(entries, leaks) -> int`, `main_from_cli(a, project_dir, base, cdir, run_id) -> int`.
  - 결과 파일 `forms-probe.json` = `{"jar_sha256": <runtime.json jar 의 sha256>, "resources": {...}, "entries": {이름: {verified, exit_code, external_checked, class_error, tid_requests, log_tail, classpath_strategy[, runtime_fallback]}}}`. Task 7 `_load_probe`가 이 형식을 읽고, jar 해시가 다르면 stale로 본다(S-I5).
  - 종료 코드(S-I9, run-batch-job 관례): `EXIT_OK` 0 = 대상 전부 verified, `EXIT_TESTS` 1 = 하나 이상 미검증(결과 파일은 쓴다), `EXIT_PRECHECK` 3 = 사전 조건(runtime.json 없음·`runtime.unsupported`·방언 밖·관리자 접속 실패·자원 생성 실패·허용 문자 밖 값), `EXIT_LEAK` 4 = 자기 자원 정리 실패, 130 = 중단.

- [ ] **Step 1: 실패하는 selftest** — `skills/run-batch-job/selftest.py` 끝(요약 앞)에:

```python
# ─── 4a: --probe-forms (REQ-525, 526d, 540d, 595a) ───
_pf_spec = importlib.util.spec_from_file_location("rbj_probe_forms", _SKILL / "probe_forms.py")
pf = importlib.util.module_from_spec(_pf_spec)
sys.modules["rbj_probe_forms"] = pf
_pf_spec.loader.exec_module(pf)


class _FakeOps:
    def __init__(self, params=1, tid_requests=0, log="", class_error_first=False, admin_ok=True, interrupt_on_run=False, run_exit=0, drop_fail=False):
        self.calls, self.params, self.tid_requests, self.log = [], params, tid_requests, log
        self.cef, self.admin_ok, self.interrupt, self.runs = class_error_first, admin_ok, interrupt_on_run, 0
        self.run_exit, self.drop_fail = run_exit, drop_fail

    def compose(self, *args, input_text=None, timeout=900):
        self.calls.append(("compose",) + tuple(args))
        if args and args[0] == "run":
            self.runs += 1
            if self.interrupt:
                raise KeyboardInterrupt()
            if self.cef and self.runs == 1:
                return 1, "Exception in thread main java.lang.NoClassDefFoundError: org/x/Y"
            return self.run_exit, self.log
        return 0, ""

    def mysql(self, sql, db="", input_text=None):
        self.calls.append(("mysql", sql, db, bool(input_text)))
        if sql == "SELECT 1" and not self.admin_ok:
            return 1, "ERROR 1045 (28000): Access denied"
        if self.drop_fail and sql.startswith("DROP DATABASE"):
            return 1, "ERROR 2013: Lost connection"
        if "BATCH_JOB_EXECUTION_PARAMS" in sql:
            return 0, "mysql: [Warning] Using a password\n%d\n" % self.params
        return 0, ""

    def wiremock_count(self, path_prefix):
        self.calls.append(("wm-count", path_prefix))
        return self.tid_requests

    def rm_label(self, selector):
        self.calls.append(("rm-label", selector))


check("REQ-525a: judge — 상관 행 1건·exit 0·클래스 오류 없음 → verified", pf.judge(1, 0, 0, "", True),
      {"verified": True, "external_checked": False, "class_error": False, "tid_requests": 0})
check("REQ-525a: judge — 상관 행 0건 → 실패", pf.judge(0, 0, 0, "", False)["verified"], False)
check("REQ-525c: judge — base URL 이 있고 /t/<tid>/ 요청 0건에 exit≠0 → 실패(샌드박스가 원래 주소를 막아 주입 실패가 연결 오류로 드러남)",
      (pf.judge(1, 1, 0, "", True)["verified"], pf.judge(1, 1, 2, "", True)["verified"], pf.judge(1, 1, 2, "", True)["external_checked"]), (False, True, True))
check("REQ-526a: judge — NoClassDefFoundError → 실패 + class_error", pf.judge(1, 0, 0, "java.lang.NoClassDefFoundError: a/B", False)["class_error"], True)
check("REQ-525a: 프로브 URL·이름(nonce, 32자 이하)", (pf.container_url("jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "bbtg_probe_r1_n1"),
      pf.probe_names("R1", "n1"), len(pf.probe_names("A" * 40, "abc123")[0]) <= 32, pf.probe_tid("n1", 2)),
      ("jdbc:mysql://db:3306/bbtg_probe_r1_n1?connectionTimeZone=UTC", ("bbtg_probe_r1_n1", "bbtg_probe_r1_n1"), True, "PROBE-n1-2"))
check("REQ-526d: 프로브 계정은 프로브 스키마에만 권한", pf.setup_sql("bbtg_probe_r1_n1", "bbtg_probe_r1_n1", "pw")[2],
      "GRANT ALL ON `bbtg_probe_r1_n1`.* TO 'bbtg_probe_r1_n1'@'%'")
_pp = Path(tempfile.mkdtemp())
(_pp / "docker/init-db").mkdir(parents=True)
(_pp / "docker/init-db/00-a.sql").write_text("CREATE TABLE a (x INT);\n", encoding="utf-8")
(_pp / "src/main/resources").mkdir(parents=True)
(_pp / "src/main/resources/legacy-db.properties").write_text("legacy.db.url=jdbc:mysql://localhost:3306/plaindb\n", encoding="utf-8")
_settle_map = {"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": None},
               "launch": {"runtime_main": {"main": "com.example.plain.SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"}},
               "overrides": [{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
                             {"key": "partner.base-url", "via": "jvm_sysprop", "role": "base_url", "source": {"kind": "property_source"}}]}
_legacy_map = {"kind": "batch_job", "name": "legacyExport", "runtime": "spring", "probe": {"required": True, "verified": None},
               "launch": {"runtime_main": {"main": "com.example.plain.LegacyMain", "style": "annotation_context", "args_format": "k=v...", "job_arg": "legacyExport"}},
               "overrides": [{"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}}]}
_fixed_map = dict(_settle_map, name="fixedMain", generation="unsupported", generation_reasons=["trigger_unavailable: x"])
_strict_map = dict(_settle_map, name="strictExport", generation="unsupported", generation_reasons=["override_unverified: x"])
check("REQ-525d: 프로브 대상 = 필요 + (사유 없음 | override_unverified 만)", [m["name"] for m in pf.eligible([_settle_map, _fixed_map, _strict_map])], ["settle", "strictExport"])
_RT = {"runtime": "spring", "strategy": "copy_dependencies", "db_type": "mysql", "container_db": {"url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC"}}
_ops = _FakeOps()
_out = pf.run_probe(_ops, _pp, [_settle_map, _legacy_map], dict(_RT), "R1", rebuild=lambda: dict(_RT), nonce="n1")
check("REQ-525a: 두 진입점 verified, 자원 이름 기록", ({k: v["verified"] for k, v in _out["entries"].items()}, _out["resources"]),
      ({"settle": True, "legacyExport": True}, {"schema": "bbtg_probe_r1_n1", "user": "bbtg_probe_r1_n1", "nonce": "n1"}))
_runs = [c for c in _ops.calls if c[0] == "compose" and c[1] == "run"]
check("REQ-525a: 프로브 실행 — -D 는 프로브 스키마·계정, 앱 인자 = main + job + bbtg.tid=PROBE-<nonce>-<n>, 자원 라벨",
      (any(x.startswith("JAVA_TOOL_OPTIONS=") and "-Dbatch.db.url=jdbc:mysql://db:3306/bbtg_probe_r1_n1?connectionTimeZone=UTC" in x
           and "-Dpartner.base-url=http://wiremock:8080/t/PROBE-n1-1" in x for x in _runs[0]), list(_runs[0][-3:]), "bbtg.probe=bbtg_probe_r1_n1" in _runs[0]),
      (True, ["com.example.plain.SettleMain", "settle", "bbtg.tid=PROBE-n1-1"], True))
check("REQ-525c: WireMock 은 /t/PROBE-<nonce>-<n>/ 요청 수만 조회 — 요청 기록 초기화 없음 (S-I15)",
      ([c[1] for c in _ops.calls if c[0] == "wm-count"], any(c[0] == "wm-reset" for c in _ops.calls)), (["/t/PROBE-n1-1/"], False))   # legacy 는 base_url 없음 → 조회 안 함 (#6)
check("REQ-524a: overlay 진입점은 -v <dir>:/bbtg-overlay:ro + 끝나면 디렉터리 삭제", (any(str(x).endswith(":/bbtg-overlay:ro") for x in _runs[1]),
      (_pp / "docker/bbtg-overlay/PROBE-n1-2").exists()), (True, False))
_sqls = [c[1] for c in _ops.calls if c[0] == "mysql"]
check("REQ-595a: 정리 — 프로브 스키마·계정 DROP + 자원 라벨 컨테이너 정리 + 레지스트리 비움", ("DROP DATABASE IF EXISTS `bbtg_probe_r1_n1`" in _sqls,
      "DROP USER IF EXISTS 'bbtg_probe_r1_n1'@'%'" in _sqls, ("rm-label", "bbtg.probe=bbtg_probe_r1_n1") in _ops.calls,
      sorted(p.name for p in (_pp / pf.REGISTRY_DIR).glob("*.json")), _out["leaks"]), (True, True, True, [], []))
check("REQ-525a: init DDL 을 프로브 스키마에 적용", any(c[0] == "mysql" and c[2] == "bbtg_probe_r1_n1" and c[3] for c in _ops.calls), True)
_o2a, _o2b = _FakeOps(), _FakeOps()
_r2a = pf.run_probe(_o2a, _pp, [_settle_map], dict(_RT), "R9", rebuild=lambda: dict(_RT), nonce="aa1")
_r2b = pf.run_probe(_o2b, _pp, [_settle_map], dict(_RT), "R9", rebuild=lambda: dict(_RT), nonce="bb2")
check("REQ-595a: 같은 RUN_ID 프로브 2회 → 서로 다른 자원, 각자 자기 것만 정리 (Review Focus 6)",
      (_r2a["resources"]["schema"] != _r2b["resources"]["schema"], any("bbtg_probe_r9_bb2" in str(c) for c in _o2a.calls),
       any("bbtg_probe_r9_aa1" in str(c) for c in _o2b.calls)), (True, False, False))
_df = _FakeOps(drop_fail=True)
_rdf = pf.run_probe(_df, _pp, [_settle_map], dict(_RT), "R7", rebuild=lambda: dict(_RT), nonce="cc3")
check("REQ-595a: DROP 실패 → 레지스트리 항목 유지 + leaks 보고 + exit 4",
      ((_pp / pf.REGISTRY_DIR / "bbtg_probe_r7_cc3.json").exists(), bool(_rdf["leaks"]), pf.exit_code_for(_rdf["entries"], _rdf["leaks"])), (True, True, 4))
(_pp / pf.REGISTRY_DIR / "bbtg_probe_r7_cc3.json").unlink()
check("REQ-525d: 종료 코드 — 전부 verified 0, 미검증 있으면 1 (S-I9)",
      (pf.exit_code_for({"a": {"verified": True}}, []), pf.exit_code_for({"a": {"verified": True}, "b": {"verified": False}}, [])), (0, 1))
check("REQ-525a: 상관 행 0건 → verified false",
      pf.run_probe(_FakeOps(params=0), _pp, [_settle_map], dict(_RT), "R2", rebuild=lambda: dict(_RT), nonce="n2")["entries"]["settle"]["verified"], False)


def _abort(ops, runtime, nonce):
    try:
        pf.run_probe(ops, _pp, [_settle_map], runtime, "R3", rebuild=lambda: dict(_RT), nonce=nonce)
        return None
    except pf.ProbeAbort as exc:
        return str(exc)


_ad = _FakeOps(admin_ok=False)
_m = _abort(_ad, dict(_RT), "n3")
check("REQ-526d: 관리자 접속 없음 → ProbeAbort(fail closed), 계정 생성 시도 없음", (bool(_m) and "관리자" in _m,
      any("CREATE" in (c[1] or "") for c in _ad.calls if c[0] == "mysql")), (True, False))
_pg = _FakeOps()
_m = _abort(_pg, dict(_RT, db_type="postgresql"), "n4")
check("REQ-503a: 방언 밖(postgresql) → dialect_unsupported: ProbeAbort, 인프라·계정 호출 0 (G-I2)",
      ((_m or "").startswith("dialect_unsupported:"), len(_pg.calls)), (True, 0))
_sp = _FakeOps()
_m = _abort(_sp, dict(_RT, container_db={"url": "jdbc:mysql://db:3306/plaindb?a=b c"}), "n5")
check("REQ-523a: 허용 문자 밖 -D 값 → ProbeAbort + 정리, 메시지에 비밀번호 없음 (S-I15)",
      ("허용 문자 밖" in (_m or ""), "DROP DATABASE IF EXISTS `bbtg_probe_r3_n5`" in [c[1] for c in _sp.calls if c[0] == "mysql"],
       any(c[1] == "run" for c in _sp.calls if c[0] == "compose")), (True, True, False))
_rb_calls = []
_cf = _FakeOps(class_error_first=True)
_rres = pf.run_probe(_cf, _pp, [_settle_map], dict(_RT, strategy="runnable_jar"), "R4", rebuild=lambda: (_rb_calls.append(1), dict(_RT))[1], nonce="n6")
check("REQ-526a: runnable_jar 에서 NoClassDefFoundError → 폴백 1회 후 재시도",
      (len(_rb_calls), _rres["entries"]["settle"]["verified"], _rres["entries"]["settle"].get("runtime_fallback")), (1, True, True))
_ki = _FakeOps(interrupt_on_run=True)
try:
    pf.run_probe(_ki, _pp, [_settle_map], dict(_RT), "R5", rebuild=lambda: dict(_RT), nonce="n7")
    _int = False
except KeyboardInterrupt:
    _int = True
check("REQ-595a: 중단(Ctrl-C) 경로에서도 스키마·계정 DROP", (_int, "DROP DATABASE IF EXISTS `bbtg_probe_r5_n7`" in [c[1] for c in _ki.calls if c[0] == "mysql"]), (True, True))


class _A:
    docker_compose, db_admin_user, db_admin_password, wiremock_url = "docker/docker-compose.yml", "root", "x", None


_np = Path(tempfile.mkdtemp())
check("REQ-525d: runtime.json 없음 → exit 3 (S-I9)", pf.main_from_cli(_A(), _np, ["docker"], _np / "docker", "R8"), 3)
(_np / ".bbtg/artifacts/test-env").mkdir(parents=True)
(_np / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "unsupported": ["build_unsupported: gradle build"]}), encoding="utf-8")
check("REQ-503a: runtime.unsupported(Gradle) → exit 3, 사유 출력 (G-I1)", pf.main_from_cli(_A(), _np, ["docker"], _np / "docker", "R8"), 3)
_cli_src = (_SKILL / "cli.py").read_text(encoding="utf-8")
check("REQ-595a: --probe-forms 는 RUN_ID 전체 라벨 정리 앞에서 분기하고 leak_check 를 쓰지 않는다 (#7)",
      (_cli_src.index("if a.probe_forms:") < _cli_src.index("install_signal_cleanup(run_id"), "leak_check" in (_SKILL / "probe_forms.py").read_text(encoding="utf-8")),
      (True, False))
```

  (`selftest.py`가 `json`을 import하지 않았다면 블록 머리에 둔다.)
- [ ] **Step 2: 실패 확인** — `python3 skills/run-batch-job/selftest.py` → `probe_forms.py` 없음.
- [ ] **Step 3: `probe_forms.py`**

```python
#!/usr/bin/env python3
"""run-batch-job --probe-forms (spec §9.3 + 구현 단계 정오표) — 비 Boot(F2) 진입점마다 설정 주입이 실제로 먹는지 프로브 전용 스키마·계정으로 확인한다.

1) 프로브 스키마·계정 bbtg_probe_<run12>_<nonce> — 이름을 정리 레지스트리에 먼저 기록한 뒤 생성 + init DDL
2) 진입점마다 샌드박스 batch 서비스로 1회 실행(-D 는 프로브 스키마·계정, 외부 base URL 은 /t/PROBE-<nonce>-<n>; 값은 run-batch-job 과 같은 허용 문자 검사)
3) BATCH_JOB_EXECUTION_PARAMS 의 bbtg.tid 식별 파라미터 · 종료 코드 · 클래스 로딩 오류 · WireMock /t/<tid>/ 요청 수로 판정 (요청 기록은 지우지 않는다)
4) 모든 경로(성공·실패·Ctrl-C)에서 자기 스키마·계정·overlay·컨테이너만 정리하고, 정리가 끝난 자원만 레지스트리에서 지운다.
결과: .bbtg/artifacts/test-env/forms-probe.json = {"jar_sha256", "resources", "entries"}. 종료 코드: 0 / 1 미검증 / 3 사전 조건 / 4 정리 누수 / 130 중단.
이 모듈은 런타임 lint 대상이다(Boot 로더·패키징 리터럴 금지) — 런타임별 사실은 어댑터에서 얻는다.
"""
from __future__ import annotations

import importlib.util
import json
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import config_sources, forms  # noqa: E402
from common_lib.coverage_tools import EXIT_LEAK, EXIT_OK, EXIT_PRECHECK, EXIT_TESTS, redact_text, validate_jvm_props  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import PROBE_JSON, RUNTIME_JSON, artifact_sha256, scan_project  # noqa: E402  — 경로 상수 정본 (#15)

REGISTRY_DIR = ".bbtg/artifacts/test-env/probe-resources"
CLASS_ERR = re.compile(r"NoClassDefFoundError|ClassNotFoundException")
EXIT_INTERRUPTED = 130
LOG_TAIL = 40


class ProbeAbort(Exception):
    """사전 조건 미충족 — exit 3(EXIT_PRECHECK), F2 생성 불가."""


def probe_names(run_id: str, nonce: str) -> tuple:
    """같은 RUN_ID 로 겹친 프로브가 서로의 자원을 지우지 않게 nonce 를 붙인다 (G-I4). MySQL 계정 이름 32자 이하."""
    name = "bbtg_probe_%s_%s" % (re.sub(r"[^a-z0-9]", "", run_id.lower())[:12], nonce)
    return name, name


def probe_tid(nonce: str, n: int) -> str:
    return "PROBE-%s-%d" % (nonce, n)


def setup_sql(schema: str, user: str, password: str) -> list:
    return ["CREATE DATABASE `%s`" % schema, "CREATE USER '%s'@'%%' IDENTIFIED BY '%s'" % (user, password),
            "GRANT ALL ON `%s`.* TO '%s'@'%%'" % (schema, user)]


def teardown_sql(schema: str, user: str) -> list:
    return ["DROP DATABASE IF EXISTS `%s`" % schema, "DROP USER IF EXISTS '%s'@'%%'" % user]


def params_sql(schema: str, tid: str) -> str:
    return ("SELECT COUNT(*) FROM `%s`.BATCH_JOB_EXECUTION_PARAMS WHERE PARAMETER_NAME = 'bbtg.tid' AND PARAMETER_VALUE = '%s' "
            "AND IDENTIFYING = 'Y'" % (schema, tid))


def container_url(url: str, schema: str) -> str:
    return re.sub(r"(jdbc:\w+://[^/]+/)[^?]*", lambda m: m.group(1) + schema, url or "", count=1)


def judge(params_count: int, exit_code: int, tid_requests: int, log_text: str, has_base_url: bool) -> dict:
    """상관 행 1건 + 클래스 로딩 오류 없음 + (base URL 이 있으면) /t/<tid>/ 요청이 왔거나 exit 0.
    샌드박스가 원래 외부 주소를 막으므로, base URL 주입이 실패한 호출은 연결 오류 → 비0 exit 로 드러난다(정오표 E-6)."""
    class_error = bool(CLASS_ERR.search(log_text or ""))
    external_ok = (not has_base_url) or tid_requests > 0 or exit_code == 0
    return {"verified": params_count == 1 and not class_error and external_ok, "external_checked": bool(has_base_url and tid_requests > 0),
            "class_error": class_error, "tid_requests": tid_requests}


def eligible(maps: list) -> list:
    return [m for m in maps if (m.get("probe") or {}).get("required")
            and all(str(r).startswith("override_unverified:") for r in m.get("generation_reasons") or [])]


def exit_code_for(entries: dict, leaks: list) -> int:
    if leaks:
        return EXIT_LEAK
    return EXIT_OK if entries and all(v.get("verified") for v in entries.values()) else EXIT_TESTS


def _overlay_files(entry: dict, values: dict, project_dir: Path) -> dict:
    """진입점 하나 — 규칙은 config_sources.overlay_files (run-batch-job 과 공용, #9)."""
    return config_sources.overlay_files(entry.get("overrides"), values, project_dir)


class Ops:
    """docker compose·mysql(db 컨테이너 안)·WireMock 관리 API 호출 — selftest 는 같은 메서드를 가진 가짜로 바꾼다."""

    def __init__(self, base: list, cwd: Path, admin_user: str, admin_password: str, wiremock_url: str):
        self.base, self.cwd = list(base), cwd
        self.admin_user, self.admin_password, self.wiremock_url = admin_user, admin_password, wiremock_url.rstrip("/")

    def compose(self, *args, input_text=None, timeout=900):
        p = subprocess.run(self.base + [str(a) for a in args], cwd=str(self.cwd), capture_output=True, text=True, timeout=timeout, input=input_text)
        return p.returncode, (p.stdout or "") + (p.stderr or "")

    def mysql(self, sql, db="", input_text=None):
        cmd = ["exec", "-T", "db", "mysql", "-u" + self.admin_user, "-p" + self.admin_password, "-N", "-B"] + ([db] if db else []) + (["-e", sql] if sql else [])
        return self.compose(*cmd, input_text=input_text, timeout=300)

    def wiremock_count(self, path_prefix):
        """이 프로브 tid 접두의 요청 수만 센다 — 요청 기록 전체를 읽거나 지우지 않는다(다른 실행의 기록 보존, S-I15)."""
        body = json.dumps({"urlPathPattern": re.escape(path_prefix) + ".*"}).encode("utf-8")
        req = urllib.request.Request(self.wiremock_url + "/__admin/requests/count", data=body, method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return int(json.loads(r.read().decode("utf-8") or "{}").get("count", 0))

    def rm_label(self, selector):
        p = subprocess.run(["docker", "ps", "-aq", "--filter", "label=%s" % selector], capture_output=True, text=True, timeout=60)
        ids = p.stdout.split()
        if ids:
            subprocess.run(["docker", "rm", "-f"] + ids, capture_output=True, timeout=120)


def _last_int(out: str) -> int:
    return next((int(l.strip()) for l in reversed((out or "").splitlines()) if l.strip().isdigit()), 0)


def _probe_one(ops, project_dir: Path, entry: dict, values: dict, tid: str, run_id: str, schema: str, overlays: list, cdir: Path) -> dict:
    props = {o["key"]: values[o["role"]] for o in entry.get("overrides") or [] if o.get("via") == "jvm_sysprop" and values.get(o.get("role"))}
    errs = validate_jvm_props(props, tid)                        # run-batch-job 과 같은 허용 문자 검사 — 공백 등은 JVM 이 옵션을 쪼갠다
    if errs:
        raise ProbeAbort("; ".join(errs))
    cmd = ["run", "--rm", "--name", "bbtg-%s-probe-%s" % (run_id, tid.lower()), "--label", "bbtg.run=" + run_id, "--label", "bbtg.probe=" + schema,
           "-e", "JAVA_TOOL_OPTIONS=" + " ".join("-D%s=%s" % kv for kv in sorted(props.items()))]
    files = _overlay_files(entry, values, project_dir)
    if files:
        d = cdir / "bbtg-overlay" / tid                               # run-batch-job overlay_leaks(cdir, …)와 같은 기준 (#14)
        overlays.append(d)
        for rel, content in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(content, encoding="utf-8")
        cmd += ["-v", "%s:/bbtg-overlay:ro" % d.resolve()]
    adapter = (registry.by_runtime(entry.get("runtime") or "spring") or registry.by_runtime("spring"))()
    rc, out = ops.compose(*(cmd + ["batch"] + adapter.job_launch_args(entry) + ["bbtg.tid=%s" % tid]), timeout=600)
    q_rc, q_out = ops.mysql(params_sql(schema, tid))
    has_base = any(o.get("role") == "base_url" for o in entry.get("overrides") or [])
    res = judge(_last_int(q_out) if q_rc == 0 else 0, rc, ops.wiremock_count("/t/%s/" % tid) if has_base else 0, out, has_base)
    res.update({"exit_code": rc, "log_tail": redact_text("\n".join((out or "").splitlines()[-LOG_TAIL:]))})
    return res


def run_probe(ops, project_dir: Path, maps: list, runtime: dict, run_id: str, rebuild, nonce=None, cdir=None) -> dict:
    nonce = nonce or secrets.token_hex(3)
    cdir = Path(cdir) if cdir else project_dir / "docker"            # compose 파일 디렉터리 (#14)
    schema, user = probe_names(run_id, nonce)
    reg = project_dir / REGISTRY_DIR / (schema + ".json")
    password = secrets.token_hex(12)
    out = {"resources": {"schema": schema, "user": user, "nonce": nonce}, "entries": {}, "leaks": []}
    created, overlays = False, []
    try:
        scope = forms.scope_reasons(None, runtime.get("db_type") or "mysql")   # 문구 정본은 forms (#15)
        if scope:
            raise ProbeAbort(scope[0])
        rc, text = ops.compose("up", "-d", "--wait", "db", "wiremock")
        if rc != 0:
            raise ProbeAbort("인프라 기동 실패: %s" % text[-400:])
        rc, text = ops.mysql("SELECT 1")
        if rc != 0:
            raise ProbeAbort("프로브 관리자 접속 실패(--db-admin-user/--db-admin-password) — 프로브를 실행하지 않는다: %s" % text[-300:])
        reg.parent.mkdir(parents=True, exist_ok=True)                 # 생성 전에 이름을 기록 — 중간에 죽어도 무엇을 지울지 남는다
        reg.write_text(json.dumps({"schema": schema, "user": user, "run_id": run_id, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}),
                       encoding="utf-8")
        created = True                                                # DROP … IF EXISTS 는 부분 생성에도 안전하다
        for sql in setup_sql(schema, user, password):
            rc, text = ops.mysql(sql)
            if rc != 0:
                raise ProbeAbort("프로브 스키마·계정 생성 실패: %s" % text[-300:])
        for ddl in sorted((cdir / "init-db").glob("*.sql")):
            rc, text = ops.mysql("", db=schema, input_text=ddl.read_text(encoding="utf-8"))
            if rc != 0:
                raise ProbeAbort("init DDL %s 적용 실패: %s" % (ddl.name, text[-300:]))
        rc, text = ops.compose("build", "batch")
        if rc != 0:
            raise ProbeAbort("batch 이미지 빌드 실패: %s" % text[-400:])
        values = {"db_url": container_url((runtime.get("container_db") or {}).get("url") or "", schema), "db_user": user, "db_password": password}
        retried = False
        for n, entry in enumerate(maps, 1):
            tid = probe_tid(nonce, n)
            values["base_url"] = "http://wiremock:8080/t/%s" % tid
            res = _probe_one(ops, project_dir, entry, values, tid, run_id, schema, overlays, cdir)
            if res["class_error"] and runtime.get("strategy") == "runnable_jar" and not retried:
                retried = True                                        # spec §7.1-3: 실행 jar 판정이 틀렸다 → copy-dependencies 로 바꾸고 1회 재시도
                runtime = rebuild()
                res = _probe_one(ops, project_dir, entry, values, tid, run_id, schema, overlays, cdir)
                res["runtime_fallback"] = True
            res["classpath_strategy"] = runtime.get("strategy")
            out["entries"][entry["name"]] = res
        return out
    finally:
        clean = True
        if created:
            for sql in teardown_sql(schema, user):
                rc, _t = ops.mysql(sql)
                clean = clean and rc == 0
        for d in overlays:
            shutil.rmtree(d, ignore_errors=True)
            if d.exists():
                clean = False
                out["leaks"].append(str(d))
        if created:
            ops.rm_label("bbtg.probe=" + schema)                      # 자기 자원 라벨만 — 같은 RUN_ID 의 다른 프로브 컨테이너는 건드리지 않는다
        if created and clean:
            reg.unlink()
        elif created:
            out["leaks"].append("%s (registry %s)" % (schema, reg))
            print("⚠️  프로브 자원 정리 실패: %s — 레지스트리 %s 를 남긴다" % (schema, reg), file=sys.stderr)


def _render_plain():
    path = Path(__file__).resolve().parent.parent / "prepare-test-env" / "render_plain.py"
    spec = importlib.util.spec_from_file_location("pte_render_plain", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _default_rebuild(project_dir: Path, ops, artifact_file: str, cdir: Path):
    def rebuild() -> dict:
        project = scan_project(project_dir)
        rt = json.loads((project_dir / RUNTIME_JSON).read_text(encoding="utf-8"))
        cls = registry.by_id(rt.get("adapter")) or registry.by_runtime(rt.get("runtime") or "spring")
        cp = cls().classpath_strategy(project, project_dir / (rt.get("jar") or ("target/" + artifact_file)), force="copy_dependencies")
        rt.update(cp.to_json())
        (project_dir / RUNTIME_JSON).write_text(json.dumps(rt, indent=2, ensure_ascii=False), encoding="utf-8")
        (cdir / "Dockerfile").write_text(_render_plain().render_dockerfile(rt, Path(rt.get("jar") or artifact_file).name), encoding="utf-8")
        ops.compose("build", "batch")
        return rt
    return rebuild


def main_from_cli(a, project_dir: Path, base: list, cdir: Path, run_id: str) -> int:
    from common_lib.shared_sut import compose_config, service_env, literal
    runtime_path = project_dir / RUNTIME_JSON
    if not runtime_path.is_file():
        print("❌ %s 없음 — 먼저 prepare-test-env --path . --resolve-classpath 를 실행하세요" % RUNTIME_JSON)
        return EXIT_PRECHECK
    runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
    if runtime.get("unsupported"):
        for r in runtime["unsupported"]:
            print("❌ %s" % r)
        return EXIT_PRECHECK
    maps = []
    d = project_dir / ".bbtg/artifacts/batch-map"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if m.get("kind") == "batch_job" and m.get("runtime") in ("spring", "plain"):
            maps.append(m)
    targets = eligible(maps)
    if not targets:
        print("❌ 프로브할 비 Boot 진입점이 없습니다 — inspect-batch --job <name> 으로 batch-map 을 먼저 만드세요")
        return EXIT_PRECHECK
    admin_password = a.db_admin_password or literal(service_env(compose_config(project_dir / a.docker_compose), "db").get("MYSQL_ROOT_PASSWORD"))
    if not admin_password:
        print("❌ 프로브 관리자 비밀번호를 알 수 없습니다(--db-admin-password 또는 compose db MYSQL_ROOT_PASSWORD) — fail closed")
        return EXIT_PRECHECK
    import signal as _signal

    def _interrupt(signum, frame):                         # 자체 핸들러 — RUN_ID 전체 라벨 정리(install_signal_cleanup)를 쓰지 않는다 (#7)
        raise KeyboardInterrupt()

    _signal.signal(_signal.SIGINT, _interrupt)
    _signal.signal(_signal.SIGTERM, _interrupt)
    ops = Ops(base, project_dir, a.db_admin_user, admin_password, a.wiremock_url or "http://localhost:9091")
    try:
        res = run_probe(ops, project_dir, targets, runtime, run_id, _default_rebuild(project_dir, ops, runtime.get("jar") or "", cdir), cdir=cdir)
    except ProbeAbort as exc:
        print("❌ %s" % redact_text(str(exc)))
        return EXIT_PRECHECK
    except KeyboardInterrupt:
        print("⚠️  프로브 중단 — 스키마·계정·컨테이너 정리 완료")
        return EXIT_INTERRUPTED
    out = project_dir / PROBE_JSON
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"jar_sha256": artifact_sha256(project_dir), "resources": res["resources"], "entries": res["entries"]},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    for name, r in res["entries"].items():
        print("  %s %s (exit %s, external_checked=%s, /t/<tid>/ requests=%s)" % ("✅" if r["verified"] else "❌", name, r["exit_code"],
                                                                              r["external_checked"], r["tid_requests"]))
    print("  결과: %s — inspect-batch --job <이름> 을 다시 실행하면 verified=false 진입점이 override_unverified: 로 바뀐다" % out)
    if res["leaks"]:
        print("❌ 프로브 자원 정리 누수: %s" % res["leaks"])
    return exit_code_for(res["entries"], res["leaks"])
```

  `common_lib.shared_sut`의 `compose_config(compose_path, docker_cmd=("docker",), extra_files=())`·`service_env(cfg, service)`·`literal(value)`는 기존 함수다(2026-10-20 확인).
- [ ] **Step 4: `cli.py` 배선** — `main()`의 인자에:

```python
    ap.add_argument("--probe-forms", action="store_true", help="pre-step: 비 Boot(F2) 진입점 설정 주입 실효 프로브 → .bbtg/artifacts/test-env/forms-probe.json (exit 0/1/3/4/130)")
    ap.add_argument("--db-admin-user", default="root", help="--probe-forms: 프로브 스키마·계정 생성용 관리자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="--probe-forms: 관리자 비밀번호 (기본 compose db 의 MYSQL_ROOT_PASSWORD)")
```

  `install_signal_cleanup(run_id)` **앞**에 둔다(사전 점검 #7). 프로브에는 RUN_ID 전체 라벨 정리(시그널 핸들러·atexit `leak_check(run_id)`)를 걸지 않는다 — 같은 RUN_ID의 다른 실행 컨테이너를 지우지 않게. `main_from_cli`가 자체 SIGINT·SIGTERM 핸들러(KeyboardInterrupt → `run_probe`의 `finally` 정리 → exit 130)를 두고 컨테이너는 `bbtg.probe=<schema>` 라벨만 정리한다. Task 11 `forms_precheck`보다도 앞이다(프로브가 `probe.verified`를 만드는 단계):

```python
    if a.probe_forms:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("rbj_probe_forms", Path(__file__).resolve().parent / "probe_forms.py")
        probe_forms = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(probe_forms)
        sys.exit(probe_forms.main_from_cli(a, project_dir, compose_cmd(a.docker_compose, project_name), compose_dir(a.docker_compose, project_dir), run_id))
```

- [ ] **Step 5: 통과 확인** — JDK17 접두로 `python3 tests/run_selftests.py --skill run-batch-job` → PASS, SKIP 0. `python3 -m compileall -q skills/run-batch-job` → 0. 런타임 lint: `python3 -c "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; print([h for h in lint.scan_runtime('.') if 'probe_forms' in h[0]])"` → `[]`.
- [ ] **Step 6: 커밋**

```bash
git add skills/run-batch-job/probe_forms.py skills/run-batch-job/cli.py skills/run-batch-job/selftest.py
git commit -m "feat(run-batch-job): --probe-forms override effectiveness probe with nonce-scoped schema/account, registry and full cleanup

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 13: `ScheduledLauncher.startResident`·`awaitEffect`·`forced`/`leak` + `run-scheduled-job` 상주형 precheck — opus

**REQ-IDs:** REQ-522a, REQ-522b, REQ-532a, REQ-532b, REQ-532c, REQ-542a, REQ-551b, REQ-553a

**Files:**
- Modify: `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`(`Effect`, `startResident`×2, `launch` 추출, `dockerCommand(tid, args, service)`, `awaitEffect`, `baseline`, `effectCount`, `countEffect`, `wiremockCount`, `containerState`, `logTail`, `stop()`의 `forced`·`leak`)
- Modify: `skills/generate-scheduled-tests/selftest_support/FakeDocker.sh`(`inspect`), Create: `skills/generate-scheduled-tests/selftest_support/ResidentProbe.java`
- Modify: `skills/run-scheduled-job/cli.py`(`needs_inject_precheck` 근처(약 57~60행)에 `resident_only`, 주입 precheck 조건, 정리 호출 5곳 `graceful=True`)
- Modify: `skills/common_lib/coverage_tools.py`(`leak_check`·`install_signal_cleanup`·`run_test_process`의 `graceful` 인자 — S-I6)
- Test: `skills/generate-scheduled-tests/selftest.py`, `skills/run-scheduled-job/selftest.py`

**Interfaces:**
- Consumes: Task 9 batch-map(`trigger.overrides`, `trigger.service`, `observe.window_s`, `coexisting`), Task 11 `BatchLauncher.writeRunRecord(…, forced, leak)`, 2차 `TestSchema.db()`·`containerJdbcUrl()`, `SchemaDb.count(sql)`.
- Produces(Java, 패키지 비공개 — 생성 테스트와 같은 패키지):
  - `record ScheduledLauncher.Effect(String kind, String table, String predicate, String method, String pathSuffix)` + `Effect.dbWrite(table, predicate)`, `Effect.wiremock(method, pathSuffix)`, `countSql()`.
  - `static ScheduledLauncher startResident(String tid, String entryStem, TestSchema schema, Effect target, List<String> extraArgs)`, 같은 이름의 `(String tid, String entryStem, SchemaDb db, String containerJdbcUrl, Effect target, List<String> extraArgs)`(selftest·진단용).
  - `long awaitEffect(Effect target, long minEffects, Duration window)` — 실패 메시지 정본: `"SUT exited before effect (exit <code>): <로그 50줄>"`, `"resident effect not observed within <w>s (allowance <a>s): observed=<k-base>"`.
  - `long baseline()`, `long effectCount(Effect target)`.
  - run record(STOPPED)의 `forced`(정지 후 컨테이너 exit 137 = SIGKILL), `leak`(`rm -f` 1회 재시도 후에도 실패).
- Produces(Python): `run-scheduled-job.resident_only(test_classes, batch_map_dir) -> bool`.

- [ ] **Step 1: 공통 헬퍼 + 실패하는 selftest** — `skills/generate-scheduled-tests/selftest.py`의 `main()` 안 LauncherProbe 블록 뒤에(같은 들여쓰기):

```python
    # ---------- 4a F6a: startResident / awaitEffect (REQ-522, 532, 542a, 553) ----------
    bm_resident = write_json("heartbeat-runner-run.json", {"kind": "resident_loop", "trigger": {"kind": "resident.loop", "overrides": ["--app.cleanup.cron=-"]},
                                                          "observe": {"window_s": 60}, "coexisting": []})
    props_res = base_props + ["-Dtest.batch.launch-argv=" + json.dumps([FAKE, "compose", "-f", "x.yml", "run", "--rm"])]

    def _resident(scenario, extra_env=None, bm=None):
        """ResidentProbe <scenario> <batch-map.json> 를 가짜 docker 로 실행 → (rc, stdout, stderr, docker 로그 줄)."""
        plog = Path(tempfile.mkdtemp()) / "docker.log"
        env = {"FAKE_DOCKER_LOG": str(plog), **(extra_env or {})}
        rr = java([PKG + ".ResidentProbe", scenario, str(bm or bm_resident)], env=env, timeout=120, props=props_res)
        return rr.returncode, rr.stdout, rr.stderr, (plog.read_text(encoding="utf-8").splitlines() if plog.exists() else [])

    rc_o, out_o, err_o, log_o = _resident("observed")
    rv = rvals(out_o)
    check("REQ-532a: 상주형 fireAt 은 null (발화 시각 없음 — S-I14)", rv.get("fireAt"), "null")
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    runl = next((l for l in log_o if l.startswith("compose") and " run -d " in l), "")
    check("REQ-532a: 기준값은 기동 직전 값, 증가분이 보이면 반환", (rv.get("baseline"), rv.get("seen"), rv.get("end"), err_o[-300:] if rc_o else ""), ("1", "2", "ok", ""))
    check("REQ-532a: 실행 인자 — batch-map 무력화 인자 + 테스트 스키마 URL, 발화 시각 치환 없음",
          ((runl + " ").count(" --app.cleanup.cron=- "), "--spring.datasource.url=jdbc:h2:mem:x" in runl, "${FIRE" in runl, " --rm" in runl), (1, True, False, False))
    check("REQ-522a: 정지 = stop -t 10 → rm -f, 기록 STOPPED·forced=false·leak=false",
          ("stop -t 10 bbtg-R1-T1" in log_o, rec.get("state"), rec.get("forced"), rec.get("leak")), (True, "STOPPED", False, False))
    rc_e, out_e, err_e, log_e = _resident("exited", {"FAKE_DOCKER_INSPECT": "exited 1"})
    rv = rvals(out_e)
    check("REQ-553a: SUT 가 먼저 죽으면 첫 폴링에서 'SUT exited before effect' (Review Focus 4)",
          (rv.get("error", "").startswith("SUT exited before effect (exit 1)"), int(rv.get("elapsed_ms", "99999")) < 5000), (True, True))
    rc_t, out_t, err_t, log_t = _resident("timeout")
    check("REQ-532c: 창 안에 효과 없음 → 'resident effect not observed within'",
          bool(re.fullmatch(r"resident effect not observed within 2s \(allowance \d+s\): observed=0", rvals(out_t).get("error", ""))), True)
    check("REQ-522b: 실패 경로에서도 정지(stop → rm)", ("stop -t 10 bbtg-R1-T1" in log_t, "rm -f bbtg-R1-T1" in log_t), (True, True))
    _resident("observed", {"FAKE_DOCKER_INSPECT_AFTER_STOP": "exited 137"})
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    check("REQ-522a: SIGTERM 유예(10초) 안에 안 끝나 SIGKILL(137) → forced=true", rec.get("forced"), True)
    bm_guard = write_json("guard-resident.json", {"kind": "resident_loop", "trigger": {"kind": "resident.loop", "overrides": []}, "observe": {"window_s": 60},
                                                  "coexisting": [{"name": "a.X#m", "cron": "*/10 * * * * *", "zone": "UTC", "cron_dialect": "spring", "trigger": "scheduled.hardcoded"}]})
    rc_g, out_g, err_g, log_g = _resident("observed", bm=bm_guard)
    check("REQ-542a: 동거 하드코딩 cron 이 창 안이면 기동 전에 실패 (docker run 0회)", ("동거 하드코딩 cron" in (out_g + err_g), any(" run -d " in l for l in log_g)), (True, False))
```

  `skills/run-scheduled-job/selftest.py` 끝(요약 앞)에:

```python
# ─── 4a: 상주형(F6a)만 고르면 주입 precheck 생략 (REQ-532a) ───
_bmd = Path(tempfile.mkdtemp())
(_bmd / "heartbeat-runner-run.json").write_text(json.dumps({"kind": "resident_loop", "pascal_name": "HeartbeatRunnerRun", "trigger": {"service": "scheduled"}}), encoding="utf-8")
(_bmd / "inj-loop-run.json").write_text(json.dumps({"kind": "resident_loop", "pascal_name": "InjLoopRun", "trigger": {"service": "scheduled-inject"}}), encoding="utf-8")
(_bmd / "settle-scheduler-settle-daily.json").write_text(json.dumps({"kind": "scheduled_method", "pascal_name": "SettleSchedulerSettleDaily"}), encoding="utf-8")
check("REQ-532a: resident_only — 상주형만 true, 섞이거나 비었거나 주입 기동이면 false",
      [rsj.resident_only(c, _bmd) for c in ("HeartbeatRunnerRunScheduledBlackBoxTest", "HeartbeatRunnerRunScheduledBlackBoxTest,SettleSchedulerSettleDailyScheduledBlackBoxTest",
                                            "", "InjLoopRunScheduledBlackBoxTest")], [True, False, False, False])
```

  (이 파일은 `json`·`tempfile`·`Path`를 이미 import한다 — 없으면 블록 머리에 둔다.)

  기존 단언 수정(같은 파일, 사전 점검 #8): `check("REQ-115b: 타임아웃 시 stop() 호출(logs → stop → rm)", …, ["logs", "stop", "rm"])`의 이름을 `…(logs → stop → inspect → rm)`, 기대값을 `["logs", "stop", "inspect", "rm"]`로 바꾼다 — spec §11의 `forced` 판정이 정지 뒤 상태 조회(`inspect`)를 하기 때문이다.
- [ ] **Step 2: 실패 확인** — JDK17 접두로 `python3 skills/generate-scheduled-tests/selftest.py` → `ResidentProbe` 없음(컴파일 대상 없음)으로 FAIL. `python3 skills/run-scheduled-job/selftest.py` → `resident_only` 없음.
- [ ] **Step 3: `FakeDocker.sh`·`ResidentProbe.java`** — `FakeDocker.sh`의 `case`에 `logs)` 줄 뒤:

```sh
  inspect)   # docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' <name> — stop 이후에는 FAKE_DOCKER_INSPECT_AFTER_STOP 이 있으면 그 값
    if [ -n "$FAKE_DOCKER_INSPECT_AFTER_STOP" ] && grep -q '^stop ' "${FAKE_DOCKER_LOG:-/dev/null}" 2>/dev/null; then
      printf '%s\n' "$FAKE_DOCKER_INSPECT_AFTER_STOP"
    else
      printf '%s\n' "${FAKE_DOCKER_INSPECT-running 0}"
    fi;;
```

  `selftest_support/ResidentProbe.java`:

```java
package bbtg.selftest;

import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;

/** ScheduledLauncher.startResident/awaitEffect 를 가짜 docker + H2 로 검증하는 자식 JVM 진입점.
 *  ResidentProbe <observed|exited|timeout> <batch-map.json> — 결과 "R <key>=<value>". */
public class ResidentProbe {
    static void r(String key, Object value) { System.out.println("R " + key + "=" + value); System.out.flush(); }

    public static void main(String[] a) throws Exception {
        Path bm = Path.of(a[1]);
        System.setProperty("test.scheduled.batch-map-dir", bm.getParent().toString());
        String stem = bm.getFileName().toString().replaceFirst("\\.json$", "");
        SchemaDb db = new SchemaDb("jdbc:h2:mem:res" + a[0] + System.nanoTime() + ";DB_CLOSE_DELAY=-1", "sa", "");
        db.execute("CREATE TABLE heartbeat (id INT)");
        db.execute("INSERT INTO heartbeat VALUES (1)");                         // 기동 전 1행 → 기준값 1
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        Instant t0 = Instant.now();
        try (ScheduledLauncher sut = ScheduledLauncher.startResident("T1", stem, db, "jdbc:h2:mem:x", target, List.of("--x=1"))) {
            r("baseline", sut.baseline());
            r("fireAt", sut.fireAt());
            if ("observed".equals(a[0])) {
                new Thread(() -> {
                    try {
                        Thread.sleep(700);
                        db.execute("INSERT INTO heartbeat VALUES (2)");
                    } catch (Exception e) {
                        throw new RuntimeException(e);
                    }
                }).start();
                r("seen", sut.awaitEffect(target, 1, Duration.ofSeconds(10)));
            } else {
                try {
                    sut.awaitEffect(target, 1, Duration.ofSeconds(2));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                }
            }
        } catch (AssertionError e) {
            r("error", e.getMessage().split("\n")[0]);                           // 가드 실패 등 기동 전 실패
        }
        r("elapsed_ms", Duration.between(t0, Instant.now()).toMillis());
        r("end", "ok");
    }
}
```

  `"SUT exited before effect (exit 1): <로그>"` 메시지의 첫 줄만 기록한다(로그 꼬리가 여러 줄이다).

- [ ] **Step 4: `ScheduledLauncher.java`** — 클래스 필드 선언부(`private boolean stopped;` 뒤)에:

```java
    private SchemaDb effectDb;
    private long baseline;
    private boolean forced;

    /** 상주형(F6a) 관측 대상 — batch-map observe.target 을 옮긴다 (spec §6.3·§8.2). */
    record Effect(String kind, String table, String predicate, String method, String pathSuffix) {
        static Effect dbWrite(String table, String predicate) { return new Effect("db_write", table, predicate, null, null); }
        static Effect wiremock(String method, String pathSuffix) { return new Effect("wiremock", null, null, method, pathSuffix); }
        String countSql() { return "SELECT COUNT(*) FROM " + table + (predicate == null || predicate.isBlank() ? "" : " WHERE " + predicate); }
    }
```

  `dockerCommand(String tid, List<String> appArgs)`를 서비스 인자 판으로 나눈다:

```java
    static List<String> dockerCommand(String tid, List<String> appArgs) {
        return dockerCommand(tid, appArgs, System.getProperty("test.scheduled.service", "scheduled"));
    }

    static List<String> dockerCommand(String tid, List<String> appArgs, String service) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\"]")));
        cmd.remove("--rm");                                                                    // 장기 실행: 명시 stop/rm (REQ-116a)
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + jacoco, service));
        cmd.addAll(appArgs);
        return cmd;
    }
```

  private `start(String tid, Map<String, Object> entry, List<String> extraArgs, Duration allowance)`의 본문을 둘로 나눈다 — 가드·인자 조립은 그대로 두고, `Instant startedAt = Instant.now();`부터 `return l;`까지를 새 메서드 `launch`로 옮긴다(아래가 옮긴 뒤의 전체 코드다 — 바뀐 곳은 `dockerCommand`의 서비스 인자뿐):

```java
    private static ScheduledLauncher start(String tid, Map<String, Object> entry, List<String> extraArgs, Duration allowance) throws IOException, InterruptedException {
        long maxAwait = Long.parseLong(System.getProperty("test.scheduled.max-await-seconds", "600"));
        Instant now = now();
        guardCoexisting(entry, now, allowance.toSeconds() + maxAwait + 30);                    // 실패 시 docker 호출 0회
        Instant fireAt = now.plus(allowance);
        List<String> appArgs = buildArgs(entry, extraArgs, fireAt, allowance);
        return launch(tid, appArgs, fireAt, allowance, System.getProperty("test.scheduled.service", "scheduled"));
    }

    /** 컨테이너 기동 + STARTED 기록 (기록 실패 시 정리 후 전파) — start·startResident 공용. 상주형은 fireAt == null. */
    private static ScheduledLauncher launch(String tid, List<String> appArgs, Instant fireAt, Duration allowance, String service) throws IOException, InterruptedException {
        Instant startedAt = Instant.now();
        Process p = new ProcessBuilder(dockerCommand(tid, appArgs, service)).redirectErrorStream(true).start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
        boolean exited = p.waitFor(60, TimeUnit.SECONDS);
        if (!exited || p.exitValue() != 0) {
            p.destroyForcibly();
            String rm = BatchLauncher.dockerRemove(BatchLauncher.containerName(tid));
            AssertionError e = new AssertionError("scheduled container start failed" + (exited ? " (exit " + p.exitValue() + ")" : " (60s 초과)") + ": " + BatchLauncher.redact(out.joinTail()));
            if (rm != null) e.addSuppressed(new IOException(rm));
            throw e;
        }
        ScheduledLauncher l = new ScheduledLauncher(tid, startedAt, fireAt, allowance, appArgs);
        try {
            BatchLauncher.writeRunRecord(tid, appArgs, -1, startedAt, Instant.now(), BatchLauncher.redact(out.joinTail()), "STARTED");
        } catch (IOException | RuntimeException recordFailure) {                               // 기록 실패로 컨테이너가 고아가 되지 않게 정리 후 전파
            l.stopped = true;
            try {
                Process s = new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", l.name).redirectErrorStream(true).start();
                BatchLauncher.TailDrain sd = BatchLauncher.TailDrain.start(s.getInputStream());
                if (!s.waitFor(40, TimeUnit.SECONDS)) s.destroyForcibly();
                sd.joinTail();
            } catch (IOException stopFailure) {
                recordFailure.addSuppressed(stopFailure);
            }
            String rm = BatchLauncher.dockerRemove(l.name);
            if (rm != null) recordFailure.addSuppressed(new IOException(rm));
            throw recordFailure;
        }
        return l;
    }
```

  `startResident`·관측·정지(같은 클래스, `fireAt()` 아래):

```java
    static ScheduledLauncher startResident(String tid, String entryStem, TestSchema schema, Effect target, List<String> extraArgs) throws Exception {
        return startResident(tid, entryStem, schema.db(), schema.containerJdbcUrl(), target, extraArgs);
    }

    /** 상주형 기동 (spec §8.1·§8.2): 가드 → 기동 직전 기준값 → 원래 진입점 + 테스트 스키마 URL + batch-map 무력화 인자. 발화 시각 없음. */
    static ScheduledLauncher startResident(String tid, String entryStem, SchemaDb db, String containerJdbcUrl, Effect target, List<String> extraArgs) throws Exception {
        Map<String, Object> entry = entry(entryStem);
        Duration allowance = effectiveAllowance(Duration.ofSeconds(10));
        Instant now = now();
        guardCoexisting(entry, now, allowance.toSeconds() + residentWindow(entry) + 30);    // 실패 시 docker 호출 0회
        long base = countEffect(db, target, tid);
        List<String> extra = new ArrayList<>(extraArgs);
        extra.add("--spring.datasource.url=" + containerJdbcUrl);
        Object svc = MiniJson.map(entry.get("trigger")).get("service");
        ScheduledLauncher l = launch(tid, buildArgs(entry, extra, now, allowance), null, allowance,
                svc == null ? System.getProperty("test.scheduled.service", "scheduled") : MiniJson.str(svc));
        l.effectDb = db;
        l.baseline = base;
        return l;
    }

    static long residentWindow(Map<String, Object> entry) {
        Object w = MiniJson.map(entry.get("observe")).get("window_s");
        return w == null ? 60 : (long) Double.parseDouble(MiniJson.str(w));
    }

    long baseline() { return baseline; }

    long effectCount(Effect target) throws Exception { return countEffect(effectDb, target, tid); }

    static long countEffect(SchemaDb db, Effect t, String tid) throws Exception {
        return "wiremock".equals(t.kind()) ? wiremockCount(t.method() == null ? "ANY" : t.method(), "/t/" + tid + "/.*") : db.count(t.countSql());
    }

    /** WireMock /__admin/requests/count (urlPathPattern) — 생성 테스트의 WireMockStubs 에 기대지 않는 자체 구현. */
    static long wiremockCount(String method, String urlPathPattern) throws IOException, InterruptedException {
        String body = "{\"method\":\"" + method + "\",\"urlPathPattern\":\"" + urlPathPattern + "\"}";
        java.net.http.HttpResponse<String> r = java.net.http.HttpClient.newHttpClient().send(
                java.net.http.HttpRequest.newBuilder(java.net.URI.create(System.getProperty("test.wiremock.url", "http://localhost:9091") + "/__admin/requests/count"))
                        .header("Content-Type", "application/json").POST(java.net.http.HttpRequest.BodyPublishers.ofString(body)).build(),
                java.net.http.HttpResponse.BodyHandlers.ofString());
        Matcher m = Pattern.compile("\"count\"\\s*:\\s*(\\d+)").matcher(r.body());
        if (r.statusCode() != 200 || !m.find()) throw new AssertionError("WireMock 요청 수 조회 실패 status=" + r.statusCode());
        return Long.parseLong(m.group(1));
    }

    /** 500ms 마다 컨테이너 상태 → 효과 수. 기준값 + n 이상이면 반환, 컨테이너가 먼저 끝나면 즉시 실패, 시한(allowance + window) 초과도 실패 (spec §8.2). */
    long awaitEffect(Effect target, long minEffects, Duration window) throws Exception {
        Instant deadline = Instant.now().plus(allowance).plus(window);
        long seen = baseline;
        while (Instant.now().isBefore(deadline)) {
            String state = containerState();
            if (!state.startsWith("running")) {
                String code = state.contains(" ") ? state.substring(state.lastIndexOf(' ') + 1) : "?";
                String tail = logTail(50);
                stop();
                throw new AssertionError("SUT exited before effect (exit " + code + "): " + BatchLauncher.redact(tail));
            }
            seen = countEffect(effectDb, target, tid);
            if (seen >= baseline + minEffects) return seen;
            Thread.sleep(500);
        }
        stop();
        throw new AssertionError("resident effect not observed within " + window.toSeconds() + "s (allowance " + allowance.toSeconds() + "s): observed=" + (seen - baseline));
    }

    /** docker inspect → "<Status> <ExitCode>" (예: "running 0", "exited 137"). 조회 실패면 그 출력 그대로. */
    String containerState() throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return d.joinTail().trim();
    }

    String logTail(int lines) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", "--tail", String.valueOf(lines), name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return d.joinTail();
    }
```

  `stop()`를 다음으로 바꾼다(정지 후 상태로 `forced`, `rm -f` 1회 재시도 후에도 실패면 `leak` — 기존 `STOPPED`/`TIMEOUT` 상태 규칙은 유지):

```java
    void stop() throws IOException, InterruptedException {
        if (stopped) return;
        stopped = true;
        Process s = new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain sd = BatchLauncher.TailDrain.start(s.getInputStream());
        if (!s.waitFor(40, TimeUnit.SECONDS)) s.destroyForcibly();
        sd.joinTail();
        forced = containerState().endsWith(" 137");                                             // SIGTERM 유예 초과 → SIGKILL (spec §11)
        String rm = BatchLauncher.dockerRemove(name);
        if (rm != null) rm = BatchLauncher.dockerRemove(name);                                  // 1회 재시도 — 그래도 남으면 leak
        BatchLauncher.writeRunRecord(tid, args, 0, started, Instant.now(), BatchLauncher.redact(rm == null ? "" : rm), rm == null ? "STOPPED" : "TIMEOUT", forced, rm != null);
    }
```

- [ ] **Step 4b: `fireAt == null` 소비처 확인 (S-I14)** — `grep -rn "fireAt" skills/*/templates/*.java skills/*/selftest_support/*.java` → `ScheduledLauncher.java` 밖의 사용이 없어야 한다(2026-10-20 확인: 없음). `ScheduledLauncher` 안의 사용처는 필드·생성자·`fireAt()`·`buildArgs`(상주형은 `now`를 넘긴다)·`awaitDb` 메시지다. `awaitDb` 메시지의 `"스케줄 미발화: fireAt=" + fireAt`를 `"스케줄 미발화: fireAt=" + (fireAt == null ? "n/a(resident)" : fireAt)`로 바꾼다. 위 selftest `REQ-532a: 상주형 fireAt 은 null`이 이 경계를 고정한다.
- [ ] **Step 4c: 상주 SUT의 시그널·시한 초과 정리 (S-I6)** — `coverage_tools.leak_check(run_id, docker_cmd=("docker",), graceful=False)`: `graceful`이면 라벨 범위 id들에 `docker stop -t 10 <ids>`(SIGTERM → 10초 → SIGKILL) 뒤 `rm -f <ids>`. `install_signal_cleanup(..., graceful=False)`와 `run_test_process(..., graceful=False)`가 이 값을 `leak_check`에 넘긴다(기본값 False — 1차·3a·3b 동작 불변). `run-scheduled-job/cli.py`의 `install_signal_cleanup(` 2곳·`run_test_process(` 2곳·`leak_check(run_id)` 1곳에 `graceful=True`. 코드:

```python
def leak_check(run_id: str, docker_cmd=("docker",), graceful: bool = False) -> list:
    ps = subprocess.run(list(docker_cmd) + ["ps", "-aq", "--filter", "label=bbtg.run=%s" % run_id], capture_output=True, text=True)
    ids = ps.stdout.split()
    if ids:
        if graceful:                   # 상주 SUT(2차·F6a): 종료 훅이 돌 시간을 준 뒤 지운다 — 라벨 범위만 (S-I6)
            subprocess.run(list(docker_cmd) + ["stop", "-t", "10"] + ids, capture_output=True, timeout=120)
        subprocess.run(list(docker_cmd) + ["rm", "-f"] + ids, capture_output=True)
    return ids
```

  `skills/run-scheduled-job/selftest.py` 끝(요약 앞)에:

```python
# ─── 4a: 상주 SUT 정리 경로 — 라벨 범위 stop -t 10 → rm -f (REQ-522b, S-I6) ───
from common_lib.coverage_tools import leak_check as _lc  # noqa: E402
os.environ["FAKE_DOCKER_LOG"] = str(Path(tempfile.mkdtemp()) / "graceful.log")
os.environ["FAKE_DOCKER_PS"] = "c1\nc2\n"
_left = _lc("R6", docker_cmd=(FAKE,), graceful=True)
check("REQ-522b: 시그널·시한 초과 정리 — 라벨 범위 stop -t 10 뒤 rm -f", (_left, Path(os.environ["FAKE_DOCKER_LOG"]).read_text().splitlines()),
      (["c1", "c2"], ["ps -aq --filter label=bbtg.run=R6", "stop -t 10 c1 c2", "rm -f c1 c2"]))
os.environ["FAKE_DOCKER_PS"] = ""
check("REQ-522b: run-scheduled-job 의 정리 호출 5곳이 graceful=True", (Path(__file__).resolve().parent / "cli.py").read_text(encoding="utf-8").count("graceful=True"), 5)
```

- [ ] **Step 5: `run-scheduled-job/cli.py`** — `needs_inject_precheck` 아래에:

```python
def resident_only(test_classes: str, batch_map_dir: Path) -> bool:
    """선택한 클래스가 모두 상주형(F6a resident_loop, 원래 진입점 기동) 테스트면 True — scheduled-inject·override.jar 를 요구하지 않는다."""
    names = [c.strip().split("#")[0].split(".")[-1] for c in (test_classes or "").split(",") if c.strip()]
    if not names:
        return False
    resident = set()
    for f in (batch_map_dir.glob("*.json") if batch_map_dir.is_dir() else []):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("kind") == "resident_loop" and d.get("pascal_name") and (d.get("trigger") or {}).get("service") != "scheduled-inject":
            resident.add(d["pascal_name"] + "ScheduledBlackBoxTest")
    return all(n in resident for n in names)
```

  `main()`의 precheck 두 곳의 `needs_inject_precheck(a.test_classes)`를 `(needs_inject_precheck(a.test_classes) and not resident_only(a.test_classes, project_dir / ".bbtg/artifacts/batch-map"))`로 바꾼다(변수 `need_inject`로 한 번 계산해 두 곳에 쓴다).
- [ ] **Step 6: 통과 확인** — JDK17 접두로 `python3 tests/run_selftests.py --skill generate-scheduled-tests` → 138 + 신규 PASS, SKIP 0(REQ-116b·116c 단언은 바꾸지 않는다. REQ-115b만 Step 1대로 `inspect`를 포함하게 갱신한다 — 그 밖의 기존 단언이 깨지면 단언이 아니라 코드를 맞춘다). `python3 tests/run_selftests.py --skill run-scheduled-job` → PASS(기존 1 skip 유지). `python3 tests/run_selftests.py --skill generate-dbjob-tests` → PASS(`ScheduledLauncher` 공유 템플릿 회귀).
- [ ] **Step 7: 커밋**

```bash
git add skills/generate-scheduled-tests/templates/ScheduledLauncher.java skills/generate-scheduled-tests/selftest_support skills/generate-scheduled-tests/selftest.py skills/run-scheduled-job/cli.py skills/run-scheduled-job/selftest.py skills/common_lib/coverage_tools.py
git commit -m "feat(scheduled): resident start/awaitEffect for F6a, forced/leak stop records, resident-only precheck

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 14: `resident_loop` 하류 소비자 — `plan-tests`·`dependency-map`·`scan-test-assets`·`derive-test-data` + 미지원 건너뜀

**REQ-IDs:** REQ-503c, REQ-505b, REQ-510b, REQ-532b, REQ-551a

**Files:**
- Modify: `skills/plan-tests/cli.py`(`SCHEDULED_KINDS`(약 1813행), `build_scheduled_plan`(resident 분기), `build_resident_plan`, `_target_text`, `_skip_unsupported`, `_src_java_root`·`_batch_focal`(약 1244행), `main()`의 kind 오류 문구·건너뜀 호출)
- Modify: `skills/dependency-map/cli.py`(루트 라벨 `[Scheduled]`/`[Quartz]`를 고르는 블록(약 1402행)에 `[Resident]`, `_render_scheduled_io`(약 1305행) 라벨)
- Modify: `skills/scan-test-assets/cli.py`(`_ENTRY_RE`(약 1600행)에 `resident`, 접미사 `ScheduledBlackBoxTest`)
- Modify: `skills/derive-test-data/cli.py`(`_ENTRY_ARG_RE`(약 574행)), `parse_entry_arg`, `entry_artifact_stem`, `resident_observe_guidance`, `main()`의 `entry_extra`
- Test: 각 스킬 `selftest.py`

**Interfaces:**
- Consumes: Task 9 F6a batch-map(`observe`, `loop.period`, `cohabitants`, `cohabitants_uncontrolled`, `start_method`, `parallel_safety`), `entry_point.scheduled_file_stem`.
- Produces:
  - `plan-tests.build_resident_plan(bm) -> (cases, note)`: `happyPath_<method>_observed`(+ `periodShrink_<method>_twice` — `loop.period.source.default`(ms)가 관측 창 `window_s*1000`보다 **길 때만**, 값 `window_s*1000/4`(< 기본값), `min_effects=2`. 재정의가 먹지 않으면 창 안에 2회가 불가능해 이 케이스가 실패할 수 있어야 한다 — S-I3. 기본값을 모르거나 창 이하이면 만들지 않고 `note`에 이유).
  - `plan-tests._src_java_root(source_file) -> Path|None`: `_batch_focal`이 XML Job(F2)의 `source_file`(`src/main/resources/…`)에서도 형제 `src/main/java`를 찾는다(S-I1). `build_scheduled_plan(bm)`은 `kind == "resident_loop"`이면 이 함수를 돌려준다. `_skip_unsupported(bm) -> bool`: `generation == "unsupported"`면 `{"test_cases": [], "skipped": [{"name", "reasons"}], …}`를 출력하고 True(`--entry-kind batch|scheduled`).
  - `dependency-map`: `resident_loop` 루트 라벨 `[Resident] 시작 시 루프`, 테이블 의사 노드 `[Resident] <name>`.
  - `scan-test-assets`: `--entry "resident <FQN#method>"` → `<Class><Method>ScheduledBlackBoxTest` 경계 일치.
  - `derive-test-data`: `--entry "resident <FQN#method>"`(`scheduled`와 같은 stem 규칙), 출력에 `resident_observe = {entry, batch_map, target, rule}`.

- [ ] **Step 1: 실패하는 selftest**

  `skills/plan-tests/selftest.py` 끝(요약 앞):

```python
# ─── 4a resident_loop 계획 (REQ-505b, 532b) + 미지원 건너뜀 (REQ-503c) ───
_rbm = {"kind": "resident_loop", "name": "a.HeartbeatRunner#run", "start_method": {"class": "a.HeartbeatRunner", "method": "run"},
        "observe": {"target": {"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}, "window_s": 60, "min_effects": 1},
        "loop": {"period": {"source": {"key": "app.heartbeat.period-ms", "default": "120000"}, "literal_ms": None}},
        "cohabitants": [{"name": "a.Cleanup#purge", "controllable": True}], "cohabitants_uncontrolled": ["a.Outbox#start"]}
_rc, _rn = pt.build_scheduled_plan(_rbm)
check("REQ-505b: resident_loop → happyPath_<m>_observed + periodShrink_<m>_twice", [c["id"] for c in _rc], ["happyPath_run_observed", "periodShrink_run_twice"])
check("REQ-532b: 관측 대상·주기 축소 값·동거 무력화 사후 단언", (_rc[0]["expected"]["await_effect"]["table"], _rc[1]["expected"]["period_override"],
      _rc[1]["expected"]["min_effects"], _rc[0]["expected"]["coexisting_effect_zero"]), ("heartbeat", "--app.heartbeat.period-ms=15000", 2, ["a.Cleanup#purge"]))
_short = pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": {"key": "app.heartbeat.period-ms", "default": "5000"}, "literal_ms": None}}))
check("REQ-532b: 기본 주기 ≤ 관측 창이면 주기 축소 케이스를 만들지 않는다 — 재정의 없이도 2회라 실패할 수 없음 (S-I3)",
      ([c["id"] for c in _short[0]], "periodShrink 생략" in _short[1]), (["happyPath_run_observed"], True))
check("REQ-532b: 축소 값 < 기본 주기", int(_rc[1]["expected"]["period_override"].split("=")[1]) < 120000, True)
_xml_bm = {"kind": "batch_job", "name": "archiveJob",
           "source_file": str(_SKILL_DIR.parent.parent / "tests/spring-batch-plain/src/main/resources/jobs/archive-job.xml"),
           "steps": [{"name": "archiveStep", "type": "tasklet", "tasklet": {"class": "com.example.plain.tasklet.ArchiveTasklet", "start_method": "execute"}}]}
check("REQ-510b: XML Job(F2) source_file → 형제 src/main/java 의 tasklet 을 focal 로 (sys.exit 없음 — S-I1)", pt._batch_focal(_xml_bm),
      (str(_SKILL_DIR.parent.parent / "tests/spring-batch-plain/src/main/java/com/example/plain/tasklet/ArchiveTasklet.java"), "execute"))
check("REQ-505b: 주기 하드코딩 → 주기 축소 케이스 없음", [c["id"] for c in pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": None, "literal_ms": 2000}}))[0]],
      ["happyPath_run_observed"])
import json as _pj, subprocess as _psp  # noqa: E402
_ud = Path(tempfile.mkdtemp())
(_ud / "fixed.json").write_text(_pj.dumps({"kind": "batch_job", "name": "fixedMain", "generation": "unsupported", "generation_reasons": ["trigger_unavailable: x"]}), encoding="utf-8")
_up = _psp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "batch", "--batch-map", str(_ud / "fixed.json"), "--output", str(_ud / "plan")], capture_output=True, text=True)
_uj = _pj.loads(_up.stdout) if _up.stdout.strip().startswith("{") else {}
check("REQ-503c: unsupported 진입점 → 케이스 없이 건너뜀 목록·사유 출력 (exit 0)", (_up.returncode, _uj.get("test_cases"), _uj.get("skipped")),
      (0, [], [{"name": "fixedMain", "reasons": ["trigger_unavailable: x"]}]))
```

  `skills/dependency-map/selftest.py` 끝(요약 앞, 기존 REQ-144c 블록과 같은 방식):

```python
# 4a REQ-505b: --entry-kind scheduled 가 resident_loop batch-map 을 [Resident] 로 렌더
_FIX_R = _SKILL_DIR.parent.parent / "tests" / "springboot-resident"
_r_out = Path(_tf.mkdtemp())
_ibr = _sp.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--resident", "com.example.resident.loop.HeartbeatRunner#run",
                "--path", str(_FIX_R), "--output", str(_r_out / "bm")], capture_output=True, text=True)
_r_maps = sorted((_r_out / "bm").glob("*.json"))
_dmr2 = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_r_maps[0]),
                 "--src-root", str(_FIX_R / "src/main/java"), "--output", str(_r_out / "dm")], capture_output=True, text=True) if _r_maps else None
_r_text = "".join(f.read_text(encoding="utf-8") for f in sorted((_r_out / "dm").glob("*.md")))
check("REQ-505b: resident 루트 라벨·테이블 노드", (_ibr.returncode, _dmr2.returncode if _dmr2 else None, "[Resident]" in _r_text, "[Table] HEARTBEAT" in _r_text),
      (0, 0, True, True))
```

  `skills/scan-test-assets/selftest.py` 끝(요약 앞 — 이 스위트의 4인자 `check`):

```python
_rrecs = [{"java_class": type("C", (), {"name": "HeartbeatRunnerRunScheduledBlackBoxTest"})(), "path": "x", "source": ""}]
_rq = cli.build_entry_query("resident com.example.resident.loop.HeartbeatRunner#run", _rrecs, {"blackbox": None})
check("REQ-505b", "resident 질의 → <Class><Method>ScheduledBlackBoxTest 일치", [x["class"] for x in _rq["existing"]] == ["HeartbeatRunnerRunScheduledBlackBoxTest"],
      str(_rq["existing"]))
_brecs = [{"java_class": type("C", (), {"name": "SettleBatchBlackBoxTest"})(), "path": "x",
           "source": 'BatchLauncher.launch(tid, List.of("com.example.plain.SettleMain", "settle", "bbtg.tid=" + tid), Duration.ofMinutes(3));'}]
_bq = cli.build_entry_query("batch settle", _brecs, {"blackbox": None})
check("REQ-551a", "F2 batch 질의 → <Name>BatchBlackBoxTest 클래스명 일치 (#19)", [x["class"] for x in _bq["existing"]] == ["SettleBatchBlackBoxTest"], str(_bq["existing"]))
```

  `skills/derive-test-data/selftest.py` 끝(요약 앞):

```python
check("REQ-505b: resident 파싱·stem", (dtd.parse_entry_arg("resident com.example.resident.loop.HeartbeatRunner#run"),
      dtd.entry_artifact_stem("resident", "com.example.resident.loop.HeartbeatRunner#run")),
      (("resident", "com.example.resident.loop.HeartbeatRunner#run"), "heartbeat-runner-run"))
_rgd = Path(tempfile.mkdtemp())
(_rgd / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_rgd / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").write_text(json.dumps({"kind": "resident_loop", "observe": {
    "target": {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}}}), encoding="utf-8")
_rg = dtd.resident_observe_guidance("resident com.example.resident.loop.HeartbeatRunner#run", str(_rgd))
check("REQ-505b: resident 관측 대상 테이블에 기준 데이터 규칙", (_rg["target"]["table"], "status = 'SENT'" in _rg["rule"]), ("outbox", True))
```

  (`derive-test-data/selftest.py`가 `json`·`tempfile`을 import하지 않았다면 블록 머리에 둔다.)

- [ ] **Step 2: 실패 확인** — 각 `python3 skills/<skill>/selftest.py` → 새 단언 FAIL.
- [ ] **Step 3: `plan-tests/cli.py`** — `SCHEDULED_KINDS = ("scheduled_method", "quartz_job", "resident_loop")`. `build_scheduled_plan` 첫 줄에 `if bm.get("kind") == "resident_loop": return build_resident_plan(bm)`. 그 위에:

```python
def _target_text(t: dict) -> str:
    if (t or {}).get("kind") == "wiremock":
        return "wiremock %s %s%s" % (t.get("method"), t.get("url_property"), t.get("path_suffix") or "")
    return "%s%s" % ((t or {}).get("table"), (" WHERE " + t["predicate"]) if (t or {}).get("predicate") else "")


def build_resident_plan(bm: dict) -> tuple:
    """상주형(F6a) 진입점 (spec §5.2·§8.2): 발화 시각 대신 observe.target·min_effects 축. 주기 키가 있으면 주기 축소 케이스."""
    obs = bm.get("observe") or {}
    target = obs.get("target") or {}
    window, need = int(obs.get("window_s") or 60), int(obs.get("min_effects") or 1)
    method = (bm.get("start_method") or {}).get("method") or "run"
    short = re.sub(r"\W+", "_", method).strip("_")
    disabled = [c["name"] for c in bm.get("cohabitants") or [] if c.get("controllable")]
    uncontrolled = list(bm.get("cohabitants_uncontrolled") or [])
    cases = [{"id": "happyPath_%s_observed" % short, "prefix": "happyPath", "path": "property", "param": None,
              "condition": "TestSchema → startResident → awaitEffect(%s ≥ %d, %ds)" % (_target_text(target), need, window),
              "expected": {"await_effect": target, "min_effects": need, "window_s": window, "base_schema_unchanged": True,
                           "coexisting_effect_zero": disabled, "uncontrolled": uncontrolled},
              "source": "batch-map (resident_loop)"}]
    period = ((bm.get("loop") or {}).get("period") or {}).get("source")
    default_ms = _ms((period or {}).get("default"))
    skip_note = ""
    if period and (default_ms is None or default_ms <= window * 1000):   # S-I3: 재정의 없이도 2회가 나오면 이 케이스는 실패할 수 없다
        skip_note = "; periodShrink 생략: 기본 주기 %s ms 가 관측 창 %d ms 이하이거나 알 수 없음" % (default_ms, window * 1000)
    if period and not skip_note:
        shrink = "--%s=%d" % (period["key"], window * 1000 // 4)
        cases.append({"id": "periodShrink_%s_twice" % short, "prefix": "periodShrink", "path": "property", "param": None,
                      "condition": "%s → awaitEffect(%s ≥ 2, %ds)" % (shrink, _target_text(target), window),
                      "expected": {"await_effect": target, "min_effects": 2, "window_s": window, "period_override": shrink, "coexisting_effect_zero": disabled},
                      "source": "batch-map (resident_loop)"})
    note = "resident_loop: observe.target=%s; 무력화 불가 동거=%s%s" % (_target_text(target), ", ".join(uncontrolled) or "없음", skip_note)
    return cases, note


def _ms(value):
    try:
        return int(str(value).strip().rstrip("Ll"))
    except (TypeError, ValueError):
        return None


def _src_java_root(source_file: str):
    """source_file 의 조상에서 src/main/java 를 찾는다. XML Job(F2)은 source_file 이 src/main/resources/… 이므로 형제 java 디렉터리를 쓴다 (S-I1)."""
    p = Path(source_file).resolve()
    for anc in [p] + list(p.parents):
        if anc.name == "java" and anc.parent.name == "main":
            return anc
        if anc.name == "main" and anc.parent.name == "src" and (anc / "java").is_dir():
            return anc / "java"
    return None


def _skip_unsupported(bm: dict) -> bool:
    """REQ-503c: generation=unsupported 진입점은 케이스를 만들지 않고 건너뜀 목록·사유를 출력한다."""
    if bm.get("generation") != "unsupported":
        return False
    print(json.dumps({"class": bm.get("pascal_name") or bm.get("name"), "test_cases": [],
                      "skipped": [{"name": bm.get("name"), "reasons": list(bm.get("generation_reasons") or [])}],
                      "summary": {"total": 0}, "note": "generation=unsupported — 테스트를 생성하지 않는다"}, ensure_ascii=False, indent=2))
    return True
```

  `_batch_focal`의 소스 루트 탐색 루프를 다음으로 바꾼다(오류 문구는 그대로). 바꿀 범위는 docstring 바로 뒤 첫 줄
  `    src_root = Path(bm["source_file"]).resolve()`부터 그 `while` 블록의 마지막 줄 `        src_root = src_root.parent`까지(둘 다 포함)이며, 그다음 줄 `    cands = []`는 남긴다:

```python
    src_root = _src_java_root(bm["source_file"])
    if src_root is None:
        sys.exit("[plan-tests] batch-map source_file 에서 src/main/java 를 찾을 수 없습니다: %s" % bm["source_file"])
```

  (CLI 경로 `plan-tests --entry-kind batch --batch-map <archiveJob.json>`은 E2E-F11이 실제 F2 batch-map으로 실행한다.)

  `main()`: scheduled 분기의 kind 검사 오류 문구를 `"kind 가 scheduled_method|quartz_job|resident_loop 인 batch-map"`으로 바꾸고, 검사 뒤 `if _skip_unsupported(scheduled_map): return`. batch 분기에서 `batch_map = json.loads(…)` 뒤에 `if _skip_unsupported(batch_map): return`.
- [ ] **Step 4: `dependency-map/cli.py`** — 루트 라벨을 고르는 블록(약 1402행, `if entry_kind == "scheduled":`):

```python
        if entry_kind == "scheduled":    # 2차: 루트 라벨 [Scheduled]/[Quartz], 4a: [Resident]
            bkind = (batch_map or {}).get("kind")
            kind_label = {"quartz_job": "[Quartz] Quartz Job", "resident_loop": "[Resident] 시작 시 루프"}.get(bkind, "[Scheduled] @Scheduled 메서드")
```

  `_render_scheduled_io`의 라벨 줄:

```python
    label = {"quartz_job": "Quartz", "resident_loop": "Resident"}.get((batch_map or {}).get("kind"), "Scheduled")
```

- [ ] **Step 5: `scan-test-assets/cli.py`** — `_ENTRY_RE = re.compile(r"^(batch|runner|scheduled|resident|quartz|listener|dbjob)\s+(\S+)$")`, `class_name_match = kind in ("scheduled", "resident", "quartz", "listener", "dbjob")`, `if kind in ("scheduled", "resident", "listener"):`, 접미사 `"ListenerBlackBoxTest" if kind == "listener" else "ScheduledBlackBoxTest"`, 오류 문구에 `"resident <FQN#method>"`를 더한다. 그리고 `batch` 질의는 기존 `spring.batch.job.name=<name>` 패턴에 더해 테스트 클래스명 `\b<Name>BatchBlackBoxTest\b`(이름 첫 글자 대문자 — F2 `pascal_name` 규칙) 경계 일치도 인정한다 — F2 테스트에는 `--spring.batch.job.name`이 없다(#19):

```python
    elif kind == "batch":                # 1차: 실행 프로퍼티 / 4a F2: 테스트 클래스명 (F2 는 --spring.batch.job.name 이 없다)
        patterns = [re.compile(r'spring\.batch\.job\.name=%s(?![\w.-])' % re.escape(name))]
        batch_class = re.compile(r"\b%sBatchBlackBoxTest\b" % re.escape(name[:1].upper() + name[1:]))
```

  루프 앞에 `batch_class = None`을 두고(다른 kind), 마지막 판정을 `if class_name_match or any(p.search(src) for p in patterns) or (batch_class is not None and batch_class.search(rec["java_class"].name)):`로 바꾼다(`BatchLauncher.launch(` 필터는 그대로).
- [ ] **Step 6: `derive-test-data/cli.py`** — `_ENTRY_ARG_RE = re.compile(r"^(batch|runner|scheduled|resident|quartz|listener|dbjob)\s+(\S+)$")`. `parse_entry_arg`의 `if kind in ("scheduled", "listener")`를 `("scheduled", "resident", "listener")`로, `entry_artifact_stem`의 `if kind == "scheduled":`를 `if kind in ("scheduled", "resident"):`로. 그리고:

```python
def resident_observe_guidance(entry: str, project_root: str) -> dict:
    """상주형(F6a) 관측 대상 테이블의 기준 데이터 규칙 (spec §5.2): 기동 직전 기준값과 비교하므로 setup 은 대상 조건을 만족하지 않는 상태로 둔다."""
    kind, name = parse_entry_arg(entry)
    stem = entry_artifact_stem(kind, name)
    path = Path(project_root) / ".bbtg" / "artifacts" / "batch-map" / (stem + ".json")
    target = {}
    if path.is_file():
        try:
            target = (json.loads(path.read_text(encoding="utf-8")).get("observe") or {}).get("target") or {}
        except (OSError, ValueError):
            target = {}
    if target.get("kind") == "db_write" and target.get("access") == "update":
        rule = "%s 에 갱신 대상 행을 setup 으로 넣되 '%s' 를 만족하지 않게 둔다 (효과 = 그 조건을 만족하는 행 수 증가)" % (target.get("table"), target.get("predicate"))
    elif target.get("kind") == "db_write":
        rule = "%s 는 비워 두거나 기준 행만 둔다 (효과 = INSERT 행 수 증가, 기동 직전 기준값과 비교)" % target.get("table")
    else:
        rule = "WireMock /t/<tid>/ 스텁만 등록한다 (효과 = 요청 수 증가)"
    return {"entry": name, "batch_map": str(path), "target": target, "rule": rule}
```

  `main()`의 `entry_extra` 분기에:

```python
            if entry_kind_name[0] == "resident":
                entry_extra = {"resident_observe": resident_observe_guidance(args.entry, os.path.abspath(args.project_root))}
```

- [ ] **Step 7: 통과 확인** — `python3 tests/run_tests.py`(먼저) → `plan-tests(resident)`·`dependency-map(resident)` PASS. 이어서 `python3 tests/run_selftests.py --skill plan-tests`, `--skill dependency-map`, `--skill scan-test-assets`, `--skill derive-test-data`(각각 따로) → PASS.
- [ ] **Step 8: 커밋**

```bash
git add skills/plan-tests skills/dependency-map skills/scan-test-assets skills/derive-test-data
git commit -m "feat(pipeline): resident_loop in plan-tests/dependency-map/scan-test-assets/derive-test-data, skip unsupported entries

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 15: `check-test-code` R-F1·R-F2 + 형태별 실패 분류(`troubleshoot-failures`)

**REQ-IDs:** REQ-550b, REQ-552a, REQ-552b, REQ-553a

**Files:**
- Modify: `skills/check-test-code/cli.py`(`_SB_LAUNCH`(약 1072행), `analyze_scheduled_rules`(R-F1, SB3·SB5의 `startResident`/`awaitEffect` 처리, SB5 범위 검사 경계), `analyze_batch_rules`(R-F2))
- Modify: `skills/troubleshoot-failures/cli.py`(`DIAGNOSTIC_RULES` 앞쪽에 4개 규칙 + `bucket`, `diagnose_by_rules`가 `bucket`을 옮긴다)
- Test: `skills/check-test-code/selftest.py`, `skills/troubleshoot-failures/selftest.py`

**Interfaces:**
- Consumes: Task 3·4의 검증 사본, Task 13의 실패 메시지 정본, Task 17 F2 패턴의 `"DB override may not be effective (see forms-probe.json)"`.
- Produces: 위반 태그 `[R-F1]`(scheduled 프로파일: `ScheduledLauncher.startResident(` 결과가 try-with-resources 자원이 아니고 `finally`에서 `.stop()`/`.close()`도 부르지 않음 — REQ-552a. 경계: `startResident`를 쓰는 메서드의 **정지 경로**는 R-F1만 본다. SB5의 "ScheduledLauncher 는 try-with-resources 또는 finally" 범위 검사는 그 메서드에서 생략하고, SB5의 setup 순서 검사는 그대로 둔다 — 같은 결함을 두 번 보고하지 않는다), `[R-F2]`(batch 프로파일: `BatchLauncher.writeOverlay(` 또는 `test.batch.overlay-dir`을 쓰는 테스트가 `finally`·`@AfterEach`에서 `BatchLauncher.removeOverlay(`를 부르지 않음). 진단 범주 `RESIDENT_EFFECT_NOT_OBSERVED`(시한 초과), `SUT_EXITED_BEFORE_EFFECT`(환경), `OVERRIDE_NOT_EFFECTIVE`(환경), `F2_LAUNCH_ENVIRONMENT`(환경 — exit 2 Job 이름·XML 경로).

- [ ] **Step 1: 실패하는 selftest** — `skills/check-test-code/selftest.py` 끝(요약 앞):

```python
# ─── 4a R-F1·R-F2 (REQ-552) ───
import json as _cj  # noqa: E402
_VF = Path(__file__).resolve().parents[2] / "tests" / "validate-fixtures"
_RES_BM = {"kind": "resident_loop", "isolation": {"mode": "db_per_test"}, "parallel_safety": {"tables": []},
           "start_method": {"class": "com.example.resident.loop.HeartbeatRunner", "method": "run"}}
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java"), profile="scheduled", batch_map=_RES_BM)
check("REQ-552a: R-F1 양성 — startResident 가 try-with-resources 자원 (SB 위반도 없음)", (_ok, [v for v in _vio if v.startswith(("[R-F1]", "[SB"))]), (True, []))
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "resident-invalid/BadResidentScheduledBlackBoxTest.java"), profile="scheduled", batch_map=_RES_BM)
check("REQ-552a: R-F1 음성 — 지역 변수 + finally 밖 stop() 은 R-F1 만 위반 (S-I13)", (_ok, sorted({v.split("]")[0] + "]" for v in _vio})), (False, ["[R-F1]"]))
_fin = Path(tempfile.mkdtemp()) / "FinallyResidentScheduledBlackBoxTest.java"
_fin.write_text((_VF / "resident-invalid/BadResidentScheduledBlackBoxTest.java").read_text(encoding="utf-8")
                .replace("class BadResidentScheduledBlackBoxTest", "class FinallyResidentScheduledBlackBoxTest")
                .replace("            long seen = sut.awaitEffect", "            try {\n            long seen = sut.awaitEffect")
                .replace("            sut.stop();\n", "            } finally {\n                sut.close();\n            }\n"), encoding="utf-8")
_ok, _vio, _w = ctc.validate_java_file(str(_fin), profile="scheduled", batch_map=_RES_BM)
check("REQ-552a: R-F1 양성 — finally { sut.close(); } 도 인정, SB 위반 없음", (_ok, [v for v in _vio if v.startswith(("[R-F1]", "[SB"))]), (True, []))
_FB_BM = _cj.loads((_VF / "forms-batch-valid/batch-map.json").read_text(encoding="utf-8"))
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "forms-batch-valid/LegacyExportBatchBlackBoxTest.java"), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 양성 — finally 에서 removeOverlay", (_ok, [v for v in _vio if v.startswith(("[R-F2]", "[BB"))]), (True, []))
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "forms-batch-invalid/BadOverlayBatchBlackBoxTest.java"), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 음성 — removeOverlay 없음", (_ok, any(v.startswith("[R-F2]") for v in _vio)), (False, True))
_aft = Path(tempfile.mkdtemp()) / "AfterEachOverlayBatchBlackBoxTest.java"
_aft.write_text((_VF / "forms-batch-invalid/BadOverlayBatchBlackBoxTest.java").read_text(encoding="utf-8").replace(
    "class BadOverlayBatchBlackBoxTest {", "class AfterEachOverlayBatchBlackBoxTest {\n    private String tid;\n"
    "    @AfterEach\n    void cleanup() { BatchLauncher.removeOverlay(tid); }\n"), encoding="utf-8")
_ok, _vio, _w = ctc.validate_java_file(str(_aft), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 — @AfterEach 정리도 인정", any(v.startswith("[R-F2]") for v in _vio), False)
```

  (`validate_java_file`은 `(ok, violations, warnings)`를 돌려준다(약 127행). 이 파일에 `tempfile`이 import돼 있지 않으면 블록 머리에 둔다.)

  `skills/troubleshoot-failures/selftest.py` 끝(요약 앞):

```python
# ─── 4a 형태별 실패 분류 (REQ-553a) ───
_cases553 = [
    ("java.lang.AssertionError: resident effect not observed within 60s (allowance 12s): observed=0", "RESIDENT_EFFECT_NOT_OBSERVED", "시한 초과"),
    ("java.lang.AssertionError: SUT exited before effect (exit 1): Caused by: java.sql.SQLException", "SUT_EXITED_BEFORE_EFFECT", "환경"),
    ("AssertionError: 메타 미기록 — DB override may not be effective (see forms-probe.json)", "OVERRIDE_NOT_EFFECTIVE", "환경"),
    ("AssertionError: override not effective: base schema heartbeat 3 -> 4", "OVERRIDE_NOT_EFFECTIVE", "환경"),
]
for _txt, _cat, _bucket in _cases553:
    _m = tf.diagnose_by_rules(_txt)
    check("REQ-553a: %s → %s" % (_cat, _bucket), [(x["category"], x.get("bucket")) for x in _m][:1], [(_cat, _bucket)])
check("REQ-553a: 기존 규칙 결과에는 bucket 키를 붙이지 않는다", "bucket" in (tf.diagnose_by_rules("Connection refused")[0]), False)
```

- [ ] **Step 2: 실패 확인** — `python3 skills/check-test-code/selftest.py`, `python3 skills/troubleshoot-failures/selftest.py` → 새 단언 FAIL.
- [ ] **Step 3: `check-test-code/cli.py`** — `_SB_LAUNCH` 정의(약 1072행)와 그 근처:

```python
_SB_LAUNCH = re.compile(r'(InvokeLauncher\.launch|ScheduledLauncher\.startResident|ScheduledLauncher\.start|\.awaitDb|\.awaitEffect)\s*\(')
_SB_RESIDENT = re.compile(r'ScheduledLauncher\.startResident\s*\(')
_BB_OVERLAY_WRITE = re.compile(r'BatchLauncher\s*\.\s*writeOverlay\s*\(')
_BB_OVERLAY_REMOVE = re.compile(r'BatchLauncher\s*\.\s*removeOverlay\s*\(')
```

  SB5 범위 검사 줄(`if _SB_LAUNCHER_VAR.search(body) and not _SB_LAUNCHER_TRY.search(resources) and …`)의 조건 맨 앞에 `not _SB_RESIDENT.search(body) and`를 더한다(경계 — 상주형 정지 경로는 R-F1이 본다). `analyze_scheduled_rules`의 SB3 루프 첫 줄에 `if call.group(1) == "ScheduledLauncher.startResident": continue`(Duration은 `awaitEffect`가 갖는다), SB5 `starts`를 `[c.start() for c in launches if c.group(1) not in (".awaitDb", ".awaitEffect")]`로, 그리고 `resources, finals = …` 줄 뒤에:

```python
        if _SB_RESIDENT.search(body) and not _SB_RESIDENT.search(resources) and not re.search(r'\.(?:stop|close)\s*\(\s*\)', finals):
            violations.append("[R-F1] %s(): ScheduledLauncher.startResident(...) 결과는 try-with-resources 자원이거나 finally 에서 stop()/close() 해야 합니다 — "
                              "정지(SIGTERM→SIGKILL·rm)가 실패·예외·타임아웃 경로에서도 실행되게 (REQ-552a)" % m.name)
```

  `analyze_batch_rules`의 `return` 앞에:

```python
    overlay_users = [m for m in methods if (_BB_TEST_ANN & m.annotations) and (_BB_OVERLAY_WRITE.search(m.body_masked) or "test.batch.overlay-dir" in m.body)]
    after_each = any("AfterEach" in m.annotations and _BB_OVERLAY_REMOVE.search(m.body_masked) for m in methods)
    for m in overlay_users:
        if not after_each and not _BB_OVERLAY_REMOVE.search(_sb_finally_bodies(m.body_masked)):
            violations.append("[R-F2] %s(): overlay 파일(BatchLauncher.writeOverlay)을 쓰는 테스트는 finally 또는 @AfterEach 에서 "
                              "BatchLauncher.removeOverlay(tid) 를 호출해야 합니다 (REQ-552b)" % m.name)
```

  (`_sb_finally_bodies`는 `analyze_scheduled_rules` 위(약 1113행)에 이미 있다 — `analyze_batch_rules`가 그보다 위에 정의돼도 호출 시점에는 정의돼 있다.)
- [ ] **Step 4: `troubleshoot-failures/cli.py`** — `DIAGNOSTIC_RULES = [` 바로 다음(맨 앞)에:

```python
    {
        "pattern": r"resident effect not observed within",
        "category": "RESIDENT_EFFECT_NOT_OBSERVED",
        "bucket": "시한 초과",
        "hint": ("상주형(F6a) 루프의 효과가 관측 창 안에 보이지 않았습니다. 다음을 확인하세요:\n"
                 "1. setup 이 효과 조건을 만족하지 않는 상태로 대상 행을 넣었는지 (UPDATE 대상이면 대상 행이 있어야 한다)\n"
                 "2. 루프가 쓰는 테이블이 테스트 스키마 DDL(test.schema.ddl)에 있는지\n"
                 "3. 주기가 창보다 길면 주기 키를 줄이는 periodShrink 케이스를 쓰거나 observe.window_s 를 늘린다"),
    },
    {
        "pattern": r"SUT exited before effect",
        "category": "SUT_EXITED_BEFORE_EFFECT",
        "bucket": "환경",
        "hint": ("상주형 SUT 가 효과를 내기 전에 종료됐습니다 — 메시지의 마지막 로그 50줄을 보세요. DB 접속(테스트 스키마 URL·자격),\n"
                 "필수 프로퍼티 누락, Ready 리스너 예외가 흔한 원인입니다."),
    },
    {
        "pattern": r"DB override may not be effective|override not effective",
        "category": "OVERRIDE_NOT_EFFECTIVE",
        "bucket": "환경",
        "hint": ("설정 주입이 SUT 에 먹지 않았을 수 있습니다. F2 는 .bbtg/artifacts/test-env/forms-probe.json 의 verified·log_tail 을,\n"
                 "F6a 는 기본 스키마 행 수 변화(효과가 원래 DB 로 감)를 확인하고 inspect-batch 의 overrides 를 다시 보세요."),
    },
    {
        "pattern": r"(?:JOB_NOT_PROVIDED|NO_SUCH_JOB|No job configuration with the name|Cannot load job)",
        "category": "F2_LAUNCH_ENVIRONMENT",
        "bucket": "환경",
        "hint": "CommandLineJobRunner exit 2 — Job 이름이나 XML 경로가 batch-map launch.runtime_main 과 다릅니다.",
    },
```

  `diagnose_by_rules`의 `matched.append({"category": cat, "hint": rule["hint"]})`를:

```python
                item = {"category": cat, "hint": rule["hint"]}
                if rule.get("bucket"):
                    item["bucket"] = rule["bucket"]        # 4a 형태 규칙만 범주(SUT 결함/환경/시한 초과)를 함께 준다 — 기존 결과 모양 불변
                matched.append(item)
```

- [ ] **Step 5: 통과 확인** — `python3 tests/run_tests.py` → `check-test-code(resident-*)`·`check-test-code(forms-batch-*)` PASS. `python3 tests/run_selftests.py --skill check-test-code`, `--skill troubleshoot-failures`(따로) → PASS.
- [ ] **Step 6: 커밋**

```bash
git add skills/check-test-code skills/troubleshoot-failures
git commit -m "feat(check-test-code): R-F1 resident stop in try-with-resources, R-F2 overlay cleanup; F6a/F2 failure categories

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 16: 라우팅 문서 + SKILL.md 4a 절 + lint 0건

**REQ-IDs:** REQ-503c, REQ-550a, REQ-550b, REQ-551a, REQ-580b, REQ-581a

**Files:**
- Modify: `commands/create.md`(라우팅 표에 form·runtime 열, 프로브 안내), `commands/run.md`(F2·F6a 줄)
- Modify: `skills/generate-batch-tests/SKILL.md`(맨 끝에 `<!-- forms:begin -->`…`<!-- forms:end -->` F2 절), `skills/generate-scheduled-tests/SKILL.md`(같은 표식의 F6a 절)
- Modify: `skills/prepare-test-env/SKILL.md`(`--resolve-classpath`·`runtime` 섹션), `skills/run-batch-job/SKILL.md`(`--probe-forms`·`--jvm-prop`·overlay 누수), `skills/inspect-batch/SKILL.md`(`--resident`, 새 필드, F2 `--job`)
- Test: `skills/common_lib/selftest.py`(실제 저장소 lint 0건)

**Interfaces:**
- Consumes: Task 5 `lint.missing_targets/scan_runtime/scan_forms`, Task 1 E2E-F12의 문자열 계약(`resident_loop`, `F2`, `F6a`, `runtime`, `--probe-forms`, "배치 → 스케줄 → 리스너 → db_job", "F2는 `*BatchBlackBoxTest`", "F6a는 `*ScheduledBlackBoxTest`").
- Produces: 생성 지시서의 F2·F6a 규칙(Task 17이 이 지시서대로 고정 산출물을 만든다).

- [ ] **Step 1: 실패하는 selftest** — `skills/common_lib/selftest.py` Task 6 블록 뒤에:

```python
check("REQ-581a·REQ-580b: 실제 저장소 — lint 대상 누락 없음, 런타임·형태 리터럴 0건",
      (_rlint.missing_targets(_REPO), _rlint.scan_runtime(_REPO), _rlint.scan_forms(_REPO)), ([], [], []))
```

- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → missing_targets에 두 SKILL.md(표식 없음)로 FAIL. 탐지기(`detect_plain_batch`·`detect_resident`)는 Task 8·9가 처음부터 `_SIG[...]`로 썼고 각 task 끝에서 `scan_forms` 0건을 확인했으므로 여기서 탐지기 히트는 없어야 한다(S-I11).
- [ ] **Step 3: `generate-batch-tests/SKILL.md` F2 절** — 파일 맨 끝에 덧붙인다:

~~~markdown
<!-- forms:begin -->
## F2: Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch (4a)

`inspect-batch --list` 행의 `runtime == "spring"`·`form == "F2"`인 진입점은 이 절을 따른다. B0~B6의 규칙은 그대로 적용하고 아래만 다르다.

### F2 Pre-Step (프로젝트당 1회, 빌드 후)

1. `mvn -q -DskipTests package`로 앱 jar를 만든다.
2. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --resolve-classpath` — 실행 jar 판정(shade/assembly 산출물·`Main-Class`·XML 네임스페이스 항목·`jdeps` 폐포) 또는 `mvn dependency:copy-dependencies` 폴백을 정하고 `.bbtg/artifacts/test-env/runtime.json`을 쓴다. exit 2면 출력의 사유(Maven 출력 꼬리, 샌드박스 렌더링 불가, 4a 범위 밖 — `build_unsupported:`(Gradle)·`dialect_unsupported:`(MySQL/MariaDB 밖))를 사용자에게 보고하고 멈춘다.
3. 산출물의 `recipes.compose_batch_plain`을 `docker/docker-compose.yml`로, `recipes.dockerfile_batch_plain`을 `docker/Dockerfile`로 **그대로** 쓴다(손으로 고치지 않는다). `batch` 서비스는 외부 송신이 막힌 `bbtg-sandbox` 네트워크에만 붙는다.
4. 비 Boot 앱은 메타 스키마 자동 초기화가 없다 — Pre-Step 4(메타 스키마 provisioning)를 항상 한다. 업무 DDL은 `docker/init-db/00-init-schema.sql`.
5. 진입점마다 `inspect-batch --path . --job <이름>`으로 batch-map을 만든 뒤 **주입 실효 프로브**를 돌린다:
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml \
     --project-name <compose-project> --wiremock-url http://localhost:9091 --probe-forms
   ```
   종료 코드: 0 = 대상 전부 verified, 1 = 일부 미검증(그 진입점은 다음 `inspect-batch`에서 `override_unverified:`), 3 = 사전 조건(관리자 접속·범위 밖·허용 문자 밖 값 — 출력 사유를 보고하고 멈춘다), 4 = 프로브 자원 정리 누수(`.bbtg/artifacts/test-env/probe-resources/`), 130 = 중단. 그다음 `inspect-batch --job <이름>`을 다시 실행한다. `probe.verified == true`인 진입점만 생성한다. 프로브 뒤 앱을 다시 빌드하면 jar 해시가 달라져 `override_unverified:`가 되고 `run-batch-job`도 exit 3으로 거부하므로 프로브부터 다시 한다. `generation: unsupported` 진입점(사유 접두 `override_unverified:`·`trigger_unavailable:`·`form_unknown:`·`jdbc_url_hardcoded:`·`external_url_hardcoded:`·`config_source_dynamic:`·`build_unsupported:`·`dialect_unsupported:`·`runtime_unknown:`)은 건너뛰고 목록과 사유를 사용자에게 보고한다(`plan-tests`도 `skipped`로 같은 정보를 낸다).

### F2 생성 규칙 (생성 규칙 1~8에 더한다)

- **F2-1 앱 인자 = `launch.runtime_main`.** 첫 항목은 `main` FQN이다. `args_format`이 `<jobName> k=v...`면 둘째가 `job_arg`, `<xml> <jobId> k=v...`면 `xml`·`job_arg`가 이어진다. 그 뒤에 Job 파라미터 `k=v`와 `bbtg.tid=<tid>`. `--spring.batch.job.name=`은 쓰지 않는다.
- **F2-2 설정은 앱 인자로 넘기지 않는다.** DB URL·자격·외부 base URL은 `run-batch-job`이 `test.batch.jvm-props`로 넘기고 `BatchLauncher`가 `JAVA_TOOL_OPTIONS`(-D)에 합친다. 테스트 코드에 `-D`나 `--<url_property>=`를 쓰지 않는다. WireMock 스텁은 `/t/${TID}/…`(외부 base URL = `http://wiremock:8080/t/${TID}`).
- **F2-3 overlay.** `overrides[].via == "overlay_file"`인 진입점은 `launch` 전에 `BatchLauncher.writeOverlay(tid, "<file>")`, `finally`에서 `BatchLauncher.removeOverlay(tid)`(check-test-code R-F2).
- **F2-4 종료 코드는 `exit_code.mapping`을 따른다.** `CommandLineJobRunner`는 `COMPLETED → 0`, `FAILED → 1`. 실패 시나리오는 exit 1과 `STATUS = 'FAILED'`를 함께 단언한다.
- **F2-5 진단.** 메타 조회가 "메타 미기록"으로 실패하고 exit ≠ 0이면 메시지에 `DB override may not be effective (see forms-probe.json)`를 덧붙인다(아래 `findOrDiagnose`).
- **F2-6 격리는 1차와 같다**(공유 DB + `bbtg.tid` 상관 + `parallel_safety` 락). `db_per_test`를 쓰지 않는다.

### F2 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:SETTLE_RESULT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:SETTLE_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class SettleBatchBlackBoxTest {
    @Test
    void happyPath_settle_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/settle-setup.sql"), Map.of("BATCH_KEY", batchKey));
        String stubId = WireMockStubs.register(Db.resource("wiremock/settle-partner-notify-ok.json").replace("${TID}", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, List.of("com.example.plain.SettleMain", "settle", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("settle", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM settle_result WHERE batch_key = ?", batchKey));
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(Db.resource("sql/settle-teardown.sql"), Map.of("BATCH_KEY", batchKey));
        }
    }

    static BatchMeta.Execution findOrDiagnose(String job, String tid, BatchLauncher.Result r) throws Exception {
        try {
            return BatchMeta.findExecutionByParam(job, "bbtg.tid", tid);
        } catch (AssertionError e) {
            if (r.exitCode() != 0) throw new AssertionError(e.getMessage() + " — DB override may not be effective (see forms-probe.json)", e);
            throw e;
        }
    }
}
```

### F2 실패 분류

| 상황 | 분류 |
|---|---|
| exit 1 + 상관 행 있음 + `STATUS=FAILED` | SUT 결함 |
| exit 1 + 상관 행 없음 | 환경(컨텍스트 로드·설정 주입·DB 접속) — `forms-probe.json` 확인 |
| exit 2 | 환경(Job 이름·XML 경로) |
| 시한 초과 | 시한 초과 |
<!-- forms:end -->
~~~

- [ ] **Step 4: `generate-scheduled-tests/SKILL.md` F6a 절** — 파일 맨 끝에:

~~~markdown
<!-- forms:begin -->
## F6a: 시작 시 무한루프 (Boot, 4a)

`inspect-batch --list`의 `kind == "resident_loop"`·`form == "F6a"` 진입점(Runner·초기화 메서드·Ready 리스너 안의 종료 조건 없는 루프)은 이 절을 따른다. 발화 시각이 없다 — 루프는 기동 직후 스스로 돈다. 테스트는 "기동 → 효과 관측 → 정지"다.

### F6a 사전 단계

1. Pre-Step·`run-scheduled-job --build-override`·`--probe-startup`은 2차와 같다(기동 allowance 실측).
2. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --resident <FQN#method>`로 batch-map을 만든다. `generation: unsupported` 진입점(`trigger_unavailable:` — 초기화 메서드의 inline 루프·다른 inline 루프에 막힘·관측할 효과 없음, `coexisting_conflict:` — 무력화할 수 없는 동거 작업과 효과가 겹침)은 건너뛰고 목록·사유를 보고한다.
3. `plan-tests --entry-kind scheduled --batch-map <F6a batch-map>` — 케이스는 `happyPath_<method>_observed`, 주기 키가 있으면 `periodShrink_<method>_twice`.

### F6a 생성 규칙 (생성 규칙 1~13에 더한다)

- **R1** `ScheduledLauncher.startResident(tid, "<file_stem>", schema, TARGET, extraArgs)` 결과는 **try-with-resources** 자원으로 받는다(check-test-code R-F1은 `finally`의 `stop()`/`close()`도 인정하지만 생성 패턴은 try-with-resources 하나로 쓴다). `close()` = `docker stop -t 10`(SIGTERM→SIGKILL) → `rm -f` → STOPPED 기록.
- **R2** `TARGET`은 batch-map `observe.target` 그대로: `db_write`면 `ScheduledLauncher.Effect.dbWrite("<table>", <predicate 문자열 또는 null>)`, `wiremock`이면 `ScheduledLauncher.Effect.wiremock("<method>", "<path_suffix>")`. 테이블 이름은 batch-map의 대소문자 그대로.
- **R3** `TestSchema.create(tid)`를 try-with-resources로 열고, setup(`schema.db().executeFile(…)`, `WireMockStubs.register`)은 **`startResident` 앞**에 둔다. UPDATE 대상이면 setup 행은 대상 조건을 만족하지 않는 상태로 넣는다.
- **R4** `long seen = sut.awaitEffect(TARGET, <min_effects>, Duration.ofSeconds(<window_s>))` 뒤 `assertTrue(seen - sut.baseline() >= <min_effects>)` — 절대 개수가 아니라 기동 직전 기준값 대비 증가분이다. 효과 행의 내용(또는 WireMock 요청 수)을 업무 단언으로 하나 더 둔다.
- **R5 주입 실효**: 기동 전후 `Db.count(…)`(기본 스키마) 행 수가 같음을 단언하고 메시지에 `override not effective`를 넣는다. `effects.url_properties`와 `cohabitants_uncontrolled`의 URL 프로퍼티마다 `--<key>=http://wiremock:8080/t/` + tid를 extraArgs로 넘기고, 외부 호출이 대상이면 `/t/<tid>/` 요청 수를 단언한다.
- **R6 동거 작업**: `cohabitants[].controllable == true`(batch-map `trigger.overrides`로 자동 무력화) 작업의 효과 테이블은 테스트 끝에 변화가 없음을 사후 단언한다. `cohabitants_uncontrolled` 작업은 대상과 효과가 겹치지 않는다 — 대상 효과만 증가분으로 단언한다.
- **R7 주기 축소**(`periodShrink_…`): plan-tests가 이 케이스를 낸 경우(기본 주기 > 관측 창 — 재정의가 먹지 않으면 실패해야 하므로)에만 쓴다. 케이스의 `period_override`(`--<loop.period.source.key>=<window_s*1000/4>`)를 extraArgs로 주고 `min_effects = 2`.
- **R8** 클래스 락은 `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)`(SB7). 테스트별 스키마라 테이블 락은 필요 없다(`isolation.mode == lock`이면 2차 lock 규칙).

### F6a 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HeartbeatRunnerRunScheduledBlackBoxTest {
    private static final String ENTRY = "heartbeat-runner-run";
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("heartbeat", null);

    @Test
    void happyPath_run_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM heartbeat");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/heartbeat-runner-run-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "heartbeat 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat WHERE node_name = 'node-1'") >= 1, "효과 행 내용");
            }
            assertEquals(2, schema.db().count("SELECT COUNT(*) FROM purge_queue"), "CleanupScheduler 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM heartbeat"), "override not effective: 기본 스키마 행 수 변화");
    }
}
```

### F6a 실패 분류

| 메시지 | 분류 |
|---|---|
| `resident effect not observed within <w>s (allowance <a>s): observed=<n>` | 시한 초과 |
| `SUT exited before effect (exit <code>): <로그 50줄>` | 환경 |
| `override not effective: …` | 환경 |
<!-- forms:end -->
~~~

- [ ] **Step 5: 라우팅·기타 SKILL.md** — `commands/create.md`의 표를 다음으로 바꾼다(3~6행에 form·runtime 열, 7행 순서 문구는 그대로):

~~~markdown
| 판정 순서 | 조건 | form · runtime | 사용할 스킬 |
|---|---|---|---|
| 1 | 대상 파일에 `@RestController`/`@Controller`가 있으면 → `generate-tests` | — | `generate-tests` |
| 2 | 없으면 **항상** `python3 $CLAUDE_PLUGIN_ROOT/skills/inspect-batch/cli.py --path . --list`를 먼저 실행(정적 분석이라 수 초)해, 대상이 `entry_points`에 등재돼 있는지와 그 kind·form·runtime을 본다 | — | (아래 3~8행) |
| 3 | 등재 kind가 `batch_job`/`runner`만 → `generate-batch-tests` | F1·F1r(boot), F2(spring — 생성 전 `run-batch-job --probe-forms`) | `generate-batch-tests` |
| 4 | 등재 kind가 `scheduled_method`/`quartz_job`/`resident_loop`만 → `generate-scheduled-tests` | F4·F6b·F6c·F6a(boot) | `generate-scheduled-tests` |
| 5 | 등재 kind가 `message_listener`만 → `generate-listener-tests` (JMS/SQS 리스너는 `generation: unsupported`로 보고만 한다) | ext(boot) | `generate-listener-tests` |
| 6 | 등재 kind가 `db_job`만 → `generate-dbjob-tests` (JobRunr·db-scheduler 잡. `generation: unsupported` 진입점은 사유만 보고한다) | ext(boot) | `generate-dbjob-tests` |
| 7 | 둘 이상 섞여 있으면(배치와 스케줄이 둘 다 등재된 경우 포함: 두 지시서를 모두 수행) → 배치 → 스케줄 → 리스너 → db_job 순서로 해당 지시서를 수행하되, pre-step(compose·DDL·override.jar·probe)은 1회만 수행한다. `override.jar`는 마지막 단계 실행기(`run-dbjob-tests --build-override`)로 빌드한다 | — | `generate-batch-tests` → `generate-scheduled-tests` → `generate-listener-tests` → `generate-dbjob-tests` |
| 8 | 어느 쪽도 아니거나 Controller와 공존하면 → **사용자에게** 어느 파이프라인을 쓸지 확인한다 | — | (확인 후 결정) |
~~~

  표 아래 목록에 두 줄을 더한다:

~~~markdown
- `runtime`이 `spring`/`plain`인 진입점(F2)이 있으면 생성 전에 `prepare-test-env --resolve-classpath` → `run-batch-job --probe-forms` → `inspect-batch --job <이름>` 재실행을 하고, `probe.verified == true`인 진입점만 생성한다.
- `generation: unsupported` 진입점은 생성하지 않고, 건너뛴 진입점 목록과 사유(`generation_reasons`)를 사용자에게 보고한다.
~~~

  `commands/run.md`의 라우팅 목록 아래에:

~~~markdown
- 배치 실행 형태(4a): F2는 `*BatchBlackBoxTest`(run-batch-job이 `runtime.json`·batch-map의 `runtime`을 읽어 `jvm-props`·overlay를 붙임), F6a는 `*ScheduledBlackBoxTest`(run-scheduled-job, 원래 진입점 + 프로퍼티 경로). 접미사 라우팅은 위와 같다.
~~~

  `skills/prepare-test-env/SKILL.md`에 "비 Boot 앱(4a)" 절: `--resolve-classpath`(빌드 후 실행, exit 2 조건 — 4a 범위 밖(Gradle·MySQL/MariaDB 밖)이면 `runtime.unsupported`에 사유를 남기고 레시피를 만들지 않는다), 출력 `runtime`·`recipes.compose_batch_plain`·`recipes.dockerfile_batch_plain`·`runtime.json`, 샌드박스 네트워크(`bbtg-sandbox`, `internal: true` — db·wiremock은 default와 둘 다, batch는 샌드박스만), Boot 앱 출력 불변. `skills/run-batch-job/SKILL.md`에 "비 Boot(F2)" 절: `--probe-forms`(프로브 스키마·계정 `bbtg_probe_<run12>_<nonce>`와 정리 레지스트리 `probe-resources/`, 관리자 계정 `--db-admin-user`/`--db-admin-password`, 결과 `forms-probe.json` = `{jar_sha256, resources, entries}`, WireMock은 `/t/PROBE-<nonce>-<n>/` 요청 수만 조회, 모든 경로 정리, exit 0/1/3/4/130), 실행 전 `forms_precheck`(Maven·MySQL/MariaDB 범위, `probe.verified == true`, jar 해시 일치, `batch` 서비스가 internal `bbtg-sandbox`에만 — 실패 시 exit 3), 실행 시 `runtime.json`·batch-map을 읽어 `-Dtest.batch.jvm-props`·`-Dtest.batch.overlay-dir`·`-Dtest.batch.overlay-files`를 붙임, `--jvm-prop KEY=VALUE`(허용 문자 키 `[A-Za-z0-9._-]+`·값 `[A-Za-z0-9._:/?&=%@+,-]+`), 누수 검사에 overlay 디렉터리·`leak:true` 기록 포함. `skills/inspect-batch/SKILL.md`에 "배치 실행 형태(4a)" 절: 모든 진입점의 `runtime`·`runtime_evidence`·`form`·`lifecycle`, F2(`--job`이 `runtime == spring`이면 F2 판정: `launch.runtime_main`·`overrides`·`probe`·`classpath`), F6a(`--resident FQN#method`: `loop`·`observe`·`effects`·`cohabitants`·`cohabitants_uncontrolled`), 사유 접두 닫힌 집합, `forms-probe.json` 소비.
- [ ] **Step 6: lint 0건 확인** — `python3 skills/common_lib/selftest.py` → Step 1 단언 PASS. 히트가 남으면 그 파일만 고친다 — 형태 리터럴은 `forms.signal(...)`·`_SIG[...]` 조회로, 문자열·docstring의 신호 이름은 일반어("초기화 메서드", "Ready 리스너")로. 탐지기에서 히트가 나오면 Task 8·9 Step 끝 검사가 놓친 것이므로 그 task의 코드 규칙을 따른다.
- [ ] **Step 7: 회귀** — `python3 tests/run_tests.py` → 90/90. `python3 tests/run_selftests.py` → 21/21.
- [ ] **Step 8: 커밋**

```bash
git add commands skills/generate-batch-tests/SKILL.md skills/generate-scheduled-tests/SKILL.md skills/prepare-test-env/SKILL.md skills/run-batch-job/SKILL.md skills/inspect-batch/SKILL.md skills/common_lib/selftest.py skills/inspect-batch/detect_plain_batch.py skills/inspect-batch/detect_resident.py
git commit -m "docs(forms): F2/F6a generation sections, routing with form/runtime, lint clean

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 17: 고정 산출물 `examples/forms/f2`·`examples/forms/f6a` + E2E-F1·F2·F6·F11 green

**REQ-IDs:** REQ-522a, REQ-522b, REQ-523a, REQ-523b, REQ-524a, REQ-525a, REQ-525c, REQ-526a, REQ-526d, REQ-530a, REQ-530b, REQ-532a, REQ-532b, REQ-532c, REQ-535a, REQ-540a, REQ-540d, REQ-541a, REQ-542a, REQ-550a, REQ-551a, REQ-551b, REQ-553a, REQ-571a

**Files:**
- Create: `examples/forms/README.md`
- Create: `examples/forms/f2/docker/{Dockerfile,docker-compose.yml,init-db/00-init-schema.sql,init-db/01-spring-batch-schema.sql}`, `examples/forms/f2/src/test/java/com/example/plain/blackbox/{SettleBatchBlackBoxTest,ArchiveJobBatchBlackBoxTest,LegacyExportBatchBlackBoxTest,BatchLauncher,BatchMeta,Db,WireMockStubs}.java`, `examples/forms/f2/src/test/resources/{junit-platform.properties,sql/*.sql,wiremock/settle-partner-notify-ok.json}`
- Create: `examples/forms/f6a/docker/{Dockerfile,docker-compose.yml,init-db/00-init-schema.sql}`, `examples/forms/f6a/src/test/java/com/example/resident/blackbox/{HeartbeatRunnerRunScheduledBlackBoxTest,OutboxPollerStartScheduledBlackBoxTest,MetricsReporterOnReadyScheduledBlackBoxTest,ResidentNotObservedDiagnosticTest,ResidentExitDiagnosticTest,BatchLauncher,BatchMeta,Db,SchemaDb,TestSchema,ScheduledLauncher,InvokeLauncher,QuartzMeta,MiniJson,CronEval,WireMockStubs}.java`, `examples/forms/f6a/src/test/resources/{junit-platform.properties,sql/*.sql,wiremock/outbox-poller-start-notify-ok.json}`

**Interfaces:**
- Consumes: Task 16 지시서(F2·F6a 절), Task 1 E2E 계약(`F2_CLASSES`, `F6A_METHODS`, 진단 클래스 이름·실패 메시지).
- Produces: E2E-F2·F6·F11이 쓰는 고정 산출물. 지원 클래스는 템플릿을 그대로 복사하고 첫 줄 `package ${PACKAGE};`만 바꾼다(F2: `com.example.plain.blackbox`, F6a: `com.example.resident.blackbox`). `WireMockStubs.java`는 `skills/generate-scheduled-tests/templates/WireMockStubs.java`.

- [ ] **Step 1: 지시서대로 docker 산출물 생성** — F2: `tests/spring-batch-plain`을 scratchpad로 복사(`target`·`.bbtg` 제외) → JDK17 접두로 `mvn -q -DskipTests package` → `python3 skills/prepare-test-env/cli.py --path <copy> --resolve-classpath` → 출력의 `recipes.compose_batch_plain`을 `examples/forms/f2/docker/docker-compose.yml`로, `recipes.dockerfile_batch_plain`을 `examples/forms/f2/docker/Dockerfile`로 그대로 저장한다. 기대 내용(렌더러 출력 — 다르면 렌더러가 아니라 이 기대를 다시 확인한다):

```yaml
services:
  db:
    networks: [default, bbtg-sandbox]
    image: mysql:8
    command: ["--character-set-server=utf8mb4", "--collation-server=utf8mb4_0900_ai_ci", "--max-connections=300", "--default-time-zone=+00:00"]
    environment: { MYSQL_ROOT_PASSWORD: root_pass, MYSQL_DATABASE: "plaindb", MYSQL_USER: "plain_user", MYSQL_PASSWORD: "plain_pass" }
    ports: ["13307:3306"]
    volumes: ["./init-db:/docker-entrypoint-initdb.d:ro"]
    healthcheck: { test: ["CMD", "mysqladmin", "ping", "-h", "127.0.0.1", "-uplain_user", "-pplain_pass"], interval: 3s, timeout: 3s, retries: 60 }
  wiremock:
    networks: [default, bbtg-sandbox]
    image: wiremock/wiremock:3.5.4
    ports: ["9091:8080"]
  batch:
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [batch]
    restart: "no"
    depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }
    environment:
      TZ: UTC
      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}
    volumes: ["./jacoco-agent:/jacoco", "./jacoco-output:/jacoco-output"]
    networks: [bbtg-sandbox]
    entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]
networks:
  bbtg-sandbox: { internal: true }
```

  `init-db/00-init-schema.sql` = `tests/spring-batch-plain/db/init-schema.sql` 사본. `init-db/01-spring-batch-schema.sql` = `unzip -p ~/.m2/repository/org/springframework/batch/spring-batch-core/5.1.1/spring-batch-core-5.1.1.jar org/springframework/batch/core/schema-mysql.sql`. F6a: `tests/springboot-resident` 사본에 `mvn -q -DskipTests package` → `prepare-test-env --path <copy>` → `recipes.compose_scheduled`를 `examples/forms/f6a/docker/docker-compose.yml`로(2차 레시피 — `scheduled`·`scheduled-inject` 서비스, DB `residentdb`), Dockerfile은 2차와 같은 `FROM eclipse-temurin:17-jre` + `COPY target/*.jar /app/app.jar`, `init-db/00-init-schema.sql` = `tests/springboot-resident/db/init-schema.sql` 사본. 두 예제 모두 `src/test/resources/junit-platform.properties`는 `examples/batch/src/test/resources/junit-platform.properties`와 같은 5줄.
- [ ] **Step 2: F2 테스트·SQL·스텁** — `SettleBatchBlackBoxTest.java`는 Task 16 F2 절의 패턴 그대로(머리 import: `static org.junit.jupiter.api.Assertions.assertEquals`, `java.time.Duration`, `java.util.List`, `java.util.Map`, JUnit `Tag`·`Test`·`parallel.Execution`·`ExecutionMode`·`ResourceAccessMode`·`ResourceLock`) + `happyPath` 안에 `assertEquals(2, WireMockStubs.count("POST", "/t/" + tid + "/notify"));`. `ArchiveJobBatchBlackBoxTest.java`:

```java
package com.example.plain.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** archiveJob(F2, XML + CommandLineJobRunner) — 같은 batch 서비스로 다른 main 을 실행한다. 실패 시나리오는 exit 1 + STATUS=FAILED. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:ARCHIVE_SOURCE", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:ARCHIVE_TARGET", mode = ResourceAccessMode.READ_WRITE)
class ArchiveJobBatchBlackBoxTest {
    private static final String RUNNER = "org.springframework.batch.core.launch.support.CommandLineJobRunner";

    @Test
    void happyPath_archiveJob_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/archive-job-setup.sql"), Map.of("BATCH_KEY", batchKey));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, List.of(RUNNER, "jobs/archive-job.xml", "archiveJob", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("archiveJob", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM archive_target WHERE batch_key = ?", batchKey));
        } finally {
            Db.execute(Db.resource("sql/archive-job-teardown.sql"), Map.of("BATCH_KEY", batchKey));
        }
    }

    @Test
    void errorPath_archiveJob_badRow_failed() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/archive-job-bad-setup.sql"), Map.of("BATCH_KEY", batchKey));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, List.of(RUNNER, "jobs/archive-job.xml", "archiveJob", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("archiveJob", tid, r);
            assertEquals("FAILED", exec.status());
            assertEquals(1, r.exitCode());
            assertEquals(0, Db.count("SELECT COUNT(*) FROM archive_target WHERE batch_key = ?", batchKey), "BAD 행에서 롤백");
        } finally {
            Db.execute(Db.resource("sql/archive-job-teardown.sql"), Map.of("BATCH_KEY", batchKey));
        }
    }

    static BatchMeta.Execution findOrDiagnose(String job, String tid, BatchLauncher.Result r) throws Exception {
        try {
            return BatchMeta.findExecutionByParam(job, "bbtg.tid", tid);
        } catch (AssertionError e) {
            if (r.exitCode() != 0) throw new AssertionError(e.getMessage() + " — DB override may not be effective (see forms-probe.json)", e);
            throw e;
        }
    }
}
```

  `LegacyExportBatchBlackBoxTest.java`는 `tests/validate-fixtures/forms-batch-valid/LegacyExportBatchBlackBoxTest.java`와 같은 본문에 `findOrDiagnose` 헬퍼를 더하고 `BatchMeta.findExecutionByParam(…)` 호출을 `findOrDiagnose("legacyExport", tid, r)`로 바꾼 것이다. SQL(`src/test/resources/sql/`):

```sql
-- settle-setup.sql
INSERT INTO settle_source (batch_key, amount, status) VALUES ('${BATCH_KEY}', 100.00, 'NEW'), ('${BATCH_KEY}', 250.50, 'NEW'), ('${BATCH_KEY}', 10.00, 'DONE');
-- settle-teardown.sql
DELETE FROM settle_result WHERE batch_key = '${BATCH_KEY}';
DELETE FROM settle_source WHERE batch_key = '${BATCH_KEY}';
-- archive-job-setup.sql
INSERT INTO archive_source (batch_key, payload, status) VALUES ('${BATCH_KEY}', 'a', 'OK'), ('${BATCH_KEY}', 'b', 'OK');
-- archive-job-bad-setup.sql
INSERT INTO archive_source (batch_key, payload, status) VALUES ('${BATCH_KEY}', 'a', 'OK'), ('${BATCH_KEY}', 'b', 'BAD');
-- archive-job-teardown.sql
DELETE FROM archive_target WHERE batch_key = '${BATCH_KEY}';
DELETE FROM archive_source WHERE batch_key = '${BATCH_KEY}';
-- legacy-export-setup.sql
INSERT INTO legacy_source (batch_key, name) VALUES ('${BATCH_KEY}', 'x'), ('${BATCH_KEY}', 'y');
-- legacy-export-teardown.sql
DELETE FROM legacy_export WHERE batch_key = '${BATCH_KEY}';
DELETE FROM legacy_source WHERE batch_key = '${BATCH_KEY}';
```

  (`-- 파일명` 줄은 이 계획의 구분용이다 — 각 파일에는 그 아래 문장만 둔다.) `wiremock/settle-partner-notify-ok.json`:

```json
{"request": {"method": "POST", "urlPathPattern": "/t/${TID}/notify"}, "response": {"status": 200}}
```

- [ ] **Step 3: F6a 테스트·SQL·스텁** — `HeartbeatRunnerRunScheduledBlackBoxTest.java`는 Task 16 F6a 절 패턴 + 두 번째 메서드:

```java
    @Test
    void periodShrink_run_twice() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM heartbeat");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/heartbeat-runner-run-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--app.heartbeat.period-ms=15000", "--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 2, "주기 축소 후 2회 이상");
            }
            assertEquals(2, schema.db().count("SELECT COUNT(*) FROM purge_queue"), "CleanupScheduler 무력화 — cron */5 가 살아 있으면 15초 안에 지워진다");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM heartbeat"), "override not effective: 기본 스키마 행 수 변화");
    }
```

  `OutboxPollerStartScheduledBlackBoxTest.java`:

```java
package com.example.resident.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** OutboxPoller(F6a, 초기화 메서드 + executor 루프) — 대상 = outbox status='SENT' UPDATE, 외부 partner 호출은 /t/<tid>/ 로만. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class OutboxPollerStartScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("outbox", "status = 'SENT'");

    @Test
    void happyPath_start_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaSent = Db.count("SELECT COUNT(*) FROM outbox WHERE status = 'SENT'");
        String stubId = WireMockStubs.register(SchemaDb.resource("wiremock/outbox-poller-start-notify-ok.json").replace("${TID}", tid));
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/outbox-poller-start-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "outbox-poller-start", schema, TARGET,
                    List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "SENT 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM outbox WHERE status = 'SENT' AND sent_at IS NOT NULL") >= 1, "sent_at 기록");
            }
            assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/notify") >= 1, "외부 호출이 테스트 접두로 들어옴");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaSent, Db.count("SELECT COUNT(*) FROM outbox WHERE status = 'SENT'"), "override not effective: 기본 스키마 행 수 변화");
    }
}
```

  `MetricsReporterOnReadyScheduledBlackBoxTest.java`(같은 머리, 메서드 `happyPath_onReady_observed`):

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MetricsReporterOnReadyScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("metrics_snapshot", null);

    @Test
    void happyPath_onReady_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM metrics_snapshot");
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "metrics-reporter-on-ready", schema, TARGET,
                     List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
            long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
            assertTrue(seen - sut.baseline() >= 1, "snapshot 증가분");
            assertTrue(schema.db().count("SELECT COUNT(*) FROM metrics_snapshot WHERE heap_used > 0") >= 1, "효과 행 내용");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM metrics_snapshot"), "override not effective: 기본 스키마 행 수 변화");
    }
}
```

  진단 테스트(같은 패키지, `@Tag("diagnostic")` — 기본 실행에서 제외되고 E2E-F6이 `--include-tags diagnostic`으로 실행한다):

```java
package com.example.resident.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/** E2E-F6 음성 1: 관측 대상 테이블을 SUT 가 쓸 수 없는 모양으로 바꾼다 → "resident effect not observed within" 로 실패해야 한다. */
@Tag("diagnostic")
class ResidentNotObservedDiagnosticTest {
    @Test
    void heartbeatTableReplaced_notObserved() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().execute("DROP TABLE heartbeat");
            schema.db().execute("CREATE TABLE heartbeat (id BIGINT PRIMARY KEY)");          // INSERT(node_name, beat_at) 실패 → 효과 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "heartbeat-runner-run", schema, target, List.of())) {
                sut.awaitEffect(target, 1, Duration.ofSeconds(20));
            }
        }
    }
}
```

```java
package com.example.resident.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/** E2E-F6 음성 2: 잘못된 DB 자격으로 기동 → Ready 리스너의 첫 INSERT 가 실패해 SUT 가 끝난다 → "SUT exited before effect" 로 실패해야 한다. */
@Tag("diagnostic")
class ResidentExitDiagnosticTest {
    @Test
    void badCredentials_exitsBeforeEffect() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "heartbeat-runner-run", schema, target,
                     List.of("--spring.datasource.username=no_such_user"))) {
            sut.awaitEffect(target, 1, Duration.ofSeconds(60));
        }
    }
}
```

  SQL·스텁:

```sql
-- heartbeat-runner-run-setup.sql (CleanupScheduler 사후 단언용: 하루 넘은 정리 대상 2행)
INSERT INTO purge_queue (created_at) VALUES (NOW(3) - INTERVAL 2 DAY), (NOW(3) - INTERVAL 3 DAY);
-- outbox-poller-start-setup.sql (대상 조건 status='SENT' 를 만족하지 않는 PENDING 2행)
INSERT INTO outbox (payload, status) VALUES ('{"id":"${TID}-1"}', 'PENDING'), ('{"id":"${TID}-2"}', 'PENDING');
```

```json
{"request": {"method": "POST", "urlPathPattern": "/t/${TID}/notify"}, "response": {"status": 200}}
```

  (`wiremock/outbox-poller-start-notify-ok.json`.)
- [ ] **Step 4: 정적 확인** — 각 고정 테스트에 `check-test-code`(F2 `--profile batch --batch-map <scratch batch-map> --wiremock-dir examples/forms/f2/src/test/resources/wiremock`, F6a `--profile scheduled`) → `"valid": true`. `python3 tests/e2e/forms/run_e2e.py --case E2E-F11` → PASS(F2 메서드 접두가 plan-tests 출력 접두에 없으면 고정 테스트 메서드 이름을 그 접두에 맞춘다 — 기대값은 E2E가 아니라 plan-tests가 정본. 이름을 바꾸면 Task 1 `case_f2`의 `expect` 집합도 같은 커밋에서 고친다. `errorPath`가 plan-tests 출력에 없으면 이름을 바꾸기 전에 보고한다 — #18). `python3 tools/sanitize_examples.py --check` → exit 0(절대경로 잔존 없음).
- [ ] **Step 5: E2E green (직렬)** — JDK17 접두로 하나씩: `python3 tests/e2e/forms/run_e2e.py --case E2E-F1` → PASS. `… --case E2E-F2` → 전 단언 PASS(F2b 포함). `… --case E2E-F6` → 전 단언 PASS. 실패하면 `superpowers:systematic-debugging`대로 재현 테스트(해당 selftest·하네스)를 먼저 만들고 제품 코드를 고친다 — E2E 단언을 약화하지 않는다. 각 실행 뒤 `docker ps -a --filter label=bbtg.run=<그 실행의 RUN_ID>`와 `docker compose ls -a`에 이 세션 프로젝트가 없음을 확인한다.
- [ ] **Step 5b: 시간 예산 실측·재설정 (I2)** — 처음으로 green이 된 `python3 tests/e2e/forms/run_e2e.py --all`의 결과 JSON(`.bbtg/artifacts/e2e/forms-*.json`)에서 케이스별 `elapsed` INFO 줄과 `E2E-ALL total`을 읽어 실측표(f1·f2·f6·f11·f12·합계)를 Task 보고와 `tests/e2e/forms/README.md` 예산표에 적는다. `CASE_BUDGET`을 각 실측의 약 1.5배(10초 단위 올림)로 바꾼다. **실측 합계가 1500초를 넘으면 `BUDGET`을 올리지 말고 멈춰서 실측표와 함께 보고한다** — REQ-596 역전파 여부는 컨트롤러가 정한다. 1500초 이하면 `BUDGET = 1800`(REQ-596a)은 그대로 둔다.
- [ ] **Step 6: README** — `examples/forms/README.md`(한국어): 두 예제가 무엇인지(F2 = `tests/spring-batch-plain`, F6a = `tests/springboot-resident`), 생성 절차(Task 16 지시서·prepare-test-env·`--probe-forms`), 파일 목록, E2E가 이 파일을 쓰는 방식(스크래치 사본에 덮어씀), 다시 만들 때의 명령.
- [ ] **Step 7: 커밋**

```bash
git add examples/forms
git commit -m "test(forms): frozen F2/F6a examples; E2E-F1/F2/F6/F11 green

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

### Task 18: 문서·버전·CI·다른 E2E 기대값 + 최종 회귀 게이트 + 매트릭스 4a 100%

**REQ-IDs:** REQ-570a, REQ-570b, REQ-571a, REQ-580a, REQ-590a, REQ-591a, REQ-592a, REQ-593a, REQ-594a, REQ-595a, REQ-596a

**Files:**
- Modify: `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`
- Modify: `tests/e2e/batch/run_e2e.py`, `tests/e2e/scheduled/run_e2e.py`, `tests/e2e/listener/run_e2e.py`, `tests/e2e/dbjob/run_e2e.py`(수치·버전 기대값)
- Create: `docs/batch-forms.md`
- Modify: `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(추적 매트릭스 Status, Coverage(4a) 줄)

**Interfaces:**
- Consumes: Task 1 E2E-F12 계약(README 표 헤더 문자열 "지원 배치 형태"/"Supported batch forms", 셀 비교 열 = runtime·격리 모드·상태, `1.6.0`, `90케이스`/`90 cases`, `21스위트`/`21 suites`, `스킬 29개`/`29 skills`, `docs/batch-forms.md` 필수 문구).
- Produces: 4a 완료 상태의 문서·수치.

- [ ] **Step 1: README 지원 형태 표** — `README.md`의 "## 배치(Spring Batch) 테스트" 절 바로 앞에 새 절을 넣는다. runtime·격리 모드·상태 열은 두 언어에서 같은 토큰을 쓴다(E2E-F12 셀 비교):

~~~markdown
## 지원 배치 형태

| 형태 | 내용 | runtime | 트리거 수단 | 격리 모드 | 상태 | 한계 |
|---|---|---|---|---|---|---|
| F1 | Spring Boot 기반 Spring Batch | boot | 프로세스 1회 실행 | shared_db+tid | supported | Batch 4.x 미지원 |
| F2 | Boot 없이 Spring 컨텍스트를 띄우는 Spring Batch | spring | 프로세스 1회 실행(`main`·`CommandLineJobRunner`), 설정은 `-D`·overlay | shared_db+tid | supported(4a) | Maven·MySQL/MariaDB만, `JobOperator` 전용 시작·`tablePrefix`·하드코딩 JDBC URL·코드에 박힌 외부 URL 미지원, 생성 전 `--probe-forms` 필수(재빌드하면 다시) |
| F3 | Boot 없는 Spring Quartz | spring | — | — | planned(4b) | — |
| F4 | Spring Boot Quartz | boot | 주입·프로퍼티·JDBC nudge | db_per_test | supported | — |
| F5 | 순수 Java Quartz | plain | — | — | planned(4b) | — |
| F6a | Boot 시작 시 무한루프(Runner·초기화 메서드·Ready 리스너) | boot | 관측 후 정지 | db_per_test | supported(4a) | 루프 탐지는 1단계 호출까지, inline 초기화 루프 미지원, SUT 컨테이너는 샌드박스 밖(2차 `scheduled` 서비스 공유) |
| F6b | Boot `@Scheduled`(설정 파일 시각) | boot | 프로퍼티·주입 | db_per_test | supported | — |
| F6c | Boot `@Scheduled`(하드코딩 시각) | boot | 주입 | db_per_test | supported | — |
| F7 | Boot Timer·Executor | boot | — | — | planned(4b) | — |
| F8 | 순수 Java Timer·Executor | plain | — | — | planned(4b) | — |
| F9 | 순수 Java `main` 크론 | plain | — | — | planned(4c) | — |

비 Boot 앱(F2) 사전 준비: Maven 빌드(`mvn package`), `copy-dependencies`를 위한 Maven 저장소 접근, `prepare-test-env --resolve-classpath`, 생성 전 `run-batch-job --probe-forms`. 형태를 더하는 절차는 [`docs/batch-forms.md`](docs/batch-forms.md).
~~~

  `README.en.md`의 "## Batch (Spring Batch) testing" 앞에 같은 표(헤더 `## Supported batch forms`, 열 `| Form | Description | runtime | Trigger | Isolation | Status | Limits |`, runtime·Isolation·Status 셀은 위와 같은 토큰, Description·Trigger·Limits는 영어)와 비 Boot 사전 준비 문단을 넣는다.
- [ ] **Step 2: 수치·버전** — `README.md`: "현재 플러그인 버전은 **1.5.0**" → **1.6.0**, "현재는 1.5.0" → 1.6.0, "fixture 테스트(70케이스)" → "fixture 테스트(90케이스)", "7개 fixture 프로젝트" → "10개 fixture 프로젝트", Fixture 표에 `spring-batch-plain`(Spring Framework 6.1 + Spring Batch 5.1, 비 Boot F2 | JDBC | Maven), `springboot-resident`(Spring Boot + 시작 시 무한루프 F6a | JDBC | Maven), `forms-static`(정적 음성 앱 11개 | — | —) 3행. "변경 사항 (1.5.0)" 단락 앞에 "> **변경 사항 (1.6.0):** 배치 실행 형태 확장 4a — 모든 진입점에 `runtime`·`form`·`lifecycle` 기록, Boot 없는 Spring Batch(F2: `--probe-forms`·샌드박스 네트워크·`-D`/overlay 주입), 시작 시 무한루프(F6a: `--resident`, 관측 후 정지). 스킬 수는 그대로 29개." `README.en.md`: 같은 항목(1.5.0 → 1.6.0, "(70 cases)" → "(90 cases)", fixture 수·표, "Change (1.6.0)" 단락). `.github/workflows/ci.yml` 4행 주석: `fixture 70케이스` → `fixture 90케이스`.
- [ ] **Step 2b: `.claude-plugin/plugin.json` 버전 (Z-I6)** — `"version": "1.5.0"` → `"version": "1.6.0"`, `description` 끝 문장에 "Boot 없는 Spring Batch(F2)·시작 시 무한루프(F6a)"를 더한다. 확인: `python3 -c "import json; print(json.load(open('.claude-plugin/plugin.json'))['version'])"` → `1.6.0`.
- [ ] **Step 3: 다른 E2E 기대값** — 네 파일에서 `"1.5.0"` → `"1.6.0"`, `70/70` → `90/90`, `70케이스` → `90케이스`를 모두 바꾼다. 추가로 `tests/e2e/batch/run_e2e.py`의 `if "21" not in ko or "70" not in ko:`·메시지 `counts 21/70` → `"90"`·`21/90`, `tests/e2e/listener/run_e2e.py`의 `"batch E2E B8/docs_check with 1.5.0/70/21 expectations"` → `1.6.0/90/21`. 바꾼 뒤 `grep -n '1\.5\.0\|70/70\|70케이스' tests/e2e/*/run_e2e.py` → 0줄.
- [ ] **Step 4: `docs/batch-forms.md`** — 한국어 문서. 절: "1. 형태 레지스트리"(`common_lib/forms.py`의 `FORMS`·신호·사유 접두), "2. 런타임 어댑터"(`common_lib/runtime_adapters/` 계약 표, 새 런타임은 어댑터 + `registry.ADAPTERS`), "3. 탐지기"(`inspect-batch/detect_*.py`, 신호는 레지스트리에서 읽기, 하네스 케이스), "4. 컨테이너화"(`prepare-test-env/render_plain.py`, 샌드박스), "5. 생성 패턴"(SKILL.md의 `<!-- forms:begin -->` 절), "6. 실행기"(`run-batch-job`/`run-scheduled-job`, `--probe-forms`), "7. fixture"(`tests/<fixture>`, `tests/forms-static` 음성 앱), "8. E2E"(`tests/e2e/forms/run_e2e.py`), "9. 검증 명령"(아래 블록). 문서에 다음 명령을 그대로 둔다:

```bash
python3 tests/run_tests.py
python3 tests/run_selftests.py --skill common_lib
python3 tests/run_selftests.py --skill inspect-batch
python3 tests/e2e/forms/run_e2e.py --self-check
python3 tests/e2e/forms/run_e2e.py --all
```

- [ ] **Step 5: E2E-F12·F13 green** — `python3 tests/e2e/forms/run_e2e.py --case E2E-F12` → PASS. `python3 tests/e2e/forms/run_e2e.py --regression` → PASS(90/90, 21/21, compileall, 네 E2E `docs_check`).
- [ ] **Step 6: 최종 회귀 게이트(직렬, JDK17 접두)** — 순서대로, 하나가 끝난 뒤 다음:
  1. `python3 tests/run_tests.py` → `90/90`.
  2. `python3 tests/run_selftests.py` → `21/21`, 스위트별 수 ≥ 기준선, 새 SKIP 0.
  3. tree-sitter 없는 venv(`python3 -m venv <scratch>/v` 후 `<scratch>/v/bin/python tests/run_selftests.py`) → `21/21`(CI `compat-py39`와 같은 조건).
  4. `python3 -m compileall -q skills tests` → 0.
  5. `python3 tests/e2e/listener/run_e2e.py --all` → exit 0(REQ-592a).
  6. `python3 tests/e2e/scheduled/run_e2e.py --all` → exit 0(REQ-591a).
  7. `python3 tests/e2e/batch/run_e2e.py --all` → exit 0(REQ-590a).
  8. `python3 tests/e2e/dbjob/run_e2e.py --all` → exit 0(REQ-593a).
  9. `python3 tests/e2e/forms/run_e2e.py --all` → exit 0, 마지막 `E2E-ALL total … (limit 1800s)` PASS(REQ-596a).
  각 실행의 RUN_ID(출력 첫머리)를 기록해 둔다.
- [ ] **Step 7: 누수 검사(REQ-595a)** — 기록한 RUN_ID마다 `docker ps -a --filter label=bbtg.run=<RUN_ID> -q` → 빈 출력. `docker compose ls -a`에 `bbtg-e2e-` 접두 중 이 세션 RUN_ID를 가진 프로젝트 없음. 각 E2E 결과 JSON(`.bbtg/artifacts/e2e/*.json`)의 teardown 줄(`누수 점검`/`leak check`)이 PASS. 잔존이 있으면 그 RUN_ID·프로젝트로만 정리하고(`docker rm -f <id>`, `docker compose -p <project> down -v --remove-orphans`) 원인 테스트를 고친 뒤 해당 E2E를 다시 돌린다 — 잔존이 있으면 green으로 보고하지 않는다.
- [ ] **Step 8: 매트릭스 4a 100%** — 요구사항명세 추적 매트릭스에서 "단계"에 4a가 들어간 34개 REQ의 Status를 바꾼다: 단계가 `4a`뿐이면 `🟢 green (4a)`, 분할 REQ(504·505·521·524·525·541·552·571)는 `🟢 4a green / 🔴 4b·4c planned`. 각 행의 수용 테스트 칸은 실제로 통과한 테스트 이름(selftest `REQ-5xx…` 이름, 하네스 id, E2E 라벨)과 대조한다. `Coverage(4a)` 줄을 `Coverage(4a): 34/34 green (100%) — …`로 바꾼다(전체 Coverage 줄은 4b·4c 대상이 남아 그대로 둔다).
- [ ] **Step 9: 커밋**

```bash
git add README.md README.en.md .claude-plugin/plugin.json .github/workflows/ci.yml docs/batch-forms.md tests/e2e docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md
git commit -m "docs(forms): supported forms table, 1.6.0, counts, batch-forms guide; 4a regression green and matrix 100%

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU"
```

---

## Self-Review

**1. Spec coverage (spec 절 → task)**

| spec | 내용 | task |
|---|---|---|
| §1.3 B-6·B-7·샌드박스 | 사유 접두 집합·`JAVA_TOOL_OPTIONS` 병합·샌드박스 | 6, 11, 10·12 |
| §2 | 4a 범위·"단계" 열 | 18(매트릭스) |
| §4.1~4.3 | 어댑터 계약·`matches`·lint | 5, 16 |
| §5.1~5.3 | 레지스트리·`resident_loop` 소비자·사유 검사 | 5·6, 7·9·14, 6 |
| §6.1 | batch-map 새 필드 | 7·8·9 (골든 제외 목록 Task 0) |
| §6.2 | F2 JavaConfig·XML·종료 코드·배치 인프라 | 2, 5, 8, 10 |
| §6.3 | F6a 후보·루프·차단 그래프·관측 대상 | 3, 4, 9 |
| §6.4 | 비 Boot 설정 출처·우선순위·DB 자격 | 6, 8 |
| §7.1~7.3 | classpath 전략·compose·샌드박스 | 5, 10, 12 |
| §8.1~8.4 | F6a 트리거·흐름·주입 확인·동거 | 9, 13, 16, 17 |
| §9.1~9.4 | F2 앱 인자·주입·비밀·프로브·격리 | 8, 11, 12, 16, 17 |
| §10.1~10.4 | 라우팅·R-F1·R-F2·실패 분류 | 16, 15 |
| §11 | 오류 처리(`forced`·`leak`·exit 2·130) | 10, 11, 12, 13 |
| §12.1~12.3 | fixture·하네스·selftest·E2E | 0~4, 1, 17 |
| §13 | 문서 | 16, 18 |
| §15 | 요구사항 역전파 | 이미 반영됨(HEAD `8b6ad76`) — 18은 Status만 |

  빈 곳 없음. spec §3.1의 `dependency-map`·`scan-test-assets`·`derive-test-data` 변경은 Task 14, `run-scheduled-job` 변경은 Task 13이 맡는다.

**2. Placeholder scan** — "TBD/TODO/implement later/적절히/Similar to Task" 없음. 산문으로만 남긴 곳은 두 군데이며 모두 정본이 따로 있다(Task 13 `launch()`는 리뷰 S-I14로 전체 코드를 실었다): Task 16 Step 5의 prepare-test-env·run-batch-job·inspect-batch SKILL.md 설명 절(기능 코드가 아니라 문서 — 들어갈 항목을 열거), Task 17 `LegacyExportBatchBlackBoxTest`(Task 4의 전체 코드 + 바꿀 한 줄 지정).

**3. Type consistency** — (리뷰 1라운드 후 다시 대조) 추가·변경된 이름: `runtime_adapters.base.artifact_sha256`(7→11·12), `coverage_tools.validate_jvm_props`·`JVM_KEY_RX`·`JVM_VALUE_RX`(11→12), `coverage_tools.leak_check/install_signal_cleanup/run_test_process(..., graceful)`(13), run-batch-job `forms_precheck/probe_stale`(11), `probe_forms.probe_names(run_id, nonce)/probe_tid/judge(params, exit, tid_requests, log, has_base)/exit_code_for/run_probe(..., nonce)`(12 — 반환 `{resources, entries, leaks}`, 파일 `{jar_sha256, resources, entries}`를 7·11이 읽음), `detect_resident.blocking/scan_resident(..., batch_jobs)`(9), `plan-tests._src_java_root/_ms`(14), 사유 접두 `build_unsupported:`·`dialect_unsupported:`·`external_url_hardcoded:`(6→8·10·11·12). 그 밖은 1차 대조와 같다: `forms.annotate/add_reason/check_reason/signal/FORMS`(5·6→7·8·9), `registry.classify/by_id/by_runtime`(5→7·8·10·12), `scan_project`·`Project.resolve`·`match_brace`·`AmbiguousMain`·`ClasspathError`·`resolve_nonboot_classpath`(5→8·9·10·12), `spring.import_closure`(5→8), `config_sources.scan/resolve/keys_used/role_of/overrides/entry_reasons/all_origins`(6→8·10), `detect_plain_batch.analyze_plain_job/list_row/xml_rows`(8→cli), `detect_resident.analyze_resident/scan_resident/apply_blocking`(9→cli), `render_plain.render_compose/render_dockerfile/attach_sandbox`(10→12), `BatchLauncher.writeOverlay/removeOverlay/overlayDir/writeRunRecord(9인자)`(11→13·17), run-batch-job `forms_sys_props/overlay_leaks/record_leaks/load_runtime`(11→12), `probe_forms.run_probe/judge/eligible/main_from_cli`(12), `ScheduledLauncher.Effect/startResident/awaitEffect/baseline`(13→16·17), `plan-tests.build_resident_plan/_skip_unsupported`(14), 위반 태그 `[R-F1]`·`[R-F2]`(15→3·4·17), batch-map 키 `launch.runtime_main.{main,style,args_format,job_arg,xml}`·`overrides[].{key,source,via,role}`·`probe.{required,verified}`·`observe.{target,window_s,min_effects}`·`loop.{hook,threading,period}`·`cohabitants_uncontrolled`(8·9→1·2·3·11·12·13·14). E2E 상수(`F2_EXPECT`·`F6A_EXPECT`·`F6A_METHODS`·`STATIC_EXPECT`)는 하네스 기대값·fixture 코드·고정 예제와 같은 값이다. 한 곳을 고쳤다: run-scheduled-job run record 위치는 `RUNS_DIR = ".bbtg/artifacts/batch-runs"`(Task 1 반영).

**4. Review Focus** — 여섯 항목 모두 담당 task에 테스트가 있다: 1(`&`·공백 값) Task 11 `REQ-523a·b`/`REQ-523a 공백`, 2(비밀 마스킹) Task 11 `REQ-523a … (Review Focus 2)` 3건, 3(overlay 삭제 실패) Task 11 `REQ-524a … (Review Focus 3)`, 4(즉시 종료 SUT) Task 13 `REQ-553a … (Review Focus 4)`, 5(깊은 헬퍼 Runner) Task 9 `REQ-513c … (Review Focus 5)`, 6(같은 RUN_ID 프로브 2회) Task 12 `REQ-595a … (Review Focus 6)`.

**5. REQ 커버리지 스크립트** — scratchpad의 `req_coverage.py`가 이 문서의 `**REQ-IDs:**` 줄을 모아 요구사항명세의 "단계"에 4a가 들어간 REQ와 그 4a 수용기준 항목에 대조한다. 결과(2026-10-20): 아래 "REQ 커버리지 검사 결과" 절.

### REQ 커버리지 검사 결과

요구사항명세 추적 매트릭스에서 "단계"에 4a가 들어간 REQ 34개(분할 REQ는 4a 수용기준만)와 그 수용기준 76개를 이 문서의 `**REQ-IDs:**` 줄과 대조했다(2026-10-20):

```
task headers: 19 tasks with REQ line: 19 [0, 1, 2, ..., 18]
REQs: 34 criteria: 76
missing: []
non-4a/unknown refs: []
```

모든 task 헤더에 `**REQ-IDs:**` 줄이 있고, 4a 수용기준 누락 0건, 4b·4c 수용기준 참조 0건이다. 리뷰 1라운드 반영 뒤 다시 돌린 결과도 같다(REQ-504의 4a 항목은 R-3에 따라 `d1`로 대조).

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-10-20-batch-forms-4a.md`. 실행 방식은 사용자가 이미 위임했다("추천대로 진행하고 e2e 테스트까지 완료한 후 알려줘"). **Subagent-driven**을 권장한다 — 19개 task가 어댑터·형태 레지스트리·batch-map 필드·Java 템플릿 API를 서로 소비하고, 잘못 출하되면 비 Boot SUT가 원래 DB·외부 시스템에 닿는 안전 결함이 되므로 task마다 새 구현자 + 새 리뷰어(스펙 준수 → 코드 품질)를 두는 편이 맞다. **REQUIRED SUB-SKILL:** superpowers:subagent-driven-development. PR·머지는 E2E·회귀·누수 0 확인 뒤 사용자에게 묻는다.

## 부록 A. 모호성 판정 (spec·요구사항·사용자 지시를 맞춘 결정)

| # | 모호한 점 | 판정 |
|---|---|---|
| A1 | 사용자 지시는 selftest를 `check(name, cond, detail)`라 했지만 실제 코드는 `check(name, actual, expected)` | 실제 코드 형식을 따른다(`scan-test-assets`만 기존 4인자). |
| A2 | spec §6.1은 미지원을 `reason`이라 부르지만 3a·3b batch-map 키는 `generation`·`generation_reasons` | 3a·3b 키를 쓴다. 지원 진입점·기존 형태에는 붙이지 않는다(골든 보호). |
| A3 | REQ-594 제외 필드 목록과 spec §6.1 새 필드 목록이 다르다 | 두 목록의 합집합을 진입점·`--list` 행 **최상위**에서만 뺀다(`trigger.overrides` 같은 중첩 키를 가리지 않게). 기준선에 그 키가 이미 있으면 채취를 거부한다. |
| A4 | spec §6.1 "출력 JSON 키 순서는 기존 `sort_keys` 규칙"이지만 현행 cli는 `sort_keys`를 쓰지 않는다 | 골든 비교는 파싱한 dict 비교라 순서와 무관하다. 출력 형식은 바꾸지 않는다. |
| A5 | F6a 진입점별 분석 CLI 이름이 spec에 없다 | `inspect-batch --resident FQN#method`. |
| A6 | `kinds` 요약 튜플에 `resident_loop`를 "추가"하면 기존 fixture의 `kinds`가 바뀐다 | 리스너·db_job과 같이 개수가 0보다 클 때만 키를 둔다. |
| A7 | `family`를 batch-map에 쓸지 | 레지스트리 속성으로만 둔다(REQ-594 제외 목록에 없어 골든을 깬다). |
| A8 | 점수 "가장 높은 하나"가 합인지 최댓값인지 | 근거 가중치의 최댓값. 그래야 spec §4.2 "서로 다른 런타임 `main`이 있으면 점수가 같아진다"가 성립한다. |
| A9 | spec §7.1 `jdeps -summary <jar>`는 Spring 선택 의존성 때문에 shade jar에서도 `not found`를 낸다 | `-include '<앱 base package>\..*'`로 앱 클래스의 직접 의존만 본다. Task 2 Step 4에서 실측한다. |
| A10 | spec §7.2 기본 볼륨 `./bbtg-overlay/empty:/bbtg-overlay:ro`가 `run -v <dir>:/bbtg-overlay`와 같은 마운트 지점을 두 번 만든다 | 기본 볼륨을 두지 않는다. JVM은 없는 classpath 항목을 무시하고, 실행기가 테스트별 디렉터리만 마운트한다. spec 정오표 E-2로 spec도 갱신(리뷰 G-I5). |
| A11 | `test.batch.overlay-dir`을 실행기가 `<project>/docker/bbtg-overlay/<tid>`로 채운다고 했지만 실행기는 tid를 모른다 | 실행기는 `<compose dir>/bbtg-overlay`를 넘기고 `BatchLauncher`가 `<tid>`를 붙인다. overlay 내용은 `test.batch.overlay-files`(파일 → 내용)로 넘긴다. |
| A12 | 실행기가 `jvm-props` 값(컨테이너 DB URL·자격)을 어디서 얻는지 | prepare-test-env가 `runtime.json`에 `container_db`를 쓴다(원래 설정 값에서 host만 `db:3306`으로). `overrides[]`에 `role`(db_url·db_user·db_password·base_url·period)을 더해 값을 고른다. |
| A13 | classpath 판정에 빌드 산출물이 필요한데 prepare-test-env는 정적 분석이다 | 기본 실행은 정적 예측(`copy_dependencies`, `checks.resolved=false`), 빌드 후 `--resolve-classpath`가 실제 판정·copy-dependencies를 한다(exit 2 조건 포함). |
| A14 | spec §12.2는 `generate-batch-tests` selftest를 요구하지만 그 스킬에는 selftest가 없다 | `BatchLauncher` 검증을 기존 `run-batch-job` 스위트에 둔다(스위트 수 21 유지, README·CI 수치 불변). |
| A15 | spec §8.2 `startResident(tid, schema, overrides)` 3인자 (spec 정오표 E-1) | batch-map의 무력화 인자와 관측 대상이 필요하므로 `startResident(tid, entryStem, schema, target, extraArgs)`. 기준값은 `effectCount`가 아니라 `baseline()`으로 읽는다. |
| A16 | E2E-F2 "`/proc/1/cmdline`에 `-D` 없음" — 배치가 몇 초 만에 끝나 `exec`할 틈이 없다 | **(리뷰 S-I7로 변경)** 손으로 만든 `compose run`이 아니라 `BatchLauncher`가 실제로 조립한 명령을 본다: `run-batch-job.forms_sys_props`가 만든 sys props 그대로 `BatchLauncher --dry-run` → `-D`는 `JAVA_TOOL_OPTIONS=` 토큰 안에만, `batch` 뒤 앱 인자는 `main`·Job·`bbtg.tid`뿐(spec 정오표 E-1). |
| A17 | (spec 정오표 E-1) E2E-F6 음성 2 "잘못된 DB URL" — Boot는 같은 옵션을 두 번 주면 값을 쉼표로 합친다 | 잘못된 DB **자격**(`--spring.datasource.username=no_such_user`)으로 같은 경로(Ready 리스너 첫 INSERT 실패 → 종료)를 만든다. |
| A18 | (spec 정오표 E-1) E2E-F6 음성 1 "테이블 DROP" — DROP하면 효과 COUNT 자체가 SQL 오류다 | 같은 이름의 호환되지 않는 테이블로 바꿔 SUT INSERT만 실패하게 한다. |
| A19 | (spec 정오표 E-1) E2E-F11 "생성 지시서를 다시 적용한 결과와 클래스·메서드 목록 일치" — 생성은 LLM 단계라 E2E가 재생성할 수 없다 | 새 batch-map으로 `plan-tests`를 다시 돌려 F6a는 메서드 집합 = 계획 id, F2는 클래스 집합 일치 + 메서드 접두 ∈ 계획 접두로 판정한다. |
| A20 | REQ-502(b)의 혼합 fixture `tests/forms-mixed`는 4b 산출물이다 | 4a에서는 `springboot-resident`(F6a + F6b)와 `spring-batch-plain`(JavaConfig + XML)으로 "한 앱 여러 형태"를 검증한다. 요구사항 (b)도 이 fixture로 다시 썼다(R-1). |
| A21 | REQ-502(c) 예시(`CronExpression` 자체 계산 루프)는 F9 계열(4c)이다 | 4a의 지원 API 밖 판정은 `job-operator`(F2 미지원 시작 API)와 비 Boot `@Scheduled`(selftest)로 검증한다. 요구사항 (c)도 이에 맞춰 다시 썼다(R-1). |
| A22 | REQ-501(c) plain 런타임 fixture가 4a 목록에 없다 | `tests/forms-static/plain-java`를 11번째 정적 앱으로 두고, 진입점 없음 메시지에 `(runtime=plain)`을 덧붙인다. |
| A23 | REQ-504(d)의 `quartz.properties` | 4a는 classpath `Properties.load`만(F5는 4b). 요구사항이 (d1) classpath `Properties.load`[4a] / (d2) `quartz.properties`[4b]로 나뉘었고(R-3), 이 계획의 라벨은 `REQ-504d1`이다. |
| A24 | F2의 "그 밖(리플렉션·조건 분기) → `form_unknown:`"과 "Job을 실행하는 `main`이 없음" | 둘 다 `form_unknown:`. `JobOperator`·`JobRegistry`를 부르는 `main`이 있으면 사유에 그 이름을 적는다. |
| A25 | spec §6.3 차단 그래프의 "Batch 자동 실행 Runner" | **(리뷰 S-I4 옵션 (a)로 변경)** 앱의 Batch Job마다 순서 0의 `batch_job:<이름>` 노드를 차단 그래프에 넣어, 순서 ≤ 0인 inline Runner 루프가 그 F1 진입점을 `trigger_unavailable:`로 막는다. inline 초기화 루프는 F6a·F1r·F6b·F6c에 더해 F1(`batch_job`)·F4(`quartz_job`)도 막는다(spec 정오표 E-4). |
| A26 | 관측 대상 테이블 이름의 대소문자 | SQL에 쓴 그대로 둔다(Linux MySQL 구분). `parallel_safety`·dependency-map은 1차 규칙대로 대문자. |
| A27 | REQ-553 "실패 분류" 구현 위치 | 형태별 메시지는 런처·생성 패턴이 고정하고, `troubleshoot-failures` 규칙이 범주(`bucket`)를 붙인다. 기존 규칙 결과 모양은 그대로. |
| A28 | spec §3.1 `run-batch-job --jvm-prop` | 수동 추가 `-D`(허용 문자 검사 포함)로 구현한다. |
| A29 | R-F2 트리거 | `BatchLauncher.writeOverlay(` 호출 또는 `test.batch.overlay-dir` 문자열. 정리는 `finally` 또는 `@AfterEach`의 `BatchLauncher.removeOverlay(`. |
| A30 | 형태 lint 대상과 탐지기의 형태 리터럴 | REQ-580b대로 탐지기도 lint 대상이다 — 탐지기는 `forms.FORMS[...].signals`에서만 리터럴을 읽는다(정규식도 신호로 만든다). |


## 부록 B. 계획 리뷰 1라운드 반영 (2026-10-20, 컨트롤러 판정)

출처: GPT(`kiro gpt-5.6-terra`) G-I1~I5, glm-5 Z-I1~I11, Claude Sonnet S-I1~I16, 요구사항 델타 R-1~R-6. spec 쪽 변경은 spec "구현 단계 정오표 (4a plan, 2026-10-20)"의 E-번호로 연결한다.

| 지적 | 판정 | 반영 위치 |
|---|---|---|
| G-I1 Gradle F2 경로가 열려 있음 | 수용 | 사유 `build_unsupported:`(Task 6 집합·Task 8 탐지), prepare-test-env `runtime.unsupported` + `--resolve-classpath` exit 2(Task 10), run-batch-job `forms_precheck` exit 3(Task 11), `--probe-forms` exit 3(Task 12), spec E-7·§14 |
| G-I2 비 MySQL 방언 프로브 | 수용 | 사유 `dialect_unsupported:`(Task 6·8), Task 10 `db_type`·`unsupported`, Task 11 사전 검사, Task 12 `ProbeAbort` 전 단계, 요구사항 사유 표, spec E-7·§5.1 |
| G-I3 DNS로 egress 판정 | 수용 | E2E-F2: `1.1.1.1:443` TCP 연결 실패(rc 1·124) + `db:3306` 대조군 성공, DNS는 판정하지 않음(Task 1) |
| G-I4 같은 RUN_ID 프로브 충돌 | 수용 | `probe_names(run_id, nonce)`·`probe_tid(nonce, n)`, 생성 전 정리 레지스트리 기록, 자원 라벨 `bbtg.probe=<schema>` 범위 정리(Task 12), Review Focus 6, spec E-6 |
| G-I5 spec §7.2 기본 overlay 볼륨 | 수용 | spec E-2(기본 볼륨 없음) |
| Z-I2 골든 경로 | 수용 | 이미 `tests/golden/forms-baseline/` 하나로 통일돼 있음을 Task 0 Step 3에 명시 |
| Z-I3·I4·I7 줄 번호 | 수용 | `파일:줄` → 심볼 이름 + "약 N행"(Task 5·7·10·11·13·14·15), Global Constraints "코드 위치 표기" |
| Z-I5 forms.py 분할 | 수용 | Task 6 Files에 선행 조건(Task 5 Step 5b 골격) |
| Z-I6 plugin.json 버전 단계 | 수용 | Task 18 Step 2b |
| Z-I1·I8·I9·I11 | 변경 없음 | Global Constraints "E2E red 기간" 한 줄 |
| Z-I10 selftest 헬퍼 통합 | 기각 | 스위트별 헬퍼가 저장소 관례 |
| S-I1 `_batch_focal`이 XML Job에서 종료 | 수용 | `_src_java_root`(Task 14) + selftest `REQ-510b: XML Job(F2) …` |
| S-I2 listener fixture의 `scheduled_method` | 수용 | `EXISTING_FORMS` + self-check 4번째 줄(실제 `--list` kind 대조)(Task 1) |
| S-I3 periodShrink가 실패할 수 없음 | 수용 | fixture 기본 주기 120000ms(Task 3), plan-tests는 기본 주기 > 관측 창일 때만 케이스(Task 14), SKILL R7(Task 16), spec E-3 |
| S-I4 차단 그래프의 Batch 자동 실행 | 수용(옵션 a) | `blocking(..., batch_jobs)`가 순서 0 `batch_job:<이름>` 노드를 넣고, inline 초기화 루프는 `batch_job`·`quartz_job`도 막는다(Task 9). 검증은 기존 fixture 사본에 클래스 하나를 더한 임시 앱으로만(골든 불변). "dead branch"였던 `batch_job:` 키 소비 경로(`_row_key`·cli 진입점별 분기)는 생산자가 생겨 살아 있는 경로가 됐으므로 지울 코드가 남지 않았다. spec E-4 |
| S-I5 (1)(2)(3) | 수용 | `forms_precheck`: `probe.verified != true` 거부, `docker compose config`로 `batch`가 internal `bbtg-sandbox`에만 붙었는지, `forms-probe.json`의 `jar_sha256`과 지금 jar 대조(Task 11). inspect-batch `_load_probe`의 stale 처리(Task 7). 음성 selftest 각 1건, E2E-F2b 재빌드 후 exit 3 확인 |
| S-I5 (4) F6a Boot 서비스 샌드박스 | 확장 안 함 | 2차 `scheduled` 서비스 공유·REQ-594 — spec §14 한계(E-8), README 한계 열 |
| S-I6 상주 SUT 시그널·시한 정리 | 수용 | `leak_check(..., graceful)`·`install_signal_cleanup`·`run_test_process` 인자, run-scheduled-job 5곳(Task 13 Step 4c), 가짜 docker selftest |
| S-I7 실제 조립 명령으로 `-D` 위치 판정 | 수용 | E2E-F2: `run-batch-job.forms_sys_props` 값으로 `BatchLauncher --dry-run`(Task 1), A16 갱신, spec E-1 |
| S-I8 독립 E2E 관측 | 수용 | E2E-F6 `independent_f6`: 별도 스키마 + batch-map 인자로 SUT 직접 기동, `purge_queue`·`heartbeat`·WireMock 요청 수를 직접 셈(Task 1) |
| S-I9 프로브 종료 코드 | 수용 | 0/1/3/4/130(`coverage_tools` 관례), `EXIT_FAIL` 삭제(Task 12), Global Constraints·SKILL 문구, spec E-5 |
| S-I10 F2 하드코딩 외부 URL | 수용 | 사유 `external_url_hardcoded:`(Task 6 `hardcoded_http`·`entry_reasons`), 요구사항 사유 표, spec E-7 |
| S-I11 탐지기 리터럴 | 수용 | Task 8·9 코드가 처음부터 `_SIG[...]`, docstring 일반어, 각 task 끝 `scan_forms` 확인, Task 16 Step 2·6 문구 |
| S-I12 spec 정오표 | 수용 | spec "구현 단계 정오표 (4a plan, 2026-10-20)" |
| S-I13 R-F1 경계 | 수용 | R-F1 = try-with-resources 또는 `finally`의 `stop()`/`close()`, `startResident` 메서드에서 SB5 범위 검사 생략(Task 15), 음성 사본은 R-F1만 위반(Task 3), `finally` 양성 selftest |
| S-I14 `launch()` 본문·`fireAt == null` | 수용 | Task 13 Step 4 전체 코드, Step 4b grep + selftest `REQ-532a: 상주형 fireAt 은 null` |
| S-I15 프로브 허용 문자·WireMock·overlay 누수 | 수용 | `validate_jvm_props`를 `coverage_tools`로 옮겨 공용(Task 11), 프로브는 `/t/PROBE-<nonce>-<n>/` 요청 수만 조회(초기화 없음), `overlay_leaks`가 `PROBE-*`도 봄(Task 11·12), E2E overlay 잔존 검사 |
| S-I16 커밋 trailer | 기각 | 세션 지정 trailer 유지 |
| R-1~R-6 | 수용 | 요구사항명세 변경(이 계획은 REQ-504(d) → (d1) 이름만 따른다) |

### 판정 중 정한 세부 결정

| # | 모호한 점 | 판정 |
|---|---|---|
| B1 | S-I15로 전역 요청 기록을 읽지 않으면 REQ-525c "다른 곳으로 가면 실패"를 어떻게 보나 | 샌드박스가 원래 외부 주소를 막으므로 주입이 실패한 호출은 연결 오류가 된다. `verified`는 base URL이 있으면 "`/t/<tid>/` 요청이 1건 이상 또는 exit 0"을 요구한다(요청이 접두로 왔으면 WireMock 404에 따른 실패 exit는 무관). |
| B2 | 같은 RUN_ID 프로브의 WireMock 접두·overlay 디렉터리 충돌 | 프로브 tid를 `PROBE-<nonce>-<n>`으로 한다(이름·접두·디렉터리가 모두 nonce로 갈린다). |
| B3 | S-I4의 "Batch 자동 실행" 노드는 `spring.batch.job.enabled: false`인 앱에도 넣나 | 넣는다. 1차 F1 테스트는 실행 시 `--spring.batch.job.enabled=true`로 켜므로(예: `tests/springboot-batch`) 설정 파일 값으로 생략하면 막힘을 놓친다. |
| B4 | periodShrink를 만들지 않는 조건 | 기본 주기를 모르거나(리터럴이 아닌 기본값) 관측 창 이하이면 만들지 않고 `note`에 이유를 남긴다. |
| B5 | `validate_jvm_props`의 위치 | 프로브와 실행기가 같은 함수를 써야 하므로 `common_lib/coverage_tools.py`(공용). run-batch-job은 import만 한다. |


## 부록 C. 사전 점검 판정 반영 (SDD preflight, 2026-10-20)

출처: `.superpowers/sdd/2026-10-20-batch-forms-4a/preflight-scan.md` §5. 컨트롤러 판정: #1~#21 전부 원안대로 수용(#9 overlay 규칙은 `common_lib` 함수 하나로, #15 상수 단일화, #16은 문구만 — 코드 불변).

| # | 내용 | 반영 위치 |
|---|---|---|
| 1 | 3b `form` 키 충돌(차단) | Task 0 `excluded_present`(db_job의 선언 형식 `form`은 히트 아님 + 값 단언), Task 7 selftest `--dbjob` 진입점 `form == "ext"`, spec 정오표 E-11 |
| 2 | `_FS_STREAM` 패키지 한정 이름 | Task 6 `config_sources` 정규식 |
| 3 | `_bl` 단언의 generation 기본값 | Task 9 selftest `r.get("generation", "supported")` |
| 4 | `_pcr` 기대값 | Task 9 selftest — springboot-scheduled 사본은 quartz_job·scheduled_method, springboot-batch 사본(`_with_init_loop`)은 batch_job·runner |
| 5 | `detect_runtime`의 `build_system` 미정 | Task 10 `detect_runtime` 첫 줄 `if self.build_system == "unknown": self.load()` |
| 6 | `wm-count` 기대값 | Task 12 selftest `["/t/PROBE-n1-1/"]` |
| 7 | 프로브 정리 범위 | Task 12 Step 4(분기를 `install_signal_cleanup` 앞으로), `main_from_cli` 자체 SIGINT·SIGTERM 핸들러, selftest(분기 순서·`leak_check` 미사용), Global Constraints "정리 범위", Task 11 주석, spec 정오표 E-6 |
| 8 | 기존 REQ-115b와 `inspect` | Task 13 Step 1(기존 단언 갱신)·Step 6 문구 |
| 9 | overlay 규칙 중복 | Task 6 `config_sources.overlay_content`·`overlay_files` + selftest, Task 11 `overlay_files_for`·Task 12 `_overlay_files`는 감싸기만 |
| 10 | 실패할 수 없는 단언 | Task 1 `case_f1` 두 줄 삭제 |
| 11 | teardown 라벨 | Task 1 `teardown_all`에 정리 레지스트리 0건 검사, 라벨 "probe registry" |
| 12 | Task 11 selftest 위치 | `forms_precheck` 블록을 Java 블록 밖 모듈 수준으로 |
| 13 | Task 11 회귀 범위 | Step 6에 listener·dbjob 4개 스위트 |
| 14 | 프로브의 compose 디렉터리 | Task 12 `run_probe(..., cdir)`·`_probe_one`·`_default_rebuild` |
| 15 | 범위 상수·문구 단일화 | `forms.SUPPORTED_DIALECTS`·`scope_reasons`(Task 6), `runtime_adapters.base.RUNTIME_JSON`·`PROBE_JSON`(Task 7), Task 8·10·11·12는 import |
| 16 | profile 근거 문구 | Task 11 `forms_precheck`·`shared_sut` 주석, spec 정오표 E-9(코드 불변) |
| 17 | 참조 정정 | Review Focus 2, Self-Review §4(여섯 항목) |
| 18 | Task 17 메서드 이름 변경 규칙 | Task 17 Step 4 |
| 19 | scan-test-assets의 F2 | Task 14 Step 5 `batch_class` + selftest `REQ-551a`, spec 정오표 E-12 |
| 20 | runtime 섹션 적용 범위 | Task 10 `analyze()` — 배치가 있는 비 Boot 앱만, spec 정오표 E-12 |
| 21 | E2E-F2b 검증 강화 | Task 1 `case_f2` F2b — compose 레시피도 쓰고 `entrypoint` 단언 |
