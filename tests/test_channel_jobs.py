"""HSPICE .LIN and native sputil oracles, corners, cancellation and a real Tk workflow."""
import cmath
import math
import os
from pathlib import Path
import sys
import tempfile
from threading import Event,Thread
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/'tests/fixtures'
sys.path.insert(0,str(ROOT/'Waveform Studio.app/Contents/Resources'))
from channel_jobs import JobsWindow,Runset,SPUtility,channel_deck,corner_table,execute,load_project,save_project
from channel_sim import Bench,ChannelWindow
from formula_rf import Network
from sparam_solver import Deck,frequencies,import_deck
from touchstone_import import read_network
from waveview import Viewer


class TwoPortTests(unittest.TestCase):
    def test_native_hspice_rlc_line_and_hierarchical_corner(self):
        deck=Deck(import_deck(FIX/'channel_sparam.sp'))
        freq=frequencies(1e6,1e10,17,'log')
        for corner,out in (({},'channel_sparam.s2p'),({'rs':18,'cpad':2.2e-12,'lser':2.5e-9},'channel_slow.s2p')):
            circuit=deck.compile(corner)
            golden=Network(read_network(FIX/out)[0][1])
            self.assertEqual(len(golden.x),17)
            for f,printed,mat in zip(freq,golden.x,golden.matrices('S')):
                self.assertTrue(math.isclose(f,printed,rel_tol=3e-6))
                ours=circuit.at(f)
                for z,ref in zip(ours,mat[0]+mat[1]):
                    self.assertLess(abs(z-ref),1.2e-6)
        with self.assertRaisesRegex(ValueError,'未定义'):deck.compile({'unknown':1})

    def test_ideal_line_and_nonreciprocal_controlled_sources(self):
        p="* ports\nP1 a 0 PORT=1 Z0=40\nP2 b 0 PORT=2 Z0=40\n"
        c=Deck(p+'T1 a 0 b 0 Z0=40 TD=1n\n.end').compile({})
        for f in (5e6,250e6,500e6,1e9):
            a,b,c21,d=c.at(f)
            self.assertAlmostEqual(abs(a)+abs(d),0.,places=12)
            self.assertAlmostEqual(abs(c21-cmath.exp(-1j*math.tau*f*1e-9)),0.,places=12)
            self.assertAlmostEqual(abs(c21-b),0.,places=12)
        for element,transfer in [('Ggain b 0 a 0 -.025',1),('Eamp b 0 a 0 3',3)]:
            one=Deck(p+'Rin a 0 40\n'+element+'\n.end').compile({})
            s=one.at(1e6)
            self.assertLess(abs(s[0])+abs(s[1]),1e-12)
            self.assertAlmostEqual(s[2].real,transfer)
        for invalid in (p+'D1 a b model\n.end',p+'M1 b a 0 0 model\n.end',
                        p+'.if mode\nR1 a b 8\n.endif\n.end'):
            with self.assertRaises(ValueError):Deck(invalid).compile({})

    def test_native_sputil_and_unequal_reference_file_exchange(self):
        calc=SPUtility((FIX/'channel_renorm.spu').read_text(),FIX)
        result=calc.evaluate({},Event(),lambda *args:None)
        self.assertEqual(result.filename,'channel_75.s2p')
        reference=Network(read_network(FIX/'channel_75.s2p')[0][1])
        for f,got,want in zip(result.frequency,result.scattering,reference.matrices('S')):
            for a,b in zip(got,want[0]+want[1]):self.assertLess(abs(a-b),9e-7)
        bench=Bench()
        spec=Deck(channel_deck(bench)).compile({})
        result.refs=spec.refs
        result.scattering=[spec.at(f) for f in result.frequency]
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'unequal.s2p'
            result.write(dest)
            reread=Network(read_network(dest)[0][1])
            self.assertEqual(reread.refs,spec.refs)
            for a,b in zip(reread.matrices('S'),result.scattering):
                self.assertTrue(all(abs(x-y)<1e-14 for x,y in zip(a[0]+a[1],b)))

    def test_project_replay_error_isolation_and_no_partial_cancel_results(self):
        native=Runset(name='Normalize',mode='SPUTIL',source=(FIX/'channel_renorm.spu').read_text(),
                      base=str(FIX),corners='A\nB zref_out=87')
        sweep=Runset(corners='nominal\nbad no_such_value=1\nfast rlead=7')
        with tempfile.TemporaryDirectory() as temp:
            file=Path(temp)/'suite.wvrun'
            save_project(file,{v.name:v for v in (native,sweep)},native.name)
            sets,active=load_project(file)
            self.assertEqual(active,native.name)
            self.assertEqual(Path(sets[active].base),FIX)
            events=[]
            execute(sets[active],Event(),events.append)
            self.assertEqual([e[2].refs for e in events if e[0]=='result'],[(75,75),(87,87)])
            events=[]
            execute(sweep,Event(),events.append)
            self.assertEqual([e[1] for e in events if e[0]=='error'],['bad'])
            self.assertEqual([e[1] for e in events if e[0]=='result'],['nominal','fast'])
            events=[];cancel=Event()
            def on_event(e):
                events.append(e)
                if e[0]=='progress':cancel.set()
            execute(sweep,cancel,on_event)
            self.assertEqual(events[-1],('finished',True))
            self.assertFalse(any(e[0]=='result' for e in events))
        with self.assertRaises(ValueError):corner_table('a r=1\na r=2')

    def test_cartesian_csa_corners_are_numerical_networks(self):
        net=Deck(channel_deck(Bench()))
        grid=corner_table('sweep package r1=1,9 c1=0,1p,2p')
        self.assertEqual(len(grid),6)
        points=[net.compile(v).at(1e9)[2] for v in grid.values()]
        self.assertEqual(len(set(points)),6)
        with self.assertRaisesRegex(ValueError,'256'):corner_table('sweep x a='+','.join(map(str,range(257))))

    def test_cancel_reaps_own_external_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            marker=folder/'pid'
            tool=folder/'hspice'
            tool.write_text('#!/bin/sh\necho $$ > "$WVS_JOB_TEST_PID"\nexec /bin/sleep 25\n')
            tool.chmod(0o755)
            record=Runset(backend='vendor',count=8,corners='one')
            events=[];cancel=Event()
            with patch.dict(os.environ,{'PATH':tmp+os.pathsep+os.environ.get('PATH',''),'WVS_JOB_TEST_PID':str(marker)}):
                t=Thread(target=execute,args=(record,cancel,events.append));t.start()
                try:
                    end=time.monotonic()+5
                    while not marker.exists() and time.monotonic()<end:time.sleep(.02)
                    self.assertTrue(marker.is_file(),events)
                    pid=int(marker.read_text())
                    cancel.set();t.join(6)
                    self.assertFalse(t.is_alive())
                    self.assertEqual(events[-1],('finished',True))
                    with self.assertRaises(ProcessLookupError):os.kill(pid,0)
                finally:
                    cancel.set();t.join(5)


class JobsGui(unittest.TestCase):
    def test_csa_entry_background_jobs_inspection_and_touchstone_export(self):
        try:root=tk.Tk()
        except tk.TclError as exc:self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        v=Viewer(root);panel=ChannelWindow(v)
        jobs=panel.network_jobs()
        self.assertIsInstance(jobs,JobsWindow)
        with patch('tkinter.simpledialog.askstring',return_value='package r1=1,9 c1=0,2p'):
            jobs.sweep()
        self.assertEqual(len(corner_table(jobs.corners.get('1.0','end-1c'))),5)
        with patch('tkinter.filedialog.askopenfilename',return_value=str(FIX/'channel_sparam.sp')):
            jobs.import_source()
        self.assertEqual(int(jobs.count.get()),17)
        jobs.corners.delete('1.0','end');jobs.corners.insert('1.0','nominal\nslow rs=18 cpad=2.2p lser=2.5n')
        jobs.run_btn.invoke()
        until=time.monotonic()+8
        while jobs.thread is not None and time.monotonic()<until:
            root.update();time.sleep(.01)
        self.assertIsNone(jobs.thread)
        finished=jobs.table.get_children()
        self.assertEqual([jobs.table.set(k,'status') for k in finished],['完成','完成'])
        jobs.table.selection_set(finished[1]);jobs.plot()
        self.assertEqual(v.data.sweep_parameters['rs'],18.)
        self.assertEqual(Network(v.data).refs,(50.,50.))
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'result.s2p'
            with patch('tkinter.filedialog.asksaveasfilename',return_value=str(dest)):jobs.export()
            self.assertEqual(Network(read_network(dest)[0][1]).x,v.data.signals[0].time)
        jobs.close()


if __name__=='__main__':unittest.main()
