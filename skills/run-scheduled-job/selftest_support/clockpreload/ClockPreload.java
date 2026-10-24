// selftest 전용 선행 agent(REQ-537a): bbtg agent 보다 먼저 -javaagent 로 붙어, 인자로 받은 범위 안 앱 클래스를 초기화 없이 적재한다.
// 그래야 bbtg ClockInstaller 가 그 클래스를 "이미 적재됨" 재변환 경로로 처리한다(재변환 성공·설치 중 변환 실패 → premain fail closed 검증).
public final class ClockPreload {
    private ClockPreload() {
    }

    public static void premain(String args) throws Exception {
        Class.forName(args, false, ClassLoader.getSystemClassLoader());
    }
}
