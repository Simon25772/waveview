"""Connectivity equivalence, hierarchy ambiguity and opt-in probe exchange."""
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from unittest.mock import patch
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from netlist_probe import NetExplorer, read_bridge, read_netlist, write_bridge
from waveview import Dataset, Signal, Viewer


class NetlistTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        (self.folder/"devices.spi").write_text(
            ".subckt INV a b g\nM1 b a internal g nmos l=1u\n"
            "R1 internal g 2k\nC1 internal vdd! 1p\n.ends\n")
        self.netlist=self.folder/"test.cir"
        self.netlist.write_text("* netlist example\n.include \"devices.spi\"\n"
                                "XU1 in y 0 INV\nXU2 y z\n+ 0 INV params: gain=1\n"
                                "Rload z 0 1k\n.end\n")
        self.graph=read_netlist(self.netlist)

    def test_hierarchy_ports_devices_and_wave_aliases(self):
        graph=self.graph
        y=graph.match("v(y)")
        self.assertEqual(graph.match("/U1/b"),y)
        self.assertEqual(graph.match("TOP.xU2.a"),y)
        self.assertEqual(graph.match("V(XU1.internal) · Re"),{("XU1","internal")})
        self.assertNotEqual(graph.match("v(XU1.internal)"),graph.match("v(XU2.internal)"))
        self.assertEqual(graph.match("v(internal)"),set())
        self.assertEqual(graph.match("I(Rload)"),set())
        self.assertEqual(graph.match("v(vdd!)"),{("vdd!",)})
        pins={(p,ref,pin) for p,ref,pin,_ in graph.links[next(iter(y))]}
        self.assertTrue({((),"XU1","b"),((),"XU2","a"),(("XU1",),"M1","D"),(("XU2",),"M1","G")}<=pins)

    def test_no_recursive_include_and_no_implicit_leaf_match(self):
        p=self.folder/"bad.sp"
        p.write_text('.include "bad.sp"\n')
        with self.assertRaisesRegex(ValueError,"递归"):
            read_netlist(p)
        self.netlist.write_text("XU1 1 A\nUunused 1 0\n.subckt A p\nR1 p 0 1k\n.ends A\n")
        self.assertEqual(len(read_netlist(self.netlist).scopes),2)

    def test_selection_exchange_and_ui_routes(self):
        try:
            root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        viewer=Viewer(root)
        traces=[Signal("V(XU1.internal)",[0,1],[0,1]),Signal("v(y)",[0,1],[1,0])]
        viewer.load(Dataset(traces,0,1,"s"),"test")
        view=NetExplorer(viewer,self.graph,"test.cir")
        root.update()
        view.wave.current(0);view.from_wave();root.update()
        self.assertEqual(view.path,("XU1",))
        self.assertEqual(view.current_local,"internal")
        self.assertEqual(len(view.devices.get_children()),3)
        path=self.folder/"selected.wvp"
        view.library.insert(0,"Example")
        with patch("tkinter.filedialog.asksaveasfilename",return_value=path):
            view.for_virtuoso()
        self.assertEqual(read_bridge(path),["Example","INV","internal"])
        viewer.select_none()
        write_bridge(path,"Example","INV","b")
        with patch("tkinter.filedialog.askopenfilename",return_value=path):
            view.from_virtuoso()
        self.assertEqual(viewer.selected_indices(),[1])
        view.select_path(())
        write_bridge(path,"Example","INV","internal")
        with patch("tkinter.filedialog.askopenfilename",return_value=path):
            view.from_virtuoso()
        self.assertIn("多个实例",view.message.get())

    def test_explicit_waveform_binding_routes_in_both_directions(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        viewer = Viewer(root)
        payload = Signal("capture.channel11", [0, 1], [0, 1])
        viewer.load(Dataset([payload], 0, 1), "capture")
        view = NetExplorer(viewer, self.graph, "test.cir")
        view.select_path(("XU2",), "internal")
        view.bind_wave()
        view.select_path(())
        view.from_wave()
        self.assertEqual((view.path, view.current_local), (("XU2",), "internal"))
        viewer.select_none()
        view.to_wave()
        self.assertEqual(viewer.selected_indices(), [0])
        view.bind_wave(clear=True)
        viewer.select_none()
        view.to_wave()
        self.assertEqual(viewer.selected_indices(), [])


if __name__=="__main__":
    unittest.main()
