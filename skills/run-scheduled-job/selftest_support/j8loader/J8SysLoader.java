/**
 * 4d Task 11 fix round 1: `-Djava.system.class.loader=J8SysLoader` 용 최소 사용자 시스템 로더. Java 8 에서 이 로더의 부모는
 * AppClassLoader 다 — agent 격리 로더 부모를 `getSystemClassLoader().getParent()` 로 잡으면 앱 classpath 가 보인다.
 */
public class J8SysLoader extends ClassLoader {
    public J8SysLoader(ClassLoader parent) {
        super(parent);
    }
}
