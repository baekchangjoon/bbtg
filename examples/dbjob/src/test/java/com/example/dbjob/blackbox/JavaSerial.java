package com.example.dbjob.blackbox;
// bbtg-support-version: 4d

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.ObjectOutputStream;
import java.io.Serializable;
import java.io.UncheckedIOException;
import java.util.Collection;
import java.util.Map;

/** one-time 데이터 인코딩 java_builtin 용 직렬화 헬퍼(bbtg generate-dbjob-tests 템플릿, spec §2.1·§6.3).
 *  테스트 JVM 의 ObjectOutputStream 으로 JDK 타입만 직렬화한다 — SUT 고유 클래스는 테스트가 만들 수 없으므로(내부 클래스 import 금지, DB1)
 *  trigger.path = inject 경로를 쓴다. 컬렉션·맵은 원소까지 JDK 타입인지 확인한다. 내부 클래스 import 없음. */
final class JavaSerial {
    private JavaSerial() {}

    static byte[] of(Serializable value) {
        requireJdk(value);
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        try (ObjectOutputStream out = new ObjectOutputStream(buffer)) {
            out.writeObject(value);
        } catch (IOException e) {
            throw new UncheckedIOException("JavaSerial 직렬화 실패: " + value.getClass().getName(), e);
        }
        return buffer.toByteArray();
    }

    /** 클래스 이름이 java. 로 시작하지 않으면 IllegalArgumentException. null 원소는 허용(직렬화 가능). */
    private static void requireJdk(Object value) {
        if (value == null) return;
        String name = value.getClass().getName();
        if (!name.startsWith("java.")) {
            throw new IllegalArgumentException("JavaSerial 은 JDK 타입만: " + name + " — SUT 고유 데이터 클래스는 주입 경로(trigger.path=inject)로 생성");
        }
        if (value instanceof Collection<?>) {
            for (Object item : (Collection<?>) value) requireJdk(item);
        } else if (value instanceof Map<?, ?>) {
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {
                requireJdk(entry.getKey());
                requireJdk(entry.getValue());
            }
        }
    }
}
