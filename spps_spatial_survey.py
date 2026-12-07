#file for fixed receiver, changing

import argparse
import math
import os
from collections import defaultdict, deque
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile, BadZipFile

import sys
import threading
import time


class Progress:
    # track current project and give updates every 10 seconds
    def __init__(self):
        self.started = time.monotonic()
        self.room = ''
        self.stage = 'Starting survey'
        self.detail = ''
        self.solver_log = None
        self.stop = threading.Event()
        self.lock = threading.Lock()

    def report(self):
        with self.lock:
            elapsed = int(time.monotonic() - self.started)
            print(f'[{elapsed//60:02d}:{elapsed%60:02d}] {self.room}{self.stage} {self.detail}'.rstrip(),
                  file=sys.stderr, flush=True)

    def begin(self, stage, detail=''):
        with self.lock:
            self.stage, self.detail = stage, detail
        self.report()

    def heartbeat(self):
        while not self.stop.wait(10):
            self.report()

#load packages and start threading
progress = Progress()
if __name__ == '__main__':
    progress.begin('Loading Python packages')
    threading.Thread(target=progress.heartbeat, daemon=True).start()

try:
    import numpy as np
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
except ImportError as exc:
    raise SystemExit(f'Loading Python packages failed: {exc}. Run python -m pip install numpy openpyxl.')

EPS = 1e-7

def relative(value):
    p = PurePosixPath(value.replace('\\', '/'))
    if p.is_absolute() or PureWindowsPath(value).drive or '..' in p.parts:
        raise ValueError(f'Expected a relative input path, got {value!r}')
    return p


def stage(source, work):
    #copy only NEW INPUTS
    archive = ZipFile(source) if source.is_file() and source.suffix.lower() == '.proj' else None
    try:
        if archive:
            names = archive.namelist()
            runs = []
            for name in names:
                if PurePosixPath(name).name == 'config.xml':
                    root = ET.fromstring(archive.read(name))
                    sim = root.find('simulation')
                    if sim is not None and 'nbparticules' in sim.attrib:
                        runs.append((PurePosixPath(name).parent.name, name))
            if not runs:
                raise ValueError(f'{source}: run SPPS in I-Simpa and save the project first.')
            _, config = max(runs)
            base = PurePosixPath(config).parent
            root = ET.fromstring(archive.read(config))
        else:
            base = source if source.is_dir() else source.parent
            config = base/'config.xml'
            if source.is_file() and source.name != 'config.xml':
                raise ValueError(f'Expected a .proj, config.xml or SPPS run directory: {source}')
            root = ET.parse(config).getroot()
        sim = root.find('simulation')
        if sim is None or 'nbparticules' not in sim.attrib:
            raise ValueError(f'{config} is not a SPPS configuration.')
        paths = [relative(sim.attrib[key]) for key in ('modelName', 'tetrameshFileName')]
        for node in root.findall('.//*[@directivity_file]'):
            if node.get('directivity_file'):
                paths.append(relative(sim.get('directivities_directory', '')) / relative(node.get('directivity_file')))
                node.set('directivity_file', node.get('directivity_file').replace('\\', '/'))
        for path in set(paths):
            dest = work/path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if archive:
                with archive.open(str(base/path)) as src, dest.open('wb') as out:
                    shutil.copyfileobj(src, out)
            else:
                shutil.copyfile(base/path, dest)
        for key, value in list(sim.attrib.items()):
            if key in ('modelName', 'tetrameshFileName') or key.endswith(('_folder','OutputName','_directory','_filename','_cut_filename','_filename_adv')):
                relative(value)
                sim.set(key, value.replace('\\', '/'))
        root.set('workingdirectory', str(work.resolve()) + os.sep)
        return root, work/paths[1], str(config)
    finally:
        if archive:
            archive.close()

#read the mesh to locate sources, vertices, etc. and get boundaries
def room_faces(path, sources):
    progress.begin('Reading tetrahedral mesh', path.name)
    raw = path.read_bytes()
    nt, nv = struct.unpack_from('<ii', raw)
    if min(nt, nv) <= 0 or len(raw) != 8 + nv*12 + nt*100:
        raise ValueError(f'Unsupported tetrahedral mesh: {path.name}')
    vertices = np.frombuffer(raw, '<f4', nv*3, 8).reshape(-1, 3).astype(float)
    records = np.frombuffer(raw, '<i4', offset=8+nv*12).reshape(nt, 25)
    tetra = records[:, :4]
    faces = records[:, 5:].reshape(nt, 4, 5)
    if (tetra.min() < 0 or tetra.max() >= nv or faces[:, :, :3].min() < 0
            or faces[:, :, :3].max() >= nv or faces[:, :, 4].max() >= nt):
        raise ValueError('Invalid vertex or neighbor index in tetrahedral mesh.')
    progress.begin('Locating sources in mesh', f'({nt:,} tetrahedra, {nv:,} vertices)')
    corners = vertices[tetra]
    lower, upper = corners.min(axis=1), corners.max(axis=1)
    seeds = []
    for point in sources:
        possible = np.flatnonzero(((lower-EPS <= point) & (point <= upper+EPS)).all(axis=1))
        for index in possible:
            c = corners[index]
            try:
                weights = np.linalg.solve((c[1:]-c[0]).T, point-c[0])
            except np.linalg.LinAlgError:
                continue
            if weights.min() >= -EPS and weights.sum() <= 1+EPS:
                seeds.append(index)
                break
        else:
            raise ValueError(f'Source {point} is outside the tetrahedral mesh.')
    seen = {seeds[0]}
    queue = deque(seen)
    progress.begin('Tracing connected room volume')
    visited = 0
    while queue:
        visited += 1
        if visited % 1024 == 0:
            progress.detail = f'({visited:,} tetrahedra visited, {len(queue):,} queued)'
        for marker, neighbor in faces[queue.popleft(), :, 3:]:
            if marker < 0 and neighbor >= 0 and neighbor not in seen:
                queue.append(neighbor)
                seen.add(neighbor)
    if not seen.issuperset(seeds):
        raise ValueError('Sources occupy separate enclosed volumes. Supply one single-room SPPS snapshot per room.')
    progress.begin('Extracting room boundaries', f'({visited:,} connected tetrahedra)')
    ids = np.array(sorted(seen))
    sides = faces[ids]
    owners, local = np.where((sides[:,:,3] >= 0) | (sides[:,:,4] < 0))
    indices = sides[owners,local,:3]
    tri = vertices[indices]
    normals = np.cross(tri[:,1]-tri[:,0], tri[:,2]-tri[:,0])
    toward_air = corners[ids[owners]].mean(axis=1)-tri[:,0]
    sign = np.sign(np.einsum('ij,ij->i', normals, toward_air))
    normals *= sign[:,None]
    return indices, tri, normals


def placements(mesh, sources, spacing, step, max_extra_checks=64):
    indices, tri, normals = room_faces(mesh, sources)
    area = np.linalg.norm(normals, axis=1)
    support = (area > 0) & (normals[:,2] >= area * math.cos(math.radians(45)))
    if not support.any():
        raise ValueError('No eligible floor or object tops in the source room.')
    low, high = tri.min(axis=1), tri.max(axis=1)
    origin = low.min(axis=0)[:2]
    
    # bin projected triangles so each vertical ray checks only nearby geometry
    bins = defaultdict(list)
    triangles = np.flatnonzero(area > 0)
    progress.begin('Indexing boundary triangles', f'({len(triangles):,} triangles)')
    for n,i in enumerate(triangles):
        if n % 128 == 0:
            progress.detail = f'({n:,}/{len(triangles):,} indexed)'
        left, bottom = np.floor((low[i,:2]-origin)/spacing).astype(int)
        right, top = np.floor((high[i,:2]-origin)/spacing).astype(int)
        for ix in range(left, right+1):
            for iy in range(bottom, top+1):
                bins[ix,iy].append(i)
    covered = set()
    covered_bins = set()
    height_bin = min(.05, step)
    base_z = low[:,2].min()
    points = {}
    edge_b = tri[:,1] - tri[:,0]
    edge_c = tri[:,2] - tri[:,0]
    determinant = edge_b[:,0]*edge_c[:,1] - edge_b[:,1]*edge_c[:,0]
    vertical = abs(determinant) <= EPS*area

    def cast(x, y):
        cell = tuple(np.floor((np.array([x,y])-origin)/spacing).astype(int))
        ids = np.asarray(bins.get(cell, ()), dtype=int)
        
        # keep the full geometry for ray intersections, so reject distant triangles
        # by their XY boxes before doing the more expensive intersection tests
        # saves time!
        near = ids[(low[ids,0] <= x+EPS) & (high[ids,0] >= x-EPS)
                   & (low[ids,1] <= y+EPS) & (high[ids,1] >= y-EPS)]
        walls = near[vertical[near]]
        faces = near[~vertical[near]]
        dx, dy = x-tri[faces,0,0], y-tri[faces,0,1]
        u = (dx*edge_c[faces,1]-dy*edge_c[faces,0])/determinant[faces]
        v = (edge_b[faces,0]*dy-edge_b[faces,1]*dx)/determinant[faces]
        inside = (u >= -EPS) & (v >= -EPS) & (u+v <= 1+EPS)
        z_hits = tri[faces,0,2]+u*edge_b[faces,2]+v*edge_c[faces,2]
        hits = list(zip(z_hits[inside],faces[inside]))
        hits.sort()
        for z,i in hits:
            if not support[i]:
                continue
            ceiling = next((h for h,_ in hits if h > z+EPS), None)
            if ceiling is None:
                continue
            limit = min(1., ceiling-z-EPS)
            if limit <= EPS:
                continue
            offsets = [step*j for j in range(1, math.ceil(1/step)) if step*j <= limit]
            if limit >= 1:
                offsets.append(1.)
            if not offsets:
                offsets = [(ceiling-z)/2]
            for dz in offsets:
                xyz = np.array([x,y,z+dz])
                
                # a grid line can coincide exactly with an interior wall or room edge
                on_wall = False
                for j in walls:
                    if np.any(xyz < low[j]-EPS) or np.any(xyz > high[j]+EPS):
                        continue
                    a,b,c = tri[j]
                    n = normals[j]/area[j]
                    if abs((xyz-a) @ n) > EPS:
                        continue
                    uv = np.linalg.lstsq(np.stack((b-a,c-a),axis=1),xyz-a,rcond=None)[0]
                    if uv.min() >= -EPS and uv.sum() <= 1+EPS:
                        on_wall = True
                        break
                if on_wall or np.min(np.linalg.norm(sources-xyz,axis=1)) < 1e-5:
                    continue
                points[tuple(np.round(xyz,7))] = (x,y,z+dz,z,dz)
                covered.add(i)
                covered_bins.add((*cell, math.floor((z-base_z)/height_bin)))
    progress.begin('Sampling horizontal grid', f'({len(bins):,} cells)')
    for n,(ix,iy) in enumerate(sorted(bins)):
        progress.detail = f'({n:,}/{len(bins):,} cells finished, {len(points):,} receivers)'
        cast(*(origin+spacing*np.array([ix+.5,iy+.5])))
        
    if max_extra_checks is None:
        # give small steps and tabletops missed by the grid a sample of their own
        # coplanar triangles sharing an edge form one support patch
        progress.begin('Grouping support surfaces', f'({len(points):,} grid receivers)')
        edges = defaultdict(list)
        unit = normals / np.maximum(area[:,None], 1e-30)
        for i in np.flatnonzero(support):
            a,b,c = indices[i]
            for edge in ((a,b),(b,c),(c,a)):
                edges[tuple(sorted(edge))].append(i)
        pending = set(np.flatnonzero(support))
        progress.begin('Checking small surfaces missed by the grid')
        while pending:
            progress.detail = f'({len(pending):,} support triangles remaining, {len(points):,} receivers)'
            start = pending.pop()
            patch = [start]
            for i in patch:
                a,b,c = indices[i]
                for edge in ((a,b),(b,c),(c,a)):
                    for j in edges[tuple(sorted(edge))]:
                        if j in pending and unit[start] @ unit[j] > 1-1e-8:
                            patch.append(j)
                            pending.remove(j)
            if covered.isdisjoint(patch):
                for i in sorted(patch,key=lambda k:-area[k]):
                    cast(*tri[i,:,:2].mean(axis=0))
                    if i in covered:
                        break
                    
    elif max_extra_checks:
        # one representative per horizontal grid cell and local height band.
        # prefer a large triangle within a bin to avoid chasing tiny scan facets
        # because they takes so much time for very little accuracy improvement
        ids = np.flatnonzero(support)
        progress.begin('Selecting extra surface checks',
                       f'({len(ids):,} support triangles; limit {max_extra_checks:,} extra rays)')
        centers = tri[ids].mean(axis=1)
        xy = np.floor((centers[:,:2]-origin)/spacing).astype(int)
        z = np.floor((centers[:,2]-base_z)/height_bin).astype(int)
        groups = np.column_stack((xy,z))
        order = np.argsort(-area[ids],kind='stable')
        _, first = np.unique(groups[order],axis=0,return_index=True)
        by_height = defaultdict(list)
        for j in order[first]:
            key = tuple(groups[j])
            if key not in covered_bins:
                by_height[key[2]].append((key,centers[j,:2]))
                
        # use different elevations -- evenly spaced selections span the sorted
        # room cells at each elevation when only a few rays are available
        heights = sorted(by_height)
        picks = defaultdict(int)
        count = min(max_extra_checks,sum(map(len,by_height.values())))
        active = heights
        remaining = count
        while remaining:
            sample = np.linspace(0,len(active)-1,min(remaining,len(active)),dtype=int)
            for j in sample:
                picks[active[j]] += 1
            remaining -= len(sample)
            active = [h for h in active if picks[h] < len(by_height[h])]
        done = 0
        progress.begin('Checking representative surfaces', f'({count:,} extra candidates)')
        for h in heights:
            cells = by_height[h]
            for j in np.linspace(0,len(cells)-1,picks[h],dtype=int):
                key,center = cells[j]
                if key not in covered_bins:
                    cast(*center)
                done += 1
                progress.detail = f'({done:,}/{count:,} candidates checked; {len(points):,} receivers)'
    if not points:
        raise ValueError('No valid receiver positions. Check the room mesh and source.')
    return list(points.values())

#read the history of any SPPS runs
def read_history(path, dt):
    raw = path.read_bytes()
    version, _, _, count = struct.unpack_from('<4i', raw)
    if version != 2 or count < 2:
        raise ValueError(f'Unsupported SPPS receiver report: {path}')
    offset = 20
    times = None
    bands = {}
    for _ in range(count):
        kind,n,size,header,title = struct.unpack_from('<h2xiqq255sx',raw,offset)
        offset += 280 + header
        if min(n,size,header)<0 or offset+size>len(raw):
            raise ValueError(f'Truncated SPPS receiver report: {path}')
        name = title.partition(b'\0')[0].strip()
        if kind==52 and size==50*n and times is None:
            labels = np.frombuffer(raw,dtype='S50',count=n,offset=offset)
            times = []
            for label in labels:
                m = re.fullmatch(rb'([0-9]+(?:[.,][0-9]+)?)\s*ms',bytes(label).strip(),re.I)
                if not m:
                    raise ValueError(f'Unrecognized time label {label!r} in {path}')
                times.append(float(m[1].replace(b",",b".")))
        else:
            m = re.fullmatch(rb'(\d+)\s*Hz', name,re.I)
            if not m or kind!=50 or size!=4*n or int(m[1]) in bands:
                raise ValueError(f'Unexpected receiver column {name!r} in {path}')
            bands[int(m[1])] = np.frombuffer(raw,dtype='<f4',count=n,offset=offset).astype(float)
        offset += size
    if not times or not bands or any(len(v)!=len(times) for v in bands.values()):
        raise ValueError(f'Inconsistent receiver report in {path}')
    # the displayed labels are bin end times rounded to tenths of a millisecond
    if not np.allclose(times, np.arange(1,len(times)+1)*dt*1000,rtol=2e-5,atol=.051):
        raise ValueError(f'Report time axis disagrees with configured time step in {path}')
    if any(np.any(~np.isfinite(v) | (v<0)) for v in bands.values()):
        raise ValueError(f'Invalid linear energy in {path}')
    return bands


def measures(energy, dt):
    total = energy.sum()
    if total <= 0:
        return [None]*6 + ['No energy']
    spl = 10*math.log10(total/(20e-6)**2)
    t = np.arange(len(energy))*dt
    
    cutoff_bins = .05/dt
    nearest = round(cutoff_bins)
    if math.isclose(cutoff_bins,nearest,rel_tol=2*np.finfo(np.float32).eps):
        cutoff_bins = nearest
    early_fraction = np.clip(cutoff_bins-np.arange(len(t)),0,1)
    early = float(early_fraction @ energy)
    late = float((1-early_fraction) @ energy)
    c50 = 10*math.log10(early/late) if min(early,late)>0 else None
    d50 = 100*early/total
    ts = 1000*(t+dt/2) @ energy / total
    status = []
    if np.count_nonzero(energy)==1:
        status.append('Single occupied bin; excluded from rankings')
    if len(energy)<=cutoff_bins or cutoff_bins<1:
        c50 = d50 = None
        status.append('Insufficient temporal coverage/resolution for 50 ms')
    elif c50 is None:
        status.append('Zero early or late energy')
    tail = np.cumsum(energy[::-1])[::-1]
    decay = np.full(len(tail),-np.inf)
    valid = tail>0
    decay[valid] = 10*np.log10(tail[valid]/total)
    fit = (decay<=-5) & (decay>=-25)
    t20 = r2 = None
    if fit.sum()<6 or not np.any(decay[valid]<=-25) or np.ptp(decay[fit])<15:
        status.append('Insufficient sampled decay for T20')
    else:
        x,y = t[fit],decay[fit]
        slope,intercept = np.polyfit(x,y,1)
        r2 = float(1-np.sum((y-(slope*x+intercept))**2)/np.sum((y-y.mean())**2))
        if slope>=0 or r2<.95:
            status.append('Weak T20 regression')
        elif (-35-intercept)/slope > len(energy)*dt:
            status.append('Record too short for T20 tail margin')
        else:
            t20 = -60/slope
    return [spl,c50,d50,ts,t20,r2,'; '.join(status) or 'OK']

#add the rankings into workbook based on data done
def add_rankings(book, room, summaries):
    for col,label,descending in [(0,'Speech clarity',True),(1,'Definition',True),
                                 (2,'Shortest centre time',False),(3,'Shortest T20',False),
                                 (4,'Closest T20 to target',False)]:
        eligible = [(v[col],p) for p,v in summaries if v[col] is not None]
        eligible.sort(key=lambda pair: -pair[0] if descending else pair[0])
        previous = None
        for i,(score,point) in enumerate(eligible,1):
            if score!=previous:
                rank = i
            book['Rankings'].append([room,label,rank,*point,score])
            previous = score

#RUN ACTUAL SURVEY
def survey(src, room, work, solver, book, args):
    progress.begin('Opening saved SPPS run',str(src))
    root, mesh, snapshot = stage(src, work)
    sim = root.find('simulation')
    dt = float(sim.attrib['pasdetemps'].replace(',','.'))
    if not math.isfinite(dt) or dt<=0 or sim.get('direct_calc','0')!='0':
        raise ValueError('Use a positive SPPS time step and disable direct-field-only calculation.')
    nodes = root.findall('./sources/source')
    if not nodes:
        raise ValueError('Enable a source in the saved SPPS run.')
    sources = np.array([[float(s.attrib[k]) for k in 'xyz'] for s in nodes])
    enabled = {int(b.get('freq')) for b in sim.findall('./freq_enum/bfreq') if b.get('docalc')=='1'}
    if not enabled:
        raise ValueError('Select frequency bands in SPPS and save a fresh run.')
    if args.targets and not set(args.targets)<=enabled:
        raise ValueError('The saved SPPS run is missing one or more requested T20 target bands.')
    points = placements(mesh,sources,args.spacing,args.z_step,args.max_extra_checks)
    rec = root.find('recepteursp')
    if rec is None:
        rec = ET.SubElement(root,'recepteursp')
    entries = []
    for i,node in enumerate(rec.findall('recepteur_ponctuel'),1):
        name = f'R{i:06d}'
        label = node.get('name') or node.get('lbl') or name
        node.set('lbl',name)
        xyz = [float(node.attrib[k]) for k in 'xyz']
        entries.append((name,'Saved: '+label,*xyz,None,None))
    used_ids = {n.get('id') for n in root.iter() if n.get('id')}
    ident = 1
    for i,point in enumerate(points,1):
        name = f'P{i:06d}'
        while str(ident) in used_ids:
            ident += 1
        x,y,z = point[:3]
        ET.SubElement(rec,'recepteur_ponctuel',id=str(ident),name=name,lbl=name,
                      x=str(x),y=str(y),z=str(z),u='1',v='0',w='0')
        ident += 1
        entries.append((name,'Survey',*point))
    if book['Position metrics'].max_row + len(entries)*len(enabled)>1048576:
        raise ValueError('Too many Excel rows. Increase survey spacing or split the rooms.')
    config = work/'config.xml'
    ET.ElementTree(root).write(config,encoding='utf-8',xml_declaration=True)
    progress.begin('Running SPPS',f'({len(entries)} receivers, {len(enabled)} bands)')
    progress.solver_log = work/'solver.log'
    with progress.solver_log.open('wb') as log:
        result = subprocess.run([str(solver),str(config)],cwd=work,stdout=log,stderr=subprocess.STDOUT)
    if result.returncode:
        raise ValueError(f'SPPS exited with status {result.returncode}')
    progress.begin('Calculating receiver metrics')
    summaries = []
    for i,entry in enumerate(entries,1):
        name = entry[0]
        progress.detail = f'({i}/{len(entries)}, {name})'
        report = work/relative(sim.attrib['receiversp_directory'])/name/relative(sim.attrib['receiversp_filename'])
        bands = read_history(report,dt)
        if set(bands)!=enabled:
            raise ValueError(f'{name}: receiver bands differ from enabled bands.')
        broadband = sum(bands.values())
        hits = np.flatnonzero(broadband>0)
        onset = int(hits[0]) if len(hits) else 0
        values = {}
        rankable = set()
        for hz,energy in sorted(bands.items()):
            metrics = measures(energy[onset:],dt)
            values[hz] = metrics
            if np.count_nonzero(energy)>=2:
                rankable.add(hz)
            book['Position metrics'].append([room,*entry,hz,onset*dt*1000 if len(hits) else None,*metrics])
        speech = (500,1000,2000)
        def average(column):
            vals = [values[f][column] for f in speech if f in rankable and values[f][column] is not None]
            return sum(vals)/3 if len(vals)==3 else None
        error = None
        if args.targets and all(values[f][4] is not None for f in args.targets):
            error = 100*np.mean([abs(values[f][4]/target-1) for f,target in args.targets.items()])
        scores = [average(c) for c in (1,2,3,4)]+[error]
        summaries.append((entry[:5],scores))
        book['Position summary'].append([room,*entry,*scores])
    add_rankings(book,room,summaries)
    for node,xyz in zip(nodes,sources):
        book['Run details'].append([room,str(src),snapshot,node.get('name'),*xyz,args.spacing,args.z_step,
                                    len(points),len(entries)-len(points),dt,sim.get('duree_simulation'),
                                    sim.get('nbparticules'),sim.get('rayon_recepteurp'),str(args.targets or '')])


#find candidates for system executable to run SPPS
def executable(value):
    if value:
        candidates = [Path(value).expanduser()]
    else:
        found = shutil.which('spps')
        candidates = [Path(found)] if found else []
        for app in Path('/Applications').glob('*[Ss][Ii][Mm][Pp][Aa]*.app'):
            candidates.extend(app.rglob('spps'))
    for p in candidates:
        if p.is_file() and os.access(p, os.X_OK):
            return p.resolve()
    raise ValueError('Supply --solver "/path/to/spps" from your I-Simpa installation.')

#main function
def main():
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('rooms',nargs='+',type=Path,help='One single-room project or dated SPPS run folder per room')
    parser.add_argument('-o','--output',type=Path,default=Path('spps_spatial_survey.xlsx'))
    parser.add_argument('--spacing',type=float,default=1.,help='Horizontal grid spacing in metres (default 1)')
    parser.add_argument('--z-step',type=float,default=.25,help='Vertical interval above each support, through 1 m (default 0.25)')
    sampling = parser.add_mutually_exclusive_group()
    sampling.add_argument('--max-extra-checks',type=int,default=64,
                          help='Maximum extra surface rays after the regular grid (default 64; 0 for grid only)')
    sampling.add_argument('--all-surfaces',action='store_true',help='Use the original exhaustive small-surface search')
    parser.add_argument('--solver',help='Path to the spps executable')
    parser.add_argument('--t20-targets',metavar='HZ=SECONDS,...',
                        help='Per-band targets, e.g. 500=1.2,1000=1.1. Uses every specified band.')
    args = parser.parse_args()
    args.targets = {}
    if args.t20_targets:
        try:
            for item in args.t20_targets.split(','):
                hz,seconds = item.split('=')
                hz,seconds = int(hz),float(seconds)
                if hz<=0 or not math.isfinite(seconds) or seconds<=0 or hz in args.targets:
                    raise ValueError()
                args.targets[hz] = seconds
        except ValueError:
            parser.error('--t20-targets requires unique positive HZ=SECONDS pairs.')
    if not (math.isfinite(args.spacing) and args.spacing>0 and 0<args.z_step<=1):
        parser.error('Require finite --spacing > 0 and 0 < --z-step <= 1.')
    if args.output.exists() or args.output.suffix.lower()!='.xlsx':
        parser.error('Choose a new .xlsx output filename.')
    progress.begin('Finding I-Simpa solver')
    if args.max_extra_checks < 0:
        parser.error('--max-extra-checks must be zero or greater.')
    if args.all_surfaces:
        args.max_extra_checks = None
    solver = executable(args.solver)
    book = Workbook()
    book.remove(book.active)
    place = ['Room','Receiver ID','Receiver type','X (m)','Y (m)','Z (m)','Support Z (m)','Height above support (m)']
    headers = {
        'Position metrics':place+['Band (Hz)','Arrival bin start (ms)','Total SPL (dB)','C50 (dB)','D50 (%)','Centre time (ms)','T20 (s)','T20 fit R²','Quality'],
        'Position summary':place+['Mean C50 (dB)','Mean D50 (%)','Mean centre time (ms)','Mean T20 (s)','T20 target error (%)'],
        'Rankings':['Room','Goal','Rank','Receiver ID','Receiver type','X (m)','Y (m)','Z (m)','Score (see Methods)'],
        'Run details':['Room','Input','SPPS snapshot','Source','Source X','Source Y','Source Z','XY spacing (m)','Z step (m)','Survey receivers','Saved receivers','Time step (s)','Duration (s)','Particles / band','Receiver radius (m)','T20 targets (Hz: s)'],
        'Methods':['Item','Method']}
    for title,cols in headers.items():
        ws = book.create_sheet(title)
        ws.append(cols)
        ws.freeze_panes = 'C2'
        for i,c in enumerate(ws[1],1):
            c.font = Font(bold=True,color='FFFFFF')
            c.fill = PatternFill('solid',fgColor='205469')
            ws.column_dimensions[get_column_letter(i)].width = max(len(c.value)+3,15)
    for row in [
        ('Energy','Native SPPS .recp linear energies, summed for total SPL relative to (20 µPa)².'),
        ('Arrival','Time zero at start of first nonzero broadband bin per receiver. Sub-bin arrival times are unresolved.'),
        ('Early energy','First 50 ms from arrival. Energy distributed uniformly within each bin.'),
        ('Centre time','Energy-weighted mean bin midpoint after arrival, in milliseconds.'),
        ('T20','Backward-integrated energy. Least-squares slope over −5 to −25 dB; T20 = −60 / slope.'),
        ('T20 quality','Requires ≥6 fit bins, ≥15 dB fit span, −25 dB reached, R² ≥0.95 and projected −35 dB within record. Screening heuristic.'),
        ('Ranking','Separate ranks per room and goal. Summary means require 500, 1000 and 2000 Hz. Saved receivers identified separately.'),
        ('Ranking units','Speech clarity: dB; definition: %; shortest centre time: ms; shortest T20: s. Target match: mean absolute percent error.'),
        ('Targets','Target ranking requires a valid T20 in every supplied target band. Match bandwidth and centre frequency to measurements.'),
        ('Blanks','Missing or undefined results are blank. Single-bin responses and incomplete scores are excluded from rankings. Inspect Quality for each band.'),
        ('Level interpretation','SPPS integrated level for the total simulated field. Frequency columns follow the saved SPPS band selection.'),
    ]:
        book['Methods'].append(row)
    book['Methods'].column_dimensions['B'].width = 126
    used = set()
    for index,src in enumerate(args.rooms,1):
        progress.room = f'{src.name} | '
        progress.begin('Checking project path')
        src = src.expanduser().resolve(strict=True)
        room = src.stem if src.is_file() and src.suffix.lower()=='.proj' else src.name
        if room in used:
            room = f'{room} ({index})'
        used.add(room)
        with tempfile.TemporaryDirectory(prefix='tcr_survey_') as tmp:
            progress.solver_log = None
            try:
                survey(src,room,Path(tmp),solver,book,args)
            except Exception:
                log = progress.solver_log
                if log and log.is_file() and log.stat().st_size:
                    with log.open('rb') as stream:
                        stream.seek(max(0, log.stat().st_size - 4096))
                        print('Last SPPS output:', stream.read().decode(errors='replace'), file=sys.stderr, flush=True)
                raise
    progress.room = ''
    progress.begin('Saving Excel workbook', str(args.output.resolve()))
    for sheet in book:
        sheet.auto_filter.ref = sheet.dimensions
    book['Run details'].column_dimensions['B'].width = 55
    book['Run details'].column_dimensions['C'].width = 65
    with tempfile.NamedTemporaryFile(dir=args.output.parent,suffix='.xlsx',delete=False) as temp:
        tempname = temp.name
    try:
        book.save(tempname)
        os.link(tempname,args.output)
    finally:
        os.unlink(tempname)
    print(f'Saved {args.output.resolve()}')


if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(f'Survey interrupted during {progress.room}{progress.stage}.')
    except Exception as exc:
        raise SystemExit(f'Survey failed during {progress.room}{progress.stage} {progress.detail}\n'
                         f'{type(exc).__name__}: {exc}')
    finally:
        progress.stop.set()
