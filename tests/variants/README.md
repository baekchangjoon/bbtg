# tests/variants — 빌드·런타임 변형 fixture (10종)

forms-4d 하네스(Task 2·23)가 스크래치 사본으로 복사해 빌드·실행하는 fixture 모음이다. 저장소에는 소스·빌드 파일·`variant.json`·`lib.txt`만 두고, jar(`lib/*.jar`)와 빌드 산출물(`target/`·`build/`·`bin/`·`.bbtg/`)은 두지 않는다(`.gitignore` 참고).

각 fixture 의 `variant.json` 은 R-5 스키마를 따른다. 모듈별 기대값은 `expect.modules` 아래에 둔다.
`base` 가 있는 fixture(`gradle-*`, `multimodule-gradle`)는 하네스가 `base` 의 `src/`(또는 소스 트리)를 복사하고 `drop` 파일을 뺀 뒤 이 디렉터리의 파일로 덮어 스크래치를 만든다.

## 기대 판정

| fixture | 빌드 | Java | runtime / adapter | forms | DB | 비고 |
|---|---|---|---|---|---|---|
| springboot2-batch | Maven | 8 | boot / boot2 | F1, F1r | settledb | `tests/springboot-batch` 의 Boot 2.7.18 이식. `java.version=1.8` 만 선언(`maven.compiler.release` 없음) — `1.8` 을 8 로 정규화하는지 검증. 실행 접두 `--spring.batch.job.names=` |
| springboot2-scheduled | Maven | 8 | boot / boot2 | F6b, F6c, F4 | settledb | `tests/springboot-scheduled` 의 Boot 2.7.18 이식(`maven.compiler.release 8`, ShedLock 4.x, `spring-boot-starter-quartz`) |
| spring5-batch-plain | Maven | 11 | spring / spring5 | F2 | plaindb | `tests/spring-batch-plain` 의 Spring 5.3.39 + Batch 4.3.10 이식, `javax.annotation.PostConstruct` |
| spring5-quartz-plain | Maven | 11 | spring / spring5 | F3 | sqdb | `tests/spring-quartz-plain` 의 Spring 5.3.39 + Quartz 2.3.2 이식 |
| gradle-batch-plain | Gradle | 17 | spring / spring6 | F2 | plaindb | base `tests/spring-batch-plain`, `pom.xml` 제외. 의존 jar 는 `build/bbtg-lib` 로 복사 |
| gradle-java-executor | Gradle | 21 | plain / plain_java17 | F8 | app | base `tests/java-executor`, 빌드·도구 JDK 모두 J21 |
| multimodule | Maven 집계 | 11 | batch-app: spring / spring6, cron-app: plain / plain_java17 | F2, F9 | mmdb | Java 수준은 부모 pom 만 선언(상속 검증). `batch-app` 은 `src/java`·`src/res` 소스 루트 |
| multimodule-gradle | Gradle | 11 | 위와 같음 | F2, F9 | mmdb | `multimodule` 소스 공유, `settings.gradle` + 모듈별 `build.gradle` |
| legacy-ant | Ant | 8 | plain / plain_java17 | F8(Timer), F9(cron4j) | legacydb | `lib.txt`(g:a:v)로 `lib/` 를 채운다. 빌드 JDK 8, 도구 JDK 17. 테스트 전용 jar(junit·hamcrest) 제외 검증용 항목 포함 |
| legacy-eclipse | Eclipse | 8 | spring / spring5 | F2(XML Job `exportJob`), F9(one_shot) | eclipsedb | `.classpath` 의 `lib` 항목 순서 = `lib.txt` 순서(15줄). `Messages.java` 는 MS949 인코딩 |

## 기대 entry (multimodule 계열)

- `batch-app`: `settleJob`
- `cron-app`: `com.example.mm.cron.Cron4jMain#execute@0`
- 후보 모듈은 `batch-app`·`cron-app`(main 또는 F2 XML Job 보유). `common`·집계 루트는 후보가 아니다.
