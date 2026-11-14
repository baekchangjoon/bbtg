package io.bbtg.agent.impl;

import static net.bytebuddy.matcher.ElementMatchers.any;
import static net.bytebuddy.matcher.ElementMatchers.is;
import static net.bytebuddy.matcher.ElementMatchers.isBootstrapClassLoader;
import static net.bytebuddy.matcher.ElementMatchers.isDeclaredBy;
import static net.bytebuddy.matcher.ElementMatchers.isStatic;
import static net.bytebuddy.matcher.ElementMatchers.isSynthetic;
import static net.bytebuddy.matcher.ElementMatchers.nameStartsWith;
import static net.bytebuddy.matcher.ElementMatchers.named;
import static net.bytebuddy.matcher.ElementMatchers.none;
import static net.bytebuddy.matcher.ElementMatchers.takesArguments;

import io.bbtg.agent.boot.Hook;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.IllegalClassFormatException;
import java.lang.instrument.Instrumentation;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.security.ProtectionDomain;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Calendar;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicBoolean;
import net.bytebuddy.ByteBuddy;
import net.bytebuddy.agent.builder.AgentBuilder;
import net.bytebuddy.asm.AsmVisitorWrapper;
import net.bytebuddy.asm.MemberSubstitution;
import net.bytebuddy.description.method.MethodDescription;
import net.bytebuddy.description.type.TypeDescription;
import net.bytebuddy.dynamic.DynamicType;
import net.bytebuddy.jar.asm.Handle;
import net.bytebuddy.jar.asm.Label;
import net.bytebuddy.jar.asm.MethodVisitor;
import net.bytebuddy.jar.asm.Opcodes;
import net.bytebuddy.matcher.ElementMatcher;
import net.bytebuddy.utility.JavaModule;
import net.bytebuddy.utility.OpenedClassReader;

/**
 * 시계 이동 설치기(4c spec §7.1·§7.3·§5.5, 스파이크 Q1). 4b·cron 변환 빌더와 <b>별도의</b> {@code AgentBuilder}로 {@code clock.scope} 접두
 * 클래스(중첩·익명·람다 본문·합성 메서드 포함 — {@code ignore(none())})만 변환한다.
 * <ul>
 *   <li>{@code MemberSubstitution}: {@code System.currentTimeMillis()}, {@code Instant/LocalTime/LocalDate/LocalDateTime/ZonedDateTime/
 *       OffsetDateTime.now()}·{@code now(ZoneId)}, {@code Clock.systemDefaultZone()/systemUTC()/system(ZoneId)}, {@code Calendar.getInstance()}
 *       4 오버로드 → {@link Hook}.</li>
 *   <li>ASM: {@code new java.util.Date()}(무인자)와 {@code LambdaMetafactory} indy 의 메서드 참조 핸들({@code LocalTime::now}, {@code Date::new} 등)
 *       → {@link Hook}.</li>
 *   <li>사전 필터: {@code makeRaw()} 변환기를 감싼 {@link ClassFileTransformer}가 범위 밖 이름이거나 상수 풀 UTF8 에 {@link #TIME_CONSTANTS}가
 *       하나도 없으면 ByteBuddy 에 넘기지 않는다(무변환).</li>
 *   <li>OFFSET: {@code T}(= {@code clock.zone} 기준 {@code now + lead_ms} 이상에서 처음 오는 {@code target}) − {@code lead_ms} − {@code now}
 *       (Python {@code agent_plan.clock_offset_ms}와 같은 값 — Ruling T5-b, {@code lead_ms}는 이미 lead_eff).</li>
 * </ul>
 * 바뀌지 않는 것: {@code System.nanoTime}, {@code Thread.sleep}, JDK·라이브러리·범위 밖 클래스.
 */
final class ClockInstaller {
    static final String HOOK = "io/bbtg/agent/boot/Hook";
    /** 사전 필터 UTF8 상수(spec §7.1) — 하나라도 있어야 변환 대상이다. */
    static final List<String> TIME_CONSTANTS = Collections.unmodifiableList(Arrays.asList("java/time/", "currentTimeMillis", "java/util/Date", "java/util/Calendar"));
    /** selftest 전용: 켜면 변환·사전 필터 제외 클래스를 {@code BBTG_AGENT clock test …} 줄로 남긴다. JVM {@code -D}로만 켜진다. */
    static final String TRACE_PROPERTY = "bbtg.agent.test.clock-trace";
    /** selftest 전용: 이 이름의 범위 안 타입 변환을 일부러 실패시킨다(설치 중 → fail closed, 설치 뒤 → error=transform 신호 검증). */
    static final String FAIL_PROPERTY = "bbtg.agent.test.clock-fail";
    private static final byte[][] NEEDLES = needles();

    private ClockInstaller() {
    }

    /** OFFSET 계산 결과. targetIso = T 의 UTC Instant(초까지, {@code Instant.toString} 형식 {@code …T02:00:00Z}). */
    static final class Shift {
        final long offsetMs;
        final long fireRealMs;
        final String targetIso;

        Shift(long offsetMs, long fireRealMs, String targetIso) {
            this.offsetMs = offsetMs;
            this.fireRealMs = fireRealMs;
            this.targetIso = targetIso;
        }
    }

    /**
     * spec §7.3·Ruling T5-b: T = zone 기준 (now + lead) 이상에서 처음 도래하는 target(HH:mm 이면 HH:mm:00, 같은 순간이면 그 T → offset 0),
     * offset = T − lead − now, fireReal = now + lead. Python {@code clock_offset_ms}와 같은 규칙(DST 없는 존 기준 parity 표로 대조).
     */
    static Shift shift(String target, String zone, long leadMs, long nowMs) {
        ZoneId zoneId = ZoneId.of(zone);
        LocalTime at = LocalTime.parse(target);
        long base = nowMs + leadMs;
        LocalDate day = Instant.ofEpochMilli(base).atZone(zoneId).toLocalDate();
        for (int shift = 0; shift < 3; shift++) {
            long t = day.plusDays(shift).atTime(at).atZone(zoneId).toInstant().toEpochMilli();
            if (t >= base) {
                return new Shift(t - leadMs - nowMs, base, Instant.ofEpochMilli(t).truncatedTo(ChronoUnit.SECONDS).toString());
            }
        }
        throw new IllegalStateException("no next occurrence of " + target + " in " + zone);   // 도달 불가(방어)
    }

    /**
     * OFFSET 을 정하고 변환기를 설치한다. 반환한 Shift 로 호출자가 {@code clock action=shift} 줄을 찍는다. 설치 중(이미 적재된 범위 안 클래스
     * 재변환) 실패는 예외(→ premain fail closed), 설치 뒤 로드 시 변환 실패는 {@code BBTG_AGENT error=transform} 신호.
     */
    static Shift install(Instrumentation inst, AgentConfig.Clock clock) {
        Shift shift = shift(clock.target, clock.zone, clock.leadMs, System.currentTimeMillis());
        Hook.OFFSET = shift.offsetMs;
        boolean trace = Boolean.getBoolean(TRACE_PROPERTY);
        List<String> errors = new CopyOnWriteArrayList<>();
        AtomicBoolean installed = new AtomicBoolean();
        AgentBuilder.Listener listener = new AgentBuilder.Listener.Adapter() {
            @Override
            public void onTransformation(TypeDescription type, ClassLoader classLoader, JavaModule module, boolean loaded,
                                         DynamicType dynamicType) {
                if (trace) {
                    Log.signal("clock test transformed class=" + type.getName());
                }
            }

            @Override
            public void onError(String typeName, ClassLoader classLoader, JavaModule module, boolean loaded, Throwable throwable) {
                if (installed.get()) {                    // 설치 뒤(로드 시 변환) 실패는 JVM 을 멈출 수 없어 신호로만 — launcher 가 즉시 실패
                    Log.signal("error=transform " + typeName + " " + Log.describe(throwable));
                } else {                                  // 설치 중(재변환) 실패만 모아 premain 을 fail closed 로 끝낸다
                    errors.add(typeName + ": " + Log.describe(throwable));
                }
            }
        };
        ElementMatcher.Junction<TypeDescription> scope = none();
        for (String prefix : clock.scope) {                // 경계: 같은 이름 · prefix + "." · prefix + "$" (탐지기 D8 과 같다 — final review #1)
            scope = scope.or(named(prefix)).or(nameStartsWith(prefix + ".")).or(nameStartsWith(prefix + "$"));
        }
        // 무시 규칙은 ByteBuddy 기본값과 같되, "확장 로더"를 getSystemClassLoader().getParent() 대신 사슬 맨 위 로더로 본다(4d fix #1):
        // -Djava.system.class.loader=<사용자 로더> 면 기본값이 AppClassLoader 를 확장 로더로 오인해 앱 클래스를 통째로 무시한다.
        ClassLoader top = ClassLoader.getSystemClassLoader();
        while (top != null && top.getParent() != null) {
            top = top.getParent();
        }
        ElementMatcher.Junction<ClassLoader> platformLoaders = top == null ? isBootstrapClassLoader() : isBootstrapClassLoader().or(is(top));
        ClassFileTransformer raw = new AgentBuilder.Default(new ByteBuddy().ignore(none()))
                .ignore(any(), platformLoaders)
                .or(isSynthetic().or(nameStartsWith("net.bytebuddy.")).or(nameStartsWith("sun.reflect.")).or(nameStartsWith("jdk.internal.reflect.")))
                .disableClassFormatChanges()
                .with(AgentBuilder.RedefinitionStrategy.RETRANSFORMATION)
                .with(AgentBuilder.InitializationStrategy.NoOp.INSTANCE)
                .with(AgentBuilder.TypeStrategy.Default.REDEFINE)
                .with(listener)
                .type(scope)
                .transform(ClockInstaller::substitute)
                .assureReadEdgeTo(inst, Hook.class)
                .makeRaw();
        Prefilter prefilter = new Prefilter(raw, clock.scope, trace);
        inst.addTransformer(prefilter.forInstrumentation(), true);
        List<Class<?>> loaded = new ArrayList<>();
        for (Class<?> type : inst.getAllLoadedClasses()) {
            if (prefilter.inScope(type.getName().replace('.', '/')) && inst.isModifiableClass(type)) {
                loaded.add(type);
            }
        }
        if (!loaded.isEmpty()) {                       // premain 시점엔 보통 비어 있다 — 있으면 재변환 경로로 끌어온다
            try {
                inst.retransformClasses(loaded.toArray(new Class<?>[0]));
            } catch (Exception | LinkageError e) {
                throw new IllegalStateException("clock retransform failed: " + Log.describe(e), e);
            }
        }
        installed.set(true);
        if (!errors.isEmpty()) {
            throw new IllegalStateException("clock transform failed: " + String.join("; ", errors));
        }
        return shift;
    }

    private static DynamicType.Builder<?> substitute(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                     JavaModule module, ProtectionDomain domain) {
        if (type.getName().equals(System.getProperty(FAIL_PROPERTY))) {
            throw new IllegalStateException("injected clock transform failure (" + FAIL_PROPERTY + ")");
        }
        return builder
                .visit(substitution().on(any()))
                .visit(new AsmVisitorWrapper.ForDeclaredMethods().invokable(any(),
                        (instrumented, method, visitor, context, pool, writerFlags, readerFlags) -> new DateCtorAndIndy(visitor)));
    }

    private static Method hook(String name, Class<?>... params) {
        try {
            return Hook.class.getMethod(name, params);
        } catch (NoSuchMethodException e) {
            throw new IllegalStateException("Hook." + name + " missing", e);
        }
    }

    private static ElementMatcher.Junction<MethodDescription> st(Class<?> owner, String name, Class<?>... params) {
        return isStatic().and(isDeclaredBy(owner)).and(named(name)).and(takesArguments(params));
    }

    static MemberSubstitution substitution() {
        return MemberSubstitution.relaxed()
                .method(st(System.class, "currentTimeMillis")).replaceWith(hook("currentTimeMillis"))
                .method(st(Instant.class, "now")).replaceWith(hook("instantNow"))
                .method(st(LocalTime.class, "now")).replaceWith(hook("localTimeNow"))
                .method(st(LocalTime.class, "now", ZoneId.class)).replaceWith(hook("localTimeNow", ZoneId.class))
                .method(st(LocalDate.class, "now")).replaceWith(hook("localDateNow"))
                .method(st(LocalDate.class, "now", ZoneId.class)).replaceWith(hook("localDateNow", ZoneId.class))
                .method(st(LocalDateTime.class, "now")).replaceWith(hook("localDateTimeNow"))
                .method(st(LocalDateTime.class, "now", ZoneId.class)).replaceWith(hook("localDateTimeNow", ZoneId.class))
                .method(st(ZonedDateTime.class, "now")).replaceWith(hook("zonedDateTimeNow"))
                .method(st(ZonedDateTime.class, "now", ZoneId.class)).replaceWith(hook("zonedDateTimeNow", ZoneId.class))
                .method(st(OffsetDateTime.class, "now")).replaceWith(hook("offsetDateTimeNow"))
                .method(st(OffsetDateTime.class, "now", ZoneId.class)).replaceWith(hook("offsetDateTimeNow", ZoneId.class))
                .method(st(Clock.class, "systemDefaultZone")).replaceWith(hook("clockSystemDefaultZone"))
                .method(st(Clock.class, "systemUTC")).replaceWith(hook("clockSystemUTC"))
                .method(st(Clock.class, "system", ZoneId.class)).replaceWith(hook("clockSystem", ZoneId.class))
                .method(st(Calendar.class, "getInstance")).replaceWith(hook("calendarGetInstance"))
                .method(st(Calendar.class, "getInstance", TimeZone.class)).replaceWith(hook("calendarGetInstance", TimeZone.class))
                .method(st(Calendar.class, "getInstance", Locale.class)).replaceWith(hook("calendarGetInstance", Locale.class))
                .method(st(Calendar.class, "getInstance", TimeZone.class, Locale.class))
                .replaceWith(hook("calendarGetInstance", TimeZone.class, Locale.class));
    }

    /** owner.name+desc(JDK 정적 시각 메서드) → 같은 desc 의 Hook 메서드 — 메서드 참조(indy 핸들) 치환용. MemberSubstitution 목록과 같다. */
    static final Map<String, String> HANDLE_MAP;

    static {
        String[][] rows = {
            {"java/lang/System", "currentTimeMillis", "()J", "currentTimeMillis"},
            {"java/time/Instant", "now", "()Ljava/time/Instant;", "instantNow"},
            {"java/time/LocalTime", "now", "()Ljava/time/LocalTime;", "localTimeNow"},
            {"java/time/LocalTime", "now", "(Ljava/time/ZoneId;)Ljava/time/LocalTime;", "localTimeNow"},
            {"java/time/LocalDate", "now", "()Ljava/time/LocalDate;", "localDateNow"},
            {"java/time/LocalDate", "now", "(Ljava/time/ZoneId;)Ljava/time/LocalDate;", "localDateNow"},
            {"java/time/LocalDateTime", "now", "()Ljava/time/LocalDateTime;", "localDateTimeNow"},
            {"java/time/LocalDateTime", "now", "(Ljava/time/ZoneId;)Ljava/time/LocalDateTime;", "localDateTimeNow"},
            {"java/time/ZonedDateTime", "now", "()Ljava/time/ZonedDateTime;", "zonedDateTimeNow"},
            {"java/time/ZonedDateTime", "now", "(Ljava/time/ZoneId;)Ljava/time/ZonedDateTime;", "zonedDateTimeNow"},
            {"java/time/OffsetDateTime", "now", "()Ljava/time/OffsetDateTime;", "offsetDateTimeNow"},
            {"java/time/OffsetDateTime", "now", "(Ljava/time/ZoneId;)Ljava/time/OffsetDateTime;", "offsetDateTimeNow"},
            {"java/time/Clock", "systemDefaultZone", "()Ljava/time/Clock;", "clockSystemDefaultZone"},
            {"java/time/Clock", "systemUTC", "()Ljava/time/Clock;", "clockSystemUTC"},
            {"java/time/Clock", "system", "(Ljava/time/ZoneId;)Ljava/time/Clock;", "clockSystem"},
            {"java/util/Calendar", "getInstance", "()Ljava/util/Calendar;", "calendarGetInstance"},
            {"java/util/Calendar", "getInstance", "(Ljava/util/TimeZone;)Ljava/util/Calendar;", "calendarGetInstance"},
            {"java/util/Calendar", "getInstance", "(Ljava/util/Locale;)Ljava/util/Calendar;", "calendarGetInstance"},
            {"java/util/Calendar", "getInstance", "(Ljava/util/TimeZone;Ljava/util/Locale;)Ljava/util/Calendar;", "calendarGetInstance"},
        };
        Map<String, String> map = new HashMap<>();
        for (String[] row : rows) {
            map.put(row[0] + "." + row[1] + row[2], row[3]);
        }
        HANDLE_MAP = Collections.unmodifiableMap(map);
    }

    /**
     * {@code NEW java/util/Date; DUP; INVOKESPECIAL Date.<init>()V} → {@code INVOKESTATIC Hook.newDate()}, 그리고 LambdaMetafactory indy 인자의
     * 정적 시각 메서드 핸들·{@code Date::new} 핸들 → Hook 핸들(스파이크 DateCtorAndIndy 그대로).
     */
    static final class DateCtorAndIndy extends MethodVisitor {
        private int pending;                         // 0 없음, 1 NEW Date 보류, 2 NEW Date + DUP 보류

        DateCtorAndIndy(MethodVisitor visitor) {
            super(OpenedClassReader.ASM_API, visitor);
        }

        private void flush() {
            if (pending >= 1) {
                super.visitTypeInsn(Opcodes.NEW, "java/util/Date");
            }
            if (pending >= 2) {
                super.visitInsn(Opcodes.DUP);
            }
            pending = 0;
        }

        @Override
        public void visitTypeInsn(int opcode, String type) {
            flush();
            if (opcode == Opcodes.NEW && type.equals("java/util/Date")) {
                pending = 1;
                return;
            }
            super.visitTypeInsn(opcode, type);
        }

        @Override
        public void visitInsn(int opcode) {
            if (pending == 1 && opcode == Opcodes.DUP) {
                pending = 2;
                return;
            }
            flush();
            super.visitInsn(opcode);
        }

        @Override
        public void visitMethodInsn(int opcode, String owner, String name, String desc, boolean itf) {
            if (pending == 2 && opcode == Opcodes.INVOKESPECIAL && owner.equals("java/util/Date") && name.equals("<init>") && desc.equals("()V")) {
                pending = 0;
                super.visitMethodInsn(Opcodes.INVOKESTATIC, HOOK, "newDate", "()Ljava/util/Date;", false);
                return;
            }
            flush();
            super.visitMethodInsn(opcode, owner, name, desc, itf);
        }

        @Override
        public void visitInvokeDynamicInsn(String name, String desc, Handle bsm, Object... bsmArgs) {
            flush();
            if (bsm.getOwner().equals("java/lang/invoke/LambdaMetafactory")) {
                for (int i = 0; i < bsmArgs.length; i++) {
                    if (bsmArgs[i] instanceof Handle) {
                        Handle handle = (Handle) bsmArgs[i];
                        String to = HANDLE_MAP.get(handle.getOwner() + "." + handle.getName() + handle.getDesc());
                        if (handle.getTag() == Opcodes.H_INVOKESTATIC && to != null) {
                            bsmArgs[i] = new Handle(Opcodes.H_INVOKESTATIC, HOOK, to, handle.getDesc(), false);
                        } else if (handle.getTag() == Opcodes.H_NEWINVOKESPECIAL && handle.getOwner().equals("java/util/Date")
                                && handle.getDesc().equals("()V")) {
                            bsmArgs[i] = new Handle(Opcodes.H_INVOKESTATIC, HOOK, "newDate", "()Ljava/util/Date;", false);
                        }
                    }
                }
            }
            super.visitInvokeDynamicInsn(name, desc, bsm, bsmArgs);
        }

        @Override
        public void visitVarInsn(int opcode, int var) {
            flush();
            super.visitVarInsn(opcode, var);
        }

        @Override
        public void visitFieldInsn(int opcode, String owner, String name, String desc) {
            flush();
            super.visitFieldInsn(opcode, owner, name, desc);
        }

        @Override
        public void visitJumpInsn(int opcode, Label label) {
            flush();
            super.visitJumpInsn(opcode, label);
        }

        @Override
        public void visitLabel(Label label) {
            flush();
            super.visitLabel(label);
        }

        @Override
        public void visitLdcInsn(Object value) {
            flush();
            super.visitLdcInsn(value);
        }

        @Override
        public void visitIntInsn(int opcode, int operand) {
            flush();
            super.visitIntInsn(opcode, operand);
        }

        @Override
        public void visitIincInsn(int var, int increment) {
            flush();
            super.visitIincInsn(var, increment);
        }

        @Override
        public void visitLineNumber(int line, Label start) {
            flush();
            super.visitLineNumber(line, start);
        }

        @Override
        public void visitFrame(int type, int numLocal, Object[] local, int numStack, Object[] stack) {
            flush();
            super.visitFrame(type, numLocal, local, numStack, stack);
        }

        @Override
        public void visitTableSwitchInsn(int min, int max, Label dflt, Label... labels) {
            flush();
            super.visitTableSwitchInsn(min, max, dflt, labels);
        }

        @Override
        public void visitLookupSwitchInsn(Label dflt, int[] keys, Label[] labels) {
            flush();
            super.visitLookupSwitchInsn(dflt, keys, labels);
        }

        @Override
        public void visitMultiANewArrayInsn(String desc, int dims) {
            flush();
            super.visitMultiANewArrayInsn(desc, dims);
        }

        @Override
        public void visitMaxs(int maxStack, int maxLocals) {
            flush();
            super.visitMaxs(maxStack, maxLocals);
        }
    }

    // ─── 사전 필터(spec §7.1 대형 앱 대책) ───
    private static byte[][] needles() {
        byte[][] out = new byte[TIME_CONSTANTS.size()][];
        for (int i = 0; i < out.length; i++) {
            out[i] = TIME_CONSTANTS.get(i).getBytes(StandardCharsets.US_ASCII);
        }
        return out;
    }

    /**
     * 클래스 파일 상수 풀의 CONSTANT_Utf8 가운데 {@link #TIME_CONSTANTS} 하나라도 포함하는 것이 있으면 true. 형식을 읽지 못하면 true
     * (판단 불가 → ByteBuddy 에 넘겨 원래 경로대로 — 걸러서 시각 읽기를 놓치는 쪽보다 안전하다).
     */
    static boolean hasTimeConstant(byte[] bytes) {
        try {
            if (bytes.length < 10 || readU4(bytes, 0) != 0xCAFEBABEL) {
                return true;
            }
            int count = readU2(bytes, 8);
            int pos = 10;
            for (int index = 1; index < count; index++) {
                int tag = bytes[pos] & 0xFF;
                switch (tag) {
                    case 1: {                                      // Utf8
                        int length = readU2(bytes, pos + 1);
                        if (containsAny(bytes, pos + 3, length)) {
                            return true;
                        }
                        pos += 3 + length;
                        break;
                    }
                    case 7: case 8: case 16: case 19: case 20:   // Class, String, MethodType, Module, Package
                        pos += 3;
                        break;
                    case 15:                                       // MethodHandle
                        pos += 4;
                        break;
                    case 3: case 4: case 9: case 10: case 11: case 12: case 17: case 18:
                        pos += 5;
                        break;
                    case 5: case 6:                                // Long, Double — 두 칸
                        pos += 9;
                        index++;
                        break;
                    default:
                        return true;
                }
            }
            return false;
        } catch (ArrayIndexOutOfBoundsException e) {
            return true;
        }
    }

    private static boolean containsAny(byte[] bytes, int start, int length) {
        for (byte[] needle : NEEDLES) {
            int last = start + length - needle.length;
            outer:
            for (int i = start; i <= last; i++) {
                for (int j = 0; j < needle.length; j++) {
                    if (bytes[i + j] != needle[j]) {
                        continue outer;
                    }
                }
                return true;
            }
        }
        return false;
    }

    private static int readU2(byte[] bytes, int pos) {
        return ((bytes[pos] & 0xFF) << 8) | (bytes[pos + 1] & 0xFF);
    }

    private static long readU4(byte[] bytes, int pos) {
        return ((long) readU2(bytes, pos) << 16) | readU2(bytes, pos + 2);
    }

    /** 범위 밖 이름·시각 상수 없는 클래스는 null(무변환), 나머지만 ByteBuddy raw 변환기에 넘긴다. */
    static final class Prefilter implements ClassFileTransformer {
        private final ClassFileTransformer delegate;
        private final String[] internalScope;
        private final boolean trace;

        Prefilter(ClassFileTransformer delegate, List<String> scope, boolean trace) {
            this.delegate = delegate;
            this.internalScope = scope.stream().map(s -> s.replace('.', '/')).toArray(String[]::new);
            this.trace = trace;
        }

        /** internal name(`a/b/C$D`) 이 internal 접두의 클래스 자신·하위 패키지·중첩 클래스인가 — `com/acme/job` 은 `com/acme/jobs2/X` 를 덮지 않는다. */
        static boolean inScopeName(String internalName, String prefix) {
            return internalName.equals(prefix) || internalName.startsWith(prefix + "/") || internalName.startsWith(prefix + "$");
        }

        boolean inScope(String internalName) {
            if (internalName == null) {
                return false;
            }
            for (String prefix : internalScope) {
                if (inScopeName(internalName, prefix)) {
                    return true;
                }
            }
            return false;
        }

        private boolean pass(String className, byte[] bytes) {
            if (!inScope(className)) {
                return false;
            }
            if (!hasTimeConstant(bytes)) {
                if (trace) {
                    Log.signal("clock test prefiltered class=" + className.replace('/', '.'));
                }
                return false;
            }
            return true;
        }

        @Override
        public byte[] transform(ClassLoader loader, String className, Class<?> classBeingRedefined, ProtectionDomain domain, byte[] bytes)
                throws IllegalClassFormatException {
            return pass(className, bytes) ? delegate.transform(loader, className, classBeingRedefined, domain, bytes) : null;
        }

        /**
         * Instrumentation 에 등록할 변환기. Java 8: this(5인자 transform 만 있다). Java 9+: JVM 은 6인자
         * {@code transform(Module, ClassLoader, String, Class, ProtectionDomain, byte[])}를 부르므로, 옛 동작(6인자 재정의 → 사전 필터 뒤
         * delegate 의 6인자 호출 — ByteBuddy 가 모듈 정보를 받는다)과 같도록 {@code Module} 타입을 소스에 쓰지 않고(--release 8)
         * {@link Proxy}로 두 오버로드를 모두 받는다: 6인자는 {@link #pass} 뒤 같은 {@link Method}를 delegate 에 호출하고, 5인자는 this 로 보낸다.
         * (인터페이스 기본 6인자 메서드가 5인자로 넘기게 두면 delegate 가 모듈 없는 경로로 바뀐다 — 그래서 프록시.)
         */
        ClassFileTransformer forInstrumentation() {
            if (!moduleAwareJvm()) {
                return this;
            }
            final Prefilter self = this;
            InvocationHandler handler = new InvocationHandler() {
                @Override
                public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
                    if (method.getDeclaringClass() == Object.class) {
                        switch (method.getName()) {
                            case "equals":
                                return proxy == args[0];
                            case "hashCode":
                                return System.identityHashCode(proxy);
                            default:
                                return "bbtg-clock-prefilter";
                        }
                    }
                    Object target = self;
                    if ("transform".equals(method.getName()) && args != null && args.length == 6) {
                        if (!self.pass((String) args[2], (byte[]) args[5])) {
                            return null;
                        }
                        target = self.delegate;
                    }
                    try {
                        return method.invoke(target, args);
                    } catch (InvocationTargetException e) {
                        throw e.getCause();
                    }
                }
            };
            return (ClassFileTransformer) Proxy.newProxyInstance(Prefilter.class.getClassLoader(), new Class<?>[]{ClassFileTransformer.class}, handler);
        }

        /** 6인자 {@code transform(Module, …)} 오버로드가 있는 JVM(9+)인가. */
        static boolean moduleAwareJvm() {
            for (Method m : ClassFileTransformer.class.getMethods()) {
                if ("transform".equals(m.getName()) && m.getParameterTypes().length == 6) {
                    return true;
                }
            }
            return false;
        }
    }
}
