"""Export the displayed Tk canvas with its grid, cursors, labels and traces."""
from functools import lru_cache
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tkinter import filedialog, font, messagebox
from xml.etree import ElementTree as ET


def write_svg(canvas, path):
    canvas.update_idletasks()
    x, y = canvas.canvasx(0), canvas.canvasy(0)
    w, h = canvas.winfo_width(), canvas.winfo_height()
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width=str(w), height=str(h),
                      viewBox=f"{x} {y} {w} {h}")
    @lru_cache(None)
    def color(value):
        if not value:
            return "none"
        return "#" + "".join(f"{c//257:02x}" for c in canvas.winfo_rgb(value))
    ET.SubElement(root, "rect", x=str(x), y=str(y), width=str(w), height=str(h),
                  fill=color(canvas.cget("background")))
    @lru_cache(None)
    def text_font(spec):
        f = font.Font(root=canvas,font=spec)
        size = f.actual("size")
        pixels = -size if size < 0 else size*canvas.winfo_fpixels("1i")/72
        return f.actual("family"),str(pixels),f.actual("weight"),f.metrics("ascent"),f.metrics("linespace")
    for item in canvas.find_overlapping(x,y,x+w,y+h):
        if canvas.itemcget(item,"state")=="hidden":
            continue
        kind = canvas.type(item)
        coords = canvas.coords(item)
        get = lambda key: canvas.itemcget(item,key)
        if kind == "text":
            bounds=canvas.bbox(item)
            if not bounds:
                continue
            family,size,weight,ascent,spacing=text_font(get("font"))
            anchor=get("anchor")
            align="start" if "w" in anchor else "end" if "e" in anchor else "middle"
            for i,line in enumerate(get("text").splitlines()):
                el=ET.SubElement(root,"text",x=str(coords[0]),y=str(bounds[1]+ascent+i*spacing),
                                 fill=color(get("fill")),**{"font-family":family,"font-size":size,
                                 "font-weight":weight,"text-anchor":align})
                angle=float(get("angle"))
                if angle:
                    offset=0 if "n" in anchor else -spacing*(len(get("text").splitlines())) if "s" in anchor else -spacing*len(get("text").splitlines())/2
                    el.set("y",str(coords[1]+offset+ascent+i*spacing))
                    el.set("transform",f"rotate({-angle} {coords[0]} {coords[1]})")
                el.text=line
        elif kind in ("line","polygon","rectangle","oval"):
            stroke=get("fill") if kind=="line" else get("outline")
            attrs={"stroke":color(stroke),"fill":"none" if kind=="line" else color(get("fill")),
                   "stroke-width":get("width") or "1"}
            dash=get("dash")
            if dash:
                attrs["stroke-dasharray"]=",".join(str(i) for i in canvas.tk.splitlist(dash))
            if kind in ("polygon","line"):
                attrs["points"]=" ".join(f"{a:.5f},{b:.5f}" for a,b in zip(coords[::2],coords[1::2]))
                ET.SubElement(root,"polygon" if kind=="polygon" else "polyline",attrs)
                if kind=="line" and get("arrow")!="none":
                    a,b,half=(float(v) for v in canvas.tk.splitlist(get("arrowshape")))
                    ends=[]
                    if get("arrow") in ("last","both"):
                        ends.append(coords[-4:])
                    if get("arrow") in ("first","both"):
                        ends.append(coords[2:4]+coords[:2])
                    for x0,y0,tip_x,tip_y in ends:
                        distance=math.hypot(tip_x-x0,tip_y-y0)
                        if not distance:
                            continue
                        ux,uy=(tip_x-x0)/distance,(tip_y-y0)/distance
                        points=[(tip_x,tip_y),(tip_x-ux*b-uy*half,tip_y-uy*b+ux*half),
                                (tip_x-ux*a,tip_y-uy*a),(tip_x-ux*b+uy*half,tip_y-uy*b-ux*half)]
                        ET.SubElement(root,"polygon",fill=attrs["stroke"],points=" ".join(f"{x:.5g},{y:.5g}" for x,y in points))

            else:
                a,b,c,d=coords
                if kind=="oval":
                    ET.SubElement(root,"ellipse",attrs,cx=str((a+c)/2),cy=str((b+d)/2),
                                  rx=str(abs(c-a)/2),ry=str(abs(d-b)/2))
                else:
                    ET.SubElement(root,"rect",attrs,x=str(min(a,c)),y=str(min(b,d)),
                                  width=str(abs(c-a)),height=str(abs(d-b)))
    ET.ElementTree(root).write(path,encoding="utf-8",xml_declaration=True)


def rasterize(source, out, fmt, size):
    if sys.platform=="win32":
        from io import BytesIO
        from PIL import Image
        from resvg_py import svg_to_bytes
        width,height=size or (None,None)
        pixels=svg_to_bytes(svg_path=str(source),width=width,height=height)
        if fmt=="png":
            out.write_bytes(pixels)
        else:
            with Image.open(BytesIO(pixels)) as image:
                image.convert("RGB").save(out,format=fmt.upper())
        return
    if sys.platform=="darwin":
        cmd=["/usr/bin/sips","-s","format",fmt]
        if size:cmd.extend(["--resampleHeight",str(size[1])])
        cmd.extend([str(source),"--out",str(out)])
        subprocess.run(cmd,capture_output=True,text=True,timeout=60,check=True)
        return
    # Distribution-provided PyGObject uses the system's SVG loader and font configuration.
    worker=Path(__file__).with_name("gdk_export.py")
    errors=[]
    for exe in dict.fromkeys((sys.executable,"/usr/bin/python3","/usr/bin/python")):
        if not Path(exe).is_file():continue
        cmd=[exe,"-B",str(worker),str(source),str(out),fmt]
        if size:cmd.extend(map(str,size))
        result=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
        if result.returncode==0:return
        errors.append(result.stderr.strip().splitlines()[-1:] or [exe])
    raise ValueError("无法转换 SVG。请安装 GdkPixbuf、SVG loader 和 Python GI。 "+str(errors[-1:]))


def save_plot(canvas, path, max_height=None):
    target=Path(path)
    kind=target.suffix.lower()
    with TemporaryDirectory(dir=target.parent) as tmp:
        out=Path(tmp)/("plot"+kind)
        if kind in (".ps",".eps"):
            canvas.postscript(file=str(out),colormode="color",x=canvas.canvasx(0),y=canvas.canvasy(0),
                              width=canvas.winfo_width(),height=canvas.winfo_height())
        elif kind==".svg":
            write_svg(canvas,out)
        elif kind in (".png",".jpg",".jpeg",".bmp"):
            source=Path(tmp)/"chart.svg"
            write_svg(canvas,source)
            fmt="jpeg" if kind in (".jpeg",".jpg") else kind[1:]
            height=canvas.winfo_height()
            size=None
            if max_height and height>max_height:
                size=max(1,round(canvas.winfo_width()*max_height/height)),max_height
            rasterize(source,out,fmt,size)
        else:
            raise ValueError("请选择 PNG、JPEG、BMP、SVG 或 PostScript。")
        os.replace(out,target)


def export_dialog(canvas):
    path=filedialog.asksaveasfilename(parent=canvas,defaultextension=".png",
        filetypes=[("PNG","*.png"),("JPEG","*.jpg"),("Bitmap","*.bmp"),("SVG","*.svg"),("PostScript","*.ps")])
    if path:
        try:
            save_plot(canvas,path)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            messagebox.showerror("无法导出图表",str(exc),parent=canvas)
