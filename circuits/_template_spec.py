"""
새 회로 정의 템플릿 (이 파일을 복사해서 이름 바꿔 쓰기)
  예: circuits/motor_hbridge_spec.py

채울 것
  1. template   : 회로 템플릿 파일 이름
  2. params     : AI가 바꿔볼 변수 (템플릿의 {{이름}} 과 똑같이)
  3. objective  : 최적화할 .meas 이름 + maximize / minimize
  4. constraints: 반드시 지킬 조건 (안전 한계)
  5. compat     : 부품 모델이 PSpice용이면 "psa", LTspice용이면 "lta", 아니면 None
"""

from pathlib import Path

from circuit_spec import CircuitSpec, Constraint, Param

HERE = Path(__file__).resolve().parent

NEW_SPEC = CircuitSpec(
    name="new_circuit",
    template=HERE / "_template.cir",

    params=[
        Param("RG",   1.0,  100.0, log=True, unit="ohm"),
        Param("FPWM", 5e3,  50e3,  log=True, unit="Hz"),
    ],

    objective="eff",
    direction="maximize",

    constraints=[
        Constraint("imax", max=4.0),     # 모터/드라이버 최대 전류 4.0 A
        # Constraint("vmax", max=4.20),  # 배터리 최대 충전전압
    ],

    compat=None,
    timeout=120,
)
