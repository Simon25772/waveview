"""Drive the channel port editor and verify the circuit used for simulation/export."""
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"Waveform Studio.app/Contents/Resources"))
from channel_sim import Bench,ChannelWindow
from channel_wiring import PortChain
from channel_jobs import channel_deck
from waveview import Viewer


class ChannelWiring(unittest.TestCase):
    def test_incomplete_and_cyclic_paths_leave_valid_connections_intact(self):
        chain=PortChain(3)
        with self.assertRaisesRegex(ValueError,'环路'):
            chain.connect((3,'out'),(1,'in'))
        self.assertEqual(chain.order(),[1,2,3])
        with self.assertRaises(ValueError):chain.connect((1,'in'),(2,'in'))
        chain.disconnect((2,'in'))
        with self.assertRaises(ValueError):chain.order()
        chain.connect((1,'out'),(2,'in'))
        self.assertEqual(chain.order(),[1,2,3])

    def test_graph_click_drag_apply_changes_solved_and_saved_circuit(self):
        try:root=tk.Tk()
        except tk.TclError as exc:self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        viewer=Viewer(root)
        channel=ChannelWindow(viewer)
        original=channel.bench()
        def descendants(w):
            for c in w.winfo_children():
                yield c
                yield from descendants(c)
        button=next(w for w in descendants(channel.window) if isinstance(w,ttk.Button) and w['text']=='端口连接图…')
        button.invoke();root.update()
        w=next(w for w in channel.window.winfo_children() if isinstance(w,tk.Toplevel))
        canvas=next(c for c in descendants(w) if isinstance(c,tk.Canvas))
        def pos(i,side):
            x,y,x2,y2=canvas.coords(canvas.find_withtag(f'port_{i}_{side}')[0])
            return {'x':round((x+x2)/2-canvas.canvasx(0)),'y':round((y+y2)/2-canvas.canvasy(0))}
        def click(i,side):
            for event in ('<ButtonPress-1>','<ButtonRelease-1>'):canvas.event_generate(event,**pos(i,side))
        def drag(i,j):
            canvas.event_generate('<ButtonPress-1>',**pos(i,'out'))
            canvas.event_generate('<B1-Motion>',**pos(j,'in'))
            canvas.event_generate('<ButtonRelease-1>',**pos(j,'in'))
        apply=next(c for c in descendants(w) if isinstance(c,ttk.Button) and c['text']=='应用连线')
        drag(0,2)
        apply.invoke()
        self.assertTrue(w.winfo_exists())
        self.assertEqual(channel.bench(),original)
        click(2,'out');click(1,'in')
        drag(1,3)
        apply.invoke();root.update()
        self.assertFalse(w.winfo_exists())
        rewired=channel.bench()
        self.assertEqual([s.name for s in rewired.stages],['PCB','TxPkg','RxPkg'])
        self.assertIn('R1 drv n1 25',rewired.netlist())
        self.assertIn('.param r1=25 c1=2p',channel_deck(rewired))
        y=channel.run().signals[-1].values
        before=original.simulate().signals[-1].values
        self.assertGreater(max(abs(a-b) for a,b in zip(y,before)),.01)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'ordered.wvchannel'
            rewired.save(path)
            self.assertEqual(Bench.load(path),rewired)
