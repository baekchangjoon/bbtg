package bbtg.selftest;

/** 자식 JVM 동시 append (REQ-131b): RegistryProbe <prefix> <n> — -Dtest.schema.registry 파일에 긴 줄 n 개를 TestSchema.registry 로 기록. */
public class RegistryProbe {
    public static void main(String[] a) throws Exception {
        String pad = J8.repeat("p", 300);                                     // 긴 줄 — 잠금이 없으면 두 프로세스의 쓰기가 섞이기 쉽다
        int n = Integer.parseInt(a[1]);
        for (int i = 0; i < n; i++) {
            TestSchema.registry((i % 2 == 0 ? "+" : "-") + a[0] + "_" + pad + "_" + i);
        }
        System.out.println("R appended=" + n);
    }
}
