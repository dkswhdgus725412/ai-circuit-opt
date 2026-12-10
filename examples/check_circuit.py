"""
새 회로 점검용: 템플릿을 한 번만 돌려서 측정값과 에러를 보여준다.
최적화를 돌리기 전에 이걸로 먼저 확인할 것.

사용법 (가상환경 켠 상태에서):
  python examples\\check_circuit.py 템플릿파일 변수=값 변수=값 ...

예:
  python examples\\check_circuit.py circuits\\buck_converter.cir L=22u C=100u FSW=200k D=0.37
  python examples\\check_circuit.py circuits\\motor.cir RG=10 FPWM=20k --psa

옵션
  --psa   PSpice(OrCAD) 호환 모드
  --lta   LTspice 호환 모드
  --log   ngspice 출력 전체 보기
"""

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from spice_runner import run_simulation

SUFFIX = {"meg": 1e6, "g": 1e9, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}


def parse_value(s):
    """22u, 200k, 1Meg, 0.37 같은 SPICE식 숫자를 float으로"""
    m = re.fullmatch(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*([a-zA-Z]*)", s.strip())
    if not m:
        raise ValueError(f"숫자로 읽을 수 없음: {s}")
    num, suf = float(m.group(1)), m.group(2).lower()
    for key in ("meg", "g", "k", "m", "u", "n", "p", "f"):
        if suf.startswith(key):
            return num * SUFFIX[key]
    return num


if len(sys.argv) < 2:
    print(__doc__)
    sys.exit(1)

template = Path(sys.argv[1])
compat = "psa" if "--psa" in sys.argv else ("lta" if "--lta" in sys.argv else None)
show_log = "--log" in sys.argv
params = {}
for arg in sys.argv[2:]:
    if arg.startswith("--"):
        continue
    name, val = arg.split("=", 1)
    params[name] = parse_value(val)

print(f"템플릿 : {template}")
print(f"변수   : {params}")
print(f"호환   : {compat or '없음 (순수 ngspice)'}")

t0 = time.time()
try:
    results, log = run_simulation(template, params, timeout=300, compat=compat)
except ValueError as e:
    print(f"\n[템플릿 오류] {e}")
    sys.exit(1)
dt = time.time() - t0

print(f"\n시뮬 시간: {dt:.1f} 초  (최적화 60회면 약 {dt * 60 / 60:.0f} 분)")

print("\n=== 측정값 ===")
if results:
    for k, v in results.items():
        print(f"  {k:12s} = {v:.6g}")
else:
    print("  (없음)")

defined = re.findall(r"^\s*\.meas\w*\s+\w+\s+(\w+)", Path(template).read_text(encoding="utf-8"), re.I | re.M)
missing = [m for m in defined if m.lower() not in results]
if missing:
    print(f"\n[주의] .meas 는 있는데 값이 안 나온 항목: {missing}")
    print("  -> 측정 구간(FROM/TO)이 해석 시간 안에 있는지, .save 에 노드가 있는지 확인")

problems = [l.strip() for l in log.splitlines()
            if re.search(r"error|warning|fail|could not|can't|not found|singular|timestep too small", l, re.I)]
if problems:
    print("\n=== ngspice 에러/경고 ===")
    for l in problems[:20]:
        print("  " + l)

if show_log:
    print("\n=== ngspice 전체 출력 ===")
    print(log)
