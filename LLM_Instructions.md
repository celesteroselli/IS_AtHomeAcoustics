# TASK: Build I-Simpa geometry for the selected room

Use the room folder named by the user. Read its room.md and inspect its input files before making architectural decisions. Keep original files untouched. Run commands in the starter's activated Python environment. Start a fresh numbered work folder under that room for each attempt. Save the actual repair script and transforms there so this room can be rebuilt.

## Inspect and resolve the layout

Inventory mesh files and associated textures. Unpack archives under work, rejecting absolute paths, parent traversal and links. For multi-mesh scans determine which components belong together and how they are registered. Inspect the original textured views, a plan and vertical sections. Locate the endpoints of the stated reference length. Derive metres per source unit from measured length divided by their scan separation, establish the upward direction, and cross-check against other known dimensions. Document discrepancies. Rotate tilted scans into a level frame using identified architectural references.

Compare the brief against the views. Label ambiguous areas on screenshots and ask only for missing facts affecting scale, room boundaries, ceiling or floor shape, connected levels, opening states, retained objects or repair tolerance. Group questions into one message. Record answers in room.md. Treat an unanswered field as unknown. Record the current simulation condition and the evidence for each inferred surface.

Consult relevant annotations and images from references/INDEX.md when a layout relationship would benefit from an example. Use tools/reference_layouts.py for the full index when available. Report the examples actually consulted and their influence. The user's scan and measurements determine this room's geometry.

## Reconstruct and inspect

For a single axis-aligned input mesh, run tools/prepare_scan.py with the selected file, a new candidate.npz path, --metres-per-unit and --up. Use --up=-y for a negative axis. This applies uniform scale, makes Z vertical, welds coincident vertices, triangulates and removes duplicate or zero-area faces. It preserves the scan origin and marks all groups unassigned. Use the original files for texture and material evidence. For an oblique or multipart scan, implement and record the needed registration first.

Write and run a room-specific repair script in work. Use sections and confirmed measurements to mend gaps, remove scan artifacts and reconstruct missing boundaries. Preserve real recesses, elevation changes and connected air paths. For open passages include the modeled adjoining volume or agree on a termination with the user. Determine smoothing and simplification distances in metres from the brief and measured scale. Inspect before/after sections, especially around inferred surfaces. A cleaned candidate still needs this architectural review.

Write final.npz with v (N by 3 vertices in metres, Z up), f (M by 3 integer triangle indices), and g (one integer surface-group ID per face). Orient triangles outward from the modeled air. Define the room's actual group names in groups.json as a JSON array in zero-based ID order. Assign groups by inspecting the scan and intended material boundaries. Use distinct names suitable for filenames. Render with tools/preview.py and add sections or detail views when the overview hides an important feature.

## Validate and deliver

Choose vertical checks from independent room evidence. Write probes.json as an array of objects with name, xy (two metre coordinates in the final frame), z (ascending expected surface elevations in metres), and tolerance_m. For example, a measured clear-height probe includes floor and ceiling elevations. Add checks on both sides of changes in level or ceiling profile where relevant. Place probes away from vertical edges. Also compare horizontal dimensions, oblique features and opening states directly against source sections or measurements. Record those comparisons in the notes.

The commands below use shell variables. Set ROOM to the selected room directory, RUN to its current work folder, and TETGEN to the local binary. Quote paths containing spaces.

```bash
python tools/smoke.py --tetgen "$TETGEN"
python tools/preview.py "$RUN/final.npz" "$RUN/groups.json" "$RUN/Surface_groups.png"
python tools/export_check.py "$RUN/final.npz" "$RUN/export" --groups "$RUN/groups.json" --probes "$RUN/probes.json" --tetgen "$TETGEN"
python tools/package_room.py "$RUN/export" "$RUN/Surface_groups.png" "$RUN/notes.md" "$ROOM/delivery/$(basename "$ROOM")_I-Simpa.zip"
```

The usual Mac binary is /Applications/isimpa.app/Contents/MacOS/tetgen. Inspect the logs on failure. The supplied validator targets a single connected, closed air boundary. Separate enclosed volumes or detached solid obstacles can need multiple shells and TetGen hole seeds. In those cases implement room-specific volume validation with explicit air/solid regions and independent volume checks, or report the unsupported condition. Preserve confirmed features. Keep a room marked pending while its actual validation fails.

Write notes.md before packaging. Include the coordinate transform, scale evidence, actual repairs, unresolved uncertainty, group mapping, probe results and other dimension comparisons, topology and mesh volumes, plus the status of desktop import and simulation. Package only the current validated export into a fresh ZIP and report its path. Import the grouped PLY at 1:1 in metres.
