"""Leave out of the app what Gaze Bridge never uses: about 1 GB of it.

    python app/slim.py <site-packages of the app being built>

mlx-whisper and MediaPipe ask for these packages, but only for jobs we don't do:
PyTorch to convert models, numba and SciPy for word timings, Matplotlib to draw plots.
The last three are imported at start all the same, so tiny stand-ins take their place.
Never run it on .venv, only on the copy inside the app.
"""
import re
import shutil
import sys
from importlib.metadata import distributions
from pathlib import Path

UNUSED = {"torch", "sympy", "mpmath", "networkx", "setuptools",
          "numba", "llvmlite", "scipy",
          "matplotlib", "fonttools", "contourpy", "kiwisolver", "cycler", "pyparsing", "python-dateutil"}
STAND_INS = {
    "numba/__init__.py": "def jit(*args, **kwargs):\n    return lambda f: f\n",
    "scipy/__init__.py": "signal = None\n",
    "matplotlib/__init__.py": "",
    "matplotlib/pyplot.py": "",
}


def slim(site):
    site = Path(site).resolve()
    if ".app/Contents/" not in str(site):
        sys.exit(f"Not inside an app: {site}")
    missing, doomed, kept = set(UNUSED), set(), set()
    for d in distributions(path=[str(site)]):
        name = re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower()
        tops = {f.parts[0] for f in d.files or () if f.parts[0] not in ("..", "__pycache__")}
        if name in UNUSED:
            missing.discard(name)
            doomed |= tops
        else:
            kept |= tops
    if missing:
        sys.exit(f"Not found, so check the list in app/slim.py: {', '.join(sorted(missing))}")
    for top in doomed - kept:                 # a folder another package also uses stays
        p = site / top
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    shutil.rmtree(site / "mlx" / "include", ignore_errors=True)      # only for compiling against MLX
    for name, text in STAND_INS.items():
        p = site / name
        p.parent.mkdir(exist_ok=True)
        p.write_text('"""Stand-in: see app/slim.py in the Gaze Bridge repository."""\n' + text)


if __name__ == "__main__":
    slim(sys.argv[1])
