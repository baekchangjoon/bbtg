public class NoisyMain {
    public static void main(String[] a) {
        String line = "x".repeat(64 * 1024);
        for (int i = 0; i < 50; i++) System.out.println(line);
    }
}
