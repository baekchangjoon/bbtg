# Spring/JPA 패턴별 분석 가이드

이 문서는 Phase 3에서 Repository → Entity/Query 추적 시 참조하는
상세 패턴별 분석 방법을 정의합니다.

## 목차

1. [JpaRepository 기본 메서드](#1-jparepository-기본-메서드)
2. [메서드 이름 기반 쿼리](#2-메서드-이름-기반-쿼리)
3. [JPQL @Query](#3-jpql-query)
4. [Native SQL @Query](#4-native-sql-query)
5. [Specification / Criteria API](#5-specification--criteria-api)
6. [QueryDSL](#6-querydsl)
7. [EntityManager 직접 사용](#7-entitymanager-직접-사용)
8. [MyBatis Mapper](#8-mybatis-mapper)
9. [연관관계 매핑](#9-연관관계-매핑)
10. [특수 어노테이션](#10-특수-어노테이션)
11. [Auditing 필드](#11-auditing-필드)

---

## 1. JpaRepository 기본 메서드

### 읽기 연산

| 메서드 | SQL 매핑 | 셋업 필요 데이터 |
|--------|----------|-----------------|
| `findById(id)` | `SELECT * FROM table WHERE id = ?` | 해당 id의 레코드 |
| `findAll()` | `SELECT * FROM table` | 테이블에 최소 1건 |
| `findAllById(ids)` | `SELECT * FROM table WHERE id IN (?)` | 해당 id들의 레코드 |
| `existsById(id)` | `SELECT COUNT(*) FROM table WHERE id = ?` | 존재 확인 대상 레코드 |
| `count()` | `SELECT COUNT(*) FROM table` | (기존 데이터 사용) |

### 쓰기 연산

| 메서드 | SQL 매핑 | 셋업/변경 |
|--------|----------|----------|
| `save(entity)` | 신규: `INSERT` / 기존: `UPDATE` | PK 존재 여부로 분기 |
| `saveAll(entities)` | 복수 `INSERT/UPDATE` | 각 엔티티의 PK 확인 |
| `deleteById(id)` | `DELETE FROM table WHERE id = ?` | 삭제 대상 레코드 필요 |
| `delete(entity)` | `DELETE FROM table WHERE id = ?` | 삭제 대상 레코드 필요 |
| `deleteAll()` | `DELETE FROM table` | 전체 삭제 (복원 필수) |

### save() 동작 분기 판별

```java
// JPA의 save() 판별 로직:
// 1. @Id 필드가 null → INSERT (persist)
// 2. @Id 필드가 non-null → SELECT 후 존재하면 UPDATE(merge), 없으면 INSERT
// 3. @Version 필드가 있으면 version으로도 판별

// 분석 시 확인 사항:
// - @GeneratedValue 전략 (AUTO, IDENTITY, SEQUENCE, TABLE)
// - @Id 타입 (Long/Integer: null 체크, String/UUID: 별도 로직)
```

---

## 2. 메서드 이름 기반 쿼리

Spring Data JPA의 메서드 이름 파싱 규칙:

### 키워드 → SQL 매핑

| 키워드 | SQL | 예시 |
|--------|-----|------|
| `findBy` | `SELECT ... WHERE` | `findByName(name)` → `WHERE name = ?` |
| `And` | `AND` | `findByNameAndStatus` → `WHERE name = ? AND status = ?` |
| `Or` | `OR` | `findByNameOrEmail` → `WHERE name = ? OR email = ?` |
| `Between` | `BETWEEN` | `findByDateBetween` → `WHERE date BETWEEN ? AND ?` |
| `LessThan` | `<` | `findByAgeLessThan` → `WHERE age < ?` |
| `GreaterThan` | `>` | `findByAgeGreaterThan` → `WHERE age > ?` |
| `Like` | `LIKE` | `findByNameLike` → `WHERE name LIKE ?` |
| `Containing` | `LIKE %?%` | `findByNameContaining` → `WHERE name LIKE '%?%'` |
| `In` | `IN` | `findByStatusIn` → `WHERE status IN (?)` |
| `IsNull` | `IS NULL` | `findByDeletedAtIsNull` → `WHERE deleted_at IS NULL` |
| `IsNotNull` | `IS NOT NULL` | `findByEmailIsNotNull` |
| `OrderBy` | `ORDER BY` | `findByStatusOrderByCreatedAtDesc` |
| `Not` | `<>` | `findByStatusNot` → `WHERE status <> ?` |
| `True/False` | `= true/false` | `findByActiveTrue` → `WHERE active = true` |
| `IgnoreCase` | `UPPER(col) = UPPER(?)` | `findByNameIgnoreCase` |

### 반환 타입 → SQL 매핑

| 반환 타입 | SQL 영향 |
|-----------|----------|
| `Optional<Entity>` | `LIMIT 1` |
| `List<Entity>` | 결과 전체 반환 |
| `Page<Entity>` | `LIMIT ? OFFSET ?` + `COUNT(*)` |
| `Slice<Entity>` | `LIMIT ?+1` (다음 페이지 존재 여부 확인) |
| `Stream<Entity>` | 결과 전체 (스트리밍) |
| `long` (countBy...) | `SELECT COUNT(*) WHERE ...` |
| `boolean` (existsBy...) | `SELECT CASE WHEN COUNT(*) > 0 ...` |
| `void` (deleteBy...) | `DELETE FROM ... WHERE ...` |

### 복합 예시

```java
// 메서드:
List<Order> findByUserIdAndStatusInAndCreatedAtAfterOrderByCreatedAtDesc(
    Long userId, List<String> statuses, LocalDateTime after);

// 변환 결과:
// SELECT * FROM orders
// WHERE user_id = ?
//   AND status IN (?, ?, ...)
//   AND created_at > ?
// ORDER BY created_at DESC

// 셋업 필요 데이터:
// - orders 테이블에 지정된 user_id, status, created_at 조건을 만족하는 레코드
// - users 테이블에 해당 user_id의 레코드 (FK)
```

---

## 3. JPQL @Query

```java
@Query("SELECT o FROM Order o JOIN o.items i WHERE o.user.id = :userId AND i.product.category = :category")
List<Order> findUserOrdersByCategory(@Param("userId") Long userId, @Param("category") String category);
```

### JPQL 분석 단계

1. **엔티티 식별**: `FROM Order o` → Order 엔티티 → @Table 매핑 확인
2. **JOIN 분석**: `JOIN o.items i` → Order.items 필드 → @OneToMany/@ManyToMany 매핑
3. **조건 추출**: `WHERE o.user.id = :userId` → Order → User FK → users.id
4. **중첩 참조**: `i.product.category` → Item → Product → Product.category
5. **관련 테이블 목록 수집**: orders, order_items, users, products

### JPQL 특수 함수

| 함수 | 의미 | 셋업 영향 |
|------|------|----------|
| `SIZE(collection)` | 컬렉션 크기 | 관련 레코드 수 |
| `MEMBER OF` | 컬렉션 포함 여부 | 관련 레코드 존재 |
| `KEY/VALUE` | Map 접근 | @MapKeyColumn 확인 |
| `TYPE()` | 상속 타입 | @DiscriminatorColumn 값 |
| `TREAT()` | 타입 캐스팅 | 상속 구조 하위 테이블 |

---

## 4. Native SQL @Query

```java
@Query(value = "SELECT o.* FROM orders o " +
    "INNER JOIN order_items oi ON o.id = oi.order_id " +
    "WHERE o.status = ?1 AND oi.quantity > ?2", nativeQuery = true)
List<Order> findLargeOrders(String status, int minQuantity);
```

### Native SQL 분석

1. **테이블명 직접 추출**: SQL에서 FROM/JOIN 절의 테이블명
2. **컬럼명 직접 추출**: WHERE/ON 절의 컬럼명
3. **파라미터 매핑**: `?1`, `?2` 또는 `:paramName` → 메서드 파라미터 순서/이름
4. **서브쿼리 분석**: `(SELECT ... FROM ...)` 중첩 쿼리의 테이블도 포함

**주의**: Native SQL은 Entity 매핑을 우회하므로 @Column(name) 대신 실제 DB 컬럼명을 사용합니다.

---

## 5. Specification / Criteria API

```java
public class OrderSpecification {
    public static Specification<Order> hasStatus(String status) {
        return (root, query, cb) -> cb.equal(root.get("status"), status);
    }
    public static Specification<Order> createdAfter(LocalDateTime date) {
        return (root, query, cb) -> cb.greaterThan(root.get("createdAt"), date);
    }
}
```

### 분석 방법

1. **Specification 구현체 모두 탐색**: `implements Specification<Entity>` 또는 람다 반환
2. **root.get("fieldName")** → Entity의 해당 필드 → @Column 매핑
3. **root.join("associationField")** → 연관 테이블 JOIN
4. **cb.equal/greaterThan/like** → WHERE 조건 타입
5. **동적 조합**: `Specification.where(a).and(b).or(c)` → 실행 시점 조건 결정

**⚠️ 주의**: Specification은 동적 쿼리이므로 모든 가능한 조건 조합을 나열해야 합니다.
사용자에게 "어떤 조건 조합이 테스트 대상인지" 확인을 요청하세요.

---

## 6. QueryDSL

```java
QOrder order = QOrder.order;
QOrderItem item = QOrderItem.orderItem;

List<Order> result = queryFactory
    .selectFrom(order)
    .join(order.items, item)
    .where(order.status.eq("COMPLETED")
        .and(item.price.goe(1000)))
    .fetch();
```

### 분석 방법

1. **Q클래스 식별**: `QOrder` → `Order` 엔티티 → `orders` 테이블
2. **조인 분석**: `.join(order.items, item)` → Order → OrderItem 관계
3. **조건 추출**: `.where()` 내부 → 컬럼 + 연산자 + 값
4. **프로젝션**: `.select(Projections.constructor(...))` → 반환 컬럼 제한

---

## 7. EntityManager 직접 사용

```java
@PersistenceContext
private EntityManager em;

// JPQL
List<Order> orders = em.createQuery(
    "SELECT o FROM Order o WHERE o.status = :status", Order.class)
    .setParameter("status", "PENDING")
    .getResultList();

// Native SQL
em.createNativeQuery("UPDATE orders SET status = 'CANCELLED' WHERE expired_at < NOW()")
    .executeUpdate();
```

### 분석 방법

- `createQuery(jpql)` → JPQL 분석 (Section 3과 동일)
- `createNativeQuery(sql)` → Native SQL 분석 (Section 4와 동일)
- `find(Entity.class, id)` → `findById`와 동일
- `persist(entity)` → INSERT
- `merge(entity)` → SELECT + UPDATE (또는 INSERT)
- `remove(entity)` → DELETE
- `flush()` → 즉시 DB 반영 (트랜잭션 내)

---

## 8. MyBatis Mapper

프로젝트에 MyBatis가 혼용된 경우:

```java
@Mapper
public interface OrderMapper {
    @Select("SELECT * FROM orders WHERE user_id = #{userId}")
    List<Order> findByUserId(@Param("userId") Long userId);
}
```

또는 XML 매퍼:
```xml
<!-- resources/mapper/OrderMapper.xml -->
<select id="findByCondition" resultType="Order">
    SELECT * FROM orders
    <where>
        <if test="status != null">AND status = #{status}</if>
        <if test="userId != null">AND user_id = #{userId}</if>
    </where>
</select>
```

### 분석 방법

1. `@Mapper` 인터페이스 → 같은 이름의 XML 매퍼 파일 찾기
2. XML 내 `<select>`, `<insert>`, `<update>`, `<delete>` 태그의 SQL 직접 분석
3. `<if>`, `<choose>`, `<foreach>` 등 동적 SQL 요소의 모든 경로 추적
4. `resultMap` → 컬럼 ↔ 필드 매핑 확인

---

## 9. 연관관계 매핑

### FK 방향과 테이블 구조

| 어노테이션 | FK 위치 | 셋업 순서 |
|-----------|---------|----------|
| `@ManyToOne` | 현재 엔티티 테이블 | 참조 대상 먼저 INSERT |
| `@OneToMany(mappedBy)` | 상대 엔티티 테이블 | 현재 엔티티 먼저 INSERT |
| `@OneToOne` | `@JoinColumn` 있는 쪽 | 참조 대상 먼저 INSERT |
| `@ManyToMany` | 중간 테이블 | 양쪽 먼저 INSERT → 중간 테이블 INSERT |

### Cascade 영향

| Cascade 타입 | INSERT 영향 | DELETE 영향 |
|-------------|-------------|-------------|
| `PERSIST` | 부모 save() → 자식도 INSERT | - |
| `REMOVE` | - | 부모 delete() → 자식도 DELETE |
| `ALL` | 양쪽 모두 | 양쪽 모두 |
| `orphanRemoval=true` | - | 컬렉션에서 제거 → DELETE |

### 셋업 시 주의

```
부모-자식 관계에서:
1. 부모 INSERT → FK가 없는 쪽
2. 자식 INSERT → FK가 있는 쪽
3. 중간 테이블 INSERT → ManyToMany인 경우

복원 시:
1. 중간 테이블 DELETE (있으면)
2. 자식 DELETE
3. 부모 DELETE
```

---

## 10. 특수 어노테이션

### @Where (Hibernate)

```java
@Entity
@Where(clause = "deleted = false")
public class Order { ... }
```

→ JPA의 모든 조회에 `AND deleted = false` 조건이 자동 추가됩니다.
→ 셋업 데이터의 `deleted` 컬럼을 `false`로 설정해야 조회됩니다.

### @SQLDelete (Soft Delete)

```java
@SQLDelete(sql = "UPDATE orders SET deleted = true WHERE id = ?")
```

→ `delete()` 호출 시 실제 DELETE가 아닌 UPDATE가 실행됩니다.
→ 복원 시 `deleted` 컬럼을 `false`로 되돌려야 합니다.

### @Formula

```java
@Formula("(SELECT COUNT(*) FROM order_items WHERE order_id = id)")
private int itemCount;
```

→ 가상 컬럼, INSERT 대상이 아님
→ 의존하는 테이블(order_items)의 데이터가 필요

### @Convert

```java
@Convert(converter = JsonToMapConverter.class)
private Map<String, Object> metadata;
```

→ DB에는 JSON 문자열로 저장
→ INSERT 시 적절한 JSON 형식으로 값 준비 필요

---

## 11. Auditing 필드

```java
@CreatedDate
private LocalDateTime createdAt;

@LastModifiedDate
private LocalDateTime updatedAt;

@CreatedBy
private String createdBy;

@LastModifiedBy
private String updatedBy;
```

→ 직접 INSERT 시 이 필드들의 값을 수동 설정해야 함
→ NOT NULL 제약이 있을 수 있으므로 반드시 값을 포함
