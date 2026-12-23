# Hold the bus clock when the NPU works beside the GPU

You need this if both are true:

- a model runs on the GPU with an engine that does not hold the clock itself, such as gufo;
- small models run on the NPU at the same time.

NPU off, or Halogen runs the GPU model? Skip it. Halogen holds the clock itself, but only while its own GPU model runs.

## What happens without it

The GPU and the NPU share one bus. The driver moves its clock (FCLK) up and down with the load, from 400 to 2000 MHz.
On our Bosgame M5 (BIOS 1.10) the GPU model crashed twice in one morning with the clock on `auto`:

| | First | Second |
|---|---|---|
| Error | `Memory access fault … Page not present` | `HSA_STATUS_ERROR_ILLEGAL_INSTRUCTION` |
| NPU requests in the minute before | 128 | 134 |

For 90% of the time the NPU got 6 requests a minute or fewer, so both crashes fell on bursts, and each hit a different part
of the engine. The cause is not proven: these are two crashes on one machine. Our second machine ran the same engine build
with the NPU idle and did not crash, but its BIOS (3.11) and its IOMMU setting differ too.

**Holding the clock does not help everyone.** Owners report hangs of the whole machine with the clock held as well; the fix is
expected from the BIOS. It is no reason to turn the NPU on where [the machine](../host/) page says to keep it off, on BIOS 3.xx.

We hold the clock this way on one machine, BIOS 1.10, since 23 December 2026.

## Run

```bash
docker compose up -d
docker logs fclk-hold      # fabric clock held: 7: 2000Mhz *   ("held already" if something else did it)
```

The service starts with the machine, checks the clock once a minute and sets it again if something moved it. The model
does not need a restart.

## Check

```bash
cat /sys/class/drm/card*/device/pp_dpm_fclk
```

The star must stand at the last line, 2000 MHz.

## Undo

```bash
docker compose down        # the clock goes back to the driver
```

Stop the NPU models first: with the clock back on `auto` they are again where the crashes were. After `docker kill` the clock
stays held until the service stops normally or the machine reboots.
