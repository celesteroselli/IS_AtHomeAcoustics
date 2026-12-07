import argparse
import concurrent.futures
import hashlib
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

#find the files to train the LLM for (reference them)
ROOT=Path(__file__).resolve().parents[1]/"references"
BASE="https://huggingface.co/datasets/manycore-research/SpatialLM-Dataset/resolve/ab8de0983f48490a0a8850baa32308982d6fbacc/"

def verified(file,row):
    if not file.is_file() or file.stat().st_size!=row["size"]:return False
    with file.open("rb") as handle:return hashlib.file_digest(handle,"sha256").hexdigest()==row["sha256"]

def fetch(row):
    dst=ROOT/row["path"]
    if verified(dst,row):return dst
    dst.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent,delete=False) as handle:tmp=Path(handle.name)
    try:
        subprocess.run(["curl","-fsSL","--retry","3","--max-time","120",BASE+row["path"],"-o",str(tmp)],check=True)
        if not verified(tmp,row):raise ValueError(f"Checksum mismatch: {dst.name}")
        tmp.replace(dst)
    finally:tmp.unlink(missing_ok=True)
    return dst

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--archives",type=int,help="Limit to the first N archives for a quick trial");args=parser.parse_args()
    rows=json.loads((ROOT/"layout_archives.json").read_text())

    if args.archives is not None:
        if not 1<=args.archives<=len(rows):parser.error("Choose a positive count within the manifest")
        rows=rows[:args.archives]

    #run 4 different threads to go through the pool of layouts, count how many are used to train
    with concurrent.futures.ThreadPoolExecutor(4) as pool:paths=list(pool.map(fetch,rows))
    catalog=ROOT/("layout_index.jsonl" if args.archives is None else f"layout_index_first_{len(paths)}.jsonl")
    count=0

    #create temporary file for going through files
    with tempfile.NamedTemporaryFile("w",dir=ROOT,delete=False) as out:
        tmp=Path(out.name)
        try:
            for path in paths:
                with zipfile.ZipFile(path) as z:
                    for entry in z.namelist():
                        if not entry.endswith(".txt") or "__MACOSX" in entry:continue
                        text=z.read(entry).decode("utf8")
                        counts={k:sum(line.startswith(k+"_") for line in text.splitlines()) for k in ["wall","door","window","bbox"]}
                        record=dict(scene=Path(entry).stem,archive=str(path.relative_to(ROOT)),member=entry,**counts)
                        out.write(json.dumps(record)+"\n");count+=1
            if not count:raise ValueError("No layouts found")
            out.flush()
        except BaseException:
            tmp.unlink(missing_ok=True);raise
    tmp.replace(catalog)
    print(f"Indexed {count} room layouts from {len(paths)} verified archives in {catalog}")

if __name__=="__main__":main()
