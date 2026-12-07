"""Compose selected live waveform canvases into printable sheets."""
from contextlib import ExitStack
from pathlib import Path
import os
import struct
import subprocess
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import ttk,filedialog

from plot_export import save_plot

PAPER={'A4':(595.28,841.89),'Letter':(612.,792.)}


def jpeg_info(data):
    if not data.startswith(b'\xff\xd8'):raise ValueError('图像不是 JPEG')
    start=2
    while start+4<=len(data):
        if data[start]!=255:raise ValueError('JPEG 标记无效')
        code=data[start+1]
        if code==255:
            start+=1
            continue
        length=int.from_bytes(data[start+2:start+4],'big')
        if length<2:break
        if code in (192,193,194):
            h,w,channels=struct.unpack_from('>HHB',data,start+5)
            if channels not in (1,3):raise ValueError('JPEG 颜色分量无效')
            return w,h,channels
        start+=length+2
    raise ValueError('JPEG 缺少尺寸')


def write_pdf(target,images,paper='A4',landscape=False,per_page=1):
    if not images or per_page not in (1,2,4):raise ValueError('请选择图窗并指定每页图数')
    width,height=PAPER[paper]
    if landscape:width,height=height,width
    cols=2 if per_page==4 or per_page==2 and landscape else 1
    rows=per_page//cols
    margin,gap=24.,12.
    cell_w=(width-2*margin-(cols-1)*gap)/cols
    cell_h=(height-2*margin-(rows-1)*gap)/rows
    objects=[None,None]
    def add(body):
        objects.append(body)
        return len(objects)
    def stream(attrs,data):
        return (f'<< {attrs} /Length {len(data)} >>\nstream\n'.encode()+data+b'\nendstream')
    pages=[]
    for start in range(0,len(images),per_page):
        bindings=[]
        ops=[]
        for i,path in enumerate(images[start:start+per_page]):
            jpeg=Path(path).read_bytes()
            w,h,ch=jpeg_info(jpeg)
            image=add(stream(f'/Type /XObject /Subtype /Image /Width {w} /Height {h} /BitsPerComponent 8 '
                             f'/ColorSpace /Device{"RGB" if ch==3 else "Gray"} /Filter /DCTDecode',jpeg))
            factor=min(cell_w/w,cell_h/h)
            dx,dy=w*factor,h*factor
            x=margin+(i%cols)*(cell_w+gap)+(cell_w-dx)/2
            y=height-margin-(i//cols)*(cell_h+gap)-(cell_h+dy)/2
            bindings.append(f'/G{i} {image} 0 R')
            ops.append(f'q {dx:.4f} 0 0 {dy:.4f} {x:.4f} {y:.4f} cm /G{i} Do Q')
        content=add(stream('','\n'.join(ops).encode()))
        page=(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] '
              f'/Resources << /XObject << {" ".join(bindings)} >> >> /Contents {content} 0 R >>')
        pages.append(add(page.encode()))
    objects[0]=b'<< /Type /Catalog /Pages 2 0 R >>'
    kids=' '.join(f'{i} 0 R' for i in pages)
    objects[1]=f'<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>'.encode()
    with TemporaryDirectory(dir=Path(target).parent) as directory:
        tmp=Path(directory)/'pages.pdf'
        with tmp.open('wb') as out:
            out.write(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
            offsets=[]
            for i,obj in enumerate(objects,1):
                offsets.append(out.tell())
                out.write(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
            start=out.tell()
            out.write(f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode())
            for offset in offsets:out.write(f'{offset:010d} 00000 n \n'.encode())
            out.write(f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode())
        os.replace(tmp,target)


def canvases(viewer):
    result=[('主波形图',None,None,viewer.canvas)]
    charts=getattr(viewer,'print_managers',())
    for manager in charts:
        for key,view in manager.views.items():
            if view.canvas and view.canvas.winfo_exists():
                result.append((view.title or view.name,manager,key,view.canvas))
    return result


def compose(target,selection,paper='A4',landscape=False,per_page=1):
    with TemporaryDirectory() as directory,ExitStack() as restore:
        images=[]
        seen=set()
        for i,(_,manager,key,canvas) in enumerate(selection):
            if manager:
                if manager not in seen:
                    if manager.active in manager.views:restore.callback(manager.current,manager.active)
                    seen.add(manager)
                manager.current(key)
                manager.update(key)
            canvas.update_idletasks()
            img=Path(directory)/f'{i}.jpg'
            save_plot(canvas,img)
            images.append(img)
        write_pdf(target,images,paper,landscape,per_page)


def dialog(viewer):
    win=tk.Toplevel(viewer.root)
    win.title('打印波形图')
    frame=ttk.Frame(win,padding=10)
    frame.pack(fill='both',expand=True)
    sources=canvases(viewer)
    ttk.Label(frame,text='选择要排入页面的图窗').grid(row=0,column=0,columnspan=4,sticky='w')
    items=tk.Listbox(frame,selectmode='extended',exportselection=False,height=min(8,max(3,len(sources))))
    items.grid(row=1,column=0,columnspan=4,sticky='ew',pady=6)
    for title,*_ in sources:items.insert('end',title)
    items.selection_set(0,'end')
    paper=ttk.Combobox(frame,values=tuple(PAPER),state='readonly',width=8)
    paper.current(0)
    paper.grid(row=2,column=0)
    horizontal=tk.BooleanVar(win)
    ttk.Checkbutton(frame,text='横向',variable=horizontal).grid(row=2,column=1)
    ttk.Label(frame,text='每页图数').grid(row=2,column=2)
    count=ttk.Combobox(frame,values=(1,2,4),state='readonly',width=4)
    count.current(0)
    count.grid(row=2,column=3)
    status=tk.StringVar(win)
    def output(send):
        try:
            selected=[sources[i] for i in items.curselection()]
            if not selected:raise ValueError('请选择图窗')
            with TemporaryDirectory() as tmp:
                if send:
                    default=subprocess.run(['/usr/bin/lpstat','-d'],capture_output=True,text=True)
                    if default.returncode or ':' not in default.stdout:raise ValueError('系统尚未设置默认打印机')
                    path=Path(tmp)/'Waveform Studio.pdf'
                else:
                    path=filedialog.asksaveasfilename(parent=win,defaultextension='.pdf',filetypes=[('PDF','*.pdf')])
                    if not path:return
                compose(path,selected,paper.get(),horizontal.get(),int(count.get()))
                if send:
                    proc=subprocess.run(['/usr/bin/lp','-t','Waveform Studio',str(path)],capture_output=True,text=True)
                    if proc.returncode:raise ValueError(proc.stderr.strip())
                    status.set(proc.stdout.strip())
                else:status.set('已保存 '+str(path))
        except (OSError,ValueError,tk.TclError,subprocess.SubprocessError) as exc:status.set(str(exc))
    ttk.Button(frame,text='保存 PDF…',command=lambda:output(False)).grid(row=3,column=0,columnspan=2,sticky='w',pady=6)
    if os.name!='nt':
        ttk.Button(frame,text='发送到默认打印机',command=lambda:output(True)).grid(row=3,column=2,columnspan=2,sticky='e')
    ttk.Label(frame,textvariable=status,wraplength=430).grid(row=4,column=0,columnspan=4)
    return win
