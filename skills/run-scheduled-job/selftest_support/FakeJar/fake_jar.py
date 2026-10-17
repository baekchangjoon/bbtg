"""가짜 SUT jar 생성 헬퍼 (run-scheduled-job selftest 전용) — MANIFEST 변형 3종 + 픽스처 jar 에서 Quartz 를 뺀 사본."""
from __future__ import annotations

import zipfile
from pathlib import Path

BOOT_NEW = "org.springframework.boot.loader.launch.JarLauncher"
BOOT_OLD = "org.springframework.boot.loader.JarLauncher"


def boot_jar(path: Path, main_class: str = BOOT_NEW) -> Path:
    """Boot 로더 레이아웃: Main-Class(로더) + Start-Class + BOOT-INF/classes·lib."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMain-Class: %s\nStart-Class: com.example.App\n" % main_class)
        z.writestr("BOOT-INF/classes/com/example/App.class", b"x")
        z.writestr("BOOT-INF/lib/spring-core-6.1.0.jar", b"x")
    return path


def shaded_jar(path: Path) -> Path:
    """shaded/커스텀 Main 모의: Main-Class 가 앱 클래스."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMain-Class: com.example.Main\n")
        z.writestr("com/example/Main.class", b"x")
    return path


def layoutless_jar(path: Path) -> Path:
    """Main-Class 는 Boot 로더인데 BOOT-INF 레이아웃이 없음."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMain-Class: %s\nStart-Class: com.example.App\n" % BOOT_NEW)
    return path


def without_quartz(src: Path, dest: Path) -> Path:
    """픽스처 fat jar 에서 BOOT-INF/lib/quartz-*.jar 만 뺀 사본 (Quartz 없는 SUT 모의)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dest, "w") as zout:
        for info in zin.infolist():
            name = info.filename
            if name.startswith("BOOT-INF/lib/quartz-"):
                continue
            zout.writestr(info, zin.read(name))
    return dest
