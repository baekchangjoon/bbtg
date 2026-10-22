package io.bbtg.agent.impl;

/** stderr 신호 한 줄(spec §4.3). 줄바꿈은 공백으로 바꿔 한 줄을 보장한다. */
final class Log {
    private Log() {
    }

    static void signal(String body) {
        System.err.println("BBTG_AGENT " + oneLine(body));
        System.err.flush();
    }

    static String oneLine(Object value) {
        return String.valueOf(value).replaceAll("[\\r\\n]+", " ");
    }

    static String describe(Throwable failure) {
        Throwable cause = failure;
        while (cause instanceof java.lang.reflect.InvocationTargetException && cause.getCause() != null) {
            cause = cause.getCause();
        }
        return oneLine(cause.getClass().getSimpleName() + ": " + cause.getMessage());
    }
}
