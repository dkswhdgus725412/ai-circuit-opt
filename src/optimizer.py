"""
optimizer.py
CircuitSpec 하나를 받아서 Optuna로 자동 최적화하는 공통 엔진.

흐름 (trial 1번):
  Optuna가 변수값 제안
  -> (spec.solve 가 있으면) 목표 측정값이 나오도록 해당 변수를 자동 조정
  -> run_simulation() -> 측정값 -> 제약조건 검사 -> 점수 계산
  -> Optuna에 점수 보고 -> 다음 값 제안

점수 규칙
  - 시뮬 실패 / 측정값 없음     : 매우 낮은 점수 (FAIL_SCORE)
  - 목표값에 못 맞춤 (solve 실패): 제약 위반으로 처리
  - 제약조건 위반              : 목표값 - (1 + 10 x 위반량)  -> 만족하는 설계보다 항상 낮게
  - 제약조건 모두 만족          : 목표값 그대로 (minimize면 부호 반대)
"""

import csv
import time
from pathlib import Path

import optuna

from spice_runner import run_simulation

FAIL_SCORE = -1e6
PENALTY_WEIGHT = 10.0


def simulate(spec, values):
    """spec 의 고정값 + values 로 한 번 시뮬레이션. 실패하면 빈 dict"""
    try:
        metrics, _ = run_simulation(spec.template, {**spec.fixed, **values},
                                    timeout=spec.timeout, compat=spec.compat)
        return metrics
    except Exception:
        return {}


def solve_operating_point(spec, values):
    """
    spec.solve 변수를 할선법(secant)으로 조정해서 목표 측정값을 맞춘다.
    반환: (맞춘 값, 그때의 측정값, 성공 여부, 시뮬 횟수)
    """
    s = spec.solve
    allv = {**spec.fixed, **values}
    target = s.target_value(allv)
    tol = s.rel_tol * max(abs(target), 1e-9)
    clamp = lambda x: min(s.high, max(s.low, x))

    x0 = clamp(s.guess(allv) if s.guess else 0.5 * (s.low + s.high))
    m0 = simulate(spec, {**values, s.param: x0})
    n = 1
    if s.metric not in m0:
        return x0, m0, False, n
    if abs(m0[s.metric] - target) <= tol:
        return x0, m0, True, n

    span = s.high - s.low
    x1 = clamp(x0 + 0.02 * span if x0 + 0.02 * span <= s.high else x0 - 0.02 * span)
    m1 = simulate(spec, {**values, s.param: x1})
    n += 1
    for _ in range(s.max_iter):
        if s.metric not in m1:
            return x1, m1, False, n
        e0, e1 = m0[s.metric] - target, m1[s.metric] - target
        if abs(e1) <= tol:
            return x1, m1, True, n
        if e1 == e0:
            break
        x2 = clamp(x1 - e1 * (x1 - x0) / (e1 - e0))
        if x2 == x1:
            break
        x0, m0, x1 = x1, m1, x2
        m1 = simulate(spec, {**values, s.param: x1})
        n += 1
    ok = s.metric in m1 and abs(m1[s.metric] - target) <= tol
    return x1, m1, ok, n


def evaluate(spec, values):
    """
    변수값 하나에 대해 시뮬 -> (점수, 측정값, 제약 만족 여부)
    solve 를 쓰면 맞춘 변수값과 시뮬 횟수도 측정값 dict 에 같이 들어간다.
    """
    solved_ok = True
    if spec.solve:
        x, metrics, solved_ok, n = solve_operating_point(spec, values)
        metrics = {**metrics, spec.solve.param: x, "n_sims": n}
    else:
        metrics = simulate(spec, values)

    if any(m not in metrics for m in spec.required_metrics()):
        return FAIL_SCORE, metrics, False

    obj = metrics[spec.objective]
    score = obj if spec.direction == "maximize" else -obj

    total_violation = sum(c.violation(metrics[c.metric]) for c in spec.constraints)
    if not solved_ok:
        s = spec.solve
        target = s.target_value({**spec.fixed, **values})
        total_violation += abs(metrics[s.metric] - target) / max(abs(target), 1e-9) \
            if s.metric in metrics else 1.0
    feasible = total_violation == 0
    if not feasible:
        score -= 1.0 + PENALTY_WEIGHT * total_violation
    return score, metrics, feasible


def optimize(spec, n_trials=60, seed=0, out_csv=None, verbose=True, start_from=None):
    """
    spec 회로를 n_trials 번 시도해서 최적화.
    start_from: 첫 시도로 넣을 변수값 dict (예: 기본 설정에서 출발)
    반환값: (제약을 만족한 trial 중 가장 좋은 것 dict 또는 None, 전체 기록 list)
    """
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    sampler = optuna.samplers.TPESampler(seed=seed)
    study = optuna.create_study(direction="maximize", sampler=sampler)
    if start_from:
        study.enqueue_trial({p.name: start_from[p.name] for p in spec.params
                             if p.name in start_from})

    records = []
    best = None
    t0 = time.time()

    def objective(trial):
        nonlocal best
        values = {
            p.name: trial.suggest_float(p.name, p.low, p.high, log=p.log)
            for p in spec.params
        }
        score, metrics, feasible = evaluate(spec, values)

        rec = {"trial": trial.number, **values, **metrics,
               "feasible": feasible, "score": score}
        records.append(rec)

        if feasible and (best is None or score > best["score"]):
            best = rec
            if verbose:
                print(f"  [trial {trial.number:3d}] 새 최고 기록  "
                      f"{spec.objective} = {metrics[spec.objective]:.4f}")
        return score

    if verbose:
        print(f"[{spec.name}] 최적화 시작: {n_trials} trials")
    study.optimize(objective, n_trials=n_trials)

    if verbose:
        n_ok = sum(r["feasible"] for r in records)
        print(f"[{spec.name}] 완료: {time.time() - t0:.0f}초, "
              f"제약 만족 {n_ok}/{len(records)}")

    if out_csv:
        save_csv(records, out_csv)
    return best, records


def save_csv(records, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = []
    for r in records:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(records)
