"""
5단계: 부품 목록(BOM)만 넣으면 제어기 설정을 자동으로 찾는 "오버클럭" 최적화

실행 (가상환경 켠 상태에서):
  python examples/step5_overclock.py                              예시 BOM, 모드별 80회
  python examples/step5_overclock.py circuits/우리팀_bom.json 120  다른 BOM, 120회

하는 일
  1. BOM -> 구동/회생 회로 템플릿 자동 생성, 탐색 범위와 안전 제약 자동 설정
  2. 사람의 보수적 기본 설정(baseline) 성능 측정
  3. 구동 모드 최적화: PWM 주파수, 데드타임, 게이트 저항 (듀티는 전류 루프가 자동 조정)
  4. 회생 모드 최적화
       a. 같은 제동 전류에서 스위칭 설정만 최적화 (설정의 순수 효과)
       b. 회생 제동 전류까지 포함해서 안전 한계 안에서 회수 전력 최대 (오버클럭)
       c. b 에서 찾은 제동 전류로 스위칭 설정 다듬기
  5. 하드웨어가 실제로 낼 수 있는 값으로 반올림 (타이머 레지스터, 표준 저항값) 후 재검증
  6. 스트레스 테스트: 모터 발열, 배터리 전압이 가혹한 조건에서 한계를 지키는지 확인
  7. 결과표(CSV), 그래프(PNG), 제어기용 C 헤더(controller_config.h) 저장
"""

import csv
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from export_c import stm32_dtg, write_header
from halfbridge import (auto_ranges, baseline_values, load_bom, make_spec,
                        stressed_bom)
from optimizer import evaluate, optimize, save_csv

BOM_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "circuits" / "bom_example.json"
N_TRIALS = int(sys.argv[2]) if len(sys.argv) > 2 else 80
F_TIM = 84e6          # 제어기 타이머 클럭 [Hz] (STM32F4 TIM1 예시)
SEED = 0
OUT = ROOT / "results" / "step5"
OUT.mkdir(parents=True, exist_ok=True)

E12 = [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2]


def e12_nearest(x):
    d = 10 ** math.floor(math.log10(x))
    c = [v * d for v in E12] + [10 * d]
    return min(c, key=lambda v: abs(math.log(v / x)))


def quantize(v):
    """AI 결과 -> 하드웨어가 실제로 낼 수 있는 값"""
    q = dict(v)
    arr = round(F_TIM / v["FSW"]) - 1
    q["FSW"] = F_TIM / (arr + 1)
    q["DT"] = stm32_dtg(v["DT"], F_TIM)[1]
    q["RG"] = e12_nearest(v["RG"])
    if "IBRAKE" in v:
        q["IBRAKE"] = math.floor(v["IBRAKE"] * 20) / 20   # 0.05 A 단위로 내림 (안전 쪽)
    return q


def knobs(v, spec):
    return {p.name: v[p.name] for p in spec.params}


def line(title, m, v):
    parts = [f"{title:<24s}",
             f"FSW {v['FSW'] / 1e3:6.1f}k", f"DT {v['DT'] * 1e9:6.1f}n", f"RG {v['RG']:5.1f}"]
    if "IBRAKE" in v:
        parts.append(f"Ibrake {v['IBRAKE']:4.2f}A")
    parts.append(f"D {m.get('D', float('nan')):.3f}")
    return "  ".join(parts)


bom = load_bom(BOM_PATH)
print("=" * 78)
print(f"BOM: {bom.get('name')}")
print("=" * 78)
summary = []


def record(mode, label, v, m, ok):
    row = {"모드": mode, "설정": label, "조건 만족": "O" if ok else "X",
           "FSW [kHz]": round(v["FSW"] / 1e3, 2), "DT [ns]": round(v["DT"] * 1e9, 1),
           "RG [ohm]": round(v["RG"], 2), "IBRAKE [A]": round(v.get("IBRAKE", float("nan")), 2),
           "D": round(m.get("D", float("nan")), 4),
           "효율 [%]": round(m.get("eff", float("nan")) * 100, 2),
           "인버터 손실 [mW]": round(m.get("ploss_inv", float("nan")) * 1e3, 1),
           "회수 전력 [W]": round(m.get("prec", float("nan")), 3),
           "충전 전류 [A]": round(m.get("ichg", float("nan")), 3),
           "버스 최대 [V]": round(m.get("vbus_max", float("nan")), 3),
           "모터 피크 [A]": round(m.get("im_peak", float("nan")), 3),
           "MOSFET 피크 [A]": round(max(m.get("id1_max", float("nan")), m.get("id2_max", float("nan"))), 2)}
    summary.append(row)
    return row


def violations(spec, m):
    out = []
    for c in spec.constraints:
        val = m.get(c.metric)
        if val is None:
            out.append(f"{c.metric}: 측정 실패")
        elif c.violation(val) > 0:
            lim = c.max if c.max is not None else c.min
            out.append(f"{c.metric} = {val:.3f} (한계 {lim:.3f})")
    return out


t_all = time.time()
final = {}

# ------------------------------------------------------------------ 구동
for mode in ("drive", "regen"):
    print(f"\n### {('구동' if mode == 'drive' else '회생제동')} 모드")
    for w in auto_ranges(bom, mode)[1]:
        print("  [범위 자동 설정] " + w)

spec_d = make_spec(bom, "drive")
base_d = baseline_values(bom, "drive")
_, m_bd, ok_bd = evaluate(spec_d, base_d)
record("구동", "사람 기본 설정", base_d, m_bd, ok_bd)

print(f"\n[구동] 최적화 {N_TRIALS}회 ...")
best_d, rec_d = optimize(spec_d, N_TRIALS, SEED, OUT / "drive_trials.csv",
                         verbose=False, start_from=base_d)
ai_d = knobs(best_d, spec_d)
record("구동", "AI", ai_d, best_d, True)

q_d = quantize(ai_d)
_, m_qd, ok_qd = evaluate(spec_d, q_d)
record("구동", "AI (하드웨어 반올림)", q_d, m_qd, ok_qd)
final["DRIVE"] = {**q_d, "D": m_qd["D"]}

# ------------------------------------------------------------------ 회생
spec_r = make_spec(bom, "regen")
base_r = baseline_values(bom, "regen")
_, m_br, ok_br = evaluate(spec_r, base_r)
record("회생", "사람 기본 설정", base_r, m_br, ok_br)

print(f"[회생 a] 같은 제동 전류({base_r['IBRAKE']} A)에서 스위칭 설정만 최적화 ...")
spec_ra = make_spec(bom, "regen", fixed={"IBRAKE": base_r["IBRAKE"]})
best_ra, rec_ra = optimize(spec_ra, N_TRIALS, SEED, OUT / "regen_same_current_trials.csv",
                           verbose=False, start_from=base_r)
v_ra = {**knobs(best_ra, spec_ra), "IBRAKE": base_r["IBRAKE"]}
record("회생", "AI (같은 제동 전류)", v_ra, best_ra, True)

print("[회생 b] 제동 전류까지 포함해서 회수 전력 최대 (안전 한계 안에서) ...")
best_rb, rec_rb = optimize(spec_r, N_TRIALS, SEED, OUT / "regen_full_trials.csv",
                           verbose=False, start_from=base_r)
v_rb = knobs(best_rb, spec_r)


def push_to_limit(spec, v, name, hi, steps=8):
    """
    오버클럭처럼 한계까지 밀기: 다른 설정은 고정하고 name 변수를 조건을 만족하는 최대값까지
    이분 탐색으로 올린다 (단조 증가하는 목표일 때만 사용)
    """
    lo = v[name]
    _, m_hi, ok_hi = evaluate(spec, {**v, name: hi})
    if ok_hi:
        return hi, m_hi
    best_m = evaluate(spec, v)[1]
    for _ in range(steps):
        mid = 0.5 * (lo + hi)
        _, m, ok = evaluate(spec, {**v, name: mid})
        if ok:
            lo, best_m = mid, m
        else:
            hi = mid
    return lo, best_m


ib_cap = next(p.high for p in spec_r.params if p.name == "IBRAKE")
ib_push, m_push = push_to_limit(spec_r, v_rb, "IBRAKE", ib_cap)
print(f"[회생 b+] 한계까지 밀기: 제동 전류 {v_rb['IBRAKE']:.2f} -> {ib_push:.2f} A "
      f"(회수 전력 {best_rb['prec']:.2f} -> {m_push['prec']:.2f} W)")
if m_push["prec"] > best_rb["prec"]:
    v_rb, best_rb = {**v_rb, "IBRAKE": ib_push}, {**m_push, **v_rb, "IBRAKE": ib_push}

print(f"[회생 c] 제동 전류 {v_rb['IBRAKE']:.2f} A 고정, 스위칭 설정 다듬기 ...")
spec_rc = make_spec(bom, "regen", fixed={"IBRAKE": v_rb["IBRAKE"]})
best_rc, rec_rc = optimize(spec_rc, N_TRIALS // 2, SEED + 1, OUT / "regen_refine_trials.csv",
                           verbose=False, start_from=v_rb)
if best_rc and best_rc["prec"] >= best_rb["prec"]:
    v_r, m_r = {**knobs(best_rc, spec_rc), "IBRAKE": v_rb["IBRAKE"]}, best_rc
else:
    v_r, m_r = v_rb, best_rb
record("회생", "AI (오버클럭)", v_r, m_r, True)

q_r = quantize(v_r)
_, m_qr, ok_qr = evaluate(spec_r, q_r)
record("회생", "AI (하드웨어 반올림)", q_r, m_qr, ok_qr)
final["REGEN"] = {**q_r, "D": m_qr["D"]}

# ------------------------------------------------------------------ 스트레스 테스트
print("\n### 스트레스 테스트 (하드웨어 반올림 설정 그대로, 가혹한 조건)")
st = bom.get("stress_test", {})
stress_notes = []
for mode, q, label in (("drive", q_d, "구동"), ("regen", q_r, "회생")):
    sb = stressed_bom(bom, mode)
    sspec = make_spec(sb, mode)
    _, m_s, ok_s = evaluate(sspec, q)
    cond = f"모터 R x{st.get('motor_r_scale', 1)}, 배터리 OCV {sb['operating_points'][mode].get('vocv', sb['battery']['vocv_nominal'])} V"
    record(label, f"스트레스 ({cond})", q, m_s, ok_s)
    v = violations(sspec, m_s)
    msg = f"  {label}: {cond} -> " + ("통과" if ok_s else "실패: " + ", ".join(v))
    print(msg)
    stress_notes.append(msg.strip())

    # 회생에서 실패하면, 그 조건에서 안전한 제동 전류 상한을 찾아준다 (제어기 디레이팅용)
    if mode == "regen" and not ok_s:
        lo, hi = bom["operating_points"]["regen"]["i_brake_min"], q["IBRAKE"]
        safe = None
        for _ in range(7):
            mid = 0.5 * (lo + hi)
            _, mm, okm = evaluate(sspec, {**q, "IBRAKE": mid})
            if okm:
                safe, lo = mid, mid
            else:
                hi = mid
        if safe:
            safe = math.floor(safe * 20) / 20
            _, mm, okm = evaluate(sspec, {**q, "IBRAKE": safe})
            record(label, f"스트레스 + 디레이팅 ({safe:.2f} A)", {**q, "IBRAKE": safe}, mm, okm)
            final["REGEN"]["IBRAKE_DERATED"] = safe
            msg = (f"  -> 이 조건에서는 제동 전류를 {safe:.2f} A 이하로 낮추면 통과 "
                   f"(제어기에서 배터리 전압이 높을 때 회생 전류를 줄이는 로직 필요)")
            print(msg)
            stress_notes.append(msg.strip())

# ------------------------------------------------------------------ 결과 출력
print("\n" + "=" * 78)
print("결과")
print("=" * 78)
cols = ["모드", "설정", "조건 만족", "FSW [kHz]", "DT [ns]", "RG [ohm]", "IBRAKE [A]",
        "효율 [%]", "인버터 손실 [mW]", "회수 전력 [W]", "모터 피크 [A]", "MOSFET 피크 [A]"]
w = {c: max(len(c), *(len(str(r[c])) for r in summary)) for c in cols}
print("  ".join(c.ljust(w[c]) for c in cols))
for r in summary:
    print("  ".join(str(r[c]).ljust(w[c]) for c in cols))

with open(OUT / "summary.csv", "w", newline="", encoding="utf-8-sig") as f:
    wr = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
    wr.writeheader()
    wr.writerows(summary)

dl = (m_qd["ploss_inv"] / m_bd["ploss_inv"] - 1) * 100
print(f"\n[구동] 효율 {m_bd['eff'] * 100:.2f} -> {m_qd['eff'] * 100:.2f} % "
      f"({(m_qd['eff'] - m_bd['eff']) * 100:+.2f} %p), 인버터 손실 {dl:+.0f} %")
rl = (best_ra["ploss_inv"] / m_br["ploss_inv"] - 1) * 100
print(f"[회생] 같은 제동 전류: 효율 {(best_ra['eff'] - m_br['eff']) * 100:+.2f} %p, 인버터 손실 {rl:+.0f} %")
print(f"[회생] 오버클럭: 회수 전력 {m_br['prec']:.2f} -> {m_qr['prec']:.2f} W "
      f"(x{m_qr['prec'] / m_br['prec']:.2f}), 제동 중 회생 비율 "
      f"{base_r['IBRAKE'] / bom['operating_points']['regen']['i_brake_demand'] * 100:.0f} -> "
      f"{q_r['IBRAKE'] / bom['operating_points']['regen']['i_brake_demand'] * 100:.0f} %")
print(f"\n전체 시간 {time.time() - t_all:.0f} 초")

# ------------------------------------------------------------------ C 헤더
hdr = write_header(OUT / "controller_config.h", final, bom.get("name", BOM_PATH.name),
                   f_tim=F_TIM, notes=["스트레스 테스트 결과:"] + stress_notes)
if "IBRAKE_DERATED" in final["REGEN"]:
    txt = Path(hdr).read_text(encoding="utf-8")
    txt = txt.replace("#endif /* CONTROLLER_CONFIG_H */",
                      f"#define REGEN_I_BRAKE_DERATED_A    {final['REGEN']['IBRAKE_DERATED']:.2f}f  "
                      f"/* 배터리 전압이 높을 때(스트레스 조건) 회생 전류 상한 */\n\n"
                      "#endif /* CONTROLLER_CONFIG_H */")
    Path(hdr).write_text(txt, encoding="utf-8")
print(f"제어기 설정 파일: {hdr.relative_to(ROOT)}")

# ------------------------------------------------------------------ 그래프
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError:
    print("(matplotlib 이 없어서 그래프는 건너뜀)")
    sys.exit(0)

INK, INK2, MUTED = "#0b0b0b", "#52514e", "#898781"
GRID, AXIS, SURFACE = "#e1e0d9", "#c3c2b7", "#fcfcfb"
BASE_C, AI_C = "#898781", "#2a78d6"

fig, axes = plt.subplots(1, 3, figsize=(11, 4), dpi=150)
fig.patch.set_facecolor(SURFACE)
panels = [
    ("Drive: inverter loss (mW)", ["Baseline", "AI"],
     [m_bd["ploss_inv"] * 1e3, m_qd["ploss_inv"] * 1e3], "{:.0f}"),
    ("Regen, same 1 A: inverter loss (mW)", ["Baseline", "AI"],
     [m_br["ploss_inv"] * 1e3, best_ra["ploss_inv"] * 1e3], "{:.0f}"),
    ("Regen: recovered power (W)", ["Baseline\n1 A", f"AI\n{q_r['IBRAKE']:.2f} A"],
     [m_br["prec"], m_qr["prec"]], "{:.2f}"),
]
for ax, (title, labels, vals, fmt) in zip(axes, panels):
    ax.set_facecolor(SURFACE)
    bars = ax.bar(labels, vals, color=[BASE_C, AI_C], width=0.55, edgecolor=SURFACE, linewidth=2)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height(), fmt.format(v),
                ha="center", va="bottom", color=INK, fontsize=10)
    ax.set_title(title, loc="left", color=INK, fontsize=10, pad=10)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.set_ylim(0, max(vals) * 1.2)
fig.text(0.01, 0.01, "AI values are after rounding to hardware-realizable settings (timer registers, E12 resistors).",
         color=MUTED, fontsize=8)
fig.tight_layout(rect=(0, 0.04, 1, 1))
fig.savefig(OUT / "step5_overclock.png", facecolor=SURFACE)
print(f"그래프: {(OUT / 'step5_overclock.png').relative_to(ROOT)}")
