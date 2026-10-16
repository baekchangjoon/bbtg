public class SlowMain {
    /** 첫 인자가 숫자면 그 초만큼, 아니면(BatchLauncher 가 붙이는 --name 등) 30초 sleep. */
    public static void main(String[] a) throws Exception {
        long millis = 30_000;
        if (a.length > 0) {
            try { millis = Long.parseLong(a[0]) * 1000; } catch (NumberFormatException ignored) { }
        }
        Thread.sleep(millis);
    }
}
