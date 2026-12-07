import argparse
import math
from pathlib import Path
import numpy as np
import vtk
from vtk.util.numpy_support import vtk_to_numpy

#load the file and run it through triangle-mesh texts 
def load(path):
    readers = {".obj": vtk.vtkOBJReader, ".ply": vtk.vtkPLYReader, ".stl": vtk.vtkSTLReader}
    reader = readers[path.suffix.lower()]()
    reader.SetFileName(str(path))
    tri = vtk.vtkTriangleFilter()
    tri.SetInputConnection(reader.GetOutputPort())
    tri.PassVertsOff()
    tri.PassLinesOff()
    tri.Update()
    mesh = tri.GetOutput()

    #make sure there's a mesh face
    if not mesh.GetNumberOfPolys():
        raise ValueError(f"No mesh faces in {path}. A point cloud needs surface reconstruction.")
    vertices = vtk_to_numpy(mesh.GetPoints().GetData()).astype(float)
    faces = vtk_to_numpy(mesh.GetPolys().GetConnectivityArray()).reshape(-1, 3)

    #return the vertices and faces of the model to create the model
    return vertices, faces

#prepare scan, searching for coordinate or triangle errors
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scan", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--metres-per-unit", type=float, required=True)
    parser.add_argument("--up", choices=["x", "y", "z", "-x", "-y", "-z"], required=True)
    args = parser.parse_args()

    #make sure the polycam scan has a normal scale and is a real mesh
    if not args.scan.is_file() or args.scan.suffix.lower() not in {".obj", ".ply", ".stl"}:
        parser.error("Choose an extracted OBJ, PLY or STL mesh.")
    if not math.isfinite(args.metres_per_unit) or args.metres_per_unit <= 0:
        parser.error("Scale must be finite and positive.")

    v, f = load(args.scan)
    axis = "xyz".index(args.up[-1])
    v = v[:, [(axis + 1) % 3, (axis + 2) % 3, axis]] * args.metres_per_unit
    if args.up.startswith("-"):
        v[:, [1, 2]] *= -1
    if not np.isfinite(v).all():
        parser.error("The scan contains nonfinite coordinates.")
    v, mapping = np.unique(v, axis=0, return_inverse=True)
    f = mapping[f]
    a, b, c = v[f].transpose(1, 0, 2)
    f = f[np.linalg.norm(np.cross(b-a, c-a), axis=1) > 0]
    _, keep = np.unique(np.sort(f, axis=1), axis=0, return_index=True)
    f = f[np.sort(keep)]
    if not len(f):
        parser.error("No usable triangles remain.")
    used, remap = np.unique(f, return_inverse=True)
    v, f = v[used], remap.reshape(-1, 3)
    args.candidate.parent.mkdir(parents=True, exist_ok=True)
    with args.candidate.open("xb") as file:
        np.savez(file, v=v, f=f, g=np.full(len(f), -1, dtype=np.int32))
    print(f"{len(f)} triangles. Bounds in metres: {v.min(0)} to {v.max(0)}. Group -1 means unassigned.")

if __name__ == "__main__":
    main()
