"""Source-session label and horizontal cursor records."""
import json
import math

from plot_notes import GOLD, valid_notes

# Native label palette index 0 is the default foreground.
PALETTE = ("#ffffff","#00ff00","#ffff00","#00ffff","#ff0000","#ff00ff","#aaaaff","#ffa500","#bdbdbd")


def note_color(value):
    if value is None:
        return GOLD
    idx = int(value)
    return PALETTE[idx] if 0<=idx<len(PALETTE) else GOLD


def native_label(args, attrs):
    anchored = "xv" in attrs and "yv" in attrs
    sx,sy = float(args[0]),float(args[1])
    note = dict(kind="text",text=args[2],color=note_color(attrs.get("color")),anchor=anchored,
                border=attrs.get("border","yes")!="no",large=attrs.get("size")=="large",
                vertical=attrs.get("orient")=="1",x=float(attrs["xv"]) if anchored else sx,
                y=float(attrs["yv"]) if anchored else sy,space="data" if anchored else "screen",
                screen_x=sx,screen_y=sy)
    if "color" in attrs:
        note["sx_color"] = attrs["color"]
    if not valid_notes([note]):
        raise ValueError("无效的 SX 文字标注")
    return int(attrs.get("lock",0)),note


def native_hcursors(args):
    markers = []
    active = None
    for field in args:
        if "=" not in field:
            continue
        key,value = field.split("=",1)
        if key=="mhcur":
            active = dict(kind="hcursor",x=0.,y=float(value),color=GOLD)
            markers.append(active)
        elif active is not None:
            if key=="mhcurx":
                active["x"] = float(value)
            elif key=="cur_lock":
                active["locked"] = value=="jump"
            elif key in ("cur_xval","cur_sign","cur_filen"):
                active[{"cur_xval":"labels","cur_sign":"signame","cur_filen":"filename"}[key]] = value=="true"
            elif key=="hcw":
                active.setdefault("waves",[]).append(value.partition("|")[2])
    if not valid_notes(markers):
        raise ValueError("无效的 SX 水平游标")
    return markers


def label_rows(panels, quote):
    for idx,pane in enumerate(panels):
        for note in pane.get("drawings",[]):
            if note["kind"]!="text":
                continue
            screen = note.get("space")=="screen"
            x = note["x"] if screen else note.get("screen_x",0)
            y = note["y"] if screen else note.get("screen_y",0)
            row = f"  label {round(x)} {round(y)} "+quote(note["text"])
            color = note.get("color",GOLD).lower()
            if note.get("sx_color") and color==note_color(note["sx_color"]):
                row += " color="+note["sx_color"]
            elif color in PALETTE:
                row += f" color={PALETTE.index(color)}"
            if not screen:
                row += f" lock={idx} lock_lidx=0 xv={note['x']:.16g} yv={note['y']:.16g}"
            if note.get("vertical"):
                row += " orient=1"
            if not note.get("border"):
                row += " border=no"
            yield row+" size="+("large" if note.get("large") else "small")


def horizontal_fields(notes, wave_file, quote):
    for note in notes:
        if note["kind"]!="hcursor":
            continue
        yield f"mhcur={note['y']:.16g}"
        yield f"mhcurx={note['x']:.16g}"
        if note.get("locked"):
            yield "jump_mode=to"
            yield "cur_lock=jump"
            yield f"cur_lockv={note['y']:.16g}"
        for name in note.get("waves",wave_file):
            if name in wave_file:
                yield quote(f"hcw={wave_file[name]}|{name}")
        for key,attr in (("labels","cur_xval"),("signame","cur_sign"),("filename","cur_filen")):
            if note.get(key):
                yield attr+"=true"


PREFIX = "# wvs-drawings "


def read_extension(raw):
    notes = json.loads(raw)
    if not valid_notes(notes):
        raise ValueError("无效的工作区图形记录")
    return notes


def write_extension(notes):
    if not valid_notes(notes):
        raise ValueError("无效的图表标注")
    return PREFIX+json.dumps(notes,ensure_ascii=False,allow_nan=False,separators=(",",":"))
