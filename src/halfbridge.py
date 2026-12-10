"""
halfbridge.py
부품 목록(BOM, json 파일) -> 하프브리지 모터 구동/회생제동 회로 템플릿 + 회로 정의(CircuitSpec)

회로 구조 (구동과 회생제동이 같은 회로, 전류 방향만 반대)

    배터리(OCV + 내부저항) -- 버스 커패시터 -- 하프브리지(MOSFET 2개) -- 모터(L, R, 역기전력)

  - 구동 (drive) : 하이사이드 듀티로 모터 평균전압을 만든다 (동기식 buck 동작)
  - 회생 (regen) : 모터 역기전력이 평균전압보다 높아서 전류가 배터리로 거꾸로 흐른다
                   (같은 스위치가 동기식 boost 로 동작)

"오버클럭" 구조
  - 부품(BOM)은 고정
  - AI가 바꾸는 것 = 제어기 설정값
        FSW    PWM 주파수
        DT     데드타임
        RG     게이트 구동 세기 (게이트 저항으로 표현, 스마트 게이트 드라이버의 IDRIVE 설정에 해당)
        IBRAKE 회생제동 전류 명령 (회생 모드만)
  - 듀티 D 는 AI가 고르지 않는다. 목표 전류가 나오도록 자동으로 맞춘다 (= 전류 제어 루프)
  - 부품 한계(전류, 전압, 배터리 충전 한계)는 제약조건으로 자동 설정
"""

import json
import math
from pathlib import Path

from circuit_spec import CircuitSpec, Constraint, Param, Solve

ROOT = Path(__file__).resolve().parent.parent
GENERATED = ROOT / "circuits" / "generated"
VT = 0.02585  # 열전압 [V] (27 C)


# ---------------------------------------------------------------- BOM 읽기
def load_bom(path):
    bom = json.loads(Path(path).read_text(encoding="utf-8"))
    bom["_path"] = str(Path(path).resolve())
    return bom


# ---------------------------------------------------------------- MOSFET 모델
def mosfet_model_lines(mos, name="NMOD"):
    """
    데이터시트 기본값 -> ngspice VDMOS 모델 (근사)
      rds_on(@rds_on_at_vgs) : 채널 50 %, 드레인 30 %, 소스 20 % 로 나눔
      ciss, crss, coss       : Cgs = ciss - crss, Cgd 는 crss 기준 비선형 근사
      body_diode_vf          : 1 A 에서 이 전압이 나오도록 Is 계산
    제조사 SPICE 모델이 있으면 bom 의 mosfet.spice_model 로 그걸 쓴다.
    """
    sm = mos.get("spice_model")
    if sm:
        return [f'.include {sm["file"]}'], sm["name"], bool(sm.get("subckt", True))

    rds = mos["rds_on"]
    vov = mos["rds_on_at_vgs"] - mos["vth"]
    kp = 1.0 / (0.5 * rds * vov)
    cgs = max(mos["ciss"] - mos["crss"], 1e-12)
    cjo = max(mos["coss"] - mos["crss"], 1e-12)
    n = 1.0
    is_ = 1.0 / (math.exp(mos["body_diode_vf"] / (n * VT)) - 1)
    line = (f".model {name} VDMOS(Vto={mos['vth']} Kp={kp:.4g} Lambda=0.02 "
            f"Rd={0.3 * rds:.4g} Rs={0.2 * rds:.4g} Rg=1 "
            f"Cgs={cgs:.4g} Cgdmax={4 * mos['crss']:.4g} Cgdmin={0.5 * mos['crss']:.4g} A=0.5 "
            f"Cjo={cjo:.4g} Is={is_:.4g} N={n} Rb=10m tt={mos.get('trr', 20e-9):.4g} "
            f"ksubthres=0.1 mtriode=1)")
    return [line], name, False


# ---------------------------------------------------------------- 템플릿 생성
def build_template(bom, mode):
    """mode = 'drive' 또는 'regen'. 회로 템플릿 텍스트를 만든다."""
    assert mode in ("drive", "regen")
    bat, cap, mos, mot, gd = (bom["battery"], bom["bus_capacitor"], bom["mosfet"],
                              bom["motor"], bom["gate_driver"])
    op = bom["operating_points"][mode]
    vocv = op.get("vocv", bat["vocv_nominal"])

    model_lines, mname, is_subckt = mosfet_model_lines(mos)
    prefix = "X" if is_subckt else "M"

    if mode == "drive":
        i0 = f"{op['i_motor']}"
        header = f"* 구동 모드: 역기전력 {op['emf']} V, 모터 전류 목표 {op['i_motor']} A"
        extra_param = ""
    else:
        i0 = "{-ibrake}"
        header = (f"* 회생 모드: 역기전력 {op['emf']} V, 배터리 OCV {vocv} V, "
                  f"제동 요구 {op['i_brake_demand']} A 중 회생으로 받는 전류 = IBRAKE (AI 변수, "
                  f"나머지는 마찰 브레이크)")
        extra_param = ".param ibrake={{IBRAKE}}"

    L = []
    L += [f"* {bom.get('name', 'half-bridge')} ({mode})",
          "* 이 파일은 src/halfbridge.py 가 BOM 으로 자동 생성함. 직접 고치지 말 것",
          header,
          "* AI 변수: {{FSW}} PWM 주파수, {{DT}} 데드타임, {{RG}} 게이트 저항"
          + (", {{IBRAKE}} 제동 전류" if mode == "regen" else ""),
          "* 자동 조정: {{D}} 하이사이드 듀티 (목표 전류가 나오도록)",
          ""]
    L += model_lines
    L += [".param fsw={{FSW}} dt={{DT}} rg={{RG}} duty={{D}}",
          extra_param,
          f".param vdrv={gd['vdrv']} tr=5n",
          f".param vocv={vocv} rint={bat['rint']} emf={op['emf']}",
          f".param rm={mot['r']} lm={mot['l']}",
          "* 측정 구간은 PWM 주기의 정수배 (아니면 L, C 저장에너지 변화가 평균전력에 섞임)",
          ".param T={1/fsw}",
          ".param tset={T*ceil(2m/T)}",
          ".param tend={tset+T*max(ceil(1m/T),10)}",
          "",
          "* 배터리 + 버스 커패시터",
          "Vocv bint 0 DC {vocv}",
          "Rint bint bus {rint}",
          f"Cbus bus cb {cap['c']} ic={{vocv}}",
          f"Resr cb 0 {cap['esr']}",
          "",
          "* 하프브리지 (Vsd1, Vsd2 는 MOSFET 전류 측정용 0 V 전원)",
          "Vsd1 bus d1 0",
          f"{prefix}1 d1 gh sw {mname}",
          "Vsd2 sw d2 0",
          f"{prefix}2 d2 gl 0 {mname}",
          "* 게이트 구동: 상보 PWM + 데드타임 (하이사이드는 sw 기준 플로팅 구동)",
          "Vgh ghd sw PULSE(0 {vdrv} 0 {tr} {tr} {max(duty*T-dt-tr,1n)} {T})",
          "Rgh ghd gh {rg}",
          "Vgl gld 0 PULSE(0 {vdrv} {duty*T} {tr} {tr} {max(T-duty*T-dt-tr,1n)} {T})",
          "Rgl gld gl {rg}",
          "",
          "* 모터 (권선 L, R + 역기전력)",
          f"Lm sw m1 {{lm}} ic={i0}",
          "Rm m1 m2 {rm}",
          "Vemf m2 0 DC {emf}",
          "",
          "* 전력/전류 측정용",
          "Bpbat pbat 0 V=-v(bint)*i(Vocv)",
          "Bpmech pmech 0 V=v(m2)*i(Vemf)",
          "Bpterm pterm 0 V=v(sw)*i(Vemf)",
          "Bpdrv pdrv 0 V=-v(ghd,sw)*i(Vgh)-v(gld)*i(Vgl)",
          "Bibat ibat 0 V=-i(Vocv)",
          "Bimabs imabs 0 V=abs(i(Vemf))",
          "",
          ".options method=gear",
          ".tran {T/400} {tend} 0 {T/200} uic",
          ".save v(pbat) v(pmech) v(pterm) v(pdrv) v(ibat) v(imabs) v(bus) "
          "i(Vemf) i(Vsd1) i(Vsd2)",
          "",
          "* 정상상태 구간만 측정",
          ".meas tran pbat AVG v(pbat) FROM={tset} TO={tend}",
          ".meas tran pmech AVG v(pmech) FROM={tset} TO={tend}",
          ".meas tran pterm AVG v(pterm) FROM={tset} TO={tend}",
          ".meas tran pdrv AVG v(pdrv) FROM={tset} TO={tend}",
          ".meas tran ibat AVG v(ibat) FROM={tset} TO={tend}",
          ".meas tran im AVG i(Vemf) FROM={tset} TO={tend}",
          ".meas tran ipp PP i(Vemf) FROM={tset} TO={tend}",
          ".meas tran im_peak MAX v(imabs) FROM={tset} TO={tend}",
          ".meas tran id1_max MAX i(Vsd1) FROM={tset} TO={tend}",
          ".meas tran id2_max MAX i(Vsd2) FROM={tset} TO={tend}",
          ".meas tran vbus_max MAX v(bus) FROM={tset} TO={tend}",
          ".meas tran ploss_inv PARAM='pbat+pdrv-pterm'"]
    if mode == "drive":
        L += [".meas tran eff PARAM='pmech/(pbat+pdrv)'",
              ".meas tran eff_inv PARAM='pterm/(pbat+pdrv)'"]
    else:
        L += [".meas tran prec PARAM='-pbat'",
              ".meas tran ichg PARAM='-ibat'",
              ".meas tran eff PARAM='-pbat/(-pmech+pdrv)'"]
    L += [".end", ""]
    return "\n".join(l for l in L if l is not None)


def write_template(bom, mode, out_dir=GENERATED):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # 제조사 모델 파일을 쓰면 상대경로가 BOM 파일 기준이 되도록 템플릿을 BOM 옆 폴더에 둔다
    path = out_dir / f"{Path(bom['_path']).stem}_{mode}.cir"
    text = build_template(bom, mode)
    sm = bom["mosfet"].get("spice_model")
    if sm and not Path(sm["file"]).is_absolute():
        abs_model = (Path(bom["_path"]).parent / sm["file"]).resolve()
        text = text.replace(f'.include {sm["file"]}', f'.include "{abs_model.as_posix()}"')
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- 범위 자동 설정
def auto_ranges(bom, mode):
    """
    부품 값과 동작점으로 AI 탐색 범위를 자동으로 정한다 (규칙 기반).
    나중에 LLM 레이어가 들어갈 자리. 반환: (범위 dict, 이유 목록)
    """
    gd, mot, bat = bom["gate_driver"], bom["motor"], bom["battery"]
    op = bom["operating_points"][mode]
    vbus = op.get("vocv", bat["vocv_nominal"])
    why = []

    # PWM 주파수 하한: 모터 전류 리플이 목표 전류의 40 % 이하가 되도록
    # (회생은 제동 전류 범위의 가운데 값 기준)
    if mode == "drive":
        i_ref = op["i_motor"]
    else:
        i_ref = 0.5 * (op["i_brake_min"] + op["i_brake_demand"])
    f_ripple = vbus * 0.25 / (mot["l"] * 0.4 * max(i_ref, 0.1))
    fsw_min = max(gd["fsw_min"], f_ripple)
    why.append(f"FSW 하한 {fsw_min / 1e3:.1f} kHz: 드라이버 하한 {gd['fsw_min'] / 1e3:.0f} kHz 와 "
               f"리플 40 % 조건 ({f_ripple / 1e3:.1f} kHz) 중 큰 값")
    if bom.get("constraints", {}).get("inaudible", False):
        fsw_min = max(fsw_min, 20e3)
        why.append("FSW 하한 20 kHz: 가청 소음 방지 옵션")
    fsw_max = gd["fsw_max"]

    ranges = {"FSW": (fsw_min, fsw_max), "DT": (gd["dt_min"], gd["dt_max"]),
              "RG": (gd["rg_min"], gd["rg_max"])}
    why.append(f"DT {gd['dt_min'] * 1e9:.0f}~{gd['dt_max'] * 1e9:.0f} ns, "
               f"RG {gd['rg_min']}~{gd['rg_max']} ohm: 게이트 드라이버 설정 범위")

    if mode == "regen":
        k = 1.0 - bom.get("constraints", {}).get("current_margin", 0.0)
        ib_max = min(op["i_brake_demand"], k * mot["i_max"])
        ranges["IBRAKE"] = (op["i_brake_min"], ib_max)
        why.append(f"IBRAKE {op['i_brake_min']}~{ib_max:.2f} A: 제동 요구 전류와 모터 최대 전류(여유 반영) 중 작은 값 "
                   f"(회생으로 못 받는 나머지는 마찰 브레이크가 담당)")
    return ranges, why


# ---------------------------------------------------------------- 회로 정의 생성
def make_spec(bom, mode, fixed=None):
    """
    BOM -> CircuitSpec.
    fixed: AI 변수 대신 고정할 값 (예: {"IBRAKE": 1.0} 이면 제동 전류는 고정하고 나머지만 최적화)
    """
    fixed = dict(fixed or {})
    bat, mos, mot = bom["battery"], bom["mosfet"], bom["motor"]
    op = bom["operating_points"][mode]
    vocv = op.get("vocv", bat["vocv_nominal"])
    r_path = mot["r"] + mos["rds_on"]
    ranges, _ = auto_ranges(bom, mode)

    params = [Param(n, lo, hi, log=(n != "IBRAKE"))
              for n, (lo, hi) in ranges.items() if n not in fixed]

    # 부품 한계 -> 제약조건 (자동). 전류 한계에는 안전 여유를 남긴다
    k = 1.0 - bom.get("constraints", {}).get("current_margin", 0.0)
    cons = [Constraint("im_peak", max=k * mot["i_max"]),
            Constraint("id1_max", max=k * mos["id_pulse_max"]),
            Constraint("id2_max", max=k * mos["id_pulse_max"]),
            Constraint("vbus_max", max=min(0.8 * mos["vds_max"],
                                           bat["v_charge_max"] if mode == "regen" else 1e9))]
    if mode == "drive":
        cons.append(Constraint("ibat", max=k * bat["i_discharge_max"]))
        target = op["i_motor"]
        guess = lambda v: (op["emf"] + op["i_motor"] * r_path) / vocv
        objective = "eff"
    else:
        cons.append(Constraint("ichg", max=k * bat["i_charge_max"]))
        target = lambda v: -v["IBRAKE"]
        guess = lambda v: (op["emf"] - v["IBRAKE"] * r_path) / vocv
        objective = "prec"

    return CircuitSpec(
        name=f"{Path(bom['_path']).stem}_{mode}",
        template=write_template(bom, mode),
        params=params,
        objective=objective,
        direction="maximize",
        constraints=cons,
        compat=bom.get("simulator_compat"),
        timeout=120,
        solve=Solve("D", "im", target, 0.03, 0.97, guess=guess),
        fixed=fixed,
    )


def baseline_values(bom, mode):
    """사람이 흔히 쓰는 보수적인 기본 설정 (BOM 의 baseline_settings)"""
    b = bom["baseline_settings"]
    v = {"FSW": b["fsw"], "DT": b["dt"], "RG": b["rg"]}
    if mode == "regen":
        v["IBRAKE"] = b["i_brake"]
    return v


def stressed_bom(bom, mode):
    """스트레스 테스트용 BOM: 모터 저항 증가(발열), 배터리 전압을 가혹한 쪽으로"""
    import copy
    st = bom.get("stress_test", {})
    b = copy.deepcopy(bom)
    b["motor"]["r"] *= st.get("motor_r_scale", 1.0)
    key = "regen_vocv" if mode == "regen" else "drive_vocv"
    if key in st:
        b["operating_points"][mode]["vocv"] = st[key]
    b["_path"] = str(Path(bom["_path"]).with_name(Path(bom["_path"]).stem + "_stress.json"))
    return b
