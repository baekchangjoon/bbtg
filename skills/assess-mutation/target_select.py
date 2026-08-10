#!/usr/bin/env python3
"""
assess-mutation: 뮤테이션 대상 클래스 선정 (A7)

왜 필요한가 (실측):
  petclinic 은 대상을 `OwnerRestController.java` 하나로 좁혀서, 도구가 최고위험
  연산자로 이미 정의해 둔 `RETURN_TRUE`(JWT validateToken → true)를 **한 번도
  적용하지 않았다**. 그 결과 1라운드에서 지적된 인증 우회 결함이 그대로 생존했다.
  diary 는 1라운드 보안 회귀(IV/DEK)가 살아 있던 `EnvelopeCryptoService` 에
  뮤턴트를 0건 넣었다.

  컨트롤러는 요청 경로에서 **가장 얇은 층**이다. 대부분 위임 + 상태코드 매핑이라
  RETURN_NULL 류 저변별력 뮤턴트만 잔뜩 나오고, 정작 사고가 나는 인증·암호·도메인
  로직에는 뮤턴트가 도달하지 않는다.

선정 규칙 (설계 판단):
  T0 (필수)  인증/인가 경계  — inspect-auth 산출물의 인터셉터/필터 클래스,
                               그리고 이름이 인증 계열인 요청 경로상의 클래스
  T0 (필수)  암호/기밀 처리  — dependency-map 의 암복호화 패턴에 등장하는 클래스,
                               그리고 이름이 암호 계열인 클래스
  T1 (권장)  도메인 서비스   — dependency-map 의존성 트리에 있는 Service/Component
  T2 (기본)  컨트롤러        — 요청 진입점 (상태코드 매핑 검증용)

  T0 는 "요청 경로에 존재하면 반드시 게이트를 돌린다". 이 규칙이 없으면 위 두
  사고가 그대로 재발한다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

# 이름만으로도 보안 임계로 보는 패턴 (산출물이 없거나 불완전할 때의 안전망)
AUTH_NAME_RE = re.compile(
    r"(?i)(auth|authoriz|authentic|token|jwt|oauth|security|login|session|"
    r"permission|privileg|acl|principal|credential|interceptor|filter|guard)")

CRYPTO_NAME_RE = re.compile(
    r"(?i)(crypt|cipher|encrypt|decrypt|envelope|kms|kek|dek|secret|vault|"
    r"keystore|signature|signer|hmac|digest|hash|mask)")

SERVICE_NAME_RE = re.compile(r"(?i)(service|manager|handler|processor|facade|usecase)")

# 이름 패턴 안전망에서만 제외하는 저가치 대상.
# Repository 인터페이스·Entity·DTO·설정 클래스는 메서드 본문이 없거나 로직이 없어
# 뮤턴트를 만들어도 0건이거나 등가가 된다. (산출물에서 온 대상은 제외하지 않는다 —
# 그쪽은 실제 요청 경로 근거가 있다)
LOW_VALUE_NAME_RE = re.compile(
    r"(?i)(Entity|Repository|Dao|Dto|Vo|Request|Response|Config|Configuration|"
    r"Properties|Constants|Exception|Mapper)$")

# 티어별로 반드시 시도할 연산자 — 그 층에서 실제 사고가 난 유형에 맞춘다
TIER_OPERATORS = {
    "T0-auth": ("RETURN_TRUE", "RETURN_FALSE", "CONDITION_FALSE",
                "NEGATE_CONDITIONAL", "REMOVE_ANNOTATION"),
    "T0-crypto": ("REMOVE_CALL", "REMOVE_CALL_ASSIGN", "LITERAL",
                  "RETURN_NULL", "BOUNDARY", "SWAP_ARGS"),
    "T1-service": ("REMOVE_CALL", "REMOVE_CALL_ASSIGN", "REMOVE_ANNOTATION",
                   "SWITCH_COLLAPSE", "CONDITION_FALSE", "BOUNDARY", "MATH"),
    "T2-controller": ("CONDITION_FALSE", "NEGATE_CONDITIONAL", "RETURN_NULL",
                      "REMOVE_ANNOTATION"),
}

TIER_RANK = {"T0-auth": 0, "T0-crypto": 1, "T1-service": 2, "T2-controller": 3}


def _read_json(path: Path) -> Optional[Dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _index_sources(src_root: Path, limit: int = 20000) -> Dict[str, List[Path]]:
    """단순 클래스명 → 파일 경로 인덱스."""
    index: Dict[str, List[Path]] = {}
    if not src_root.exists():
        return index
    for i, path in enumerate(src_root.rglob("*.java")):
        if i >= limit:
            break
        index.setdefault(path.stem, []).append(path)
    return index


def _classes_from_auth_artifacts(paths: List[Path]) -> List[Dict]:
    """inspect-auth 산출물에서 인증 경계 클래스를 뽑는다."""
    out: List[Dict] = []
    for path in paths:
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        for entry in data.get("interceptors", []) or []:
            if not isinstance(entry, dict):
                continue
            file_path = entry.get("file") or entry.get("file_path")
            name = entry.get("class_name") or (Path(file_path).stem if file_path else "")
            if not name:
                continue
            out.append({
                "class": name,
                "file": file_path,
                "reason": "inspect-auth: 인증/인가 인터셉터·필터 (auth_type={})".format(
                    data.get("auth_type", "?")),
                "source_artifact": str(path),
            })
    return out


_DEP_INTERCEPTOR_RE = re.compile(r"^- 인터셉터 클래스:\s*(.+)$", re.MULTILINE)
_DEP_CRYPTO_ROW_RE = re.compile(r"^\|\s*([A-Za-z_$][\w$]*)\.[\w$]+\s*\|", re.MULTILINE)
_DEP_CRYPTO_TREE_RE = re.compile(r"\[Crypto\]\s*([A-Za-z_$][\w$]*)\.")
_DEP_SERVICE_RE = re.compile(r"\[(?:Service|SubService|Component|Static)\]\s*"
                             r"([A-Za-z_$][\w$]*)\.")


def _classes_from_dependency_map(paths: List[Path]) -> List[Dict]:
    """dependency-map 마크다운에서 인터셉터·암복호화·서비스 클래스를 뽑는다."""
    out: List[Dict] = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in _DEP_INTERCEPTOR_RE.finditer(text):
            for name in re.split(r"[,\s]+", match.group(1).strip()):
                name = name.strip("`.,")
                if name:
                    out.append({"class": name, "file": None,
                                "reason": "dependency-map: 요청 경로에 적용되는 인터셉터",
                                "source_artifact": str(path)})
        crypto_section = text.split("## 암복호화 패턴 요약", 1)
        if len(crypto_section) == 2:
            for match in _DEP_CRYPTO_ROW_RE.finditer(crypto_section[1]):
                out.append({"class": match.group(1), "file": None,
                            "reason": "dependency-map: 암복호화 패턴 위치",
                            "source_artifact": str(path)})
        for match in _DEP_CRYPTO_TREE_RE.finditer(text):
            out.append({"class": match.group(1), "file": None,
                        "reason": "dependency-map: 의존성 트리의 [Crypto] 노드",
                        "source_artifact": str(path)})
        for match in _DEP_SERVICE_RE.finditer(text):
            out.append({"class": match.group(1), "file": None,
                        "reason": "dependency-map: 요청 경로의 도메인 서비스",
                        "source_artifact": str(path)})
    return out


def _tier_for(class_name: str, reason: str) -> str:
    blob = "{} {}".format(class_name, reason)
    if CRYPTO_NAME_RE.search(class_name) or "암복호화" in reason or "[Crypto]" in reason:
        return "T0-crypto"
    if AUTH_NAME_RE.search(blob) or "인증" in reason or "인터셉터" in reason:
        return "T0-auth"
    if SERVICE_NAME_RE.search(class_name):
        return "T1-service"
    return "T1-service"


def select_targets(controller_file: Optional[Path],
                   src_root: Optional[Path],
                   auth_artifacts: List[Path],
                   dependency_maps: List[Path]) -> Dict:
    """뮤테이션 대상 후보를 티어별로 정리한다."""
    index = _index_sources(src_root) if src_root else {}
    raw: List[Dict] = []
    raw += _classes_from_auth_artifacts(auth_artifacts)
    raw += _classes_from_dependency_map(dependency_maps)

    # 산출물이 하나도 없으면 이름 패턴으로만 안전망을 편다
    artifacts_used = bool(auth_artifacts or dependency_maps)
    if not artifacts_used and index:
        for name in index:
            if LOW_VALUE_NAME_RE.search(name):
                continue
            if AUTH_NAME_RE.search(name) or CRYPTO_NAME_RE.search(name):
                raw.append({
                    "class": name, "file": None,
                    "reason": "산출물 없음 — 클래스명 패턴으로 추정한 보안 임계 클래스",
                    "source_artifact": None,
                })

    targets: Dict[str, Dict] = {}
    for entry in raw:
        name = entry["class"]
        file_path = entry.get("file")
        if not file_path:
            hits = index.get(name, [])
            file_path = str(hits[0]) if len(hits) >= 1 else None
        tier = _tier_for(name, entry.get("reason", ""))
        key = name
        current = targets.get(key)
        if current is None or TIER_RANK[tier] < TIER_RANK[current["tier"]]:
            targets[key] = {
                "class": name,
                "file": file_path,
                "tier": tier,
                "reasons": [entry.get("reason", "")],
                "source_artifacts": [entry.get("source_artifact")],
                "operators": list(TIER_OPERATORS[tier]),
            }
        else:
            if entry.get("reason") and entry["reason"] not in current["reasons"]:
                current["reasons"].append(entry["reason"])
            if entry.get("source_artifact") and \
                    entry["source_artifact"] not in current["source_artifacts"]:
                current["source_artifacts"].append(entry["source_artifact"])
            if file_path and not current["file"]:
                current["file"] = file_path

    if controller_file:
        name = Path(controller_file).stem
        targets.setdefault(name, {
            "class": name,
            "file": str(controller_file),
            "tier": "T2-controller",
            "reasons": ["요청 진입점 (컨트롤러)"],
            "source_artifacts": [],
            "operators": list(TIER_OPERATORS["T2-controller"]),
        })

    ordered = sorted(targets.values(), key=lambda t: (TIER_RANK[t["tier"]], t["class"]))
    resolved = [t for t in ordered if t["file"]]
    unresolved = [t for t in ordered if not t["file"]]

    return {
        "artifacts_used": {
            "inspect_auth": [str(p) for p in auth_artifacts],
            "dependency_map": [str(p) for p in dependency_maps],
        },
        "src_root": str(src_root) if src_root else None,
        "required_tiers": ["T0-auth", "T0-crypto"],
        "targets": resolved,
        "unresolved": [
            {"class": t["class"], "tier": t["tier"], "reasons": t["reasons"]}
            for t in unresolved
        ],
        "note": ("T0 는 필수다. 요청 경로에 인증/암호 클래스가 있는데 게이트를 돌리지 "
                 "않으면, 인증 우회·키 하드코딩 결함이 '뮤테이션 100%' 아래에서 그대로 "
                 "생존한다(실측 사례 2건)."),
    }
