# MyBatis 패턴별 분석 가이드

이 문서는 순수 MyBatis 프로젝트에서 Mapper → SQL → 테이블/컬럼 추적 시
참조하는 상세 패턴별 분석 방법을 정의합니다.

## 목차

1. [Mapper 인터페이스 + 어노테이션 SQL](#1-mapper-인터페이스--어노테이션-sql)
2. [XML Mapper 기본 구조](#2-xml-mapper-기본-구조)
3. [resultMap 분석](#3-resultmap-분석)
4. [동적 SQL 태그](#4-동적-sql-태그)
5. [association / collection → FK 관계 추론](#5-association--collection--fk-관계-추론)
6. [sql / include 재사용 조각](#6-sql--include-재사용-조각)
7. [TypeHandler 매핑](#7-typehandler-매핑)
8. [다중 DataSource 패턴](#8-다중-datasource-패턴)

---

## 1. Mapper 인터페이스 + 어노테이션 SQL

```java
@Mapper
public interface OrderMapper {

    @Select("SELECT * FROM orders WHERE id = #{id}")
    Order findById(@Param("id") Long id);

    @Insert("INSERT INTO orders (user_id, status, created_at) VALUES (#{userId}, #{status}, NOW())")
    @Options(useGeneratedKeys = true, keyProperty = "id")
    int insert(Order order);

    @Update("UPDATE orders SET status = #{status}, updated_at = NOW() WHERE id = #{id}")
    int updateStatus(@Param("id") Long id, @Param("status") String status);

    @Delete("DELETE FROM orders WHERE id = #{id}")
    int deleteById(@Param("id") Long id);
}
```

### 분석 방법

1. `@Mapper` 어노테이션이 있는 인터페이스 탐색
2. 각 메서드의 `@Select`/`@Insert`/`@Update`/`@Delete` 어노테이션에서 SQL 추출
3. SQL에서 테이블명, 컬럼명, 파라미터(`#{param}`) 추출
4. `@Options(useGeneratedKeys = true)` → AUTO_INCREMENT PK 감지
5. `@Param` 어노테이션 → 파라미터 매핑 확인

---

## 2. XML Mapper 기본 구조

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN"
    "http://mybatis.org/dtd/mybatis-3-mapper.dtd">

<mapper namespace="com.example.order.mapper.OrderMapper">

    <select id="findById" resultMap="orderResultMap">
        SELECT * FROM orders WHERE id = #{id}
    </select>

    <insert id="insert" useGeneratedKeys="true" keyProperty="id">
        INSERT INTO orders (user_id, status, created_at)
        VALUES (#{userId}, #{status}, NOW())
    </insert>

    <update id="updateStatus">
        UPDATE orders SET status = #{status}, updated_at = NOW()
        WHERE id = #{id}
    </update>

    <delete id="deleteById">
        DELETE FROM orders WHERE id = #{id}
    </delete>

</mapper>
```

### 분석 방법

1. `namespace` → 대응하는 Mapper 인터페이스 식별
2. 각 `<select>`/`<insert>`/`<update>`/`<delete>` 태그의 SQL 파싱
3. `id` 속성 → Mapper 인터페이스의 메서드명과 매칭
4. `resultMap` / `resultType` → 반환 타입 및 컬럼 매핑
5. `useGeneratedKeys="true"` → AUTO_INCREMENT PK 감지
6. `parameterType` → 입력 파라미터 타입

### XML Mapper 파일 탐색 전략

```
1. namespace에서 패키지 경로 추출 → 같은 패키지의 인터페이스 파일
2. resources/mapper/ 디렉토리 스캔
3. resources/mybatis/mapper/ 디렉토리 스캔
4. mybatis-config.xml의 <mappers> 설정 확인
5. application.yml의 mybatis.mapper-locations 설정 확인
```

---

## 3. resultMap 분석

```xml
<resultMap id="orderResultMap" type="com.example.order.domain.Order">
    <id column="id" property="id" jdbcType="BIGINT"/>
    <result column="user_id" property="userId" jdbcType="BIGINT"/>
    <result column="status" property="status" jdbcType="VARCHAR"/>
    <result column="total_amount" property="totalAmount" jdbcType="DECIMAL"/>
    <result column="created_at" property="createdAt" jdbcType="TIMESTAMP"/>
    <result column="updated_at" property="updatedAt" jdbcType="TIMESTAMP"/>

    <association property="user" javaType="com.example.user.domain.User"
                 column="user_id" select="com.example.user.mapper.UserMapper.findById"/>

    <collection property="items" ofType="com.example.order.domain.OrderItem"
                column="id" select="com.example.order.mapper.OrderItemMapper.findByOrderId"/>
</resultMap>
```

### 분석 방법

| 태그 | 추출 정보 | EntityInfo 매핑 |
|------|----------|----------------|
| `<id>` | PK 컬럼, DB 타입 | `ColumnMapping(is_pk=True)` |
| `<result>` | 일반 컬럼, DB 타입 | `ColumnMapping` |
| `column` 속성 | 물리 DB 컬럼명 | `db_column` |
| `property` 속성 | Java 필드명 | `java_field` |
| `jdbcType` 속성 | DB 타입 | `db_type` |
| `javaType` 속성 | Java 타입 | `java_type` |
| `typeHandler` 속성 | 커스텀 변환기 | `converter` |

### resultType 사용 시

```xml
<select id="findAll" resultType="com.example.order.domain.Order">
    SELECT id, user_id AS userId, status, total_amount AS totalAmount
    FROM orders
</select>
```

- `resultType` 사용 시 컬럼명 = Java 필드명 (또는 AS 별칭)
- 명시적 매핑이 없으므로 SQL의 SELECT 절에서 컬럼 목록 추출
- AS 별칭 → Java 필드명, 원본 컬럼명 → DB 컬럼명

---

## 4. 동적 SQL 태그

### 4.1 `<if>`

```xml
<select id="findByCondition" resultMap="orderResultMap">
    SELECT * FROM orders
    <where>
        <if test="status != null">AND status = #{status}</if>
        <if test="userId != null">AND user_id = #{userId}</if>
        <if test="startDate != null">AND created_at >= #{startDate}</if>
    </where>
</select>
```

분석: 각 `<if>` 내부의 SQL 조각에서 컬럼/조건 추출. 모든 분기를 나열.

### 4.2 `<choose>` / `<when>` / `<otherwise>`

```xml
<select id="findOrders" resultMap="orderResultMap">
    SELECT * FROM orders
    <where>
        <choose>
            <when test="searchType == 'STATUS'">status = #{keyword}</when>
            <when test="searchType == 'USER'">user_id = #{keyword}</when>
            <otherwise>1 = 1</otherwise>
        </choose>
    </where>
</select>
```

분석: 각 `<when>` 분기별 SQL 조각 수집. 테스트 데이터는 모든 분기를 커버.

### 4.3 `<foreach>`

```xml
<select id="findByIds" resultMap="orderResultMap">
    SELECT * FROM orders WHERE id IN
    <foreach collection="ids" item="id" open="(" separator="," close=")">
        #{id}
    </foreach>
</select>
```

분석: `collection` → 입력 파라미터 타입(List), `item` → 개별 요소.

### 4.4 `<where>` / `<set>` / `<trim>`

```xml
<update id="updateSelective">
    UPDATE orders
    <set>
        <if test="status != null">status = #{status},</if>
        <if test="totalAmount != null">total_amount = #{totalAmount},</if>
        updated_at = NOW(),
    </set>
    WHERE id = #{id}
</update>
```

분석: `<set>` 내부의 모든 컬럼이 UPDATE 대상 후보.

### 4.5 `<bind>`

```xml
<select id="searchByName" resultMap="orderResultMap">
    <bind name="pattern" value="'%' + keyword + '%'"/>
    SELECT * FROM orders WHERE name LIKE #{pattern}
</select>
```

분석: `<bind>` → 파라미터 변환. LIKE 패턴 등 특수 조건 식별.

---

## 5. association / collection → FK 관계 추론

### association (N:1 또는 1:1)

```xml
<association property="user" javaType="User" column="user_id"
             select="UserMapper.findById"/>
```

| 속성 | 의미 | FK 추론 |
|------|------|--------|
| `column="user_id"` | 현재 테이블의 FK 컬럼 | orders.user_id → users.id |
| `javaType="User"` | 참조 대상 엔티티 | users 테이블 |
| `select="..."` | 참조 조회 쿼리 | 대상 Mapper의 SELECT 문 |

→ `RelationMapping(relation_type='FK', target_entity='User', join_column='user_id')`

### collection (1:N)

```xml
<collection property="items" ofType="OrderItem" column="id"
            select="OrderItemMapper.findByOrderId"/>
```

| 속성 | 의미 | FK 추론 |
|------|------|--------|
| `column="id"` | 현재 테이블의 PK | orders.id |
| `ofType="OrderItem"` | 자식 엔티티 | order_items 테이블 |
| `select="..."` | 자식 조회 쿼리 | order_items.order_id = orders.id |

→ `RelationMapping(relation_type='OneToMany', target_entity='OrderItem', mapped_by='items')`

### JOIN 기반 FK 추론

```xml
<select id="findWithItems">
    SELECT o.*, oi.*
    FROM orders o
    INNER JOIN order_items oi ON o.id = oi.order_id
</select>
```

→ `ON o.id = oi.order_id` 에서:
- `order_id` (_id 접미사) → FK 컬럼
- `order_items.order_id → orders.id` FK 관계 추론

### 컬럼명 패턴 기반 FK 추론 (보조)

```
*_id 패턴:
  user_id → users 테이블 참조 추정
  order_id → orders 테이블 참조 추정
  product_id → products 테이블 참조 추정

주의: 패턴 기반 추론은 정확하지 않을 수 있으므로 수동 확인 필요 항목으로 표시
```

---

## 6. sql / include 재사용 조각

```xml
<sql id="orderColumns">
    id, user_id, status, total_amount, created_at, updated_at
</sql>

<sql id="orderCondition">
    <where>
        <if test="status != null">AND status = #{status}</if>
        <if test="userId != null">AND user_id = #{userId}</if>
    </where>
</sql>

<select id="findByCondition" resultMap="orderResultMap">
    SELECT <include refid="orderColumns"/>
    FROM orders
    <include refid="orderCondition"/>
</select>
```

### 분석 방법

1. 모든 `<sql>` 태그를 먼저 수집 (id → SQL 조각 맵)
2. `<include refid="xxx"/>` 를 만나면 해당 SQL 조각으로 치환
3. 치환 후 완성된 SQL을 분석

---

## 7. TypeHandler 매핑

```xml
<result column="metadata" property="metadata"
        typeHandler="com.example.common.handler.JsonTypeHandler"/>
```

또는 mybatis-config.xml:

```xml
<typeHandlers>
    <typeHandler handler="com.example.common.handler.JsonTypeHandler"
                 javaType="java.util.Map" jdbcType="VARCHAR"/>
</typeHandlers>
```

### 분석 방법

- TypeHandler가 있는 컬럼 → DB에는 변환된 형태로 저장
- JSON TypeHandler → INSERT 시 JSON 문자열로 값 준비
- Enum TypeHandler → Enum 값의 DB 저장 형태 확인
- 셋업 SQL에서 해당 컬럼의 값 형식을 TypeHandler에 맞게 조정

---

## 8. 다중 DataSource 패턴

```java
@Configuration
public class DataSourceConfig {
    @Bean("primarySqlSessionFactory")
    public SqlSessionFactory primarySqlSessionFactory(@Qualifier("primaryDataSource") DataSource ds) { ... }

    @Bean("secondarySqlSessionFactory")
    public SqlSessionFactory secondarySqlSessionFactory(@Qualifier("secondaryDataSource") DataSource ds) { ... }
}
```

```java
@Mapper
@MapperScan(sqlSessionFactoryRef = "primarySqlSessionFactory")
public interface OrderMapper { ... }
```

### 분석 방법

1. `@MapperScan` 의 `sqlSessionFactoryRef` → 어떤 DataSource 사용하는지 식별
2. 각 DataSource별로 셋업/티어다운 SQL을 분리 출력
3. 출력 시 실행 대상 DB를 명시

```sql
-- [primary DB: order_service]
INSERT INTO orders (...) VALUES (...);

-- [secondary DB: analytics]
INSERT INTO order_analytics (...) VALUES (...);
```
