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
            if (implPath == null || implPath.isBlank()) {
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
            URLClassLoader isolated = new URLClassLoader("bbtg-agent", urls, ClassLoader.getPlatformClassLoader());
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
}
