"""Board operations that need pcbnew, run with KiCad's own Python:

    <kicad python> pcbnew_tasks.py TASK BOARD [ARGS...]

    normalize BOARD            load and save: KiCad's own writer checks and formats the file
    export_dsn BOARD DSN       Specctra design for an autorouter
    import_ses BOARD SES       the autorouter's tracks and vias, saved into the board
    pour BOARD NET LAYER       a copper zone over the whole outline (e.g. "/GND" "B.Cu")
    fill BOARD                 refill every zone

Standalone on purpose: it imports nothing from musubi, so it runs in KiCad's
interpreter. Prints one JSON line: {"ok": true, ...} or {"ok": false, "error": ...}.
"""

import json
import sys


def main(argv):
    import pcbnew

    task, path = argv[0], argv[1]
    board = pcbnew.LoadBoard(path)
    out = {"ok": True, "task": task}
    if task == "normalize":
        pass
    elif task == "export_dsn":
        if not pcbnew.ExportSpecctraDSN(board, argv[2]):
            raise RuntimeError("ExportSpecctraDSN failed")
        out["dsn"] = argv[2]
        print(json.dumps(out))
        return
    elif task == "import_ses":
        if not pcbnew.ImportSpecctraSES(board, argv[2]):
            raise RuntimeError("ImportSpecctraSES failed")
    elif task == "pour":
        net = board.FindNet(argv[2])
        if net is None:
            raise RuntimeError(f"no net {argv[2]}")
        layer = board.GetLayerID(argv[3])
        box = board.GetBoardEdgesBoundingBox()
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer)
        zone.SetNetCode(net.GetNetCode())
        zone.SetIsRuleArea(False)
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in ((box.GetLeft(), box.GetTop()), (box.GetRight(), box.GetTop()),
                     (box.GetRight(), box.GetBottom()), (box.GetLeft(), box.GetBottom())):
            outline.Append(x, y)
        board.Add(zone)
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    elif task == "fill":
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    else:
        raise RuntimeError(f"unknown task {task}")
    pcbnew.SaveBoard(path, board)
    out["tracks"] = len(board.GetTracks())
    out["footprints"] = len(board.GetFootprints())
    print(json.dumps(out))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as exc:  # report every failure as JSON to the caller
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)
