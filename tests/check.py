import sys, tempfile, shutil, json, os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import workflow as w
import numpy as np
from scipy.spatial import ConvexHull

with tempfile.TemporaryDirectory(prefix="Room test ") as d:
    root = Path(d)
    geo = root / "geometry"
    geo.mkdir()
    for name in ["spps", "classicalTheory", "claude"]:
        p = root / name
        shutil.copyfile(Path(__file__).with_name("standin.py"), p)
        p.chmod(0o755)
    v = np.array([[x, y, z] for x in [0, 4] for y in [0, 5] for z in [0, 3]], float)
    f = ConvexHull(v).simplices.copy()
    for t in f:
        a, b, c = v[t]
        if np.dot(np.cross(b - a, c - a), a - v.mean(0)) < 0:
            t[:] = t[::-1]
    g = (v[f][:, :, 2].max(1) > 0).astype(int)
    np.savez(geo / "final.npz", v=v, f=f, g=g)
    w.save(geo / "groups.json", ["Floor", "Walls"])
    scan = root / "input.obj"
    scan.write_text("# test")
    rew = root / "measurement.txt"
    rew.write_text(
        "Format is freq (Hz), BW (octaves), EDT (s), r, T20 (s), r\n"
        + "".join(f"{h}\t1/1\t0.4\t-1\t0.5\t-1\n" for h in w.cal.HZ)
    )
    cfg = dict(
        room=d,
        app=d,
        rew=str(rew),
        scan=str(scan),
        claude=str(root / "claude"),
        brief="test",
        message="first turn",
        attachment="",
        speaker="1 1 1",
        mic="2 2 1",
        duration=2,
        particles=1000,
        step=0.01,
        tolerance=5,
        spacing=3,
        vertical=1,
        jobs=2,
        rows=[
            dict(group="Floor", material="Wood floor", lock=True),
            dict(group="Walls", material="Plaster", lock=False),
        ],
    )

    def run(op):
        w.main(dict(cfg, op=op))

    run("chat")
    cfg["message"] = "second turn"
    run("chat")
    run("groups")
    run("draft")
    run("build")
    out = Path((root / "current.txt").read_text())
    cfg["assigned"] = str(out / "baseline.proj")
    run("import")
    assert w.read(root / "imported.json")[0]["alpha"].startswith("0.15 ")
    run("both")
    for k in ["receiver", "source"]:
        assert (
            w.openpyxl.load_workbook(out / (k + ".xlsx"))["Position metrics"].max_row
            > 6
        )
    assert all(
        row[4]
        for row in list(
            w.openpyxl.load_workbook(out / "fitted_coefficients.xlsx").active.values
        )[1:]
    )
    print("PASS")
