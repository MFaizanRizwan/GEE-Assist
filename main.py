"""GEE-Assist entry point. Run with:  python main.py

``GEE-Assist.exe --write-version <file>`` writes the app's version into <file> and exits at
once, without opening a window: the updater uses it to check that a downloaded release starts
and is the version it should be.

While it runs, the app holds the named mutex ``GEE-Assist-Running``: the Setup (see
installer/GEE-Assist.iss) waits for it to go before it replaces the app's files.
"""

import sys

APP_MUTEX = "GEE-Assist-Running"


def _hold_running_mutex():
    """Tell the Setup the app is running (Windows frees the mutex when the process ends)."""
    if sys.platform != "win32":
        return None
    import ctypes

    return ctypes.windll.kernel32.CreateMutexW(None, False, APP_MUTEX)


# Third-party packages the app imports (cupy is optional: only for NVIDIA GPUs, never bundled).
PACKAGES = ("PyQt6.QtWidgets", "PyQt6.QtWebEngineWidgets", "PyQt6.QtWebChannel", "numpy", "rasterio", "ee",
            "google.genai", "google.auth.transport.requests", "httpx", "keyring", "pydantic", "dotenv",
            "shapefile", "markdown_pdf", "pymupdf", "spacy", "en_core_web_sm", "sklearn", "scipy", "xgboost",
            "lightgbm", "torch", "joblib", "cupy")
# Files the app reads at run time, relative to the bundle.
DATA_FILES = ("frontend/resources/aoi_map.html", "frontend/resources/layer_map.html", "docs/GKONSOL.md",
              "assets/app.ico")


def _check_cuda() -> None:
    """The GPU parts work without a GPU being present: CUDA's runtime and NVRTC load (from the
    app's own cuda folder when installed) and NVRTC compiles a kernel with CuPy's headers for an
    NVIDIA card (an RTX 20-series here). Only running it needs the card."""
    import os

    from backend.business.analysis.compute_device import BUNDLED_CUDA, use_bundled_cuda
    from backend.config.paths import FROZEN

    if FROZEN and not use_bundled_cuda():
        raise FileNotFoundError(f"{BUNDLED_CUDA / 'bin'} is missing")
    import cupy
    from cupy.cuda import nvrtc, runtime

    runtime.runtimeGetVersion()
    include = os.path.join(os.path.dirname(cupy.__file__), "_core", "include")
    source = ('#include <cupy/carray.cuh>\nextern "C" __global__ void k(const float* a, float* b, int n)'
              '{int i = blockIdx.x * blockDim.x + threadIdx.x; if (i < n) b[i] = sqrtf(a[i]);}')
    program = nvrtc.createProgram(source, "check.cu", [], [])
    nvrtc.compileProgram(program, ["-arch=compute_75", "-std=c++17", "-I" + include])
    if not nvrtc.getPTX(program):
        raise RuntimeError("NVRTC produced no code")


def _self_check(argv: list[str]) -> bool:
    """``--self-check <file>``: import every package and every app module, check the bundled
    files, write a report and exit (no window). Proves a build contains everything it needs."""
    if "--self-check" not in argv:
        return False
    import importlib
    import pkgutil
    import traceback

    from backend.config.paths import BUNDLE_ROOT

    failures, checked, modules = [], 0, []

    def attempt(label, action):
        nonlocal checked
        checked += 1
        try:
            action()
        except BaseException:   # noqa: BLE001 - every failure is reported, none stops the check
            failures.append(f"{label}: {traceback.format_exc(limit=1).strip().splitlines()[-1]}")

    for name in PACKAGES:
        attempt(f"package {name}", lambda name=name: importlib.import_module(name))
    for root in ("backend", "frontend"):
        package = importlib.import_module(root)
        for info in pkgutil.walk_packages(package.__path__, root + "."):
            modules.append(info.name)
            attempt(f"module {info.name}", lambda name=info.name: importlib.import_module(name))
    for relative in DATA_FILES:
        def exists(relative=relative):
            if not (BUNDLE_ROOT / relative).is_file():
                raise FileNotFoundError(relative)
        attempt(f"file {relative}", exists)
    attempt("spaCy model loads", lambda: importlib.import_module("spacy").load("en_core_web_sm"))
    attempt("GPU: CUDA libraries load and compile a kernel", _check_cuda)
    index = argv.index("--self-check")
    # the module list lets a build be compared with the source: a module left out of a build is
    # not listed at all, so it could not fail above
    report = "\n".join([f"checked {checked}", f"failed {len(failures)}", *failures,
                        *(f"has {name}" for name in sorted(modules))]) + "\n"
    if index + 1 < len(argv):
        with open(argv[index + 1], "w", encoding="utf-8") as out:
            out.write(report)
    return True


def _write_version(argv: list[str]) -> bool:
    if "--write-version" not in argv:
        return False
    index = argv.index("--write-version")
    from backend.config.version import APP_VERSION

    if index + 1 < len(argv):
        with open(argv[index + 1], "w", encoding="utf-8") as report:
            report.write(APP_VERSION)
    return True


def _give_streams_somewhere_to_go() -> None:
    """The installed app has no console, so sys.stdout and sys.stderr are None; anything that
    writes or flushes them (a library's warning, a progress bar) would crash it. Send them to
    nowhere instead."""
    import os

    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


if __name__ == "__main__":
    _give_streams_somewhere_to_go()
    if _write_version(sys.argv) or _self_check(sys.argv):
        sys.exit(0)
    _running = _hold_running_mutex()   # kept for the life of the app
    from frontend.app import run

    sys.exit(run())
