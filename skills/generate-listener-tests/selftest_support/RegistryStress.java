package bbtg.selftest;

import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** REQ-226e 동시성 selftest: spawn 은 ProcessBuilder 로 자식 JVM 2개를 동시에 띄우고, write 는 스레드 8개 × 25줄을
 *  ListenerLauncher.registry(Path, String) 로 섞어 쓴다. 스레드 t 는 k=0..14 마다 "+x<jvm>_<t>_<k>" 를 쓰고 k%3!=0 이면 "-" 로 해제한다
 *  (JVM 당 200줄, 합계 400줄, 잔존 = k%3==0 인 80개). */
public class RegistryStress {
    public static void main(String[] a) throws Exception {
        if ("spawn".equals(a[0])) {
            String java = Path.of(System.getProperty("java.home"), "bin", "java").toString();
            List<Process> ps = new ArrayList<>();
            for (int j = 0; j < 2; j++) {
                ps.add(new ProcessBuilder(java, "-cp", System.getProperty("java.class.path"), RegistryStress.class.getName(), "write", a[1], String.valueOf(j))
                        .inheritIO().start());
            }
            StringBuilder codes = new StringBuilder();
            for (Process p : ps) {
                if (!p.waitFor(60, TimeUnit.SECONDS)) p.destroyForcibly();
                codes.append(codes.length() == 0 ? "" : ",").append(p.isAlive() ? -1 : p.exitValue());
            }
            System.out.println("R children=" + codes);
            return;
        }
        Path path = Path.of(a[1]);
        int jvm = Integer.parseInt(a[2]);
        CountDownLatch go = new CountDownLatch(1);
        List<Thread> ts = new ArrayList<>();
        List<Throwable> errors = new ArrayList<>();
        for (int t = 0; t < 8; t++) {
            final int thread = t;
            Thread th = new Thread(() -> {
                try {
                    go.await();
                    for (int k = 0; k < 15; k++) {
                        String name = "x" + jvm + "_" + thread + "_" + k;
                        ListenerLauncher.registry(path, "+" + name);
                        if (k % 3 != 0) ListenerLauncher.registry(path, "-" + name);
                    }
                } catch (Throwable e) {
                    synchronized (errors) { errors.add(e); }
                }
            });
            th.start();
            ts.add(th);
        }
        go.countDown();
        for (Thread th : ts) th.join();
        if (!errors.isEmpty()) {
            errors.get(0).printStackTrace();
            System.exit(1);
        }
    }
}
