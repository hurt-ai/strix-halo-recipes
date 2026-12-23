import os
import socket
import struct
import subprocess
import sys
import time

import pytest

import strix_fan as sf


def _metrics(socket_mw=86000, gfx_mw=70000, core_mw=9000, gfxclk=2900, gfx_act=95,
             thm_core=1234, fmt=3, content=0):
    b = bytearray(264)
    struct.pack_into("<HBB", b, 0, 264, fmt, content)
    struct.pack_into("<H", b, 40, 4321)  # temperature_skin sits right before gfx activity
    struct.pack_into("<H", b, 42, gfx_act)
    struct.pack_into("<I", b, 112, socket_mw)
    struct.pack_into("<I", b, 124, gfx_mw)
    struct.pack_into("<I", b, 132, core_mw)
    struct.pack_into("<H", b, 174, gfxclk)
    struct.pack_into("<7I", b, 228, 0, 10, 20, 30, thm_core, 5, 0)
    return bytes(b)


def test_gpu_metrics_v3_gives_watts_clock_and_throttle_counters():
    m = sf.parse_gpu_metrics(_metrics())
    assert m["socket_w"] == 86.0
    assert m["gfx_w"] == 70.0
    assert m["cpu_cores_w"] == 9.0
    assert m["gfxclk_mhz"] == 2900
    assert m["gfx_busy_pct"] == 95
    assert m["thr_thm_core"] == 1234
    assert m["thr_spl"] == 10


def test_gpu_metrics_of_another_format_is_not_guessed():
    assert sf.parse_gpu_metrics(_metrics(fmt=2, content=1)) is None
    assert sf.parse_gpu_metrics(b"\x00" * 10) is None


def _hwmon(tmp_path, idx, name, files):
    d = tmp_path / f"hwmon{idx}"
    d.mkdir()
    (d / "name").write_text(name + "\n")
    for k, v in files.items():
        (d / k).write_text(f"{v}\n")
    return d


def test_sensors_are_found_by_name_not_by_index(tmp_path):
    _hwmon(tmp_path, 0, "nvme", {"temp1_input": 40000})
    _hwmon(tmp_path, 7, "k10temp", {"temp1_input": 77375, "temp1_label": "Tctl"})
    _hwmon(tmp_path, 3, "amdgpu", {"temp1_input": 64000, "power1_input": 86039000})
    h = sf.read_hwmon(tmp_path)
    assert h["tctl_c"] == 77.4
    assert h["gpu_edge_c"] == 64.0
    assert h["ppt_w"] == 86.0


def test_missing_sensor_reads_as_unknown_not_zero(tmp_path):
    _hwmon(tmp_path, 0, "nvme", {"temp1_input": 40000})
    h = sf.read_hwmon(tmp_path)
    assert h["tctl_c"] is None
    assert h["ppt_w"] is None


def _ec(**regs):
    b = bytearray(256)
    for k, v in regs.items():
        b[int(k[1:], 16)] = v
    return bytes(b)


def test_ec_image_gives_each_fan_rpm_only():
    img = _ec(r21=0x10, r22=0x13, r35=0x0D, r36=0x5C,
              r23=0x21, r24=0x25, r37=0x0F, r38=0xA0,
              r25=0x30, r26=0x37, r28=0x00, r29=0x00,
              r70=71, r31=0x00)
    fans = sf.decode_ec(img)
    assert fans["fan1"] == {"rpm": 3420}
    assert fans["fan2"] == {"rpm": 4000}
    assert fans["fan3"] == {"rpm": 0}
    assert fans["ec_temp_c"] == 71


def test_throttle_grows_only_between_samples():
    a = {"thr_thm_core": 100, "thr_thm_gfx": 7, "thr_spl": 5}
    b = {"thr_thm_core": 160, "thr_thm_gfx": 7, "thr_spl": 5}
    assert sf.throttle_delta(a, b) == {"thm_core": 60, "thm_gfx": 0, "spl": 0}
    assert sf.throttle_delta(None, b) == {}


def test_power_mode_is_named_by_the_driver_map():
    assert sf.decode_ec(_ec(r31=0x01))["power_mode"] == "performance"
    assert sf.decode_ec(_ec(r31=0x00))["power_mode"] == "balanced"
    assert sf.decode_ec(_ec(r31=0x02))["power_mode"] == "quiet"
    assert sf.decode_ec(_ec(r31=0x07))["power_mode"] == "0x07"


# --- control ---------------------------------------------------------------

def test_cool_chip_keeps_the_idle_floor_instead_of_stopping():
    assert sf.target_duty(45.0, None) == 20
    assert sf.target_duty(30.0, None) == 20


def test_curve_steps_up_at_its_thresholds():
    assert sf.target_duty(50.0, None) == 60
    assert sf.target_duty(59.0, None) == 70
    assert sf.target_duty(65.0, None) == 80
    assert sf.target_duty(64.0, None) == 70
    assert sf.target_duty(91.0, None) == 80


def test_never_above_the_cap():
    assert sf.target_duty(120.0, None) <= sf.CAP


def test_steps_down_only_after_the_hysteresis_margin():
    assert sf.target_duty(63.5, 80) == 80     # 65 - 1.5: still within 3 degrees
    assert sf.target_duty(61.0, 80) == 70     # more than 3 below 65
    assert sf.target_duty(48.0, 60) == 60     # within 3 of 50: keep holding
    assert sf.target_duty(46.0, 60) == 20     # back to the idle floor, not to firmware


def test_layout_check_accepts_firmware_and_held_values():
    assert sf.layout_ok(_ec(r33=0x00, r34=0xC6, r70=70))


def test_layout_check_refuses_an_unknown_firmware():
    assert not sf.layout_ok(_ec(r33=0x45, r34=0x00, r70=70))   # no manual bit, not zero
    assert not sf.layout_ok(_ec(r33=0xE6, r34=0x00, r70=70))   # 0x80|102: above 100
    assert not sf.layout_ok(_ec(r33=0x00, r34=0x00, r70=0))    # temperature register empty


class FakeEc:
    def __init__(self, img, stuck=()):
        self.img, self.stuck = bytearray(img), set(stuck)

    def read(self):
        return bytes(self.img)

    def write(self, reg, val):
        if reg not in self.stuck:
            self.img[reg] = val


def test_controller_holds_both_cpu_fans_and_verifies():
    ec = FakeEc(_ec(r33=0, r34=0, r70=80))
    c = sf.Controller(ec)
    st = c.step(tctl=78.0, gpu=70.0)
    assert ec.img[0x33] == 0x80 | 80 and ec.img[0x34] == 0x80 | 80
    assert st["fan1"] == {"by": "program", "duty": 80}


def test_controller_releases_when_temperature_is_unknown():
    ec = FakeEc(_ec(r33=0x80 | 70, r34=0x80 | 70, r70=80))
    c = sf.Controller(ec)
    st = c.step(tctl=None, gpu=None)
    assert ec.img[0x33] == 0 and ec.img[0x34] == 0
    assert st["reason"] == "no temperature"


def test_controller_releases_when_disabled():
    ec = FakeEc(_ec(r33=0x80 | 70, r34=0x80 | 70, r70=80))
    c = sf.Controller(ec)
    c.enabled = False
    c.step(tctl=85.0, gpu=80.0)
    assert ec.img[0x33] == 0 and ec.img[0x34] == 0


def test_controller_refuses_to_write_on_unknown_layout():
    ec = FakeEc(_ec(r33=0x45, r34=0x00, r70=80))
    c = sf.Controller(ec)
    st = c.step(tctl=85.0, gpu=80.0)
    assert ec.img[0x33] == 0x45 and ec.img[0x34] == 0x00
    assert st["reason"].startswith("unknown EC layout")


def test_write_that_does_not_stick_is_reported_not_assumed():
    ec = FakeEc(_ec(r33=0, r34=0, r70=80), stuck={0x34})
    c = sf.Controller(ec)
    st = c.step(tctl=85.0, gpu=80.0)
    assert st["fan1"]["by"] == "program"
    assert st["fan2"]["by"] == "firmware"
    assert "fan2" in st["reason"]


def test_metrics_carry_no_fan_level_that_is_only_a_preset():
    img = _ec(r21=0x10, r22=0x14, r35=0x0D, r36=0x5C, r70=60)
    txt = sf.metrics_text({"ec": sf.decode_ec(img), "control": {"fan1": {"by": "program", "duty": 70}}})
    assert "fan_level_percent" not in txt
    assert 'strix_fan_rpm{fan="fan1"} 3420' in txt
    assert 'strix_fan_hold_percent{fan="fan1"} 70' in txt


def test_csv_with_an_older_header_is_not_appended_to(tmp_path):
    day = sf._csv_path(tmp_path)
    day.write_text("ts,tctl_c,old_col\n2026-01-01T00:00:00+00:00,40,1\n")
    p = sf._csv_target(tmp_path)
    assert p != day
    row = {k: "" for k in sf.COLUMNS}
    row["ts"], row["tctl_c"] = "2026-01-01T00:00:02+00:00", "41"
    sf.append_row(row, tmp_path)
    sf.append_row(row, tmp_path)
    import csv as _csv
    rows = list(_csv.DictReader(p.open()))
    assert len(rows) == 2 and rows[0]["tctl_c"] == "41"
    assert day.read_text().count("\n") == 2


# --- settings ---------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "50:60,65:80",             # nothing said below 50
    "0:20,65:80,58:70",        # temperatures go back
    "0:60,50:20,65:80",        # hotter, but slower
    "0:0,50:60,65:80",         # the fans would stop
    "0:20,50:60",              # never reaches the cap
    "0:20,95:80",              # reaches it too late
    "0:20,80:80",              # almost still until 80
    "0:20,50:60,65:100",       # above the cap
    "quiet",
])
def test_a_curve_that_could_overheat_the_chip_is_refused(text):
    with pytest.raises(ValueError):
        sf.parse_curve(text)


def test_a_curve_of_your_own_is_taken():
    assert sf.parse_curve("0:25,60:50,75:80") == ((0.0, 25), (60.0, 50), (75.0, 80))


@pytest.mark.parametrize("bios, ec", [("1.10", "1.8"), ("3.11", "3.11")])
def test_both_bios_branches_are_driven(bios, ec):
    assert sf.may_control("1", "AXB35-02", bios, ec) == ""


@pytest.mark.parametrize("mode, board, bios, ec", [
    ("0", "AXB35-02", "1.10", "1.8"),
    ("1", "AXB35-02", "3.12", "3.11"),
    ("1", "Other", "1.10", "1.8"),
    ("untested", "Other", "1.10", "1.8"),
    ("1", None, None, None),
])
def test_fans_are_left_alone_without_consent_or_on_unknown_hardware(mode, board, bios, ec):
    assert sf.may_control(mode, board, bios, ec)


def test_an_untested_bios_needs_its_own_word():
    assert sf.may_control("untested", "AXB35-02", "3.12", "3.11") == ""


def test_the_gpu_is_found_at_any_address(tmp_path):
    for addr in ("0000:00:01.0", "0000:c5:00.0"):
        (tmp_path / "bus/pci/devices" / addr).mkdir(parents=True)
    (tmp_path / "bus/pci/devices/0000:c5:00.0/gpu_metrics").write_bytes(b"x")
    (tmp_path / "bus/pci/devices/0000:c5:00.0/device").write_text("0x1586\n")
    assert sf.find_gpu_metrics(tmp_path).parent.name == "0000:c5:00.0"


def test_a_history_that_cannot_be_written_is_told_not_raised(tmp_path):
    row = {k: "" for k in sf.COLUMNS}
    assert sf.keep_row(row, tmp_path / "gone") is False
    assert sf.keep_row(row, tmp_path) is True


def test_old_history_is_thrown_away(tmp_path):
    for day in range(1, 41):
        (tmp_path / f"strix-fan-2026-01-{day:02d}.csv").write_text("x")
    sf.append_row({k: "" for k in sf.COLUMNS}, tmp_path)
    left = sorted(p.name for p in tmp_path.glob("strix-fan-*.csv"))
    assert len(left) == sf.KEEP_DAYS and "strix-fan-2026-01-01.csv" not in left


# --- fans that would stay slow on a hot chip ----------------------------------

class LosingEc(FakeEc):
    """An EC whose file is gone after `lives` accesses."""
    lives = 10 ** 6

    def _access(self):
        self.lives -= 1
        if self.lives < 0:
            raise FileNotFoundError("ec_io")

    def read(self):
        self._access()
        return super().read()

    def write(self, reg, val):
        self._access()
        super().write(reg, val)


def test_a_controller_that_lost_the_ec_is_overdue_and_a_short_loss_is_not():
    ec = LosingEc(_ec(r70=30))
    c = sf.Controller(ec, now=0)
    c.step(tctl=30.0, gpu=30.0, now=1)
    assert ec.img[0x33] == 0x80 | 20
    ec.lives = 0
    st = c.step(tctl=95.0, gpu=95.0, now=5)
    assert "not reachable" in st["reason"] and not c.overdue(5)
    ec.lives = 10 ** 6
    assert c.step(tctl=95.0, gpu=95.0, now=10)["fan1"]["duty"] == 80
    ec.lives = 0
    c.step(tctl=95.0, gpu=95.0, now=10 + sf.LOST_S + 1)
    assert c.overdue(10 + sf.LOST_S + 1)


def test_a_cycle_that_never_ends_is_overdue_too():
    c = sf.Controller(FakeEc(_ec(r70=30)), now=0)
    c.step(tctl=30.0, gpu=30.0, now=1)
    assert not c.overdue(1 + sf.LOST_S) and c.overdue(2 + sf.LOST_S)


def test_fans_we_hold_go_back_when_the_layout_stops_making_sense():
    ec = FakeEc(_ec(r70=30))
    c = sf.Controller(ec)
    c.step(tctl=30.0, gpu=30.0)
    ec.img[0x70] = 0
    c.step(tctl=95.0, gpu=90.0)
    assert ec.img[0x33] == 0 and ec.img[0x34] == 0


def test_fans_that_neither_hold_nor_go_back_are_overdue():
    ec = FakeEc(_ec(r70=30))
    c = sf.Controller(ec, now=0)
    c.step(tctl=30.0, gpu=30.0, now=1)
    ec.stuck = {0x33, 0x34}
    c.step(tctl=95.0, gpu=95.0, now=2 + sf.LOST_S)
    assert c.overdue(2 + sf.LOST_S)


def test_nothing_is_written_on_an_unknown_layout_even_at_the_end():
    ec = FakeEc(_ec(r33=0x45, r34=0x12, r70=80))
    c = sf.Controller(ec)
    c.step(tctl=85.0, gpu=80.0)
    c.enabled = False
    c.step(tctl=85.0, gpu=80.0)
    c.let_go()
    assert ec.img[0x33] == 0x45 and ec.img[0x34] == 0x12


def test_fans_held_by_a_run_that_was_killed_go_back_too():
    ec = FakeEc(_ec(r33=0x80 | 20, r34=0x80 | 20, r70=60))
    sf.Controller(ec).let_go()
    assert ec.img[0x33] == 0 and ec.img[0x34] == 0


def test_fans_that_cannot_go_back_are_left_fast():
    class NoRelease(FakeEc):
        def write(self, reg, val):
            if val:
                super().write(reg, val)
    ec = NoRelease(_ec(r33=0x80 | 20, r34=0x80 | 20, r70=60))
    assert sf.Controller(ec).let_go() is False
    assert ec.img[0x33] == 0x80 | 80 and ec.img[0x34] == 0x80 | 80


def test_the_gpu_alone_does_not_drive_the_fans():
    ec = FakeEc(_ec(r70=80))
    st = sf.Controller(ec).step(tctl=None, gpu=45.0)
    assert ec.img[0x33] == 0 and st["reason"] == "no temperature"


# --- the whole program, on files instead of the machine -------------------------

@pytest.fixture
def machine(tmp_path):
    """A hot machine of ours whose fans an earlier run has left at 20 %."""
    dmi = tmp_path / "sys/class/dmi/id"
    dmi.mkdir(parents=True)
    for name, text in (("board_name", "AXB35-02"), ("bios_version", "1.10"), ("ec_firmware_release", "1.8")):
        (dmi / name).write_text(text + "\n")
    hw = tmp_path / "sys/class/hwmon/hwmon0"
    hw.mkdir(parents=True)
    (hw / "name").write_text("k10temp\n")
    (hw / "temp1_input").write_text("95000\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "ec_io").write_bytes(_ec(r33=0x80 | 20, r34=0x80 | 20, r70=95))
    return tmp_path


def start(machine, **env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    return subprocess.Popen(
        [sys.executable, "-u", "-B", sf.__file__], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={**os.environ, "SYS": str(machine / "sys"), "EC_IO": str(machine / "ec_io"),
             "DATA": str(machine / "data"), "PORT": port, "INTERVAL": "0.1", **env})


def fans(machine):
    img = (machine / "ec_io").read_bytes()
    return img[0x33], img[0x34]


def wait_for(machine, want):
    until = time.monotonic() + 10
    while fans(machine) != want and time.monotonic() < until:
        time.sleep(0.02)
    return fans(machine)


def test_a_run_that_only_watches_gives_back_fans_left_held(machine):
    p = start(machine, FAN_CONTROL="0")
    try:
        assert wait_for(machine, (0, 0)) == (0, 0)
    finally:
        p.kill()
        p.wait()


def test_a_bad_curve_gives_back_fans_left_held_and_says_why(machine):
    p = start(machine, FAN_CONTROL="1", FAN_CURVE="0:0,50:60")
    said, _ = p.communicate(timeout=10)
    assert p.returncode == 2 and "FAN_CURVE" in said
    assert fans(machine) == (0, 0)


def test_a_broken_history_does_not_stop_the_curve(machine):
    (machine / "data/strix-fan-2026-01-01.csv").write_bytes(b"ts,tctl_c\n\xff\xfe\x00\n")
    p = start(machine, FAN_CONTROL="1")
    try:
        assert wait_for(machine, (0x80 | 80,) * 2) == (0x80 | 80,) * 2
    finally:
        p.kill()
        p.wait()


@pytest.mark.parametrize("after", [0.0, 0.05, 0.1, 0.2, 0.5])
def test_a_stop_at_any_moment_of_the_start_leaves_no_fan_held_by_this_run(machine, after):
    (machine / "ec_io").write_bytes(_ec(r70=95))
    p = start(machine, FAN_CONTROL="1")
    time.sleep(after)
    p.terminate()
    p.communicate(timeout=10)
    assert fans(machine) == (0, 0)


def test_an_untouched_bios_is_told_about_held_fans_but_not_written_to(machine):
    (machine / "sys/class/dmi/id/bios_version").write_text("3.12\n")
    p = start(machine, FAN_CONTROL="0")
    time.sleep(1)
    p.terminate()
    said, _ = p.communicate(timeout=10)
    assert fans(machine) == (0x80 | 20,) * 2
    assert "held at 20 %" in said


def test_a_broken_control_file_does_not_leave_fans_held(machine):
    (machine / "data/control.json").write_text("[]")
    p = start(machine, FAN_CONTROL="1")
    try:
        assert wait_for(machine, (0x80 | 80,) * 2) == (0x80 | 80,) * 2
    finally:
        p.kill()
        p.wait()


def test_an_external_card_is_not_taken_for_the_gpu_of_strix_halo(tmp_path):
    for addr, device in (("0000:03:00.0", "0x7550"), ("0000:c5:00.0", "0x1586")):
        d = tmp_path / "bus/pci/devices" / addr
        d.mkdir(parents=True)
        (d / "device").write_text(device + "\n")
        (d / "gpu_metrics").write_bytes(b"x")
    assert sf.find_gpu_metrics(tmp_path).parent.name == "0000:c5:00.0"
