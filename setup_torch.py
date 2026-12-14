"""Choose the PyTorch build during setup (Windows, Linux): with an NVIDIA graphics card, offer the CUDA build, which makes
vectorizing (markers, sprites) several to tens of times faster than the CPU build that a plain `pip install torch` gives.

Linux: the CPU build unless the graphics card is chosen (a plain `pip install torch` brings the large CUDA build there).
Run by setup.bat / setup.sh with the .venv Python. Running it again lets you change the choice.
Standard library only (it runs before anything else is installed).
"""
import subprocess
import sys

INDEX = "https://download.pytorch.org/whl/"


def gpu():
    """(name, compute capability as float or None, driver major as int or None), or None without an NVIDIA GPU"""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    if not out:
        return None
    name, drv = [x.strip() for x in (out[0].split(",") + [""])[:2]]
    cc = None
    try:   # compute_cap needs a fairly recent driver; without it we pick the build that covers the most cards
        c = subprocess.run(["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
        cc = float(c[0]) if c else None
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    try:
        major = int(drv.split(".")[0])
    except ValueError:
        major = None
    return name, cc, major


def pick(cc, major):
    """Which CUDA build fits the card and driver. cu130: Turing (RTX 20 / GTX 16) or newer with driver 580+.
    cu126: older cards (GTX 10 and earlier) or older drivers (527+). None: the driver is too old"""
    if major is not None and major < 527:
        return None
    if (cc is None or cc >= 7.5) and major is not None and major >= 580:
        return "cu130"
    return "cu126"


def current():
    """'cpu', 'cuXXX' or None (torch not installed yet)"""
    r = subprocess.run([sys.executable, "-c", "import torch; print(torch.version.cuda or 'cpu')"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    v = r.stdout.strip()
    return "cpu" if v == "cpu" else "cu" + v.replace(".", "")


def ask(q, default=True):
    try:
        a = input(f"{q} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    except EOFError:
        return default
    return default if not a else a.startswith("y")


def pip(*args):
    return subprocess.run([sys.executable, "-m", "pip", "install", *args]).returncode == 0


def main():
    linux = sys.platform.startswith("linux")
    if sys.platform != "win32" and not linux:
        print("PyTorch: the standard build (Apple Silicon Macs use the GPU automatically).")
        return 0
    g = gpu()
    want = "cpu"
    have = current()
    setup = "setup.sh" if linux else "setup.bat"
    if g:
        name, cc, major = g
        tag = pick(cc, major)
        print(f"\nNVIDIA graphics card found: {name}")
        if tag is None:
            print(f"Its driver is too old for PyTorch's GPU build. Update the NVIDIA driver and run {setup} again to use it.")
            print("Continuing with the CPU build (works, but vectorizing is much slower).")
        else:
            print("Using it (CUDA) makes vectorizing markers and sprites several to tens of times faster.")
            print("It downloads about 2.5 GB more than the CPU build.")
            if ask("Use the graphics card (CUDA)?", not linux or have not in (None, "cpu")):
                want = tag
    else:
        print("\nNo NVIDIA graphics card found: using the CPU build of PyTorch.")

    if have == want or (want == "cpu" and have is None and not linux):
        if have:
            print(f"PyTorch ({have}) is already installed.")
        return 0   # a CPU install (or nothing to change) is left to requirements.txt
    print(f"\nInstalling PyTorch ({'CPU' if want == 'cpu' else f'CUDA {want[2:-1]}.{want[-1]}'})…")
    extra = ["--force-reinstall", "--no-deps"] if have else []   # replace the other build; its dependencies are already there
    ok = pip("torch", "torchvision", "--index-url", INDEX + want, *extra)
    if not ok:
        print("[ERROR] Could not install PyTorch from " + INDEX + want)
        return 1
    if want != "cpu":
        r = subprocess.run([sys.executable, "-c",
                            "import torch; print('OK: ' + torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NO')"],
                           capture_output=True, text=True)
        msg = (r.stdout or "").strip()
        if msg.startswith("OK"):
            print(f"GPU ready ({msg[4:]}).")
        else:
            print("[WARNING] PyTorch's GPU build is installed but cannot use the card. Updating the NVIDIA driver usually fixes it.")
            print("Marker Clusters still works on the CPU meanwhile.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
