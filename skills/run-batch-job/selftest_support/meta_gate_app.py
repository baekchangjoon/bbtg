# -*- coding: utf-8 -*-
"""MetaGateProbe 의 가짜 "docker compose run" 앱. argv: <dir> <mode> ... --name bbtg-<run>-<tid> ...
시작(S)·표식(M)·끝(E) 시각을 <dir>/events.log 에 적는다.
mode=meta 정상(0.6초 뒤 표식, 0.6초 더), nometa 표식 없이 exit 1(validator 거부 흉내), hangfirst TG0 만 표식 없이 8초 돎(나머지는 meta)."""
import os
import sys
import time

d, mode = sys.argv[1], sys.argv[2]
name = sys.argv[sys.argv.index("--name") + 1]
tid = name.rsplit("-", 1)[1]


def ev(kind):
    with open(os.path.join(d, "events.log"), "a") as f:
        f.write("%s %s %.3f\n" % (kind, tid, time.time()))


ev("S")
if mode == "hangfirst" and tid == "TG0":
    time.sleep(8)
    ev("E")
    sys.exit(0)
time.sleep(0.6)
if mode == "nometa":
    ev("E")
    sys.exit(1)
open(os.path.join(d, tid + ".meta"), "w").close()
ev("M")
time.sleep(0.6)
ev("E")
