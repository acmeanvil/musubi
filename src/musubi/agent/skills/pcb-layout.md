---
name: pcb-layout
description: Read before setting up the board, placing footprints and generating the PCB.
---
# Board and placement

1. `set_board(width_mm, height_mm, layers)`: from the requirements. Add net classes
   for power or high-current nets (`net_classes`: name, track_width_mm,
   clearance_mm), then put nets in them with `connect(net, [], net_class=...)`.
2. Place:
   - `auto_place` puts connected parts near each other and connectors at the edges.
     It is a start. Lock what must not move with `place(..., locked=true)` first:
     connectors, mounting holes, parts the enclosure fixes.
   - `place(ref, x, y, rotation)` places by hand; x, y in mm from the board's
     top-left corner, y pointing down. Decoupling capacitors go beside the pin they
     serve; regulators near the input; crystals next to the MCU.
3. `generate_pcb` writes the .kicad_pcb (outline, nets, footprints). Parts without a
   placement are lined up to the right of the board.
4. `run_drc` checks rules and that the board matches the schematic. `unconnected`
   counts connections still to route.
5. If the user moved parts in KiCad and saved, `sync_from_pcb` takes their positions
   into the design before you regenerate; otherwise regenerating would undo them
   (musubi refuses to overwrite an edited file unless `overwrite` is set).

Back-side placement is not supported yet: keep parts on the front.
