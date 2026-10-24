import java.sql.Connection;
import java.sql.DriverManager;

public class SecretEnvProbe {
    interface Open { Connection open() throws Exception; }

    /** 4c T12-c·e: 비밀번호가 있는 H2 DB 를 먼저 만들고, -D 비밀번호 없이 env(BBTG_DB_ADMIN_PASSWORD·BBTG_DB_PASSWORD)만으로
     *  TestSchema.adminConnection·Db.connect·BatchMeta.connect 가 접속되는지 본다. 인자 "nodb" 면 Db.connect(재시도 120초)는 건너뛴다. */
    public static void main(String[] a) throws Exception {
        String url = "jdbc:h2:mem:secenv;DB_CLOSE_DELAY=-1";
        try (Connection owner = DriverManager.getConnection(url, "sa", "pw9Xsecret")) {
            System.setProperty("test.db.admin.url", url);
            System.setProperty("test.db.admin.user", "sa");
            System.setProperty("test.schema.connect-timeout-ms", "0");
            System.setProperty("test.db.url", url);
            System.setProperty("test.db.user", "sa");
            report("ADMIN", TestSchema::adminConnection);
            if (a.length == 0 || !"nodb".equals(a[0])) report("DB", Db::connect);
            report("META", BatchMeta::connect);
        }
    }

    static void report(String name, Open o) {
        try (Connection c = o.open()) {
            System.out.println(name + "=OK");
        } catch (Exception e) {
            System.out.println(name + "=FAIL " + e.getClass().getSimpleName());
        }
    }
}
