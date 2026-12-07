from pathlib import Path
from copy import deepcopy
import itertools, json, struct, zipfile, xml.etree.ElementTree as E
import numpy as np
from tools.export_check import surface, require
import calibrate_isimpa as cal

HERE = Path(__file__).resolve().parent

#get text encoded from XML
def xml(r):
    return E.tostring(r, encoding="utf-8", xml_declaration=True)


def setp(r, k, v):
    r.find(".//p[@name='%s']" % k).set("value", str(v))

#load model data (from each group) and check for invalid vertices, triangles, faces
def load(folder):
    with np.load(folder / "final.npz", allow_pickle=False) as a:
        v, f, g = a["v"].astype("<f4"), a["f"], a["g"]
    names = json.loads((folder / "groups.json").read_text())
    require(
        v.ndim == 2 and v.shape[1] == 3 and np.isfinite(v).all(), "Invalid vertices"
    )
    require(
        f.ndim == 2
        and f.shape[1] == 3
        and f.dtype.kind in "iu"
        and len(f) > 0
        and f.min() >= 0
        and f.max() < len(v),
        "Invalid triangles",
    )
    require(
        g.shape == (len(f),)
        and g.dtype.kind in "iu"
        and np.array_equal(np.unique(g), np.arange(len(names))),
        "Each named group needs faces",
    )
    require(
        len(set(s.casefold() for s in names)) == len(names)
        and all(
            s.strip() == s
            and s
            and len(s.encode()) < 240
            and " + " not in s
            and s[0] not in "=+-@"
            and "\n" not in s
            for s in names
        ),
        'Use distinct short group names without " + "',
    )
    order = np.argsort(g, kind="stable")
    f, g = f[order].astype("<i4"), g[order].astype(int)
    vol, _ = surface(v, f)
    print(
        "Closed boundary, %.3f m³. XYZ bounds in metres:" % vol,
        v.min(0),
        v.max(0),
        flush=True,
    )
    return v, f, g, names, vol

#get reader of each I-Simpa scene
def header(v, scene):
    return (
        struct.pack("<6i", 1, 2 if scene else 0, 0, 0, 24 + 12 * len(v), len(v))
        + v.astype("<f4").tobytes()
    )

#return scene files based on a model and the generated mesh
def scene_files(v, f, g, names):
    data = bytearray(header(v, True))
    data.extend(struct.pack("<4i", 4, 0, len(data) + 16, 0))
    files = {}
    for i, name in enumerate(names):
        faces = f[g == i]
        n = len(faces)
        link = len(data) + 272 + 32 * n if i + 1 < len(names) else 0
        data.extend(struct.pack("<3i256si", 1, 0, link, name.encode(), n))
        rows = np.zeros((n, 8), "<i4")
        rows[:, :3] = faces
        rows[:, 3:5] = [0x0101FFFF, 1]
        data.extend(rows.tobytes())
        files[f"{90000+i}.finfo"] = (
            struct.pack("<q", n)
            + np.column_stack((np.full(n, i), np.arange(n))).astype("<i4").tobytes()
        )
    files["sceneMesh.bin"] = bytes(data)
    return files

#generate a mesh in numpy and construct the model
def meshbin(v, f, ids):
    a = np.full((len(f), 6), -1, "<i4")
    a[:, :3] = f
    a[:, 3] = ids
    return (
        header(v, False) + struct.pack("<3i256si", 1, 0, 0, b"", len(f)) + a.tobytes()
    )

#check the volume and mesh using TetGen
def tetra(v, f, volume, points, path):
    import tetgen
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    print("Meshing air and checking face connectivity…", flush=True)
    x, t, *_ = tetgen.TetGen(v.astype(float), f).tetrahedralize(
        nobisect=True, nomergefacet=True, minratio=5, quiet=True
    )
    x = x.astype("<f4")
    t = t.astype("<i4")
    require(
        len(t) > 0 and np.array_equal(x[: len(v)], v),
        "Missing tetrahedra or boundary numbering changed",
    )
    rec = np.zeros((len(t), 25), "<i4")
    rec[:, :4] = t
    faces = rec[:, 5:].reshape(-1, 4, 5)
    faces[:, :, :3] = t[:, [[1, 3, 2], [2, 3, 0], [0, 3, 1], [1, 2, 0]]]
    faces[:, :, 3:] = -1

    # pair shared triangles independently of stored neighbour flags
    keys = np.sort(faces[:, :, :3].reshape(-1, 3), axis=1)
    order = np.lexsort(keys.T)
    s = keys[order]
    same = (s[1:] == s[:-1]).all(1)
    require(not (same[1:] & same[:-1]).any(), "Non-manifold tetrahedra")
    a, b = order[:-1][same], order[1:][same]
    faces[a // 4, a % 4, 4] = b // 4
    faces[b // 4, b % 4, 4] = a // 4
    graph = coo_matrix(
        (np.ones(len(a), bool), (a // 4, b // 4)), shape=(len(t), len(t))
    )
    require(
        connected_components(graph, directed=False, return_labels=False) == 1,
        "Disconnected air volumes",
    )
    outer = order[~(np.r_[False, same] | np.r_[same, False])]
    boundary = np.sort(f, axis=1)
    idx = np.lexsort(boundary.T)
    require(
        np.array_equal(keys[outer], boundary[idx]),
        "Tetrahedral boundary differs from room. Ask LLM to simplify or repair it.",
    )
    faces[outer // 4, outer % 4, 3] = idx
    found = np.zeros(len(points), bool)
    total = 0.0
    for block in np.array_split(t, 1 + len(t) // 50000):
        c = x[block].astype(float)
        m = c[:, 1:] - c[:, :1]
        d = np.linalg.det(m)
        require((d > 0).all(), "Degenerate tetrahedron at solver precision")
        total += d.sum() / 6
        for i, p in enumerate(points):
            sel = ((c.min(1) <= p) & (p <= c.max(1))).all(1)
            if sel.any():
                w = np.linalg.solve(
                    m[sel].transpose(0, 2, 1), (p - c[sel, 0])[:, :, None]
                )[:, :, 0]
                found[i] |= ((w.min(1) >= -1e-7) & (w.sum(1) <= 1.0000001)).any()
    require(abs(total - volume) < volume * 0.001, "Air volume mismatch")
    for ok, label in zip(found, ["Speaker", "Microphone"]):
        require(ok, label + " outside room. Check final XYZ coordinates.")
    with path.open("wb") as out:
        out.write(struct.pack("<ii", len(t), len(x)))
        x.tofile(out)
        rec.tofile(out)
    print(len(t), "connected tetrahedra. Both positions located.")

#create project based on current project xml, deep copy of the project, user materials, and the new model
def project(mesh, points, settings, curves, out):
    v, f, g, names, vol = mesh
    r = E.parse(HERE / "project.xml").getroot()
    sg = r.find(".//sgroupes")
    group = sg[0]
    sg[:] = []
    user = r.find(".//usermaterial")
    material = user.find(".//usermat")
    counter = itertools.count(100000)

    def clone(node):
        node = deepcopy(node)
        for e in node.iter():
            if "wxid" in e.attrib:
                e.set("wxid", str(next(counter)))
        return node

    tri = v[f].astype(float)
    area = (
        np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
        / 2
    )
    for k, val in dict(
        nbfacemodel=len(f),
        nbsurfacegroup=len(names),
        volmodel=vol,
        surfscene=area.sum(),
        **settings,
    ).items():
        setp(r, k, val)
    for e in r.findall('.//Core//p[@eid="69"]'):
        if e.get("name", "").isdigit():
            e.set("value", str(int(int(e.get("name")) in cal.HZ)))
    for key, p in zip(
        ["pos_source", "pos_recepteur", "direction_dot"],
        [*points, points[1] + [0, 0, 1]],
    ):
        for axis, val in zip("xyz", p):
            setp(r.find(".//position[@name='%s']" % key), axis, val)
    for i, name in enumerate(names):
        gr = clone(group)
        gr.set("name", name)
        gr.set("facesFile", f"{90000+i}.finfo")
        setp(gr, "aire", area[g == i].sum())
        sg.append(gr)
        ident = 10000 + i
        setp(gr, "idmat", ident)
        mat = clone(material)
        user.append(mat)
        mat.set("name", name + (" baseline" if curves else " UNASSIGNED"))
        spec = mat.find("materiau")
        spec.set("idmateriau", str(ident))
        values = curves[name] if curves else [0.0] * 6
        for row in spec.findall("p"):
            if row.get("name", "").isdigit():
                setp(
                    row, "absorb", cal.interpolated_alpha(int(row.get("name")), values)
                )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for k, b in scene_files(v, f, g, names).items():
            z.writestr("instance1/" + k, b)
        z.writestr("instance1/projet_config.xml", xml(r))
        for k in ["report", "temp"]:
            z.writestr("instance1/" + k + "/", b"")
    return r

#see whether group has assigned material, find it if so
def assigned(r, catalog=None):
    mats = {
        m.find("materiau").get("idmateriau"): m
        for m in r.iter("usermat")
        if m.find("materiau") is not None
    }
    if catalog:
        for m in E.parse(catalog).iter("appmateriau"):
            if m.find("materiau") is not None:
                mats.setdefault(m.find("materiau").get("idmateriau"), m)
    result = {}
    for gr in r.findall(".//sgroupes//gr"):
        ident = gr.find("p[@name='idmat']").get("value")
        m = mats.get(ident)
        require(
            m is not None and "UNASSIGNED" not in m.get("name", ""),
            "Assign a material to " + gr.get("name") + " or use the MATLAB table",
        )
        result[gr.get("name")] = (int(ident), m)
    return result

#prepares all input for I-Simpa solvers (no actual calculation done here)
def solver_inputs(kind, folder, project_root, mesh, points, settings):
    v, f, g, names, _ = mesh
    folder.mkdir(parents=True, exist_ok=True)
    r = E.parse(HERE / (kind + ".xml")).getroot()
    r.set("workingdirectory", str(folder.resolve()) + "/")
    sim = r.find("simulation")
    if kind == "sp":
        sim.attrib.update({k: str(x) for k, x in settings.items()})
    for b in sim.findall("freq_enum/bfreq"):
        b.set("docalc", str(int(int(b.get("freq")) in cal.HZ)))
    for e, p in zip(
        [r.find("sources/source"), r.find("recepteursp/recepteur_ponctuel")], points
    ):
        e.attrib.update(dict(zip("xyz", map(str, p))))
    mats = assigned(project_root)
    db = r.find("surface_absorption_enum")
    template = db[0]
    db[:] = []
    
    for name in names:
        ident, m = mats[name]
        node = deepcopy(template)
        node.set("id", str(ident))
        db.append(node)
        spec = m.find("materiau")
        for b in node:
            val = spec.find("p[@name='%s']/p[@name='absorb']" % b.get("freq"))
            require(val is not None, "Missing frequency " + b.get("freq"))
            hz = b.get("freq")
            b.attrib = dict(freq=hz, absorb=val.get("value"), diffusion="0", loi="0")
    ids = np.array([mats[n][0] for n in names])[g]
    (folder / "mesh.cbin").write_bytes(meshbin(v, f, ids))
    (folder / "config.xml").write_bytes(xml(r))
    (folder / "projet_config.xml").write_bytes(xml(project_root))
    return r
