# Dev Stack: dbjob-app
> Generated: 2026-10-19T23:50:17Z

## Project Info
- Build System: maven
- Java Version: 17

## Framework
- Core: spring-boot
- Boot Version: 3.5.16
- Cloud Version: unknown
- WebFlux: False

## Database
- ORM: [{"name": "mybatis"}]
- RDBMS: mysql-connector-j v8.3.0 (driver: com.mysql.cj.jdbc.Driver, source: default)

## Communication
- Sync: []
- Async: []

## Security
- Framework: None
- Auth Type: unknown

## Test Environment Compatibility
- JUnit: 5.10.2
- RestAssured: 5.4.0
- WireMock: wiremock-standalone 3.5.4
- Surefire: 3.2.5

## Test Environment
- Server Type: spring-boot
- Start Command: mvn spring-boot:run
- Server URL: http://localhost:8080
- Context Path: N/A
- Docker Compose: docker/docker-compose.yml
- Docker Services: db, wiremock, dbjob, dbjob-isolated
- DB URL: jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC
- DB Username: dbjob_user
- DB Password: dbjob_pass
- DB Driver Class: N/A
- WireMock Ports: N/A
