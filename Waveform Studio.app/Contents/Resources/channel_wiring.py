"""Interactive port connections for a single-ended cascade of loaded RC stages."""
import tkinter as tk
from tkinter import ttk


class PortChain:
    """Endpoints are 0 (transmitter), 1..N (stable stage IDs), N+1 (receiver)."""
    def __init__(self, count):
        self.receiver = count + 1
        self.links = {node: node + 1 for node in range(self.receiver)}

    def disconnect(self, port):
        node, side = port
        if side == 'out':
            self.links.pop(node, None)
        else:
            self.links = {a: b for a, b in self.links.items() if b != node}

    def connect(self, first, second):
        if {first[1], second[1]} != {'in', 'out'}:
            raise ValueError('请选择一个 OUT 端口和一个 IN 端口。')
        a, b = (first[0], second[0]) if first[1] == 'out' else (second[0], first[0])
        if not 0 <= a < self.receiver or not 0 < b <= self.receiver or a == b:
            raise ValueError('发射端、接收端或元件自身的连接无效。')
        links = {u: v for u, v in self.links.items() if u != a and v != b}
        node = b
        while node in links:
            node = links[node]
            if node == a:
                raise ValueError('此连线形成环路。请先断开或改接回路中的端口。')
        links[a] = b
        self.links = links

    def order(self):
        node = 0
        stages = []
        while node in self.links:
            node = self.links[node]
            if node == self.receiver:
                break
            stages.append(node)
        if node != self.receiver or len(stages) != self.receiver - 1:
            raise ValueError('请将发射端、所有通道级和接收端依次连成一条完整路径。')
        return stages


class WiringEditor:
    def __init__(self, channel):
        self.channel = channel
        self.window = win = tk.Toplevel(channel.window)
        win.title('通道端口连接图')
        win.geometry('875x365')
        win.minsize(500, 290)
        self.note = tk.StringVar(win)
        self.selected = None
        self.wire = None
        self.drag = None
        self.pressed = None
        top = ttk.Frame(win, padding=7)
        top.pack(fill='x')
        for label, cmd in (('检查路径', self.check), ('断开所选连接', self.remove),
                           ('重读通道', self.reload), ('应用连线', self.apply)):
            ttk.Button(top, text=label, command=cmd).pack(side='left', padx=2)
        ttk.Label(win, text='从 OUT 拖到 IN，或依次点选两个端口。改接会断开这两个端口原有的连接。').pack(anchor='w', padx=12)
        self.canvas = tk.Canvas(win, background='#142330', height=180, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True, padx=7, pady=(5, 0))
        scroll = ttk.Scrollbar(win, orient='horizontal', command=self.canvas.xview)
        scroll.pack(fill='x', padx=7)
        self.canvas.configure(xscrollcommand=scroll.set)
        ttk.Label(win, textvariable=self.note, wraplength=780, padding=7).pack(fill='x')
        self.canvas.bind('<ButtonPress-1>', self.press)
        self.canvas.bind('<B1-Motion>', self.motion)
        self.canvas.bind('<ButtonRelease-1>', self.release)
        win.bind('<Escape>', lambda event: self.clear())
        win.bind('<Delete>', lambda event: self.remove())
        self.reload()

    def reload(self):
        try:
            stages = self.channel.bench().stages
        except ValueError as exc:
            self.note.set(str(exc))
            return
        self.initial = [s.name for s in stages]
        self.stages = stages
        self.graph = PortChain(len(stages))
        self.selected = self.wire = self.drag = self.pressed = None
        self.canvas.xview_moveto(0)
        self.check()

    def label(self, node):
        return '发射端' if node == 0 else '接收端' if node == self.graph.receiver else self.initial[node - 1]

    def point(self, node, side):
        return 80 + 161 * node + (54 if side == 'out' else -54), 111

    def redraw(self):
        c = self.canvas
        c.delete('all')
        c.configure(scrollregion=(0, 0, 160*(self.graph.receiver+1)+20, 185))
        for a, b in self.graph.links.items():
            x, y = self.point(a, 'out')
            target, _ = self.point(b, 'in')
            color = '#ffbb64' if self.wire == a else '#62c4ba'
            if b == a + 1:
                points = (x, y, target, y)
            else:
                lift = max(13, 69 - 6 * (abs(b-a) % 9))
                points = (x, y, x+12, y, x+12, lift, target-12, lift, target-12, y, target, y)
            c.create_line(*points, fill=color, width=3, arrow='last', tags=(f'link_{a}',))
        for node in range(self.graph.receiver+1):
            x = 80 + 161*node
            c.create_rectangle(x-54, 83, x+54, 142, fill='#213649', outline='#507085', tags=(f'body_{node}',))
            s = self.label(node)
            c.create_text(x, 102, text=s if len(s)<15 else s[:12]+'…', fill='#f3f7f9', tags=(f'body_{node}',))
            caption = ('TX' if node==0 else 'RX' if node==self.graph.receiver else
                       f'{self.stages[node-1].resistance:g} Ω · {self.stages[node-1].capacitance_pf:g} pF')
            c.create_text(x, 124, text=caption, fill='#b4c8d5', tags=(f'body_{node}',))
            for side in ('in', 'out'):
                if (node==0 and side=='in') or (node==self.graph.receiver and side=='out'):
                    continue
                px, py = self.point(node, side)
                connected = node in (self.graph.links if side=='out' else self.graph.links.values())
                fill = '#ffbb64' if self.selected == (node, side) else '#69d6be' if connected else '#e3847f'
                c.create_oval(px-6, py-6, px+6, py+6, fill=fill, outline='#112432', tags=(f'port_{node}_{side}',))
                c.create_text(px, 154, text=side.upper(), fill='#b4c8d5', tags=(f'port_{node}_{side}',))

    def hit(self, event):
        c = self.canvas
        x, y = c.canvasx(event.x), c.canvasy(event.y)
        for item in reversed(c.find_overlapping(x-2, y-2, x+2, y+2)):
            tags = c.gettags(item)
            if tags and tags[0].startswith(('port_', 'link_', 'body_')):
                kind, n, *side = tags[0].split('_')
                return kind, int(n), next(iter(side), None)
        return '', None, None

    def press(self, event):
        kind, node, side = self.hit(event)
        self.pressed = None
        if kind == 'port':
            self.pressed = (node, side)
        elif kind == 'link':
            self.selected = None
            self.wire = node
            self.note.set(f'{self.label(node)} OUT → {self.label(self.graph.links[node])} IN')
            self.redraw()
        else:
            self.clear()
            if kind == 'body':
                self.note.set(self.label(node))

    def motion(self, event):
        if self.pressed is None:
            return
        if self.drag is not None:
            self.canvas.delete(self.drag)
        if event.x > self.canvas.winfo_width()-15:
            self.canvas.xview_scroll(1,'units')
        elif event.x < 15:
            self.canvas.xview_scroll(-1,'units')
        x, y = self.point(*self.pressed)
        self.drag = self.canvas.create_line(x, y, self.canvas.canvasx(event.x), self.canvas.canvasy(event.y),
                                            dash=(4, 3), width=2, fill='#ffbb64')

    def release(self, event):
        if self.pressed is None:
            return
        kind, node, side = self.hit(event)
        src = self.pressed
        self.pressed = self.drag = None
        if kind != 'port':
            self.redraw()
            return
        dest = (node, side)
        if src == dest and (self.selected is None or self.selected == dest):
            self.selected, self.wire = dest, None
            self.note.set(f'已选 {self.label(node)} {side.upper()}，请选择另一端口。')
            self.redraw()
            return
        first = self.selected if src == dest else src
        try:
            self.graph.connect(first, dest)
            self.clear()
            self.check()
        except ValueError as exc:
            self.note.set(str(exc))
            self.redraw()

    def clear(self):
        self.selected = self.wire = self.drag = self.pressed = None
        self.redraw()

    def remove(self):
        if self.selected is not None:
            self.graph.disconnect(self.selected)
        elif self.wire is not None:
            self.graph.disconnect((self.wire,'out'))
        else:
            self.note.set('请先选择连线或端口。')
            return
        self.clear()
        self.check()

    def check(self):
        try:
            order = self.graph.order()
            self.note.set(' → '.join(self.label(n) for n in [0,*order,self.graph.receiver]))
            valid = True
        except ValueError as exc:
            self.note.set(str(exc))
            valid = False
        self.redraw()
        return valid

    def apply(self):
        if not self.check():
            return
        try:
            bench = self.channel.bench()
            if [s.name for s in bench.stages] != self.initial:
                raise ValueError('主窗口中的通道级已改变。请重读通道后再编辑。')
            items = self.channel.tree.get_children()
            for i, stage in enumerate(self.graph.order()):
                self.channel.tree.move(items[stage-1], '', i)
            self.channel.note.set(self.note.get())
            self.window.destroy()
        except ValueError as exc:
            self.note.set(str(exc))
