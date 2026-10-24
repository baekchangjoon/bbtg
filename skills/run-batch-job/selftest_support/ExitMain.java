import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

public class ExitMain {
    /** 1회 실행형(launchPlainMain) selftest 용 가짜 "docker" — -Dexit=<n> 으로 종료하고, -Dov=<overlay 파일> 이 있으면 실행 시점의 내용을 출력한다.
     *  BatchLauncher 가 붙이는 인자(--name … batch <main>)는 ARGS= 한 줄로만 보여 준다. */
    public static void main(String[] a) throws Exception {
        String ov = System.getProperty("ov");
        if (ov != null) {
            Path p = Path.of(ov);
            System.out.println("OVERLAY_EXISTS=" + Files.exists(p));
            if (Files.exists(p)) System.out.print(new String(Files.readAllBytes(p), StandardCharsets.ISO_8859_1));
        }
        System.out.println("ARGS=" + String.join(" ", a));
        System.exit(Integer.getInteger("exit", 0));
    }
}
