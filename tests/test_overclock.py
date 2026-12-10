"""5단계 (BOM -> 오버클럭 최적화) 테스트; python -m unittest discover -s tests"""

import math
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from export_c import stm32_dtg
from halfbridge import auto_ranges, build_template, load_bom, make_spec, baseline_values

BOM = ROOT / "circuits" / "bom_example.json"


def decode_dtg(d, f_tim):
    t = 1 / f_tim
    if d >> 7 == 0:
        return d * t
    if d >> 6 == 2:
        return (64 + (d & 0x3F)) * 2 * t
    if d >> 5 == 6:
        return (32 + (d & 0x1F)) * 8 * t
    return (32 + (d & 0x1F)) * 16 * t


class ExportTests(unittest.TestCase):
    def test_deadtime_register_roundtrip_and_never_shorter(self):
        for ns in [1, 11, 100, 500, 1511, 1512, 3000, 5000, 6000, 11000]:
            d, real = stm32_dtg(ns * 1e-9, 84e6)
            self.assertAlmostEqual(decode_dtg(d, 84e6), real, places=15)
            self.assertGreaterEqual(real, ns * 1e-9 - 1e-15)   # 데드타임은 절대 짧아지면 안 됨


class BomTests(unittest.TestCase):
    def test_template_has_control_variables(self):
        bom = load_bom(BOM)
        drive = build_template(bom, "drive")
        regen = build_template(bom, "regen")
        for name in ("{{FSW}}", "{{DT}}", "{{RG}}", "{{D}}"):
            self.assertIn(name, drive)
            self.assertIn(name, regen)
        self.assertIn("{{IBRAKE}}", regen)
        self.assertNotIn("{{IBRAKE}}", drive)

    def test_measurement_window_is_whole_pwm_periods(self):
        t = build_template(load_bom(BOM), "drive")
        self.assertIn("tset={T*ceil(2m/T)}", t)
        self.assertIn("tend={tset+T*max(ceil(1m/T),10)}", t)

    def test_auto_ranges_respect_margin(self):
        bom = load_bom(BOM)
        r, _ = auto_ranges(bom, "regen")
        k = 1 - bom["constraints"]["current_margin"]
        self.assertLessEqual(r["IBRAKE"][1], k * bom["motor"]["i_max"] + 1e-12)

    @unittest.skipUnless(shutil.which("ngspice"), "ngspice not installed")
    def test_duty_loop_hits_current_target(self):
        from optimizer import evaluate
        bom = load_bom(BOM)
        for mode, target in (("drive", bom["operating_points"]["drive"]["i_motor"]),
                             ("regen", -bom["baseline_settings"]["i_brake"])):
            spec = make_spec(bom, mode)
            _, m, ok = evaluate(spec, baseline_values(bom, mode))
            self.assertTrue(ok, m)
            self.assertLess(abs(m["im"] - target) / abs(target), 0.006)

    @unittest.skipUnless(shutil.which("ngspice"), "ngspice not installed")
    def test_energy_balance(self):
        # 모터 동손(pterm - pmech) 은 R * Iavg^2 이상이어야 한다 (Irms >= Iavg)
        from optimizer import evaluate
        bom = load_bom(BOM)
        spec = make_spec(bom, "drive")
        for fsw in (7e3, 20e3, 61e3):
            _, m, _ = evaluate(spec, {**baseline_values(bom, "drive"), "FSW": fsw})
            cu = m["pterm"] - m["pmech"]
            self.assertGreater(cu, bom["motor"]["r"] * m["im"] ** 2 - 0.003 * m["pbat"])


if __name__ == "__main__":
    unittest.main()
