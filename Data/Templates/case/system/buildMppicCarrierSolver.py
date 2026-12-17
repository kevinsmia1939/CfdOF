%{%(mppicCarrierForce%)
%:True
# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

"""Build a case-local OpenCFD MPPICFoam with fvOptions on the carrier equation."""

import os
from pathlib import Path
import re
import shutil
import subprocess


def insert(text, anchor, replacement, filename):
    if text.count(anchor) != 1:
        raise RuntimeError(f"Unrecognised OpenFOAM source layout in {filename}: {anchor.strip()}")
    return text.replace(anchor, replacement)


def main():
    source = Path(os.environ["WM_PROJECT_DIR"]) / "applications/solvers/lagrangian/DPMFoam"
    if not (source / "MPPICFoam/MPPICFoam.C").is_file() or shutil.which("wmake") is None:
        raise RuntimeError("MPPICFoam carrier forcing needs the OpenCFD solver sources and wmake.")
    build = Path(__file__).resolve().parent / "mppicCarrierSolver"
    binary = build / "bin"
    binary.mkdir(parents=True, exist_ok=True)
    edits = {
        "DPMFoam.C": (
            ('#include "pimpleControl.H"', '#include "pimpleControl.H"\n#include "fvOptions.H"'),
            ('    #include "createFields.H"',
             '    #include "createFields.H"\n'
             '    fv::options& carrierOptions(fv::options::New(mesh));'),
            ('            if (pimple.turbCorr())',
             '            carrierOptions.correct(Uc);\n\n            if (pimple.turbCorr())'),
        ),
        "UcEqn.H": (
            ('    (1.0/rhoc)*cloudSU', '    (1.0/rhoc)*cloudSU + carrierOptions(Uc)'),
            ('UcEqn.relax();', 'UcEqn.relax();\ncarrierOptions.constrain(UcEqn);'),
        ),
    }

    # Work on copies. The installed solver files and binary are left intact.
    files = list(source.glob("*.H")) + [source / "DPMFoam.C"]
    files += list((source / "DPMTurbulenceModels").glob("*.H"))
    files += list((source / "DPMTurbulenceModels").glob("*.C"))
    files += [source / "MPPICFoam/MPPICFoam.C", source / "MPPICFoam/Make/options",
              source / "MPPICFoam/Make/files"]
    targets = {}
    for path in files:
        relative = path.relative_to(source)
        text = path.read_text()
        for anchor, replacement in edits.get(str(relative), ()):
            text = insert(text, anchor, replacement, relative)
        if relative == Path("MPPICFoam/Make/files"):
            text, count = re.subn(r"(?m)^EXE\s*=.*$", "EXE = $(CFDOF_MPPIC_BIN)/MPPICFoam", text)
            if count != 1:
                raise RuntimeError("Could not set the output path in the OpenFOAM MPPICFoam Make/files.")
        targets[build / relative] = text

    for path, text in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_text() != text:
            path.write_text(text)
    env = dict(os.environ, CFDOF_MPPIC_BIN=str(binary))
    # FreeCAD displays all stderr in red, including harmless compiler diagnostics.
    log = Path.cwd() / "log.buildMppicCarrierSolver"
    print(f"Preparing MPPICFoam with carrier forces. The first build can take several minutes. See {log}", flush=True)
    with log.open("w") as stream:
        result = subprocess.run(["wmake"], cwd=build / "MPPICFoam", env=env,
                                stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode or not os.access(binary / "MPPICFoam", os.X_OK):
        lines = log.read_text(errors="replace").splitlines()
        reason = next((line for line in lines if "error:" in line.lower()), None)
        raise RuntimeError(f"{reason or 'No working executable produced'}. See {log}")
    print("MPPICFoam is ready. Preparing the mesh and particle injection.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, subprocess.CalledProcessError) as err:
        raise SystemExit(f"Fatal error: Cannot build MPPICFoam with carrier momentum sources: {err}")
%}
