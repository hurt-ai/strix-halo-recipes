# Fans

A small service that drives the CPU fans of a Strix Halo by a curve of your own and shows what the heat does: a page with
temperatures, rpm, power, and a day of history. Left alone, the firmware keeps the fans still until about 60 °C and then has
to catch up; under a model that works all day we would rather have air moving early.

One container, plain Python, nothing else to install.

Both our machines are driven by the same registers and the same curve. This edition of the program was checked against readings
taken from both of them, but has not driven them yet: watch it first, as step 1 says.

## Which machines

The registers belong to one board, **AXB35-02**. It comes with two branches of BIOS, and the same program runs on both:

| BIOS | EC | Our machine |
|---|---|---|
| 1.10 (branch 1.xx) | 1.8 | Bosgame M5, driven by this curve |
| 3.11 (branch 3.xx) | 3.11 | Bosgame M5, driven by this curve |

See yours:

```bash
cat /sys/class/dmi/id/{board_name,bios_version,ec_firmware_release}
```

On another BIOS of this board the program only watches, and says so. `FAN_CONTROL=untested` lets it drive there at your own
risk. On another board it never writes.

## Install

Secure Boot must be off, or `enable-ec.sh` stops with an error.

**1. Watch first.**

```bash
sudo ./enable-ec.sh          # opens the board's controller to the service, also after a reboot
cp .env.example .env
docker compose up -d
```

Open `http://localhost:8795`. The temperatures must look real, and the rpm must follow the noise you hear.

**2. Then drive.** Set `FAN_CONTROL=1` in `.env` and run `docker compose up -d` again. The page must say that the program
drives the CPU fans.

## The curve

`FAN_CURVE` in `.env` is a list of `degrees:percent`; from this many degrees, this many percent:

```
FAN_CURVE=0:20,50:60,58:70,65:80
```

| Rule | Why |
|---|---|
| the hotter of the CPU and GPU sensors counts | they share one package |
| down a step only 3 °C below it | the fans do not jump back and forth |
| 20 % at least | a fan that stands still needs seconds to catch up |
| at least 40 % at 65 °C | the firmware itself has the fans turning by then |
| 80 % at most, reached by 80 °C at the latest | [others measured](https://github.com/crmaris/FanControl.AXB35) a hot fan of this board slowing down at 100 % |

A curve that breaks the rules is refused at the start. For less noise move the steps up, for example
`0:20,60:40,70:60,78:80`, and watch "CPU cores slowed down by heat" on the page under load.

## If something goes wrong

- The button on the page gives the fans back to the firmware, and it stays so after a restart.
- `docker compose down` gives them back too. So does the program when it loses the CPU temperature.
- If the fans have not obeyed for 20 seconds, the program gives them back and exits, and docker starts it again. Fans that
  cannot go back are left at 80 %.
- After `docker kill` the last speed stays. Start the service again: it takes the fans over, or, with `FAN_CONTROL=0`, gives
  them back to the firmware. This is the only thing it writes with `FAN_CONTROL=0`. On an untested BIOS it does not write; the
  page says that the fans are held, and `FAN_CONTROL=untested` gives them back.
- Run `enable-ec.sh` while the service is down. When it has to load the module again, it refuses to do so under a running one.
- The firmware always drives the third fan, the system one: the board has no documented register for it.

The history is in `data/`, one file a day, thirty files at most.

From another computer: set `BIND=0.0.0.0` in `.env`. The page has no password, and anyone who opens it can press the button.

## Undo

```bash
docker compose down
sudo rm /etc/modprobe.d/ec_sys.conf /etc/modules-load.d/ec_sys.conf
sudo modprobe -r ec_sys
```
