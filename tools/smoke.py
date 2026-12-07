import argparse
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import numpy as np

#create fake room to test TetGen code on (numpy array)
p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--tetgen", default="/Applications/isimpa.app/Contents/MacOS/tetgen")
args = p.parse_args()
v = np.array(
    [
        [0, 0, 0],
        [2, 0, 0],
        [2, 3, 0],
        [0, 3, 0],
        [0, 0, 4],
        [2, 0, 4],
        [2, 3, 4],
        [0, 3, 4],
    ]
)
f = np.array(
    [
        [0, 2, 1],
        [0, 3, 2],
        [4, 5, 6],
        [4, 6, 7],
        [0, 1, 5],
        [0, 5, 4],
        [1, 2, 6],
        [1, 6, 5],
        [2, 3, 7],
        [2, 7, 6],
        [3, 0, 4],
        [3, 4, 7],
    ]
)
#create temporary file to run the subprocesses on
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    np.savez(
        root / "fixture.npz", v=v, f=f, g=np.array([0, 0, 1, 1, 2, 2, 2, 2, 3, 3, 4, 4])
    )
    probes = root / "probes.json"
    probes.write_text(
        json.dumps(
            [dict(name="clear height", xy=[0.7, 1.4], z=[0, 4], tolerance_m=0.00001)]
        )
    )
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("export_check.py")),
            str(root / "fixture.npz"),
            str(root / "out"),
            "--tetgen",
            args.tetgen,
            "--probes",
            str(probes),
        ],
        check=True,
    )
    #if it passes, print this to show the programs are working
    print(
        "PASS: 24 m³ box, five example labels, PLY/STL readback and positive-volume tetrahedra."
    )
