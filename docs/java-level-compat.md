# Java 언어 수준 호환 안내

생성하는 테스트 코드(1차 HTTP 테스트, 배치·스케줄·리스너·DB 잡 테스트)와 함께 복사하는 지원 클래스는 **대상 모듈의 Java 수준으로 컴파일**돼야 합니다. 이 문서는 테스트를 쓰기 전에 수준을 확인하는 방법, Java 8·11 대상에서 쓰면 안 되는 문법과 그 대체, 지원 클래스 복사, 테스트 파일 위치, 테스트 의존 선언을 한곳에 모은 공용 안내입니다. `generate-tests`·`generate-batch-tests`·`generate-scheduled-tests`·`generate-listener-tests`·`generate-dbjob-tests` SKILL.md가 이 문서를 가리킵니다.

## 1. 대상 수준 확인

테스트를 쓰기 전에 `prepare-test-env` 산출물에서 대상 Java 수준을 먼저 읽습니다.

| 어디서 | 필드 | 뜻 |
|---|---|---|
| `.bbtg/artifacts/test-env/runtime.json` | `java_release` (정수: 8, 11, 17, 21) | 이번 실행 대상 모듈(`module`)의 Java 수준 |
| 같은 파일 | `modules[*].java_release` | 멀티 모듈 프로젝트에서 모듈별 수준. 테스트를 둘 모듈의 값을 씁니다 |
| 같은 파일 | `runtime_image` | SUT 컨테이너 이미지(예: `eclipse-temurin:8-jre`). Dockerfile `FROM`에 그대로 씁니다 |
| `prepare-test-env` JSON(Boot 프로젝트) | `project.java_release`, `project.runtime_image` | Boot 출력의 같은 값(기존 `project.java_version` 문자열도 그대로 있습니다) |

- `java_release`를 정하지 못한 모듈은 `java_level_unknown:` 사유로 생성이 막힙니다. 값을 추측해서 진행하지 않습니다.
- 수준이 **16 이하**이면 아래 2절의 금지 문법을 쓰지 않습니다. 생성 테스트 예시(SKILL.md)는 이미 Java 8 문법(`J8.listOf`·`J8.mapOf`)으로 쓰여 있어 그대로 따라 쓰면 됩니다.
- Dockerfile은 `FROM <runtime_image>`이고, jar 경로는 `<module>/target/*.jar`(Maven) 또는 `<module>/build/libs/*.jar`(Gradle)입니다. 단일 모듈(`module == "."`)이면 접두가 없어 `target/*.jar`입니다.

## 2. 대응표

### 2.1 문법·API 대체

| 쓰면 안 되는 것 | 최소 Java | Java 8 대체 |
|---|---|---|
| `List.of(…)`, `Set.of(…)`, `Map.of(…)`, `Map.entry(…)` | 9 | `J8.listOf(…)`, `J8.setOf(…)`, `J8.mapOf(k1, v1, k2, v2, …)` (또는 `Collections.unmodifiableList(Arrays.asList(…))`) |
| `InputStream.readAllBytes()`, `InputStream.transferTo(…)` | 9 | `J8.readAllBytes(in)`, `J8.transferTo(in, out)` |
| `var` (지역 변수 타입 추론) | 10 | 명시적 타입 선언 |
| `Optional.orElseThrow()` (인자 없음) | 10 | `get()` (또는 `orElseThrow(IllegalStateException::new)`) |
| `List.copyOf`, `Set.copyOf`, `Map.copyOf` | 10 | `J8.copyOf(c)` (또는 `Collections.unmodifiableList(new ArrayList<>(…))`) |
| `String.isBlank()`, `strip()`, `stripLeading()`, `stripTrailing()`, `repeat(n)`, `lines()` | 11 | `J8.isBlank(s)`, `J8.strip(s)`, `J8.stripLeading(s)`, `J8.stripTrailing(s)`, `J8.repeat(s, n)`, `J8.lines(s)` |
| `Files.readString`, `Files.writeString`, `Path.of` | 11 | `J8.readString(p)`, `J8.writeString(p, s)`, `Paths.get` |
| `Optional.isEmpty()` | 11 | `!isPresent()` |
| `java.net.http.HttpClient` | 11 | `J8Http`(`HttpURLConnection` 기반: GET·POST·DELETE, 타임아웃, 상태·본문). 1차 HTTP 테스트는 RestAssured만 씁니다(템플릿 기본값) |
| `switch` 화살표(`case X ->`)·switch 식 | 14 | 전통 `switch`(`case X:` + `break`) 또는 if-else |
| 텍스트 블록 `"""…"""` | 15 | 문자열 연결 |
| `record` | 16 | `final class` + `final` 필드 + 생성자 + 접근자(이름 유지: `x()`) |
| `instanceof` 패턴(`o instanceof Foo f`) | 16 | `instanceof` 검사 뒤 캐스트 |
| `Stream.toList()` | 16 | `collect(Collectors.toList())` |

`J8`·`J8Http`가 없는 곳(예: 1차 HTTP 테스트에서 지원 클래스를 복사하지 않는 경우)에서 `InputStream`을 읽을 때는 아래 헬퍼를 씁니다.

```java
private static String readAll(InputStream is) throws IOException {
    ByteArrayOutputStream out = new ByteArrayOutputStream();
    byte[] buf = new byte[8192];
    int n;
    while ((n = is.read(buf)) != -1) {
        out.write(buf, 0, n);
    }
    return new String(out.toByteArray(), StandardCharsets.UTF_8);
}

// Map.of("ID", id) 대신
Map<String, String> params = new HashMap<>();
params.put("ID", id);
```

### 2.2 `check-test-code` 금지 토큰

`check-test-code`는 대상 모듈 `java_release`를 입력으로 받아, 수준보다 높은 문법 토큰(주석·문자열 안은 제외)을 ERROR로 보고합니다. 모든 생성 테스트 유형(1차 HTTP 포함)에 같은 표를 씁니다.

| `java_release` < | 금지 토큰 |
|---|---|
| 9 | `List.of(`, `Set.of(`, `Map.of(`, `Map.entry(`, `.readAllBytes()`(InputStream), `.transferTo(`(수신자 변수가 `MultipartFile`·`Path`·`File` 류로 선언되면 제외), `Duration.toSeconds()`(무인자 `.toSeconds()`), `Matcher.appendReplacement`·`appendTail`(인자가 같은 파일에서 `StringBuilder`로 선언된 변수 또는 `new StringBuilder`), `.getPackageName()`, 이미 있는 변수에 대한 `try (resource)`, 익명 클래스 다이아몬드 `new X<>(…) {` |
| 10 | `var `(지역 변수 선언 문맥), `orElseThrow()`, `List.copyOf(`, `Set.copyOf(`, `Map.copyOf(`, `Charset`을 받는 `new PrintStream(…, StandardCharsets.X)`·`URLDecoder.decode(…, Charset)`·`URLEncoder.encode(…, Charset)` |
| 11 | `java.net.http.`, `.isBlank()`, `.strip()`, `.stripLeading()`, `.stripTrailing()`, `.repeat(`, `.lines()`(수신자가 문자열 리터럴 또는 `String`·`CharSequence` 변수일 때만 — `BufferedReader.lines()`는 Java 8 API), `Files.readString`, `Files.writeString`, `Path.of(`, `Optional.isEmpty` |
| 14 | `case … ->`(switch 화살표) |
| 15 | `"""` |
| 16 | `record `, `instanceof <Type> <ident>`, `.toList()` |

`J8.repeat(`·`J8Http.…`·`StringUtils.repeat(`·`Strings.repeat(`처럼 정적 헬퍼 호출과 `Collectors.toList()`(점 앞 공백·줄바꿈 허용)는 금지 토큰이 아닙니다. 근사 검사 두 가지: `PrintStream`·`URLDecoder`·`URLEncoder`의 `Charset` 오버로드는 마지막 인자가 `StandardCharsets.X` 또는 `Charset.forName(…)`일 때만 잡고(변수는 타입을 몰라 못 잡음), `appendReplacement`는 같은 파일의 `StringBuilder` 변수로 판정합니다. 같은 이유로 `Optional.isEmpty`·`.lines()`·`.transferTo(`의 변수 타입 판정은 메서드 범위 없이 **파일 전체의 선언 이름**을 쓰는 근사입니다(수신자 타입을 모르면 잡지 않는 쪽 — 거짓 음성은 `javac --release`가 막습니다). `Charset` 오버로드는 한 호출의 인자 목록 안에서만 봅니다. Dockerfile `FROM ${VAR}`는 앞선 `ARG VAR=기본값`으로 치환하고, 풀 수 없으면 ERROR가 아니라 경고이며, `--dockerfile`만 주고 `runtime_image`가 없으면 비교를 건너뛴다는 경고를 냅니다. 명령줄에서는 `--java-release N`(또는 `--runtime-json`)·`--dockerfile`로 이 검사를 켭니다.

토큰 검사는 조기 진단입니다. 최종 판정은 실제 컴파일입니다. Maven·Gradle은 SUT 빌드가 대상 수준으로, Ant·Eclipse는 실행기가 `javac --release <java_release>`로 컴파일하며, 실패는 `build_failed:`로 보고됩니다. 이 밖에 Dockerfile `FROM`이 `runtime_image`와 다르거나 테스트 파일이 `test_source_root` 밖에 있어도 ERROR입니다.

## 3. 지원 클래스 복사(`J8`·`J8Http` 포함)

- 지원 클래스(`BatchLauncher`, `TestSchema`, `ScheduledLauncher`, `ListenerEnv` 등)는 Java 8 소스이고, JDK 9+ API는 같은 패키지의 헬퍼 `J8`·`J8Http`로 부릅니다. 그래서 **`skills/common_lib/java_templates/J8.java`·`J8Http.java`를 지원 클래스와 항상 함께** 테스트 클래스와 같은 패키지로 복사합니다. 두 클래스는 package-private이라 다른 패키지의 같은 이름과 충돌하지 않습니다.
- 복사할 때는 1행 `package ${PACKAGE};`만 실제 패키지로 바꿉니다. 2행 `// bbtg-support-version: 4d` 표식은 지우지 않습니다. 실행기는 이 표식으로 옛 사본(stale)을 찾아 exit 3으로 멈추고 다시 복사하라고 안내합니다.
- 어떤 템플릿을 복사하는지는 각 생성 SKILL.md의 복사 표를 따릅니다.
- `run-scheduled-job --build-agent`가 만드는 Java agent(`bbtg-agent*.jar`)는 테스트 소스에 복사하지 않습니다. agent는 `javac --release 8`로 빌드돼 Java 8~21 SUT JVM 어디에나 붙습니다(빌드 도구는 JDK 17 이상).

## 4. 테스트 파일 위치

| 빌드 | 테스트 소스 루트(`runtime.json.modules[*].test_source_root`) |
|---|---|
| Maven·Gradle | `<module>/src/test/java` (리소스는 `<module>/src/test/resources`) |
| Ant·Eclipse | `bbtg-test/java` (리소스는 `bbtg-test/resources`) |

- 값을 직접 정하지 말고 `runtime.json`의 `test_source_root`를 씁니다. 멀티 모듈이면 대상 모듈(`module`) 항목의 값입니다.
- Ant·Eclipse 프로젝트에는 표준 테스트 디렉터리가 없으므로, bbtg는 사용자 소스 트리와 겹치지 않는 `bbtg-test/` 아래에 테스트를 둡니다. 사용자 `build.xml`·`.classpath`는 고치지 않습니다.

## 5. 테스트 의존 선언

| 빌드 | 할 일 |
|---|---|
| Maven·Gradle | 지금처럼 사용자가 빌드 파일(`pom.xml`·`build.gradle`)에 테스트 의존(JUnit 5, WireMock, DB 드라이버)을 선언하도록 안내합니다. bbtg는 SUT 빌드 파일을 고치지 않습니다. 버전 선택은 `inspect-stack` 안내를 따릅니다(Java 8·11 대상은 `wiremock-jre8-standalone 2.35.2`, 17 이상은 `wiremock-standalone 3.5.4`). |
| Ant·Eclipse | 선언하지 않습니다. 실행기가 대상 `java_release`와 DB 종류에 맞는 테스트 라이브러리(`common_lib/test_compat.py`의 행)를 호스트 `mvn`으로 `~/.cache/bbtg/test-lib/`에 받아 컴파일·실행합니다. 호스트에 `mvn`이 없으면 `--test-lib-dir <dir>`로 미리 준비한 jar 디렉터리를 지정합니다(없으면 `build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)`). |
