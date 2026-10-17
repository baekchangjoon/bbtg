public class SecretMain {
    /** 실행 기록 stdout_tail 마스킹 확인용 — 비밀값이 섞인 로그를 출력한다. */
    public static void main(String[] a) {
        System.out.println("db url=jdbc:mysql://h/d password=hunter2 user=app");
        System.out.println("TOKEN=abc123 secret=s3 ok");
    }
}
