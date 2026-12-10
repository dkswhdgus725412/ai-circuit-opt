"""
spice_runner.py
- 회로 템플릿(.cir)에 파라미터 값을 채워 넣고
- ngspice를 batch 모드로 실행한 뒤
- .meas 결과를 dict로 돌려주는 모듈

최적화 엔진(Optuna)은 나중에 이 run_simulation() 함수만 반복해서 부르면 된다.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def find_ngspice():
    """
    실행할 ngspice 프로그램을 찾는다.
    Windows에서는 ngspice.exe가 창을 띄우는 GUI 버전이라
    콘솔용 ngspice_con.exe를 우선으로 쓴다.
    """
    # 1순위: 환경변수 NGSPICE_PATH 로 직접 지정한 경로
    custom = os.environ.get("NGSPICE_PATH")
    if custom:
        path = shutil.which(custom)
        if path:
            return path
        raise FileNotFoundError(
            f"NGSPICE_PATH로 지정한 실행 파일을 찾을 수 없거나 실행 권한이 없음: {custom}"
        )

    # 2순위: PATH 에 등록된 ngspice
    names = ("ngspice_con", "ngspice") if os.name == "nt" else ("ngspice",)
    for name in names:
        path = shutil.which(name)
        if path:
            return path

    # 3순위: Windows 기본 설치 위치 (PATH 등록을 안 했어도 동작하게)
    if os.name == "nt":
        for candidate in (r"C:\Spice64\bin\ngspice_con.exe",
                          r"C:\Program Files\Spice64\bin\ngspice_con.exe"):
            if Path(candidate).is_file():
                return candidate

    raise FileNotFoundError(
        "ngspice를 찾을 수 없음. Arch Linux: sudo pacman -S ngspice; "
        "Ubuntu: sudo apt install ngspice; macOS: brew install ngspice. "
        "Windows는 Spice64/bin을 PATH에 추가하거나, "
        "NGSPICE_PATH에 실행 파일 전체 경로를 지정할 것."
    )


INCLUDE_LINE = re.compile(
    r'^(\s*\.(?:include|inc|lib)\s+)(?:"([^"]+)"|\'([^\']+)\'|(\S+))(.*)$', re.I | re.M)


def localize_includes(text, base_dir, run_dir, _copied=None):
    """
    .include / .lib 로 불러오는 모델 파일을 실행 폴더(run_dir)에 inc0.lib, inc1.lib ...
    같은 영문 이름으로 복사하고 넷리스트의 경로를 그 이름으로 바꾼다.

    이렇게 하는 이유
      - 시뮬레이션은 임시 폴더에서 돌아서 상대경로가 그대로면 파일을 못 찾음
      - ngspice는 '.lib "경로" 섹션' 형식에서 경로 안의 공백을 처리하지 못함
      - 한글 폴더 이름도 환경에 따라 문제를 일으킬 수 있음
    모델 파일 안에서 또 다른 파일을 불러오는 경우도 같은 방식으로 처리한다.
    """
    base_dir = Path(base_dir)
    run_dir = Path(run_dir)
    copied = {} if _copied is None else _copied

    def fix(m):
        head, dq, sq, bare, tail = m.groups()
        raw = dq or sq or bare
        p = Path(raw)
        src = p if p.is_absolute() else (base_dir / p)
        if not src.is_file():
            return m.group(0)       # 파일이 아니면 (예: 라이브러리 안의 '.lib 섹션이름') 그대로
        src = src.resolve()
        if src not in copied:
            name = f"inc{len(copied)}{src.suffix.lower() or '.lib'}"
            copied[src] = name
            inner = src.read_text(encoding="utf-8", errors="replace")
            inner = localize_includes(inner, src.parent, run_dir, copied)
            (run_dir / name).write_text(inner, encoding="utf-8")
        return f"{head}{copied[src]}{tail}"

    return INCLUDE_LINE.sub(fix, text)


def fill_template(template_path, params):
    """템플릿 안의 {{이름}} 을 params 값으로 바꾼 넷리스트 문자열을 만든다."""
    text = Path(template_path).read_text(encoding="utf-8")
    for name, value in params.items():
        text = text.replace("{{" + name + "}}", str(value))

    # 안 채워진 변수가 남아 있으면 바로 에러 (오타 잡기용)
    left = sorted(set(re.findall(r"\{\{(\w+)\}\}", text)))
    if left:
        raise ValueError(f"값이 안 들어간 변수가 있음: {left}")
    return text


MEAS_LINE = re.compile(r"^\s*(\w+)\s*=\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)")


def parse_measurements(output):
    """
    ngspice 출력에서 .meas 결과만 뽑는다.
    'Measurements for ... Analysis' 줄 아래 블록만 읽어서
    메모리 정보(Stack = 0 bytes 같은 줄)가 섞이지 않게 한다.
    """
    results = {}
    in_block = False
    for line in output.splitlines():
        if "Measurements for" in line:
            in_block = True
            continue
        if not in_block:
            continue
        if not line.strip():
            continue
        m = MEAS_LINE.match(line)
        if m:
            results[m.group(1).lower()] = float(m.group(2))
        elif "failed" in line or "measure" in line.lower():
            continue  # 측정 실패 줄 -> 그 값은 dict에 안 넣고 다음 줄 계속
        else:
            in_block = False  # 측정값 블록이 끝남
    return results


def run_simulation(template_path, params, timeout=30, compat=None):
    """
    템플릿 + 파라미터 -> 시뮬레이션 -> 측정값 dict

    compat: 호환 모드. PSpice(OrCAD)용 부품 모델을 쓰면 "psa",
            LTspice용 모델을 쓰면 "lta" 를 넣는다. 기본은 None (순수 ngspice)

    시뮬레이션이 실패하거나 측정값을 못 구하면 해당 값이 dict에 없을 수 있음.
    (최적화할 때 이런 경우는 '탈락' 처리하면 됨)
    """
    netlist = fill_template(template_path, params)

    with tempfile.TemporaryDirectory() as tmp:
        netlist = localize_includes(netlist, Path(template_path).parent, tmp)
        cir_file = Path(tmp) / "run.cir"
        cir_file.write_text(netlist, encoding="utf-8")
        if compat:
            # ngspice는 실행 폴더의 .spiceinit 을 읽어서 호환 모드를 켠다
            (Path(tmp) / ".spiceinit").write_text(f"set ngbehavior={compat}\n")
        proc = subprocess.run(
            [find_ngspice(), "-b", str(cir_file)],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            env={**os.environ, "LC_ALL": "C"},
            cwd=tmp,
        )

    output = proc.stdout + proc.stderr
    results = parse_measurements(output)
    return results, output
