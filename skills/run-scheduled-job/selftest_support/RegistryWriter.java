/** REQ-131c 상호 계약: Java TestSchema.registry 로 샘플 레지스트리를 쓴다 — RegistryWriter <line>… (-Dtest.schema.registry=<파일>). */
public class RegistryWriter {
    public static void main(String[] lines) throws Exception {
        for (String line : lines) TestSchema.registry(line);
        System.out.println("W appended=" + lines.length);
    }
}
