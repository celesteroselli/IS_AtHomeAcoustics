import argparse
import csv
import itertools
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import defaultdict
from copy import copy, deepcopy
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

HZ = BANDS = (125, 250, 500, 1000, 2000, 4000)


# Workbook (spreadsheet) layout with necessary data
def init(path):
    w = Workbook()
    room = w.active
    room.title = "Room"
    room.append(["Hz", "Measured T20 (s)", "Baseline Sabine RT (s)"])

    #go through each freq. band
    for hz in HZ:
        room.append([hz])
    #surfaces sheet with 
    surf = w.create_sheet("Surfaces")
    surf.append(["Surface", "Min multiplier", "Max multiplier", "Reference multiplier",
                 *[f"Baseline alpha {f}" for f in HZ], *[f"Reference Sabine RT {f}" for f in HZ]])
    for s in (room, surf):
        s.freeze_panes = "B2"
        for col in s[1]:
            s.column_dimensions[col.column_letter].width = max(15, len(col.value)+2)

    #save spreadsheet!!!
    save(w, path)


# make sure the path I'm using is relative not absolute because I-Simpa errors
def relative(value):
    path = Path(value.replace("\\", "/"))
    if path.is_absolute() or PureWindowsPath(value).drive or ".." in path.parts:
        raise ValueError(f"Expected a relative solver file or folder: {value!r}")
    return path

#reading sabine values from I-Simpa run
def sabine(path):

    raw = path.read_bytes()
    version, _, _, count = struct.unpack_from("<4i", raw)

    #fixing errors had with the GABE file
    if version != 2 or not 1 <= count <= 100:
        raise ValueError(f"Unsupported GABE header in {path.name}")
    pos = 20
    labels = times = None

    #check for all the data to be complete before I add it
    for _ in range(count):
        kind, n, size, header, title = struct.unpack_from("<h2xiqq255sx", raw, pos)
        if min(n, size, header) < 0 or pos + 280 + header + size > len(raw):
            raise ValueError(f"Incomplete GABE column in {path.name}")
        pos += 280 + header
        title = title.split(b"\0")[0].splitlines()[0:1]
        if kind == 52 and title == [b"TC"] and size == 50*n:
            labels = [raw[i:i+50].split(b"\0")[0] for i in range(pos,pos+size,50)]
        if kind == 50 and title == [b"TR_Sabine"] and size == 4*n:
            times = struct.unpack_from(f"<{n}f", raw, pos)
        pos += size
    if labels is None or times is None or len(times) != len(labels):
        raise ValueError(f"Missing global Sabine RT column in {path.name}")
    return {int(m[1]): t for label,t in zip(labels,times)
            if (m := re.fullmatch(rb"(\d+)\s*Hz", label.strip(), re.I))}

#finding I-Simpa results (will be .gabe file)
def find_result(folder):
    for p in sorted(folder.glob("*.gabe")):
        try:
            return sabine(p)
        except (ValueError, struct.error):
            continue
    raise ValueError(f"No readable whole-room Sabine result in {folder}.")

#get the material groups from I-Simpa scan
def get_groups(folder, root):
    scene = ET.parse(folder/"projet_config.xml")
    shared = defaultdict(list)
    for g in scene.findall(".//sgroupes//gr"):
        material = g.find("./p[@name='idmat']")
        if material is not None:
            shared[material.attrib["value"]].append(g.attrib["name"])
    groups = {}

    #get baseline coefficients and add them to config in I-Simpa
    for material in root.findall("./surface_absorption_enum/type_surface"):
        ident = material.attrib["id"]
        if ident not in shared:
            continue
        name = " + ".join(sorted(shared[ident]))
        if name in groups:
            raise ValueError(f"Ambiguous group name {name!r}. Give groups distinct names in I-Simpa.")
        nodes = {int(n.attrib["freq"]): n for n in material.findall("bfreq")}
        if not set(HZ).issubset(nodes):
            raise ValueError(f"Missing baseline material coefficients for {name}.")
        curve = [float(nodes[f].attrib["absorb"].replace(",", ".")) for f in HZ]
        if not all(math.isfinite(a) and 0 <= a <= 1 for a in curve):
            raise ValueError(f"Invalid baseline absorption for {name}.")
        groups[name] = (ident,curve)
    if not groups:
        raise ValueError("No assigned material groups in the run's projet_config.xml.")
    return groups

#get the path for the classical solver (from ISimpa!)
def solver_path(requested):
    if requested:
        #go from the user's home directory
        candidates = [requested.expanduser()]
    else:
        candidates = [Path(p) for p in [shutil.which("classicalTheory")] if p]
        for app in Path("/Applications").glob("*[Ss][Ii][Mm][Pp][Aa]*.app"):
            candidates.extend(app.rglob("classicalTheory"))
    for p in candidates:
        if p.is_file() and os.access(p, os.X_OK):
            return p.resolve()
    raise ValueError("Supply --solver with the path to the classicalTheory executable.")

#run an actual acoustic simulation (either baseline or reference depending on Change)
def evaluate(template, original, exe, change=None):
    root = deepcopy(template)
    sim = root.find("simulation")

    #make a temporary simulation folder to put all of this data in before saving
    with tempfile.TemporaryDirectory(prefix="isimpa_tcr_") as tmp:
        folder = Path(tmp)
        root.set("workingdirectory", str(folder) + os.sep)
        for key in ("modelName","tetrameshFileName","directivities_directory"):
            if not sim.get(key):
                continue
            rel = relative(sim.get(key))
            if rel == Path("."):
                if key == "directivities_directory" and not root.findall(".//*[@directivity_file]"):
                    continue
                raise ValueError(f"Expected a named input for {key}.")
            src, dest = original/rel, folder/rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if key == "directivities_directory":
                if src.is_dir():
                    shutil.copytree(src,dest)
            else:
                shutil.copyfile(src,dest)
            sim.set(key,rel.as_posix() + ("/" if key=="directivities_directory" else ""))
        for node in root.findall(".//*[@directivity_file]"):
            rel = relative(node.get("directivity_file"))
            if rel != Path(".") and not (folder/sim.get("directivities_directory","")/rel).is_file():
                raise ValueError(f"Missing source directivity file {rel}.")
            
        # try and use different output paths depending on OS so this works on both MAC and Windows
        for key in sim.attrib:
            if key.endswith(("OutputName","_directory","_filename","_filename_adv","_cut_filename")):
                value = sim.get(key)
                relative(value)
                sim.set(key,value.replace("\\","/"))

        #if this isn't a baseline and you're trying to adjust the run in some way:
        if change:
            ident, mult = change
            material = next(n for n in root.findall("./surface_absorption_enum/type_surface")
                            if n.get("id") == ident)
            for n in material.findall("bfreq"):
                if int(n.get("freq")) in HZ:

                    #multiplier your absorption coefficient by a set multiplier
                    alpha = float(n.get("absorb").replace(",", "."))*mult
                    n.set("absorb",format(min(1,alpha),".15g"))

        #now save this new configuration
        config = folder/"config.xml"
        ET.ElementTree(root).write(config,encoding="utf-8",xml_declaration=True)

        #run i-simpa and log any error messages to help debugging
        log = folder/"solver.log"
        with log.open("wb") as stream:
            proc = subprocess.run([str(exe),str(config)],cwd=folder,stdout=stream,stderr=subprocess.STDOUT)
        if proc.returncode:
            raise ValueError(f"Solver exit {proc.returncode}: "+log.read_text(errors="replace")[-1600:])
        return find_result(folder)

#make sure there is a calculated RT at all baseline run bands, so that data isn't missing before analyzing
def validated(data, bands):
    for f in bands:
        if not math.isfinite(data.get(f,math.nan)) or data[f] <= 0:
            raise ValueError(f"Missing or invalid Sabine RT at {f} Hz; check the baseline run bands.")
    return data

def run(args):
    #get the I-Simpa simulation and throw an error if there's not one
    folder = args.run.expanduser().resolve()
    root = ET.parse(folder/"config.xml").getroot()
    sim = root.find("simulation")
    if sim is None or "direct_recepteurSOutputName" not in sim.attrib:
        raise ValueError("Choose the dated Classical theory of reverberation run folder.")

    #get the material groups (using my helper function)
    groups = get_groups(folder,root)
    if args.list_groups:
        for name,(ident,_) in groups.items():
            print(f"{name}  [material {ident}]")
        return

    #make sure a new spreadsheet can be made without overrwriting data (fixing the spreadsheet re-write bug)
    if not args.output or args.output.exists():
        raise ValueError("Give a new output workbook filename.")
    exe = solver_path(args.solver)
    with tempfile.TemporaryDirectory() as tmp:
        if args.book:
            w = load_workbook(args.book)
        else:
            fresh = Path(tmp)/"input.xlsx"
            init(fresh)
            w = load_workbook(fresh)

    #create ROOM worksheet and SURFACE worksheet for a) the results and b) info about the new room coefficient for making sure it's reasonable
    room, surf = w["Room"], w["Surfaces"]
    if tuple(room.cell(i,1).value for i in range(2,8)) != HZ:
        raise ValueError("Use the Room/Surfaces template created by tcr_multisurface.py.")
    measured = [f for i,f in enumerate(HZ,2) if room.cell(i,2).value is not None]
    saved = find_result(folder)
    bands = measured or [f for f in HZ if f in saved]
    if not bands:
        raise ValueError("No workbook bands available in this run.")
    validated(saved,bands)

    #associate all the material groups with a spreadsheet row, make sure each is unique
    rows = {}
    for i in range(2,surf.max_row+1):
        vals = [c.value for c in surf[i][:16]]
        if all(v is None for v in vals):
            continue
        name = vals[0]
        if name not in groups or name in rows:
            raise ValueError(f"Unknown or duplicate group {name!r}. Use --list-groups for exact names.")
        rows[name]=i
    if not rows:
        rows = {name:i for i,name in enumerate(groups,2)}

    #check the baseline value against the saved result
    print("Checking baseline against saved I-SIMPA result...",flush=True)
    #RUN BASELINE SIMULATION AND VALIDATE IT
    base = validated(evaluate(root,folder,exe),bands)
    
    #make sure the simulation reproduces your original, microphonal results within 0.1%
    for f in bands:
        if not math.isclose(base[f],saved[f],rel_tol=0.001,abs_tol=1e-5):
            raise ValueError(f"Baseline mismatch at {f} Hz: saved {saved[f]}, replay {base[f]}.")
    for i,f in enumerate(HZ,2):
        room.cell(i,3).value = base.get(f) if f in bands else None

    #get the absorption multipliers to do so
    for name,i in rows.items():
        ident,curve = groups[name]
        maximum = max(curve)
        suggested_max = min(1.10,1/maximum) if maximum else 1.10

        #should stay around 0.9 to 1.1 for your multipliers, i.e. don't overweight a certain material
        defaults = [0.90,suggested_max,1.20 if maximum*1.20 <= 1 else 0.80]

        #user can redefine multipliers manually if some of them are really wrong or if you know a material specificially
        values = [surf.cell(i,j).value for j in (2,3,4)]
        lo,hi,ref = [float(default if val is None else val) for val,default in zip(values,defaults)]
        if not (0<=lo<=1<=hi and 0<=ref!=1 and max(hi,ref)*maximum<=1+1e-12
                and all(math.isfinite(v) for v in (lo,hi,ref))):
            raise ValueError(f"Invalid multiplier bounds or reference for {name}.")

        #run the REFERENCE SIMULATION (not baseline, hence change)
        print(f"Running {name} (material {ident}, multiplier {ref:g})...",flush=True)
        result = validated(evaluate(root,folder,exe,(ident,ref)),bands)
        if all(result[f]==base[f] for f in bands):
            print(f"Note: {name} produced no change in the selected bands.")
        for j,val in enumerate([name,lo,hi,ref,*curve,*[result[f] if f in bands else None for f in HZ]],1):
            surf.cell(i,j).value = val

    #save all the results from those runs
    save(w,args.output)
    print(f"Saved {args.output}")


# helper function to get a FINITE NUMERIC VALUE from non-numeric values like booleans
def numeric(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Enter a finite number for {label}.")
    return float(value)

#save a workbook as a new spreadsheet
def save(book, path):
    with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as temp:
        name = temp.name
    try:
        book.save(name)
        os.link(name, path)
    finally:
        os.unlink(name)

#optimization algorithm
def fit(path, output, pct, physical):
    #just check to make sure tolerance is reasonable and isn't error
    if not 0 < pct < 100:
        raise ValueError("Tolerance must be between 0 and 100 percent.")

    #get spreadsheet and data
    w = load_workbook(path, data_only=True)
    room, surfaces = w["Room"], w["Surfaces"]
    if any(k in w.sheetnames for k in ("Band fit", "Fitted alpha", "Changes")):
        raise ValueError("Use the original ready workbook as input.")
    records = []
    for row in surfaces.iter_rows(min_row=2, max_col=16, values_only=True):
        if all(v is None for v in row):
            continue
        name, lo, hi, ref = row[:4]
        if not isinstance(name,str) or not name.strip() or any(r[0]==name for r in records):
            raise ValueError("Each material group needs a unique name.")
        lo,hi,ref = [numeric(v,name+" multiplier") for v in (lo,hi,ref)]
        a = np.array([numeric(v,name+" alpha") for v in row[4:10]])
        if not (0 <= lo <= 1 <= hi and ref >= 0 and ref != 1) or np.any(a<0) or np.any(a*max(hi,ref)>1+1e-9):
            raise ValueError(f"Invalid baseline coefficients or multipliers for {name}.")
        records.append((name,lo,hi,ref,a,row[10:16]))
    if not records:
        raise ValueError("Surfaces sheet has no groups.")
    fitted = np.array([r[4] for r in records])

    changes = w.create_sheet("Changes")
    changes.append(["Hz","Group","Original alpha","Lower alpha","Upper alpha","Fitted alpha","Change","Sensitivity (1/s per alpha)","Sensitivity status"])
    rows = []
    for i,hz in enumerate(HZ):
        freq, measured, base = [room.cell(i+2,j).value for j in (1,2,3)]
        if freq != hz:
            raise ValueError("Room sheet band headings differ from the template.")
        if measured is None:
            continue
        y,b = numeric(measured,f"{hz} measured"),numeric(base,f"{hz} baseline")
        if min(y,b)<=0:
            raise ValueError(f"{hz}: RT values must be positive seconds.")
        original = fitted[:,i].copy()
        lower,upper,gain,status = [],[],[],[]
        for name,lo,hi,ref,curve,times in records:
            a = curve[i]
            t = numeric(times[i],f"{name} {hz} reference RT")
            if t<=0:
                raise ValueError("Reference RT must be positive.")
            diff = 1/t-1/b
            if a == 0 and not math.isclose(t,b,rel_tol=1e-6):
                raise ValueError(f"{name} {hz}: zero baseline alpha but reference RT changed.")
            g = diff/((ref-1)*a) if a else 0.
            if g < 0 and not math.isclose(t,b,rel_tol=1e-6):
                raise ValueError(f"{name} {hz}: reference changed RT in the wrong direction.")
            g = max(0.,g)
            locked = lo==hi==1 or g==0.
            lower.append(a if locked else (0. if physical else lo*a))
            upper.append(a if locked else (1. if physical else min(1.,hi*a)))
            gain.append(g)
            status.append("Locked" if lo==hi==1 else ("No measured sensitivity" if g==0 else "Measured"))
        low,high,g = map(np.asarray,(lower,upper,gain))

        rate = 1/b
        need = float(np.clip(rate,1/(y*(1+pct/100)),1/(y*(1-pct/100)))-rate)
        room_to_move = high-original if need>=0 else original-low
        cap = float(g@room_to_move)
        demand = min(abs(need),cap)
        if demand == 0:
            move = np.zeros_like(g)
        elif demand == cap:
            move = np.where(g>0,room_to_move,0.)
        else:
            left,right = 0.,max(room_to_move[g>0]/g[g>0])
            for _ in range(90):
                mid = (left+right)/2
                if g@np.minimum(room_to_move,mid*g)<demand:
                    left=mid
                else:
                    right=mid
            move=np.minimum(room_to_move,right*g)
        delta = np.sign(need)*move
        fitted[:,i] = original+delta
        pred = 1/(rate+g@delta)
        error = 100*(pred/y-1)
        rows.append((hz,y,b,100*(b/y-1),pred,error,"Within tolerance" if abs(error)<=pct+1e-7 else "Limit reached",pct))
        for j,rec in enumerate(records):
            changes.append([hz,rec[0],original[j],low[j],high[j],fitted[j,i],delta[j],g[j],status[j]])

    if not rows:
        raise ValueError("No measured bands.")
    fit_sheet = w.create_sheet("Band fit",0)
    fit_sheet.append(["Hz","REW T20 s","Baseline RT s","Baseline error %","Fitted RT s","Fitted error %","Status","Tolerance %"])
    for row in sorted(rows,key=lambda r:-abs(r[3])):
        fit_sheet.append(row)
    table = w.create_sheet("Fitted alpha",1)
    table.append(["Group",*HZ])
    for rec,curve in zip(records,fitted):
        table.append([rec[0],*curve.tolist()])
    for sheet in [fit_sheet, table, changes]:
        sheet.freeze_panes="B2"
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = min(48,max(14,max(len(str(c.value)) for c in col)+2))

    #save the data to the spreadsheet
    save(w,output)
    print(f"Saved {output}. {sum(r[6]=='Within tolerance' for r in rows)} of {len(rows)} bands within {pct:g}%.")
    for r in sorted(rows,key=lambda r:-abs(r[3])):
        print(f"{r[0]:4} Hz: {r[3]:+8.2f}% -> {r[5]:+8.2f}%   {r[6]}")


#make sure there are the correct number of values to interpolate from
def curve(values, label):
    if len(values) != len(BANDS) or any(isinstance(v, bool) or
        not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in values):
        raise ValueError(f"{label}: expected six numeric absorption values between 0 and 1.")
    return tuple(values)

#helper function to read all spreadsheet rows
def read_rows(sheet, start):
    rows = {}
    for values in sheet.iter_rows(min_row=2, values_only=True):
        if all(v is None for v in values):
            continue
        key = values[0]
        if not isinstance(key, str) or key in rows:
            raise ValueError(f"Invalid or duplicate group on {sheet.title}: {key}")
        rows[key] = curve(values[start:start+6], key)
    return rows

#helper function to read spreadsheet and get data, alerting any empty values here
def read_book(path):
    w = load_workbook(path, read_only=True, data_only=True)
    try:
        fitted, source = w["Fitted alpha"], w["Surfaces"]
        if tuple(c.value for c in fitted[1]) != ("Group", *BANDS):
            raise ValueError("Unexpected frequency columns in Fitted alpha.")
        if tuple(c.value for c in source[1][4:10]) != tuple(f"Baseline alpha {f}" for f in BANDS):
            raise ValueError("Unexpected baseline columns on Surfaces.")
        values, baseline = read_rows(fitted, 1), read_rows(source, 4)
        if not values or values.keys() != baseline.keys():
            raise ValueError("Group lists on Fitted alpha and Surfaces differ or are empty.")
        return values, baseline
    finally:
        w.close()

#helper function to find I-Simpa across different operating systems
def catalog_path(explicit):
    if explicit:
        return explicit
    for parent in (Path("/Applications"), Path.home()/"Applications"):
        for app in parent.glob("*[Ss][Ii][Mm][Pp][Aa]*.app"):
            for p in app.rglob("appconst.xml"):
                return p
    raise ValueError("A built-in material needs the installation's appconst.xml. Pass --catalog PATH.")


def local_nodes(spectrum):
    result = {}
    for f in BANDS:
        matches = spectrum.findall(f"./p[@name='{f}']/p[@name='absorb']")
        if len(matches) != 1:
            raise ValueError(f"Missing or duplicate absorption entry for {f} Hz.")
        result[f] = matches[0]
    return result

#interpolate all your alpha values from lowest to highest, so no zero-vals
def interpolated_alpha(hz, values):
    if hz <= BANDS[0]:
        return values[0]
    for i in range(1, len(BANDS)):
        if hz == BANDS[i]:
            return values[i]
        if hz < BANDS[i]:
            weight = math.log2(hz / BANDS[i-1]) / math.log2(BANDS[i] / BANDS[i-1])
            return values[i-1] + weight * (values[i] - values[i-1])
    return values[-1]

#get the project config file from all the I-Simpa files passed in
def project_config(archive):
    choices = [n for n in archive.namelist()
        if PurePosixPath(n).name == "projet_config.xml"
        and len(PurePosixPath(n).parts) <= 2]
    if len(choices) != 1:
        raise ValueError("Could not identify a unique active projet_config.xml in this .proj.")
    return choices[0]

#UPDATE the config xml files with new data
def update(xml, fitted, baseline, catalog):
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    root = ET.fromstring(xml, parser=parser)
    user = root.find(".//materiaux/usermaterial")
    if user is None:
        raise ValueError("Missing project user-material database.")
    refs = defaultdict(list)
    for group in root.findall(".//sgroupes//gr"):
        ref = group.find("./p[@name='idmat']")
        if ref is not None:
            refs[ref.attrib["value"]].append((group.attrib["name"], ref))
    def normalized(name):
        return " ".join(name.split()).casefold()

    members = defaultdict(list)
    for ident, entries in refs.items():
        for name, ref in entries:
            members[normalized(name)].append((ident, ref))

    assigned = set()
    jobs = []
    missing = []
    for label in fitted:
        #try to get the project name first
        keys = [normalized(label)]
        if keys[0] not in members:
            keys = [normalized(part) for part in label.split(" + ")]
        if any(key not in members for key in keys):
            missing.append(label)
            continue
        segments = defaultdict(list)
        for key in keys:
            if len(members[key]) != 1 or key in assigned:
                raise ValueError(f"Ambiguous or overlapping surface name: {key!r}")
            assigned.add(key)
            ident, ref = members[key][0]
            segments[ident].append(ref)
        jobs.extend((label, ident, links) for ident, links in segments.items())

    if missing:
        inventory = "\n".join(
            f"  Material {ident}: " + ", ".join(repr(name) for name, _ in entries)
            for ident, entries in refs.items())
        raise ValueError(f"Unmatched workbook groups: {missing}\n"
                         f"Active project groups and assignments:\n{inventory or '  (none found)'}\n"
                         "Check that this saved .proj is the baseline used for the workbook.")
    templates = {s.attrib["idmateriau"]: m for m in user.iter("usermat")
                 for s in m.findall("materiau")}
    external = {}
    if any(ident not in templates for _, ident, _ in jobs):
        db = ET.parse(catalog_path(catalog))
        external = {s.attrib["idmateriau"]: m for m in db.iter("appmateriau")
                    for s in m.findall("materiau")}
    ids = set(templates) | set(refs) | set(external)
    new_mat = itertools.count(max([9999, *map(int,ids)])+1)
    new_node = itertools.count(max(int(n.get("wxid","0")) for n in root.iter())+1)
    changed = []
    for group, ident, links in jobs:
        values = fitted[group]
        original = templates.get(ident) if ident in templates else external.get(ident)
        if original is None:
            raise ValueError(f"Material ID {ident} for {group} is missing from project/catalog.")
        clone = deepcopy(original)
        spec = clone.find("materiau")
        cells = local_nodes(spec)
        different = False
        for f, expected in zip(BANDS, baseline[group]):
            old = float(cells[f].attrib["value"].replace(",", "."))
            if not math.isclose(old,expected,rel_tol=1e-5,abs_tol=1e-7):
                raise ValueError(f"Wrong baseline? {group}, {f} Hz: project {old}, workbook {expected}.")
        for row in spec.findall("./p"):
            band = row.get("name", "")
            if not band.isdecimal() or int(band) <= 0:
                continue
            cell = row.find("./p[@name='absorb']")
            if cell is None:
                raise ValueError(f"Missing absorption entry for {group} at {band} Hz.")
            final = interpolated_alpha(int(band), values)
            if float(cell.attrib["value"].replace(",", ".")) != final:
                cell.set("value", repr(float(final)))
                different = True
        if not different:
            continue
        clone.tag = "usermat"
        clone.set("eid","40")
        clone.set("name",original.get("name",group)+" (TCR fit)")
        spec.set("eid","44")
        fitted_id = str(next(new_mat))
        spec.set("idmateriau",fitted_id)
        for node in clone.iter():
            if "wxid" in node.attrib:
                node.set("wxid",str(next(new_node)))
        user.append(clone)
        for ref in links:
            ref.set("value",fitted_id)
        if group not in changed:
            changed.append(group)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), changed

#create a new I-Simpa project based on the new data we have
def create(project, workbook, out, catalog):
    if out.suffix.lower() != ".proj" or out.exists():
        raise ValueError("Choose an unused output filename ending in .proj.")
    fitted, baseline = read_book(workbook)
    with ZipFile(project) as src:
        live = project_config(src)
        xml, changed = update(src.read(live),fitted,baseline,catalog)
        with tempfile.NamedTemporaryFile(dir=out.parent,delete=False) as f:
            tmp = Path(f.name)
        try:
            with ZipFile(tmp,"w",allowZip64=True) as dst:
                dst.comment = src.comment
                for info in src.infolist():
                    if info.filename == live:
                        dst.writestr(copy(info),xml)
                    else:
                        with src.open(info) as a, dst.open(copy(info),"w") as b:
                            shutil.copyfileobj(a,b,1024*1024)
            with ZipFile(tmp) as check:
                if check.testzip() is not None or check.read(live) != xml:
                    raise ValueError("Output archive verification failed.")
            os.link(tmp,out)
        finally:
            tmp.unlink(missing_ok=True)
    print(f"Created {out.resolve()}. Updated {len(changed)} material group(s): {', '.join(changed)}")

#read the actual REW-target data
def rew_targets(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        data = raw.decode("utf-16")
    else:
        try:
            data = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            data = raw.decode("cp1252")
    targets = {}
    layout = None
    for number, raw_line in enumerate(data.splitlines(), 1):
        line = raw_line.strip().lstrip("*#").strip()
        line = re.sub(r"^format\s*(?:is\s*:?|:)\s*", "", line, flags=re.I)
        if not line:
            continue
        # REW may describe the fields with commas and write the rows with tabs
        # tabs and semicolons also appear over decimal commas

        delimiter = next((s for s in ("\t", ";", ",") if s in line), None)
        if layout and delimiter == "," and re.match(r'^["\d]', line):
            if len(line.split()) == layout[-1] and all(
                re.fullmatch(r'[^,]*(?:,\d+)?', field) for field in line.split()
            ):
                delimiter = None
        if delimiter:
            fields = [s.strip() for s in next(csv.reader([line], delimiter=delimiter, skipinitialspace=True))]
        else:
            fields = re.sub(r"\s+([\[(][^\])]+[\])])", r"\1", line).split()
        freq = [i for i,s in enumerate(fields) if re.fullmatch(r"(?:freq(?:uency)?\.?|(?:octave )?band(?: cent(?:re|er))?|filter|f|hz)(?:\s*[\[(]hz[\])])?", s, re.I)]
        t20 = [i for i,s in enumerate(fields) if re.fullmatch(r"T20(?:\s*[\[(](?:s|ms|sec|seconds)[\])]|\s+(?:s|ms))?", s, re.I)]
        if freq and t20:
            if len(freq) != 1 or len(t20) != 1:
                raise ValueError(f"Ambiguous RT60 header on line {number}.")
            layout = delimiter, freq[0], t20[0], 'ms' in fields[t20[0]].lower(), len(fields)
            continue
        if not layout:
            continue
        _, fi, ti, milliseconds, width = layout
        if fi >= len(fields):
            continue
        match = re.fullmatch(r"([\d.,]+)\s*(k)?(?:hz)?", fields[fi], re.I)
        if not match:
            continue
        value = match[1]
        if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", value) and not match[2] and float(value.replace(",","")) in HZ:
            value = value.replace(",", "")
        hz = float(value.replace(",", ".")) * (1000 if match[2] else 1)
        if hz not in HZ:
            continue
        if hz in targets:
            raise ValueError(f"Multiple T20 values at {hz:g} Hz. Export one measurement and band resolution.")
        if width != len(fields):
            raise ValueError(f"Line {number}: expected {width} columns, found {len(fields)}. Export tab-delimited RT60 text.")
        try:
            seconds = float(fields[ti].replace(",", ".")) / (1000 if milliseconds else 1)
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError()
        except ValueError:
            raise ValueError(f"Line {number}: invalid T20 at {hz:g} Hz: {fields[ti]!r}.") from None
        targets[int(hz)] = seconds
    missing = sorted(set(HZ) - targets.keys())
    if missing:
        raise ValueError(f"Missing T20 at {missing} Hz in {path.name}. Use REW's Export RT60 data as text with octave bands and column headings.")
    return targets

#get the baseline data (using helper functions) and make sure proper files were created
def collect_baseline(source, dest):
    sim = ET.parse(source/"config.xml").find("simulation")
    if sim is None or "direct_recepteurSOutputName" not in sim.attrib:
        raise ValueError("I-Simpa did not generate a Classical Theory solver case.")
    files = [Path("config.xml"), Path("projet_config.xml")]
    for key in ("modelName", "tetrameshFileName", "directivities_directory"):
        if sim.get(key):
            item = relative(sim.get(key))
            if item != Path(".") and (key != "directivities_directory" or (source/item).is_dir()):
                files.append(item)
    for path in sorted(source.glob("*.gabe")):
        try:
            validated(sabine(path), HZ)
        except (ValueError, struct.error):
            continue
        files.append(Path(path.name))
        break
    else:
        raise ValueError(f"No fresh six-band Sabine result. Check I-Simpa Messages and {source}.")
    dest.mkdir()
    for item in files:
        to = dest/item
        to.parent.mkdir(parents=True, exist_ok=True)
        if (source/item).is_dir():
            shutil.copytree(source/item, to, dirs_exist_ok=True)
        else:
            shutil.copy2(source/item, to)

#this is the python worker that will run WITHIN I-Simpa, hence the new imports
def calibration_worker(project, rew, directory, solver, catalog=None):
    global np, Workbook, load_workbook
    import numpy as np
    from openpyxl import Workbook, load_workbook
    targets = rew_targets(rew)
    target_book = directory/"targets.xlsx"
    init(target_book)
    book = load_workbook(target_book)
    for index, hz in enumerate(HZ, 2):
        book["Room"].cell(index, 2, targets[hz])
    book.save(target_book)
    book.close()
    ready = directory/"reference_runs.xlsx"
    fitted = directory/"fitted_coefficients.xlsx"

    #running baseline simulation, fitting it, then making the NEW project with fitted data
    run(SimpleNamespace(run=directory/"baseline", output=ready, solver=solver,
                        book=target_book, list_groups=False))
    fit(ready, fitted, 5.0, True)
    create(project, fitted, directory/(project.stem+"_fitted.proj"), catalog)

#helper function for sorting folder to find the only file with a suffix (use for REW, .gabe, etc.)
def only_file(folder, suffix):
    options = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == suffix)
    if len(options) != 1:
        raise ValueError(f"Put one {suffix} input beside this script. Found in {folder}: "
                         + (", ".join(p.name for p in options) or "(none)"))
    return options[0]

#finds the python file to use when referring to terminal commands or in I-Simpa
def worker_python(folder, env):
    candidates = [Path(WORKER_PYTHON)] if globals().get("WORKER_PYTHON") else []
    candidates.extend(base/".venv"/"bin"/"python" for base in (folder, folder.parent))
    candidates.extend(base/".venv"/"Scripts"/"python.exe" for base in (folder, folder.parent))
    candidates.extend(Path(p) for p in (shutil.which("python3"), "/opt/homebrew/bin/python3",
                                        "/usr/local/bin/python3") if p)
    for candidate in candidates:
        if candidate.is_file():
            check = subprocess.run([str(candidate), "-c", "import sys,numpy,openpyxl; "
                                    "sys.exit(sys.version_info < (3,9))"], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if check.returncode == 0:
                return candidate
    raise ValueError("In Terminal, from the folder containing this script, run "
                     "python3 -m venv .venv && .venv/bin/python -m pip install numpy openpyxl")


def start_in_isimpa(ui):
    script = Path(__file__).resolve()
    folder = script.parent
    project, rew = only_file(folder, ".proj"), only_file(folder, ".txt")
    rew_targets(rew)
    paths = ui.application.getapplicationpath()
    resources = Path(paths["resources_folder"]).resolve()
    executable = "classicalTheory.exe" if os.name == "nt" else "classicalTheory"
    solver = next((p for base in (resources, resources.parent, resources.parent/"MacOS") if base.is_dir()
                   for p in base.rglob(executable) if p.is_file() and os.access(p, os.X_OK)), None)
    solver = solver_path(solver)
    catalog = next(iter(resources.rglob("appconst.xml")), None)
    env = {k: v for k,v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__")}
    python = worker_python(folder, env)
    with ZipFile(project) as archive:
        project_config(archive)
    project_stat = project.stat()
    ui.application.loadproject(str(project))
    scene = ui.element(ui.application.getrootscene())
    config = ui.element(scene.getelementbytype(ui.element_type.ELEMENT_TYPE_SCENE_PROJET_CONFIGURATION))
    if Path(config.getstringconfig("urlsave")).resolve() != project:
        raise ValueError(f"I-Simpa could not open {project}.")
    root = ui.element(ui.application.getrootcore())
    core_id = root.getelementbytype(ui.element_type.ELEMENT_TYPE_CORE_TC)
    if core_id == -1:
        raise ValueError("Can't find the Classical Theory core in this project.")
    live_core = ui.element(core_id)
    bands = ui.element(live_core.getelementbytype(ui.element_type.ELEMENT_TYPE_CORE_CORE_BFREQSELECTION))
    for hz in HZ:
        if not bands.updateboolconfig(str(hz), True):
            raise ValueError(f"Unable to enable {hz} Hz in the Classical Theory settings.")
    report = Path(paths["cachedir"]).resolve()/"report"
    existing = {p.resolve() for p in report.glob("*/*") if p.is_dir()}
    print("Running the baseline in I-Simpa...", flush=True)
    ui.application.sendevent(live_core, ui.idevent.IDEVENT_RUN_CALCULATION)
    last = ui.application.getapplicationpath()["lastcalculationpath"]
    source = Path(last).resolve()
    if not last or source in existing or report not in source.parents or not (source/"config.xml").is_file():
        raise ValueError("I-Simpa did not finish a fresh baseline. Check the mesh and solver messages.")
    directory = Path(tempfile.mkdtemp(prefix=f"{project.stem}_calibration_{datetime.now():%Y%m%d_%H%M%S}_", dir=folder))
    print(f"Calibration outputs: {directory}", flush=True)
    collect_baseline(source, directory/"baseline")
    if project.stat().st_mtime_ns != project_stat.st_mtime_ns or project.stat().st_size != project_stat.st_size:
        raise ValueError("The baseline project changed on disk during calculation. Start a fresh calibration.")
    cmd = [str(python), "-u", str(script), "--worker", str(project), str(rew), str(directory), str(solver)]
    if catalog:
        cmd.append(str(catalog))
    log = directory/"calibration.log"
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(cmd, cwd=folder, env=env, stdout=stream, stderr=subprocess.STDOUT)
    print(log.read_text(encoding="utf-8", errors="replace"))
    if result.returncode:
        raise ValueError(f"Calibration stopped. Details: {log}")
    print(f"Final project: {directory / (project.stem + '_fitted.proj')}")

#MAIN FUNTION
if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        calibration_worker(*(Path(p) for p in sys.argv[2:]))
    else:
        try:
            import uictrl
        except ImportError:
            print("In a fresh I-Simpa window, paste the following line into the Python tab:")
            print(f"import runpy; _ = runpy.run_path({str(Path(__file__).resolve())!r}, "
                  f"init_globals={{'WORKER_PYTHON': {sys.executable!r}}}, run_name='__main__')")
        else:
            start_in_isimpa(uictrl)
