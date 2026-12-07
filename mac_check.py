from pathlib import Path
import numpy as np
from scipy.spatial import ConvexHull
import workflow as w

# creates a small geometric room (via numpy) and tests I-Simpa and other installed software
def check(c):
    root = Path(c["room"]) / "jobs" / ("MacCheck-" + w.stamp())
    geo = root / "geometry"
    geo.mkdir(parents=True)
    v = np.array([[x, y, z] for x in [0, 4] for y in [0, 5] for z in [0, 3]], float)
    f = ConvexHull(v).simplices.copy()
    for t in f:
        a, b, d = v[t]
        if np.dot(np.cross(b - a, d - a), a - v.mean(0)) < 0:
            t[:] = t[::-1]
    np.savez(geo / "final.npz", v=v, f=f, g=(v[f][:, :, 2].max(1) > 0).astype(int))
    w.save(geo / "groups.json", ["Floor", "Walls"])
    rew = root / "synthetic.txt"
    rew.write_text("freq (Hz)\tT20 (s)\n" + "".join(f"{h}\t0.6\n" for h in w.cal.HZ))

    #creates fake classical room in ISimpa with multiple speakers, multiple mics, some other default data
    cfg = dict(
        room=str(root),
        app=c["app"],
        rew=str(rew),
        speaker="1.13 1.21 1.15",
        mic="2.17 2.13 1.31",
        duration=2,
        particles=15000,
        step=0.01,
        tolerance=5,
        spacing=3,
        vertical=1,
        jobs=1,
        rows=[
            dict(group="Floor", material="Wood floor", lock=True),
            dict(group="Walls", material="Plaster", lock=False),
        ],
    )
    print(
        "Synthetic 60 m³ test room. Running your installed Classical Theory and SPPS executables."
    )

    #runs surveys and creates spreadsheets to test if the programs are working
    for op in ["build", "both"]:
        w.main(dict(cfg, op=op))
    out = Path((root / "current.txt").read_text())
    for mode in ["receiver", "source"]:
        sheet = w.openpyxl.load_workbook(out / (mode + ".xlsx"), read_only=True)[
            "Position metrics"
        ]
        w.require(sheet.max_row > 6, "Survey test returned too few rows")
    (Path(c["room"]) / "test-project.txt").write_text(
        str(out / (root.name + "_fitted.proj"))
    )
    print(
        "Mac solver check passed. Use Open test project to inspect the box in I-Simpa. These results are synthetic."
    )
