# AI 기반 회로 자동 설계 최적화

회생제동 기반 배터리-모터 통합 구동 시스템의 컨버터 / 모터 구동회로 설계 파라미터를
ngspice + Optuna (+ LLM)로 자동 최적화하는 프로젝트.

최종 목표: 부품 목록(BOM)을 넣으면, 그 부품으로 낼 수 있는 최대 효율이 나오도록
제어기 설정값(PWM 주파수, 데드타임, 게이트 구동, 회생 전류)을 안전 한계 안에서
자동으로 찾는 것 (컴퓨터 오버클럭과 같은 개념).

## 진행 단계

- [x] 1단계: Python에서 ngspice 실행하고 측정값 받아오기
- [x] 2단계: 기본 buck 컨버터로 Optuna 최적화 루프 완성
- [x] 3단계: baseline(손계산 설계)과 AI 결과 비교
- [ ] 4단계: 팀원 실제 회로(컨버터 / 모터 구동)로 교체 (넣는 구조는 준비 완료)
- [x] 5단계: BOM 입력 -> 제어기 설정 자동 최적화 ("오버클럭"), C 헤더 출력
- [ ] 6단계: LLM 레이어 (지금은 규칙 기반 범위 자동 설정이 그 자리에 있음)
- [ ] 7단계: 실제 보드 검증, 보드 위 자동 튜닝 (온라인)

## 폴더 구조

```
ai-circuit-opt/
  circuits/
    rc_lowpass.cir            1단계 테스트 회로
    buck_converter.cir        2단계 buck 컨버터 템플릿
    buck_converter_spec.py    buck 회로 정의 (변수 범위, 제약, 목표)
    buck_baseline.py          사람이 교과서 공식으로 손계산한 baseline 설계
    _template.cir             새 회로 템플릿 (복사해서 사용)
    _template_spec.py         새 회로 정의 템플릿 (복사해서 사용)
    models/                   부품 모델 파일 (.lib, .mod) 두는 곳
    bom_example.json          5단계 예시 부품 목록 (이걸 복사해서 우리 부품 값으로)
    generated/                BOM에서 자동 생성된 회로 (git에는 안 올라감)
  src/
    spice_runner.py           템플릿 채우기 -> ngspice 실행 -> .meas 결과 dict
    circuit_spec.py           회로 정의 형식 (팀 공통)
    optimizer.py              Optuna 최적화 엔진 (팀 공통), 목표값 자동 맞춤(전류 루프) 포함
    halfbridge.py             BOM -> 하프브리지 구동/회생 회로 + 범위/제약 자동 설정
    export_c.py               최적 설정 -> 제어기용 C 헤더 (STM32 타이머 레지스터 포함)
  tests/                      자동 테스트 (python -m unittest discover -s tests)
  examples/                   단계별 실행 스크립트
    check_circuit.py          새 회로를 한 번만 돌려서 측정값/에러 확인
    step5_overclock.py        5단계 전체 실행 (BOM -> 최적 설정 -> 검증 -> C 헤더)
  results/                    실행 결과 CSV (git에는 안 올라감)
```

## 설치

### Arch Linux (bash / zsh)

시스템 ngspice와 Python 가상환경을 사용한다.
시스템 패키지는 전체 업그레이드와 함께 설치한다. 프로젝트 루트에서 실행:

```sh
sudo pacman -Syu --needed python python-pip ngspice

python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

ngspice --version
python examples/step1_rc_test.py
python examples/step2_buck_optimize.py
python examples/step3_compare_baseline.py
```

- 프로젝트 의존성은 위에서 만든 가상환경에 설치한다.
- 새 터미널에서는 프로젝트 루트에서 `source .venv/bin/activate`로 활성화한다.
  fish에서는 `source .venv/bin/activate.fish`를 사용한다.
- 가상환경의 Python을 직접 지정해 `.venv/bin/python examples/step1_rc_test.py`로 실행할 수 있다.
- Python의 minor 버전 업데이트 후에는 새 가상환경을 만들고 의존성을 설치한다.
- ngspice는 PATH에서 자동 탐색한다.
  실행 파일을 직접 지정하려면 `export NGSPICE_PATH=/usr/bin/ngspice`를 사용한다.
  PATH 자동 탐색으로 전환하려면 `unset NGSPICE_PATH`를 실행한다.
  `NGSPICE_PATH`에는 실행 가능한 파일 경로를 지정한다.
- 비교 그래프는 PNG 파일로 저장한다.

검증 환경: Arch Linux, Python 3.14.9, ngspice 47, NumPy 2.5.4,
Optuna 5.0.0, Matplotlib 3.11.2에서 1~3단계 실행을 확인했다.

Arch/Linux 회귀 테스트 (가상환경 활성화 후):

```sh
python -m unittest discover -s tests -p test_spice_runner.py -v
```

실제 RC 시뮬레이션 테스트는 PATH에 `ngspice`가 등록된 환경에서 실행한다.

### 다른 OS: ngspice
- Windows: https://ngspice.sourceforge.io/download.html 에서 받아서 압축을 풀고
  `Spice64` 폴더를 `C:\Spice64` 에 둔다.
  - `C:\Spice64` 에 두면 PATH 등록을 안 해도 코드가 자동으로 찾는다.
  - 다른 곳에 뒀다면 PATH에 `...\Spice64\bin` 을 추가하거나,
    환경변수 `NGSPICE_PATH` 에 `ngspice_con.exe` 전체 경로를 넣는다.
  - ngspice.exe는 창을 띄우는 GUI 버전이라 코드는 ngspice_con.exe를 쓴다.
- Mac: `brew install ngspice`
- Ubuntu: `sudo apt install ngspice`

확인: `C:\Spice64\bin\ngspice_con.exe --version` 에서 버전이 나오면 성공.

### Windows: Python + 가상환경 (명령 프롬프트)

Windows는 Python **3.13** 으로 맞춘다. Python 3.15는 optuna가 쓰는 PyYAML 설치가 실패한다
(C++ 컴파일러 필요 에러). Arch에서는 Python 3.14.9로 실행을 확인했다.

```
py install 3.13
cd 프로젝트폴더
py -3.13 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

- 줄 앞에 `(.venv)` 가 붙으면 가상환경이 켜진 상태.
- 터미널을 새로 열 때마다 `.venv\Scripts\activate` 부터 실행.
- `python --version` 에서 숫자 없이 "Python" 만 나오면 Windows 기본 바로가기(가짜)이므로
  python.org 에서 Python을 설치하거나 `py` 명령을 쓴다.

## 1단계 실행

```
python examples/step1_rc_test.py
```

RC 저역통과 필터의 차단주파수를 시뮬레이션으로 구해서 이론값 1/(2 pi R C)와 비교한다.
0.24% 정도 차이가 나는데, 정확한 차단점 이득은 -3dB가 아니라 -3.01dB 이기 때문이라 정상.

## 2단계 실행

기본 60회 실행 또는 인자로 150회 지정:

```
python examples/step2_buck_optimize.py
python examples/step2_buck_optimize.py 150
```

12V -> 약 4.2V buck 컨버터(부하 4.2 ohm, 약 1A)의 L, C, 스위칭 주파수, 듀티를
Optuna가 바꿔가며 효율을 최대로 만드는 설계를 찾는다.

- 제약: 최대전압 4.20V 이하, 평균전압 4.10V 이상, 리플 30mV 이하
- 손실 모델: 스위치 온저항, 다이오드, L의 DCR(L이 클수록 증가),
  스위치 노드 커패시턴스(주파수가 높을수록 손실 증가), C의 ESR
  -> "L 크게 / 주파수 높게 하면 리플은 줄지만 손실이 늘어나는" trade-off가 생김
- 60회 기준 약 1분, 효율 약 93.4% 설계를 찾음 (seed=0)
- 전체 trial 기록은 `results/buck_trials.csv` (엑셀로 바로 열림)

## 3단계 실행

seed 3개를 각각 기본 60회 실행하거나, 인자로 각각 100회 지정:

```
python examples/step3_compare_baseline.py
python examples/step3_compare_baseline.py 100
```

같은 buck 컨버터를 사람이 손계산한 설계 2개와 AI 설계를 비교한다.

- 사람 A: 이상적 공식 D = Vout/Vin (손실 무시)
- 사람 B: 손실 보정 공식 D = (Vout+Vd)/(Vin-Vsw+Vd), fsw 200kHz, 리플전류 40%, C 여유 2배, E6 표준값
- AI: Optuna, seed 0/1/2 (운이 아니라는 걸 보여주려고 여러 번)

결과 (60회 기준)

| 설계 | 효율 [%] | 평균전압 [V] | 리플 [mV] | 조건 |
|---|---|---|---|---|
| 사람 A | 92.78 | 3.882 | 10.5 | X (평균전압 미달) |
| 사람 B | 93.19 | 4.121 | 10.6 | O |
| AI seed 0 | 93.44 | 4.170 | 6.9 | O |
| AI seed 1 | 93.51 | 4.121 | 9.2 | O |
| AI seed 2 | 93.52 | 4.173 | 14.4 | O |

- AI가 사람 B보다 평균 +0.30 %p (seed 3개 모두 +0.25 이상)
- 이 회로는 손실 요소가 단순해서 효율 차이가 작다. 실제 팀 회로(손실 요소가 많고
  변수가 서로 얽힌 회로)로 바꾸면 차이가 더 커질 것으로 예상
- 결과 파일: `results/step3_comparison.csv`, `results/step3_convergence.png`

## 4단계: 팀원 회로 넣는 순서

1. **넷리스트 받기**
   - OrCAD Capture: PSpice -> View Netlist 로 나온 텍스트(.net)를 받는다.
   - 회로에 쓴 부품 모델 파일(.lib, .mod)도 같이 받아서 `circuits/models/` 에 넣는다.
   - 주의: OrCAD 기본 라이브러리 일부 모델은 암호화되어 있어서 ngspice에서 못 쓴다.
     이 경우 제조사 홈페이지에서 SPICE 모델을 따로 받는다.
2. **템플릿 만들기**: `_template.cir` 를 복사해서 넷리스트를 붙여넣고,
   AI가 바꿀 값만 `{{이름}}` 으로 바꾼다. `.save` 와 `.meas` 를 추가한다.
3. **한 번 돌려보기** (최적화 전에 꼭)
   ```
   python examples\check_circuit.py circuits\새회로.cir RG=10 FPWM=20k --psa
   ```
   - 측정값이 다 나오는지, 에러가 없는지, 1회 시간이 얼마인지 확인
   - PSpice에서 가져온 모델이면 `--psa`, LTspice 모델이면 `--lta`
4. **회로 정의 만들기**: `_template_spec.py` 를 복사해서 변수 범위, 목표, 제약을 채운다.
   PSpice 모델이면 `compat="psa"`.
5. **baseline 계산**: 팀원이 원래 손으로 정한 값이 곧 baseline. check_circuit 으로 돌려서 기록.
6. **최적화**: `examples/step2_buck_optimize.py` 를 복사해서 spec 이름만 바꿔 실행.

모델 파일 경로 규칙
- `.include models/부품.lib` 처럼 템플릿 파일 기준 상대경로로 쓴다.
- 시뮬레이션 때 모델 파일은 자동으로 임시 폴더에 복사되므로,
  경로에 공백이나 한글이 있어도 동작한다. 모델 안에서 다른 파일을 불러와도 처리됨.

## 5단계: BOM -> 제어기 설정 자동 최적화 ("오버클럭")

```
python examples/step5_overclock.py                               (예시 BOM, 모드별 80회, 약 4분)
python examples/step5_overclock.py circuits/우리팀_bom.json 120   (우리 BOM, 120회)
```

### 구조

```
배터리(OCV + 내부저항) -- 버스 C -- 하프브리지(MOSFET 2개) -- 모터(L, R, 역기전력)
  구동: 하이사이드 듀티로 모터 구동 (동기식 buck 동작)
  회생: 같은 스위치로 모터 전류를 배터리로 되돌림 (동기식 boost 동작)
```

- **부품은 고정**, AI가 바꾸는 건 **제어기 설정값**
  - FSW: PWM 주파수 / DT: 데드타임 / RG: 게이트 구동 세기 / IBRAKE: 회생으로 받을 제동 전류
- **듀티는 AI가 고르지 않는다.** 목표 전류가 나오도록 자동으로 맞춘다 (= 실제 제어기의 전류 루프).
  그래야 같은 토크 조건에서 공정하게 비교된다.
- **탐색 범위와 안전 제약은 BOM에서 자동으로** 만들어진다 (모터/MOSFET/배터리 한계, 전류 여유 10 %).
- AI 결과는 **하드웨어가 실제로 낼 수 있는 값으로 반올림**(타이머 레지스터, E12 저항) 후 다시 검증한다.
- **스트레스 테스트**: 모터 발열(R x1.3), 배터리 전압이 가혹한 조건에서 한계를 지키는지 확인.
  실패하면 그 조건에서 안전한 회생 전류 상한(디레이팅)을 찾아준다.
- 결과: `results/step5/summary.csv`, `step5_overclock.png`, **`controller_config.h`** (MCU에 바로 include)

### 예시 BOM 결과 (18650 1셀 + 소형 DC 모터, seed 0)

| 항목 | 사람 기본 설정 | AI (하드웨어 반올림) |
|---|---|---|
| 구동: 설정 | 20 kHz, 500 ns, 10 ohm | 29.8 kHz, 11.9 ns, 3.9 ohm |
| 구동: 전체 효율 (배터리 -> 축) | 77.06 % | 77.58 % (+0.52 %p) |
| 구동: 인버터 손실 | 192 mW | 156 mW (-18 %) |
| 회생, 같은 1 A: 인버터 손실 | 56 mW | 41 mW (-26 %) |
| 회생: 회생으로 받는 제동 전류 | 1.0 A (요구 4 A 중 25 %) | 3.45 A (86 %) |
| 회생: 배터리로 회수되는 전력 | 2.70 W | 7.05 W (x2.6) |

해석 (발표 때 꼭 같이 말할 것)
- 구동 전체 효율 차이가 작은 이유: 이 동작점(3.7 V, 2 A)에서는 손실의 대부분이 **모터 권선 저항**
  (약 1 W)이라 제어 설정으로 바꿀 수 없다. 제어 설정이 바꿀 수 있는 인버터 손실은 18~26 % 줄었다.
- 회생 회수 전력이 크게 늘어난 건 마법이 아니라, 사람이 보수적으로 1 A로 막아둔 회생 전류를
  **안전 한계(모터 전류, 배터리 충전 전류/전압, MOSFET 전류) 안에서 최대로 쓴 결과**다.
  대신 회생 효율 자체는 전류가 커서 낮아진다 (90 % -> 68 %). 버려지던 마찰 제동 에너지를 받는 것이므로 이득.
- 스트레스 테스트에서 **배터리가 거의 찬 상태(OCV 4.15 V)에서는 3.45 A 회생 시 4.2 V를 넘는다.**
  이 조건에서는 1.25 A 이하로 줄여야 한다 -> 제어기에 "배터리 전압이 높으면 회생 전류를 줄이는" 로직이 필요.
  (`REGEN_I_BRAKE_DERATED_A` 로 헤더에 같이 나옴)

### 우리 부품으로 바꾸는 법

1. `circuits/bom_example.json` 을 복사해서 데이터시트 값으로 바꾼다 (단위는 SI).
2. 제조사 MOSFET 모델이 있으면 `mosfet.spice_model` 에
   `{"file": "models/부품.lib", "name": "모델이름", "subckt": true}` (경로는 BOM 파일 기준).
   없으면 데이터시트 값(rds_on, ciss, crss, coss, body_diode_vf)으로 ngspice VDMOS 모델을 근사해서 만든다.
3. `python examples/step5_overclock.py circuits/우리팀_bom.json`

### 한계 (솔직하게)

- 시뮬레이션 결과다. 실제 보드의 기생 인덕턴스, 온도, 측정 오차는 반영 안 됨.
  특히 데드타임 12 ns 같은 공격적인 값은 **반드시 저전류에서 먼저 확인**할 것.
- 모터는 정상상태 동작점(일정 속도) 모델이다. 주행 사이클 전체의 에너지 회수율은 아직 계산하지 않는다.
- MOSFET 모델은 데이터시트 근사 (제조사 모델로 바꾸면 정확도 올라감).
- 회생 오버클럭은 회수 "전력" 기준 최적화다. 제동 요구가 4 A 인 강한 제동 상황을 가정.

## 새 회로 추가하는 법 (팀 공통 규칙)

회로 하나 = **템플릿(.cir) + 회로 정의(_spec.py)** 두 파일.
최적화 엔진(optimizer.py)은 건드리지 않는다.

템플릿 규칙
1. 바꿀 값은 `{{이름}}` 으로 표시 (예: `.param Lval={{L}}`)
2. batch 모드라서 `.save v(노드)` 로 측정에 쓰는 노드를 꼭 저장
3. 평가에 쓸 값은 전부 `.meas` 로 뽑기 (이름은 소문자로 받아짐)
4. 과도해석(.tran)은 정상상태 구간만 측정 (FROM=... TO=...)
5. 파일 맨 위 주석에 변수 목록과 단위 적어두기

회로 정의는 `circuits/buck_converter_spec.py` 를 복사해서
변수 범위(params), 목표(objective), 제약(constraints)만 바꾸면 된다.

## 사용 예

```python
from spice_runner import run_simulation

results, log = run_simulation("circuits/rc_lowpass.cir", {"R": 1000, "C": 100e-9})
print(results)   # {'fc': 1587.8, 'gain_10k': -16.07}
```

측정이 실패한 값은 dict에 빠져 있으므로, 최적화에서는 "필요한 값이 없으면 탈락"으로 처리한다.
