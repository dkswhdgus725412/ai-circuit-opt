"""
circuit_spec.py
회로 하나를 최적화 엔진에 넘기기 위한 '회로 정의' 형식 (팀 공통).

회로 하나 = 템플릿 파일 + 변수 범위 + 제약조건 + 최적화 목표

컨버터 담당, 모터 담당 모두 이 형식으로 자기 회로를 정의하면
optimizer.py 하나를 그대로 같이 쓸 수 있다.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional


@dataclass
class Param:
    """AI가 바꿔볼 설계 변수 하나"""
    name: str            # 템플릿의 {{이름}} 과 같아야 함
    low: float
    high: float
    log: bool = False    # 값 범위가 몇 배씩 차이나면(L, C, 주파수) True 추천
    unit: str = ""


@dataclass
class Constraint:
    """반드시 지켜야 하는 조건 (안전 한계 등). min/max 중 필요한 것만 쓰면 됨"""
    metric: str                      # .meas 이름
    min: Optional[float] = None
    max: Optional[float] = None

    def violation(self, value):
        """얼마나 넘었는지 (0이면 만족). 크기 비교가 되도록 상대값으로 계산"""
        v = 0.0
        if self.min is not None and value < self.min:
            v += (self.min - value) / max(abs(self.min), 1e-12)
        if self.max is not None and value > self.max:
            v += (value - self.max) / max(abs(self.max), 1e-12)
        return v


@dataclass
class Solve:
    """
    AI가 고르지 않고, 목표 측정값이 나오도록 자동으로 맞추는 변수 (제어 루프 역할).
    예) 모터 전류가 2.0 A가 되도록 듀티 D를 자동 조정
        -> 실제 제어기의 전류 제어 루프가 하는 일과 같다.

    target 은 숫자 또는 '변수값 dict -> 숫자' 함수 (예: 제동 전류 변수에 따라 목표가 바뀔 때)
    guess  는 첫 추정값을 돌려주는 함수 (없으면 범위 가운데)
    """
    param: str
    metric: str
    target: object
    low: float
    high: float
    guess: Optional[Callable] = None
    rel_tol: float = 0.005           # 목표의 0.5 % 안에 들어오면 성공
    max_iter: int = 8

    def target_value(self, values):
        return self.target(values) if callable(self.target) else self.target


@dataclass
class CircuitSpec:
    name: str
    template: Path
    params: list
    objective: str                   # 최적화할 .meas 이름
    direction: str = "maximize"      # "maximize" 또는 "minimize"
    constraints: list = field(default_factory=list)
    compat: Optional[str] = None     # PSpice 모델을 쓰면 "psa", LTspice 모델이면 "lta"
    timeout: float = 120             # 시뮬 1회 제한시간 [초], 넘으면 탈락 처리
    solve: Optional[Solve] = None    # 자동으로 맞출 변수 (없으면 사용 안 함)
    fixed: dict = field(default_factory=dict)  # 템플릿에 항상 같은 값으로 넣을 변수

    def required_metrics(self):
        names = {self.objective} | {c.metric for c in self.constraints}
        return sorted(names)
