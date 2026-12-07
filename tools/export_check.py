import argparse
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np
from plyfile import PlyData, PlyElement
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

#might end up changing this to other names for groups if more are needed
NAMES = ["Floor", "Ceiling", "Walls", "Staircase", "Other objects"]
STL = np.dtype([("normal", "<f4", 3), ("points", "<f4", (3, 3)), ("attr", "<u2")])

#helper function for sending errors becasue code taking too long
def require(ok, message):
    if not ok:
        raise ValueError(message)

#read the STL of the polycam scan
def stl(path, records):
    with path.open("wb") as stream:
        stream.write(b"Room acoustic geometry in metres".ljust(80, b" "))
        stream.write(struct.pack("<I", len(records)))
        records.tofile(stream)
    with path.open("rb") as stream:
        stream.seek(80)
        (count,) = struct.unpack("<I", stream.read(4))
        read = np.fromfile(stream, STL)
    require(
        len(read) == count and np.array_equal(read, records),
        f"STL readback failed: {path}",
    )
    return read

#get surfaces based on the vertice boundaries
def surface(v, f):
    require(
        len(np.unique(v, axis=0)) == len(v),
        "Weld coincident vertices before validation",
    )
    require(len(np.unique(f)) == len(v), "Unused vertices")
    p = v[f].astype(float)
    normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    require(np.all(np.linalg.norm(normal, axis=1) > 0), "Zero-area triangle")
    require(len(np.unique(np.sort(f, axis=1), axis=0)) == len(f), "Duplicate faces")
    edges = f[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    key = edges.min(1).astype(np.int64) * len(v) + edges.max(1)
    order = np.argsort(key)
    _, count = np.unique(key, return_counts=True)
    require(np.all(count == 2), "Open boundary or non-manifold edge")
    a, b = order[::2], order[1::2]
    require(np.all(edges[a, 0] != edges[b, 0]), "Inconsistent winding")
    graph = coo_matrix(
        (np.ones(len(a), bool), (a // 3, b // 3)), shape=(len(f), len(f))
    )
    require(
        connected_components(graph, directed=False, return_labels=False) == 1,
        "Disconnected boundary",
    )
    
    # at a manifold vertex all incident corners belong to the same fan
    corners = np.arange(f.size).reshape(f.shape)
    next_corner = corners[:, [1, 2, 0]].ravel()
    fan = coo_matrix(
        (
            np.ones(len(order), bool),
            (np.r_[a, b], np.r_[next_corner[b], next_corner[a]]),
        ),
        shape=(f.size, f.size),
    )
    require(
        connected_components(fan, directed=False, return_labels=False) == len(v),
        "Non-manifold vertex",
    )
    vol = np.einsum("ij,ij->i", p[:, 0], normal).sum() / 6
    require(vol > 0, "Expected outward normals for the acoustic air volume")
    return float(vol), normal / np.linalg.norm(normal, axis=1)[:, None]


def probes(v, f, path):
    tri = v[f].astype(float)
    a, b, c = tri.transpose(1, 0, 2)
    ab = b - a
    ac = c - a
    det = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    keep = abs(det) > 1e-12
    a, ab, ac, det = a[keep], ab[keep], ac[keep], det[keep]
    results = {}
    rows = json.loads(path.read_text())
    require(isinstance(rows, list) and rows, "Supply at least one measured room probe")
    for row in rows:
        require(isinstance(row["name"], str) and row["name"].strip() and row["name"] not in results,
                "Each probe needs a unique name")
        require(len(row["z"]) > 0 and np.isfinite(row["z"]).all() and
                np.isfinite(row["tolerance_m"]) and row["tolerance_m"] >= 0, "Invalid probe")
        x, y = row["xy"]
        dx = x - a[:, 0]
        dy = y - a[:, 1]
        u = (dx * ac[:, 1] - dy * ac[:, 0]) / det
        w = (ab[:, 0] * dy - ab[:, 1] * dx) / det
        inside = (u >= -1e-9) & (w >= -1e-9) & (u + w <= 1 + 1e-9)
        z = np.sort((a[:, 2] + u * ab[:, 2] + w * ac[:, 2])[inside])
        if len(z):
            z = z[np.r_[True, np.diff(z) > 1e-5]]
        require(
            len(z) == len(row["z"])
            and np.allclose(z, row["z"], atol=row["tolerance_m"], rtol=0),
            f"Probe {row['name']} measured {z.tolist()}",
        )
        results[row["name"]] = z.tolist()
    return results

#get the volume of the mesh
def mesh_volume(executable, work, points, faces, target):
    plc = work / "room.poly"
    with plc.open("w") as out:
        out.write(f"{len(points)} 3 0 0\n")
        np.savetxt(
            out,
            np.column_stack((np.arange(1, len(points) + 1), points)),
            fmt=["%d", "%.12g", "%.12g", "%.12g"],
        )
        out.write(f"{len(faces)} 0\n")
        np.savetxt(out, faces + 1, fmt="1 0\n3 %d %d %d")
        out.write("0\n0\n")
    for switches, log in [("-d", "intersections"), ("-pq5An", "volume")]:
        result = subprocess.run(
            [str(executable), switches, plc.name],
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        (work / (log + ".log")).write_text(result.stdout)
        require(
            result.returncode == 0
            and not re.search(
                r"skipped|program stopped|fatal error|found [1-9][0-9]* self.intersecting|two segments exactly intersect",
                result.stdout,
                re.I,
            ),
            f"TetGen failed; inspect {work}/{log}.log",
        )
        if switches == "-d":
            require(
                re.search(
                    r"surface mesh is correct|no.*intersect", result.stdout, re.I
                ),
                f"Unrecognized TetGen diagnostic. Inspect {work}/{log}.log",
            )
    nodes = np.loadtxt(work / "room.1.node", skiprows=1, usecols=(0, 1, 2, 3), ndmin=2)
    ids = nodes[:, 0].astype(int)
    order = np.argsort(ids)
    ids = ids[order]
    nodes = nodes[order, 1:]
    t = np.loadtxt(
        work / "room.1.ele", skiprows=1, usecols=(1, 2, 3, 4), ndmin=2, dtype=int
    )
    with (work / "room.1.ele").open() as handle:
        count, corners, *_ = map(int, handle.readline().split())
    require(
        len(t) == count and count > 0 and corners == 4, "Incomplete tetrahedron file"
    )
    total = 0.0
    minimum = float("inf")
    for block in np.array_split(t, max(1, len(t) // 100000)):
        idx = np.searchsorted(ids, block)
        require(
            (idx < len(ids)).all() and np.array_equal(ids[idx], block),
            "Unresolved tetrahedron node",
        )
        a, b, c, d = nodes[idx].transpose(1, 0, 2)
        volume = np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a) / 6
        require(np.all(volume > 0), "Nonpositive tetrahedron")
        minimum = min(minimum, float(volume.min()))
        total += float(volume.sum())
    require(
        abs(total - target) / target < 0.001,
        "Tetrahedral volume differs from boundary by >0.1%",
    )
    return dict(
        tetrahedra=len(t),
        tet_volume_m3=total,
        minimum_tet_m3=minimum,
        executable=str(executable),
    )

#run main calculations with requirements for valid and invalid vertices, etc.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesh", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--tetgen", default="/Applications/isimpa.app/Contents/MacOS/tetgen"
    )
    parser.add_argument("--probes", type=Path)
    parser.add_argument("--groups", type=Path, help="JSON array of surface group names in mesh ID order")
    args = parser.parse_args()
    names = json.loads(args.groups.read_text()) if args.groups else NAMES
    require(isinstance(names, list) and names and all(isinstance(n, str) and
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]*", n) for n in names),
            "Use nonempty group names with letters, digits, spaces, underscores or hyphens")
    stems = [n.replace(" ", "_").casefold() for n in names]
    require(len(set(stems)) == len(names) and "room_combined" not in stems, "Conflicting STL names")
    out = args.out.resolve()
    resolved = shutil.which(args.tetgen)
    if not resolved:
        parser.error("TetGen unavailable. Supply --tetgen /path/to/tetgen")
    with np.load(args.mesh, allow_pickle=False) as data:
        v = data["v"].astype("<f4")
        f = data["f"]
        g = data["g"]
    require(
        v.ndim == 2 and v.shape[1] == 3 and np.isfinite(v).all(), "Invalid vertices"
    )
    require(
        f.ndim == 2
        and f.shape[1] == 3
        and len(f) > 0
        and f.dtype.kind in "iu"
        and f.min() >= 0
        and f.max() < len(v),
        "Invalid face indices",
    )
    require(
        g.shape == (len(f),) and g.dtype.kind in "iu" and g.min() >= 0 and g.max() < len(names),
        "Invalid group IDs",
    )
    target, normal = surface(v, f)
    out.mkdir(parents=True, exist_ok=False)
    work = out / "validation"
    work.mkdir()
    records = np.zeros(len(f), STL)
    records["normal"] = normal
    records["points"] = v[f]
    combined = stl(out / "Room_combined.stl", records)
    for i, name in enumerate(names):
        if not np.any(g == i):
            continue
        patch = stl(out / (name.replace(" ", "_") + ".stl"), records[g == i])
        require(np.array_equal(combined[g == i], patch), "Patch mismatch")
    vertices = np.rec.fromarrays(v.T, names="x,y,z")
    faces = np.empty(len(f), dtype=[("vertex_indices", "<i4", 3), ("layer_id", "<i4")])
    faces["vertex_indices"] = f
    faces["layer_id"] = g
    layers = np.empty(len(names), dtype=[("layer_name", object)])
    for i, name in enumerate(names):
        layers["layer_name"][i] = np.frombuffer(name.encode(), dtype="u1")
    path = out / "Room_grouped.ply"
    PlyData(
        [
            PlyElement.describe(vertices, "vertex"),
            PlyElement.describe(faces, "face"),
            PlyElement.describe(layers, "layer", val_types={"layer_name": "u1"}),
        ],
        text=False,
        byte_order="<",
    ).write(path)
    p = PlyData.read(path)
    require(
        np.array_equal(np.column_stack([p["vertex"][k] for k in "xyz"]), v)
        and np.array_equal(np.stack(p["face"]["vertex_indices"]), f)
        and np.array_equal(p["face"]["layer_id"], g)
        and [bytes(x).decode() for x in p["layer"]["layer_name"]] == names,
        "Named PLY failed readback",
    )
    points, faces = np.unique(
        combined["points"].reshape(-1, 3), axis=0, return_inverse=True
    )
    checks = probes(v, f, args.probes) if args.probes else {}
    report = dict(
        surface_volume_m3=target,
        faces=len(f),
        group_counts=dict(zip(names, np.bincount(g.astype(np.int64), minlength=len(names)).tolist())),
        vertical_probes_m=checks,
        desktop_import="untested",
        simulation="not run",
    )
    report.update(
        mesh_volume(
            Path(resolved).resolve(), work, points, faces.reshape(-1, 3), target
        )
    )
    (out / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
