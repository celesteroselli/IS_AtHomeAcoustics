import argparse
import json
import zipfile
from pathlib import Path

#put everything in a zip file!
parser=argparse.ArgumentParser(description=__doc__)

for argument in ["export","preview","notes","zip"]:
    parser.add_argument(argument,type=Path)
args=parser.parse_args()
report=json.loads((args.export/"validation.json").read_text())

if report["tetrahedra"]<=0 or report["minimum_tet_m3"]<=0 or not report["vertical_probes_m"]:
    parser.error("Expected a validated room with at least one measured probe")
names=["Room_grouped.ply","Room_combined.stl","validation.json"]
names.extend(name.replace(" ", "_") + ".stl" for name, count in report["group_counts"].items() if count > 0)
files=[(args.export/name,name) for name in names]+[(args.preview,"Surface_groups.png"),(args.notes,"Repair_and_import_notes.md")]

if not all(p.is_file() and p.stat().st_size for p,_ in files):parser.error("Missing export, preview or repair notes")
args.zip.parent.mkdir(exist_ok=True,parents=True)
with zipfile.ZipFile(args.zip,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as archive:
    for path,name in files:archive.write(path,name)
with zipfile.ZipFile(args.zip) as archive:
    if archive.testzip() is not None:raise RuntimeError("Archive readback failed")

print(args.zip.resolve())
