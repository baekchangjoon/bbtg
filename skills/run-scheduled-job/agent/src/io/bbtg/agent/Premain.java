package io.bbtg.agent;

import java.io.File;
import java.lang.instrument.Instrumentation;
import java.lang.reflect.InvocationTargetException;
import java.net.URL;
import java.net.URLClassLoader;
import java.util.jar.JarFile;

/**
 * bbtg agent 진입점(spec §4.2). 의존성이 없다: 부트스트랩에 {@code bbtg-agent-boot.jar}(Hook)를 덧붙인 뒤, 부모가 플랫폼 로더인
 * 격리 {@link URLClassLoader}([impl, byte-buddy])로 {@code io.bbtg.agent.impl.Installer}를 리플렉션 호출한다.
 * <p>4d(Java 8 SUT, spec §8.1): {@code --release 8} 로 컴파일된다. 플랫폼 로더·이름 있는 로더 생성자(9+)는 리플렉션으로 찾고, Java 8 이면
 * 확장 로더({@code getSystemClassLoader().getParent()} — 9+ 플랫폼 로더의 전신)와 이름 없는 생성자를 쓴다.
 * 실패하면 {@code BBTG_AGENT error=<사유>}를 찍고 예외를 던져 JVM 기동을 실패시킨다(fail closed).
 */
public final class Premain {
    /** 격리 로더 classpath(agent jar 디렉터리 기준 상대 경로, 공백 구분) — agent_build.py 가 매니페스트에 쓴다. */
    static final String IMPL_CLASS_PATH = "Bbtg-Impl-Class-Path";

    private Premain() {
    }

    public static void premain(String args, Instrumentation inst) {
        try {
            File agentJar = new File(Premain.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            File dir = agentJar.getParentFile();
            String implPath;
            try (JarFile self = new JarFile(agentJar)) {
                implPath = self.getManifest() == null ? null : self.getManifest().getMainAttributes().getValue(IMPL_CLASS_PATH);
            }
            if (implPath == null || implPath.trim().isEmpty()) {
                throw new IllegalStateException("manifest " + IMPL_CLASS_PATH + " missing in " + agentJar);
            }
            inst.appendToBootstrapClassLoaderSearch(new JarFile(new File(dir, "bbtg-agent-boot.jar")));
            String[] entries = implPath.trim().split("\\s+");
            URL[] urls = new URL[entries.length];
            for (int i = 0; i < entries.length; i++) {
                File entry = new File(dir, entries[i]);
                if (!entry.isFile()) {
                    throw new IllegalStateException("agent file missing: " + entry);
                }
                urls[i] = entry.toURI().toURL();
            }
            URLClassLoader isolated = isolatedLoader(urls);
            isolated.loadClass("io.bbtg.agent.impl.Installer")
                    .getMethod("install", Instrumentation.class, String.class)
                    .invoke(null, inst, args);
        } catch (Throwable failure) {
            Throwable cause = failure instanceof InvocationTargetException && failure.getCause() != null ? failure.getCause() : failure;
            String message = (cause.getClass().getSimpleName() + ": " + cause.getMessage()).replaceAll("[\\r\\n]+", " ");
            System.err.println("BBTG_AGENT error=" + message);
            System.err.flush();
            throw new IllegalStateException("bbtg agent failed: " + message, cause);
        }
    }

    /**
     * 격리 로더. Java 9+: {@code new URLClassLoader("bbtg-agent", urls, ClassLoader.getPlatformClassLoader())}(옛 동작 그대로 — 스택
     * 트레이스의 {@code bbtg-agent//} 표시 포함). Java 8: 그 API 가 없으므로 {@code new URLClassLoader(urls, ext)} — ext = 시스템 로더에서
     * {@code getParent()}를 따라 올라간 마지막 non-null 로더(부트스트랩의 자식 = 확장 로더). {@code -Djava.system.class.loader=<사용자 로더>}
     * 면 시스템 로더의 직접 부모가 AppClassLoader 라, 한 단계만 올라가면 앱 classpath(앱의 ByteBuddy 등)가 부모 우선으로 보인다.
     * 앱 classpath 를 보지 않는다는 격리 성질은 9+ 와 같다.
     */
    static URLClassLoader isolatedLoader(URL[] urls) throws ReflectiveOperationException {
        ClassLoader parent;
        try {
            parent = (ClassLoader) ClassLoader.class.getMethod("getPlatformClassLoader").invoke(null);
        } catch (NoSuchMethodException java8) {
            return new URLClassLoader(urls, extensionLoader());
        }
        return URLClassLoader.class.getConstructor(String.class, URL[].class, ClassLoader.class).newInstance("bbtg-agent", urls, parent);
    }

    /** 시스템 로더 사슬의 맨 위 non-null 로더(Java 8 확장 로더). 사슬이 비면 null(부트스트랩). */
    static ClassLoader extensionLoader() {
        ClassLoader loader = ClassLoader.getSystemClassLoader();
        while (loader != null && loader.getParent() != null) {
            loader = loader.getParent();
        }
        return loader;
    }
}
