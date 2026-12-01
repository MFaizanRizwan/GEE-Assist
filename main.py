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
PACKAGES = ("PyQt6.QtWidgets", "PyQt6.QtWebEngineWidgets", "PyQt6.QtWebChannel", "PyQt6.QtNetwork", "numpy", "rasterio", "ee",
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


def _check_terrain() -> None:
    """Write a small projected DEM (with no-data) and render every DEM-page product from it: the
    GeoTIFF reading/writing, map projections and the contour drawing, as the installed app runs them."""
    import tempfile

    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    from backend.business.terrain.terrain_service import TerrainService

    y, x = np.mgrid[0:120, 0:160]
    z = (500 + 300 * np.sin(x / 20) * np.cos(y / 15)).astype("float32")
    z[:5] = -9999
    with tempfile.TemporaryDirectory() as folder:
        path = f"{folder}/dem.tif"
        with rasterio.open(path, "w", driver="GTiff", width=160, height=120, count=1, dtype="float32",
                           crs="EPSG:32643", transform=from_origin(300000, 3500000, 30, 30), nodata=-9999) as dst:
            dst.write(z, 1)
        service = TerrainService()
        info = service.describe(path)
        for product in ("elevation", "hillshade", "slope", "aspect", "contours"):
            service.render(info, product, {})
        service.save_product(info, "slope", f"{folder}/slope.tif")


def _self_check(argv: list[str]) -> bool:
    """``--self-check <file>``: import every package and every app module, check the bundled
    files, write a report and exit (no window). Proves a build contains everything it needs."""
    if "--self-check" not in argv:
        return False
    import importlib
    import pkgutil
    import traceback

    from backend.config.paths import BUNDLE_ROOT

    failures, checked, modules, failed = [], 0, [], 0

    def attempt(label, action):
        nonlocal checked, failed
        checked += 1
        try:
            action()
        except BaseException:   # noqa: BLE001 - every failure is reported, none stops the check
            # the whole error, indented under its label: a library's message can span many lines
            # (CuPy's starts with a row of "=" and gives the cause only further down)
            lines = traceback.format_exc().strip().splitlines()
            failed += 1
            failures.append(f"{label}: {lines[-1]}")
            failures.extend("    | " + line for line in lines[-40:])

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
    attempt("DEM: every product renders (contours too)", _check_terrain)
    index = argv.index("--self-check")
    # the module list lets a build be compared with the source: a module left out of a build is
    # not listed at all, so it could not fail above
    report = "\n".join([f"checked {checked}", f"failed {failed}", *failures,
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


def _point_cupy_at_the_bundled_cuda() -> None:
    """In the installed app, before anything can import CuPy: CUDA_PATH -> the app's own CUDA
    folder (a packaged app has no site-packages for CuPy to search)."""
    if getattr(sys, "frozen", False):
        from backend.business.analysis.compute_device import use_bundled_cuda

        use_bundled_cuda()


if __name__ == "__main__":
    _give_streams_somewhere_to_go()
    _point_cupy_at_the_bundled_cuda()
    if _write_version(sys.argv) or _self_check(sys.argv):
        sys.exit(0)
    _running = _hold_running_mutex()   # kept for the life of the app
    from frontend.app import run

    sys.exit(run())
