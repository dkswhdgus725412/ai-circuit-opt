"""
export_c.py
최적화로 찾은 제어 설정값 -> MCU 펌웨어용 C 헤더 (controller_config.h)

STM32 고급 타이머(TIM1) 기준으로 레지스터 값도 같이 계산한다.
  - ARR : PWM 주기 (엣지 정렬, ARR = f_tim / fsw - 1)
  - DTG : 데드타임 (TIMx_BDTR.DTG[7:0] 인코딩, CKD = 0 기준)
다른 MCU를 쓰면 주파수/데드타임 [Hz, ns] 매크로만 쓰면 된다.

주의: 게이트 저항(RG)은 하드웨어 값이다. 스마트 게이트 드라이버(IDRIVE 설정이 있는 칩)라면
      그 설정으로, 아니면 실제 게이트 저항 부품 값으로 반영한다.
"""

from datetime import date
from pathlib import Path


def stm32_dtg(dt_s, f_tim):
    """
    데드타임 [s] -> STM32 TIMx_BDTR.DTG 값 (실제 데드타임이 요청값 이상이 되도록 올림)
      DTG[7:5]=0xx : DT = DTG[7:0]        x tDTS          (0~127)
      DTG[7:5]=10x : DT = (64+DTG[5:0])   x 2  x tDTS
      DTG[7:5]=110 : DT = (32+DTG[4:0])   x 8  x tDTS
      DTG[7:5]=111 : DT = (32+DTG[4:0])   x 16 x tDTS
    반환: (DTG 레지스터 값, 실제 데드타임 [s])
    """
    import math
    t = 1.0 / f_tim
    n = math.ceil(dt_s / t - 1e-9)
    if n <= 127:
        return n, n * t
    n2 = math.ceil(dt_s / (2 * t) - 1e-9)
    if 64 <= n2 <= 127:
        return 0x80 | (n2 - 64), n2 * 2 * t
    n8 = math.ceil(dt_s / (8 * t) - 1e-9)
    if 32 <= n8 <= 63:
        return 0xC0 | (n8 - 32), n8 * 8 * t
    n16 = math.ceil(dt_s / (16 * t) - 1e-9)
    n16 = min(max(n16, 32), 63)
    return 0xE0 | (n16 - 32), n16 * 16 * t


def _mode_block(prefix, s, f_tim):
    arr = round(f_tim / s["FSW"]) - 1
    f_real = f_tim / (arr + 1)
    dtg, dt_real = stm32_dtg(s["DT"], f_tim)
    lines = [
        f"/* ---- {prefix} ---- */",
        f"#define {prefix}_PWM_FREQ_HZ        {f_real:.0f}u      /* AI 결과 {s['FSW']:.0f} Hz */",
        f"#define {prefix}_DEADTIME_NS        {dt_real * 1e9:.0f}u        /* AI 결과 {s['DT'] * 1e9:.1f} ns (올림) */",
        f"#define {prefix}_GATE_RES_OHM       {s['RG']:.1f}f       /* 하드웨어/IDRIVE 설정으로 반영 */",
        f"#define {prefix}_TIM_ARR            {arr}u",
        f"#define {prefix}_TIM_DTG            0x{dtg:02X}u",
        f"#define {prefix}_DUTY_REF           {s['D']:.4f}f     /* 동작점에서의 듀티 (전류 루프 초기값) */",
    ]
    if "IBRAKE" in s:
        lines.append(f"#define {prefix}_I_BRAKE_MAX_A      {s['IBRAKE']:.2f}f       "
                     f"/* 회생으로 받을 최대 제동 전류. 나머지는 마찰 브레이크 */")
    return lines


def write_header(path, settings, bom_name, f_tim=84e6, notes=None):
    """
    settings: {"DRIVE": {...}, "REGEN": {...}}  각 dict 에 FSW, DT, RG, D (+ IBRAKE)
    f_tim   : 타이머 클럭 [Hz]. STM32F4 계열 TIM1 예시 84 MHz
    """
    L = ["/*",
         " * controller_config.h",
         f" * 자동 생성: ai-circuit-opt / examples/step5_overclock.py ({date.today()})",
         f" * BOM: {bom_name}",
         " *",
         " * 시뮬레이션(ngspice + Optuna)으로 찾은 제어 설정값. 실제 보드에 넣기 전에",
         " * 반드시 저전류에서 먼저 확인할 것 (특히 데드타임: 너무 짧으면 관통전류).",
         " */",
         "#ifndef CONTROLLER_CONFIG_H",
         "#define CONTROLLER_CONFIG_H",
         "",
         f"#define CTRL_TIMER_CLOCK_HZ     {f_tim:.0f}u   /* 타이머 클럭. 보드에 맞게 확인 */",
         ""]
    for prefix, s in settings.items():
        L += _mode_block(prefix, s, f_tim) + [""]
    if notes:
        L += ["/*"] + [f" * {n}" for n in notes] + [" */", ""]
    L += ["#endif /* CONTROLLER_CONFIG_H */", ""]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(L), encoding="utf-8")
    return path
