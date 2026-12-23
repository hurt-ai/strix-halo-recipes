"""Fans and heat of a Strix Halo on the AXB35-02 board: a curve of your own, a history, a page."""

import csv
import json
import os
import signal
import sys
import struct
import threading
import time
import traceback
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SYS = Path(os.environ.get("SYS", "/sys"))
HWMON = SYS / "class/hwmon"
EC_IO = Path(os.environ.get("EC_IO", "/sys/kernel/debug/ec/ec0/io"))
DATA = Path(os.environ.get("DATA", "/data"))
PORT = int(os.environ.get("PORT", "8795"))
INTERVAL = float(os.environ.get("INTERVAL", "2"))
HISTORY_H = 24

THROTTLE = ("prochot", "spl", "fppt", "sppt", "thm_core", "thm_gfx", "thm_soc")

# RPM registers, high byte first (DSDT FN1L/FN1H/FN2L/FN2H; fan3 from cmetz/ec-su_axb35-linux).
FANS = {"fan1": (0x35, 0x36), "fan2": (0x37, 0x38), "fan3": (0x28, 0x29)}
EC_TEMP, EC_POWER_MODE = 0x70, 0x31
POWER_MODES = {0x00: "balanced", 0x01: "performance", 0x02: "quiet"}


def parse_gpu_metrics(raw):
    """gpu_metrics_v3_0 (kgd_pp_interface.h), natural alignment, 264 bytes."""
    if len(raw) < 264:
        return None
    _, fmt, content = struct.unpack_from("<HBB", raw, 0)
    if (fmt, content) != (3, 0):
        return None
    u16 = lambda o: struct.unpack_from("<H", raw, o)[0]
    u32 = lambda o: struct.unpack_from("<I", raw, o)[0]
    m = {
        "socket_w": round(u32(112) / 1000, 1),
        "gfx_w": round(u32(124) / 1000, 1),
        "cpu_cores_w": round(u32(132) / 1000, 1),
        "gfxclk_mhz": u16(174),
        "gfx_busy_pct": u16(42),
    }
    for i, name in enumerate(THROTTLE):
        m["thr_" + name] = u32(228 + 4 * i)
    return m


def _read(p):
    try:
        return p.read_text().strip()
    except OSError:
        return None


def _milli(p, digits=1):
    v = _read(p)
    return None if v is None else round(int(v) / 1000, digits)


def read_hwmon(root=HWMON):
    out = {"tctl_c": None, "gpu_edge_c": None, "ppt_w": None}
    for d in sorted(root.glob("hwmon*")):
        name = _read(d / "name")
        if name == "k10temp":
            out["tctl_c"] = _milli(d / "temp1_input")
        elif name == "amdgpu":
            out["gpu_edge_c"] = _milli(d / "temp1_input")
            p = _read(d / "power1_input")
            out["ppt_w"] = None if p is None else round(int(p) / 1e6, 1)
    return out


def decode_ec(img):
    out = {}
    for fan, (hi, lo) in FANS.items():
        out[fan] = {"rpm": (img[hi] << 8) | img[lo]}
    out["ec_temp_c"] = img[EC_TEMP]
    duties = [img[reg] & 0x7F for reg in DUTY_REG.values() if img[reg] & MANUAL]
    out["held"] = max(duties) if duties and layout_ok(img) else None
    pm = img[EC_POWER_MODE]
    out["power_mode"] = POWER_MODES.get(pm, f"0x{pm:02x}")
    return out


def read_ec(path=EC_IO):
    try:
        return decode_ec(path.read_bytes())
    except (OSError, IndexError):
        return None


# --- control: BIOS-documented duty registers (DSDT fields FAN1/FAN2) ---------

DUTY_REG = {"fan1": 0x33, "fan2": 0x34}
MANUAL = 0x80
CAP = 80  # others measured a hot fan of this board slowing down at 100 %: crmaris/FanControl.AXB35
MIN_DUTY = 20
WARM_C, WARM_DUTY = 65, 40  # the firmware itself has the fans turning by then
LOST_S = 20  # seconds without control before the program gives up and is started again
KEEP_DAYS = 30
HYST = 3.0
BOARD = "AXB35-02"
GPU_DEVICE = "0x1586"
TESTED = {("1.10", "1.8"), ("3.11", "3.11")}  # BIOS and EC versions this program has driven


def parse_curve(text):
    """"0:20,50:60,58:70" -> ((0.0, 20), (50.0, 60), (58.0, 70)): from °C, duty %."""
    try:
        curve = tuple((float(t), int(d)) for t, d in (p.split(":") for p in text.split(",")))
    except ValueError:
        raise ValueError(f"FAN_CURVE is not a list of degrees:percent: {text!r}") from None
    temps, duties = zip(*curve)
    if temps[0] != 0 or list(temps) != sorted(set(temps)) or list(duties) != sorted(duties):
        raise ValueError("FAN_CURVE must start at 0 degrees and grow in both numbers")
    if temps[-1] > 80 or duties[0] < MIN_DUTY or duties[-1] != CAP:
        raise ValueError(f"FAN_CURVE must stay between {MIN_DUTY} and {CAP} % and reach {CAP} % by 80 degrees")
    if max(d for t, d in curve if t <= WARM_C) < WARM_DUTY:
        raise ValueError(f"FAN_CURVE must give at least {WARM_DUTY} % at {WARM_C} degrees")
    return curve


DEFAULT_CURVE = "0:20,50:60,58:70,65:80"
CURVE = parse_curve(DEFAULT_CURVE)


def may_control(mode, board, bios, ec):
    """'' when the program may drive the fans, otherwise the reason it only watches."""
    if mode not in ("1", "untested"):
        return "FAN_CONTROL is off in .env"
    if board != BOARD:
        return f"this board is {board or 'unknown'}, the registers are known for {BOARD} only"
    if (bios, ec) not in TESTED and mode != "untested":
        return f"BIOS {bios}, EC {ec} is not tested; FAN_CONTROL=untested goes on at your own risk"
    return ""


def find_gpu_metrics(sys_root=None):
    """The GPU of Strix Halo by its device id: the address moves, and an external card has the same file."""
    for found in sorted(((sys_root or SYS) / "bus/pci/devices").glob("*/gpu_metrics")):
        if _read(found.parent / "device") == GPU_DEVICE:
            return found
    return None
CONTROL_FILE = DATA / "control.json"


def _curve(temp):
    duty = MIN_DUTY
    for t, d in CURVE:
        if temp >= t:
            duty = d
    return min(duty, CAP)


def target_duty(temp, prev):
    new = _curve(temp)
    if prev is not None and (new is None or new < prev):
        held = _curve(temp + HYST)
        if held is not None and held >= prev:
            return prev
        return held if held is not None and (new is None or held > new) else new
    return new


def layout_ok(img):
    for reg in DUTY_REG.values():
        v = img[reg]
        if not (v == 0 or (v & MANUAL and (v & 0x7F) <= 100)):
            return False
    return 5 <= img[EC_TEMP] <= 115


def duty_state(v):
    return {"by": "program", "duty": v & 0x7F} if v & MANUAL else {"by": "firmware", "duty": None}


class EcFile:
    def __init__(self, path=EC_IO):
        self.path = path

    def read(self):
        return self.path.read_bytes()

    def write(self, reg, val):
        fd = os.open(self.path, os.O_WRONLY)
        try:
            os.lseek(fd, reg, 0)
            os.write(fd, bytes([val]))
        finally:
            os.close(fd)


class Controller:
    def __init__(self, ec, now=0.0):
        self.ec = ec
        self.enabled = True
        self.prev = None
        self.ours = None  # do we hold the fans? None: not known yet, a killed run may have left them held
        self.obeyed_at = now
        self.lock = threading.Lock()

    def _set(self, reg, val):
        for _ in range(3):
            try:
                self.ec.write(reg, val)
                if self.ec.read()[reg] == val:
                    return True
            except OSError:
                pass
            time.sleep(0.005)
        return False

    def _set_all(self, val):
        return all([self._set(reg, val) for reg in DUTY_REG.values()])

    def _look(self):
        """The EC image. The first good one says whether the fans are held already."""
        img = self.ec.read()
        if self.ours is None and layout_ok(img):
            self.ours = any(img[reg] & MANUAL for reg in DUTY_REG.values())
        return img

    def _release(self):
        """Back to the firmware. Registers we never took are not touched."""
        if self.ours and self._set_all(0):
            self.ours = False
        self.prev = None
        return not self.ours

    def held(self):
        """The percent somebody has left the fans at; None when the firmware drives them."""
        img = self._look()
        return max(img[reg] & 0x7F for reg in DUTY_REG.values()) if self.ours else None

    def let_go(self):
        """The last act of the program: fans that cannot go back are left fast, not slow."""
        self.enabled = False
        locked = self.lock.acquire(timeout=3)  # a cycle that hangs must not keep the fans
        try:
            if self.ours is None:
                try:
                    self._look()
                except OSError:
                    pass
            if self._release():
                return True
            self._set_all(MANUAL | CAP)
            return False
        finally:
            if locked:
                self.lock.release()

    def overdue(self, now):
        """The fans have neither followed the curve nor gone back to the firmware for too long."""
        return now - self.obeyed_at > LOST_S

    def step(self, tctl, gpu, now=0.0):
        with self.lock:
            try:
                st, obeyed = self._step(tctl, gpu)
            except OSError as e:
                return {"reason": f"EC not reachable: {e}", "temp": None}
            if obeyed:
                self.obeyed_at = now
            return st

    def _step(self, tctl, gpu):
        img = self._look()
        temp, reason = None, ""
        if not layout_ok(img):
            obeyed = self._release()
            reason = (f"unknown EC layout: 0x33=0x{img[0x33]:02x} 0x34=0x{img[0x34]:02x} "
                      f"0x70={img[EC_TEMP]}; not writing")
        elif not self.enabled:
            obeyed, reason = self._release(), "turned off on the page"
        elif tctl is None:
            obeyed, reason = self._release(), "no temperature"
        else:
            temp = tctl if gpu is None else max(tctl, gpu)
            duty = target_duty(temp, self.prev)
            self.ours, self.prev = True, duty
            failed = [f for f, reg in DUTY_REG.items() if not self._set(reg, MANUAL | duty)]
            obeyed = all([self._set(DUTY_REG[f], 0) for f in failed])
            if failed:
                reason = ", ".join(failed) + ": write did not stick"
        img = self.ec.read()
        st = {f: duty_state(img[reg]) for f, reg in DUTY_REG.items()}
        if not obeyed:
            reason += "; the fans did not go back to the firmware"
        st.update(reason=reason, temp=temp)
        return st, obeyed


def load_enabled():
    try:
        return bool(json.loads(CONTROL_FILE.read_text()).get("enabled", True))
    except (OSError, ValueError, AttributeError):
        return True


def save_enabled(v):
    CONTROL_FILE.write_text(json.dumps({"enabled": v}))


def throttle_delta(prev, cur):
    if not prev or not cur:
        return {}
    return {n: cur["thr_" + n] - prev["thr_" + n]
            for n in ("thm_core", "thm_gfx", "spl") if "thr_" + n in cur and "thr_" + n in prev}


def sample():
    s = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    s.update(read_hwmon())
    try:
        metrics = find_gpu_metrics()
        s["gpu"] = parse_gpu_metrics(metrics.read_bytes()) if metrics else None
    except OSError:
        s["gpu"] = None
    s["ec"] = read_ec()
    return s


COLUMNS = ["ts", "tctl_c", "gpu_edge_c", "ppt_w", "socket_w", "gfx_w", "cpu_cores_w",
           "gfxclk_mhz", "gfx_busy_pct", "thm_core_delta", "spl_delta",
           "fan1_rpm", "fan2_rpm", "fan3_rpm", "ec_temp_c",
           "fan1_hold", "fan2_hold"]


def flat(s, prev_gpu):
    g, ec = s.get("gpu") or {}, s.get("ec") or {}
    d = throttle_delta(prev_gpu, s.get("gpu"))
    row = {"ts": s["ts"], "tctl_c": s["tctl_c"], "gpu_edge_c": s["gpu_edge_c"], "ppt_w": s["ppt_w"],
           "thm_core_delta": d.get("thm_core"), "spl_delta": d.get("spl"),
           "ec_temp_c": ec.get("ec_temp_c")}
    for k in ("socket_w", "gfx_w", "cpu_cores_w", "gfxclk_mhz", "gfx_busy_pct"):
        row[k] = g.get(k)
    for fan in FANS:
        f = ec.get(fan) or {}
        row[fan + "_rpm"] = f.get("rpm")
    ctl = s.get("control") or {}
    for fan in DUTY_REG:
        row[fan + "_hold"] = (ctl.get(fan) or {}).get("duty")
    return row


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.latest = None
        self.history = deque(maxlen=int(HISTORY_H * 3600 / INTERVAL))


STATE = State()


def _csv_path(data):
    return data / f"strix-fan-{datetime.now().strftime('%Y-%m-%d')}.csv"


def _csv_target(data):
    """Today's file, or the next numbered one if today's was started with other columns."""
    p, n = _csv_path(data), 1
    while p.exists():
        with p.open() as fh:
            if fh.readline().strip().split(",") == COLUMNS:
                return p
        n += 1
        p = _csv_path(data).with_suffix(f".{n}.csv")
    return p


def append_row(row, data):
    p = _csv_target(data)
    new = not p.exists()
    with p.open("a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)
    if new:
        for old in sorted(data.glob("strix-fan-*.csv"), key=lambda q: q.name)[:-KEEP_DAYS]:
            old.unlink()


def load_history():
    for p in sorted(DATA.glob("strix-fan-*.csv"), key=lambda q: q.stat().st_mtime)[-2:]:
        with p.open() as fh:
            for r in csv.DictReader(fh):
                STATE.history.append(r)


CONTROLLER = None
WATCH_ONLY = ""
STOP, BROKEN = threading.Event(), threading.Event()
MACHINE = {}


def keep_row(row, data=DATA):
    """The history is not worth the fans: a full disk must not stop the curve."""
    try:
        append_row(row, data)
        return True
    except OSError as e:
        print(f"history not written: {e}", flush=True)
        return False


def sampler():
    try:
        sample_forever()
    except BaseException:
        traceback.print_exc()
    BROKEN.set()


def sample_forever():
    prev_gpu = None
    while True:
        s = sample()
        if CONTROLLER is not None:
            s["control"] = CONTROLLER.step(s.get("tctl_c"), s.get("gpu_edge_c"), time.monotonic())
            s["ec"] = read_ec()
        s["control_enabled"] = CONTROLLER.enabled if CONTROLLER else None
        s.update(watch_only=WATCH_ONLY, machine=MACHINE, curve=CURVE, cap=CAP, hysteresis=HYST)
        d = throttle_delta(prev_gpu, s.get("gpu"))
        s["throttle_now"] = {"thm_core": d.get("thm_core"), "thm_gfx": d.get("thm_gfx"), "spl": d.get("spl")}
        row = flat(s, prev_gpu)
        prev_gpu = s.get("gpu") or prev_gpu
        with STATE.lock:
            STATE.latest = s
            STATE.history.append(row)
        keep_row(row)
        time.sleep(INTERVAL)


def metrics_text(s):
    lines = []
    def put(name, val, labels=""):
        if val is not None:
            lines.append(f"strix_{name}{labels} {val}")
    put("tctl_celsius", s.get("tctl_c"))
    put("gpu_edge_celsius", s.get("gpu_edge_c"))
    put("ppt_watts", s.get("ppt_w"))
    g = s.get("gpu") or {}
    for k in ("socket_w", "gfx_w", "cpu_cores_w"):
        put(k.replace("_w", "_watts"), g.get(k))
    put("gfxclk_mhz", g.get("gfxclk_mhz"))
    for n in THROTTLE:
        put("throttle_residency_total", g.get("thr_" + n), f'{{reason="{n}"}}')
    ec = s.get("ec") or {}
    for fan in FANS:
        f = ec.get(fan) or {}
        put("fan_rpm", f.get("rpm"), f'{{fan="{fan}"}}')
    ctl = s.get("control") or {}
    for fan in DUTY_REG:
        put("fan_hold_percent", (ctl.get(fan) or {}).get("duty"), f'{{fan="{fan}"}}')
    put("ec_temp_celsius", ec.get("ec_temp_c"))
    return "\n".join(lines) + "\n"


PAGE = (Path(__file__).parent / "page.html")


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        with STATE.lock:
            latest = STATE.latest or {}
            hist = list(STATE.history)
        path = self.path.split("?")[0]
        if path == "/":
            self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/latest":
            self._send(json.dumps(dict(latest, page_rev=int(PAGE.stat().st_mtime))), "application/json")
        elif path == "/api/history":
            self._send(json.dumps(hist), "application/json")
        elif path == "/metrics":
            self._send(metrics_text(latest), "text/plain; version=0.0.4")
        elif path == "/health":
            self._send("ok\n", "text/plain")
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/api/control" or CONTROLLER is None:
            self.send_error(404)
            return
        # A page of another site cannot send this type without asking first, and it is never allowed.
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            enabled = bool(json.loads(self.rfile.read(n) or b"{}")["enabled"])
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
            return
        CONTROLLER.enabled = enabled  # the next cycle obeys, and gives the fans back if it is off
        try:
            save_enabled(enabled)
        except OSError as e:
            self.send_error(500, f"obeyed, but a restart will forget it: {e.strerror}")
            return
        self._send(json.dumps({"enabled": enabled}), "application/json")

    def log_message(self, *a):
        pass


def give_back_the_left(controller, mode, bios, ec):
    """A run that will not drive takes nothing, but fans an earlier run has left held go back to the firmware."""
    try:
        held = controller.held()
    except (OSError, IndexError):
        return ""  # the page says that the EC does not answer
    if held is None:
        return ""
    if (bios, ec) not in TESTED and mode != "untested":
        return f"the fans are held at {held} %, and this program does not write on an untested BIOS"
    if controller.let_go():
        return f"an earlier run had left the fans at {held} %, the firmware has them back"
    return f"the fans were held at {held} % and did not go back to the firmware"


def main():
    """Fans first: the way to stop, then what an earlier run has left, and only then everything that can fail."""
    global CONTROLLER, WATCH_ONLY, CURVE
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    dmi, mode = SYS / "class/dmi/id", os.environ.get("FAN_CONTROL", "0")
    MACHINE.update(board=_read(dmi / "board_name"), bios=_read(dmi / "bios_version"),
                   ec=_read(dmi / "ec_firmware_release"))
    controller = Controller(EcFile(EC_IO), time.monotonic())
    WATCH_ONLY = may_control(mode, **MACHINE)
    bad_curve = ""
    try:
        CURVE = parse_curve(os.environ.get("FAN_CURVE") or DEFAULT_CURVE)
    except ValueError as e:
        bad_curve = str(e)
    if (WATCH_ONLY or bad_curve) and MACHINE["board"] == BOARD:
        left = give_back_the_left(controller, mode, MACHINE["bios"], MACHINE["ec"])
        WATCH_ONLY = "; ".join(filter(None, (WATCH_ONLY, left)))
    print(f"{MACHINE}: " + (f"watching only: {WATCH_ONLY}" if WATCH_ONLY else "driving the fans"), flush=True)
    if bad_curve:
        print(bad_curve, flush=True)
        sys.exit(2)

    try:
        DATA.mkdir(parents=True, exist_ok=True)
        load_history()
    except Exception as e:
        print(f"history not read: {e}", flush=True)
    controller.enabled = load_enabled()
    if not WATCH_ONLY:
        CONTROLLER = controller
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if not STOP.is_set():
        threading.Thread(target=sampler, daemon=True).start()
    while not STOP.wait(0.2) and not BROKEN.is_set() and not (CONTROLLER and CONTROLLER.overdue(time.monotonic())):
        pass
    code = 0 if STOP.is_set() else 1
    if CONTROLLER and not CONTROLLER.let_go():
        print("the fans did not go back to the firmware", flush=True)
    if code:
        print("the fans do not obey or the loop is broken: starting again", flush=True)
    sys.stdout.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
