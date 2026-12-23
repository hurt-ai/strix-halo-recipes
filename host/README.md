# The machine

A Strix Halo (Ryzen AI Max+ 395) with Ubuntu, ready for local models. We run two Bosgame M5 (board AXB35-02, 128 GB); the
scripts work out the numbers for your amount of memory. The settings are the ones our machines run with; `setup.sh` has not
yet been run on a bare machine, so do step 4.

Everything that computes lives in containers. The machine itself gets kernel parameters, a memory limit and docker; do not
install ROCm on it.

## 1. BIOS

| Setting | Value | Why |
|---|---|---|
| Secure Boot | off | the [fan service](../fan/) needs access that it blocks |
| Power mode | Performance | full power for the GPU |
| Restore on AC power loss | on | the machine comes back by itself |

Leave the GPU memory (UMA frame buffer) as it is: the script sets it to the minimum from Linux, and the GPU takes what it
needs from the common memory.

### Two branches of BIOS

The Bosgame M5 comes with a BIOS of one of two branches, on boards with the same name. We run both, and everything in this
repository works on both:

| Branch | Ours | GPU and NPU at once | GPU memory (UMA) in the BIOS menu |
|---|---|---|---|
| 1.xx | 1.10, flashed over 1.07 | works for us with the bus clock held, see below | 1.10 has no 512 MB choice: `setup.sh` sets it from Linux |
| 3.xx | 3.11, as it came | can hang the machine: keep the NPU off | `setup.sh` sets it from Linux |

Yours is in `cat /sys/class/dmi/id/bios_version`.

**Never flash an image of the other branch:** it can kill the machine, and the maker's flashing script does not check.
**Do not flash at all if the machine works.** Within 1.xx the reason to go to 1.10 is the NPU beside the GPU. Within 3.xx we stay on 3.11:
owners report that the first build of 3.12 slows the memory down.

After any flash the BIOS settings are back to their defaults: set the table above again and run `setup.sh`.

## 2. Ubuntu

Ubuntu Server 26.04 LTS, the default layout on one disk, with OpenSSH. Take a disk of 2 TB: one large model is 40–110 GB,
and its conversation cache can grow to 150 GB more. Then:

```bash
sudo apt update && sudo apt full-upgrade -y
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

On Ubuntu 24.04 install the newer kernel: `sudo apt install linux-generic-hwe-24.04`. You need Linux 6.18.4 or newer.

## 3. Settings

```bash
sudo ./setup.sh           # the NPU stays off, the GPU reads long prompts faster
sudo ./gpu-firmware.sh
sudo reboot
```

| What `setup.sh` sets | Value on 128 GB | Why |
|---|---|---|
| GPU memory in the BIOS | 512 MB | the rest stays common |
| `amdgpu.gttsize`, `ttm.pages_limit` | 120 GiB | how much common memory the GPU may take |
| `amd_iommu=off` | | reading a prompt is 7–16% faster |
| `init_on_alloc=0` | | the kernel does not wipe memory before giving it out |
| `memlock` | unlimited | the model keeps its weights in memory |
| groups `video`, `render` | your user | access to the GPU |

Need the NPU? Run `sudo NPU=1 ./setup.sh`: it sets `iommu=pt` instead. The GPU and the NPU under
heavy load together can hang the machine until you cut the power. On BIOS 1.10 we run small NPU models beside the GPU
with the bus clock (FCLK) held at 2000 MHz. Halogen holds it by itself while its GPU model runs, if it gets
`/sys:/host/sys` as a volume; with gufo the [fclk](../fclk/) service does. Without it gufo crashed twice in one morning on
ours. Holding the clock does not help every machine: owners report hangs both with it and without it.

`gpu-firmware.sh` puts the GPU firmware of linux-firmware 20261019 into `/lib/firmware/updates`, next to the Ubuntu package.

## 4. Check

After the reboot:

```bash
./check.sh
```

Every line must say `ok`. At the end it prints `VIDEO_GID` and `RENDER_GID` for the `.env` of a model.

## Undo

| What | How |
|---|---|
| kernel parameters | `sudo rm /etc/default/grub.d/zz-strix-halo.cfg && sudo update-grub`, reboot |
| GPU firmware | `sudo rm /lib/firmware/updates/amdgpu/gc_11_5_1_*.bin && sudo update-initramfs -u -k all`, reboot |
| memory limit | `sudo rm /etc/security/limits.d/90-strix-halo.conf` |
