"""Original DC/parameter-table measurements and interactive eye and window workflows."""
from contextlib import chdir
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

REF=Path(__file__).resolve().parent/'reference'
APP=REF.parents[1]/'Waveform Studio.app/Contents/Resources'
sys.path.insert(0,str(APP))
from batch_tcl import Interpreter
from waveview import Viewer


class DesktopWorkflowTests(unittest.TestCase):
    def test_histogram_report_graph_selection_and_pdf(self):
        from print_plots import canvases, compose
        import shutil
        root=tk.Tk()
        self.addCleanup(root.destroy)
        viewer=Viewer(root)
        e=Interpreter(viewer)
        call=e.tk.call
        f=call('sx_open_wdf',str(REF/'curves.raw'))
        w=call('sx_first_wave',f)
        self.assertEqual(Path(call('sx_get_filename',w)),REF/'curves.raw')
        view=call('sx_new_wv')
        p=call('sx_new_panel','histogram','1:1')
        line=call('sx_append_line',p,w)
        call('sx_set_panel_parm',p,'hist_bin=4')
        self.assertIn(line,call('sx_get_plot_lines',w))
        call('sx_expand_hierarchy',w)
        self.assertTrue(viewer.list.curselection())
        analog=call('sx_new_wv')
        panel=call('sx_new_panel','linear','1:1')
        call('sx_append_line',panel,w)
        ref=call('sx_append_spec_line',panel,'limit','2')
        self.assertEqual(e.charts.lines[ref].signal.values,[2,2])
        e.charts.select(analog,'1:1')
        call('sx_add_cursor_pair',panel,'1n','3n')
        self.assertAlmostEqual(float(call('sx_cursor_value'))*1e9,3)
        e.charts.update(analog)
        canvas=e.charts.views[analog].canvas
        left,top,right,bottom=e.charts.hits[analog][panel][0]
        canvas.event_generate('<ButtonPress-1>',x=int(left+12),y=int(top+15))
        self.assertEqual(call('sx_get_sel_panel',analog),panel)
        call('sx_display_message','Report ready')
        self.assertEqual(viewer.status.cget('text'),'Report ready')
        call('sx_show_maximized')
        call('sx_show_minimized')
        call('sx_show_normal')
        call('sx_raise_app')
        root.update()
        self.assertTrue(root.winfo_viewable())
        with tempfile.TemporaryDirectory() as temp:
            summary=Path(temp)/'statistics.txt'
            call('sx_export_hist_meas',str(summary),p)
            self.assertEqual(summary.read_text().split('# v(t)\n')[1].splitlines(),
                             ['μ=3','σ=2.65','RANGE=7','BIN-Width=1.75'])
            graphs=[item for item in canvases(viewer) if item[1] is None or item[2] in (view,analog)]
            self.assertEqual(len(graphs),3)
            pdf=Path(temp)/'graphs.pdf'
            compose(pdf,graphs,landscape=True,per_page=2)
            self.assertIn(b'/Count 2',pdf.read_bytes())
            if renderer:=shutil.which('pdftoppm'):
                subprocess.run([renderer,'-scale-to','180',str(pdf),str(Path(temp)/'page')],check=True)
                for raster in sorted(Path(temp).glob('*.ppm')):
                    data=raster.read_bytes().split(b'255\n',1)[1]
                    self.assertGreater(len(set(data)),25)

    def test_bus_rules_macros_measure_cards_and_net_connections(self):
        from simulation_formats import read_measure
        e=Interpreter()
        call=e.tk.call
        e.tk.call('sx_import_design','-design','st','-spice',str(REF/'stimuli.sp'))
        self.assertIn('Rsrc',str(call('sx_show_connections','in')))
        fixtures=REF.parent/'fixtures'
        f=call('sx_open_wdf',str(fixtures/'measure_delay.tr0'))
        with tempfile.TemporaryDirectory() as tmp:
            temp=Path(tmp)
            output=temp/'local.mt0'
            call('sx_hspice_measure',f,str(fixtures/'measure_delay.sp'),str(output),10,'mt0')
            actual=read_measure(output)[0][1].signals
            expected=[s for s in read_measure(fixtures/'measure_delay.mt0')[0][1].signals if s.name!='temper']
            self.assertEqual([s.name for s in actual],[s.name for s in expected])
            for a,b in zip(actual,expected):
                self.assertAlmostEqual(a.values[0],b.values[0],delta=max(1e-20,abs(b.values[0])*1e-8))
            lib=temp/'macros.eq'
            lib.write_text('gain(x) = 2*x+1\n')
            call('sx_load_macro',str(lib))
            self.assertEqual(float(call('sx_equation','gain(3)')),7)
            rule=temp/'compare.rule'
            rule.write_text(f'rule rc begin\nmaster "{REF}/ramp.raw"\nuse_sim_steps\nend\n'
                            f'check begin\ntarget "{REF}/ramp.raw"\nsignal *\nrule rc\nend\n')
            out=temp/'compare.csv'
            call('sx_check_waveform',str(rule),str(out))
            self.assertIn('v(out),PASS,4,0',out.read_text())
        root=tk.Tk()
        self.addCleanup(root.destroy)
        e=Interpreter(Viewer(root))
        call=e.tk.call
        f=call('sx_open_wdf',str(REF/'bus.vcd'))
        wave=call('sx_first_wave',f)
        bus=call('sx_create_bus','ab',(wave,call('sx_next_wave',wave)))
        self.assertEqual(call('sx_number_of_bits',bus),2)
        view=call('sx_new_wv')
        p=call('sx_new_panel','logic','1:1')
        call('sx_append_line',p,bus)
        call('sx_expand_bus',p)
        e.charts.update(view)
        self.assertEqual([e.charts.lines[l].signal.name for l in e.charts.panels[p].lines],['ab','ab[1]','ab[0]'])

    def test_custom_file_type_used_on_reopen(self):
        from desktop_settings import Preferences
        root=tk.Tk()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp,patch.dict('os.environ',WAVEFORM_STUDIO_PREFS=str(Path(tmp)/'preset.json')):
            v=Viewer(root)
            d=v.preferences.edit_file_filters()
            frame=d.winfo_children()[0]
            editor=next(w for w in frame.winfo_children() if isinstance(w,tk.Text))
            editor.insert('1.0','RC = *.tr0 *.ac0')
            next(w for w in frame.winfo_children() if w.winfo_class()=='TButton').invoke()
            v.preferences=Preferences(v)
            with patch('waveview.filedialog.askopenfilenames',return_value=(str(REF/'ramp.raw'),)) as chooser:
                v.open()
            self.assertEqual(chooser.call_args.kwargs['filetypes'][0],('RC',('*.tr0','*.ac0')))
            self.assertEqual(v.data.signals[0].name,'v(in)')
            root.update()

    def test_native_transfer_and_parameter_table(self):
        r=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_no_gui',str(REF/'transfer.tcl')],
                         cwd=REF,capture_output=True,text=True,timeout=35)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(r.stdout.splitlines(),(REF/'transfer.expected').read_text().splitlines())

    def test_tcl_signal_parameters_and_text_equation(self):
        e=Interpreter()
        with tempfile.TemporaryDirectory() as td,chdir(td):
            Path('xy.txt').write_text('x spare volts\n0 1 3\n1 2 8\n')
            w=e.full_expression("text2wave('xy.txt',1,3,1,1,'x','potential','s','V')")
            self.assertEqual(e.signal(w).values,[3,8])
            self.assertEqual(e.signal(w).y_unit,'V')
        k=e.tk.call('sx_add_wave','top.x','analog',1)
        e.tk.call('sx_add_param',k,'load','100 200 300')
        self.assertEqual(e.tk.call('sx_get_wave_fullname',k),'USER.top.x')
        self.assertEqual(e.tk.eval(f'sx_get_sweep_parameters {k}'),'load')
        self.assertEqual(e.tk.eval(f'sx_get_sweep_conditions {k}'),'100')
        e.tk.call('sx_append_real',k,1,3)
        self.assertEqual(e.to_list(k), (3.,))

    def test_formula_eye_object_roundtrip(self):
        e=Interpreter()
        e.sources.open(str(REF/'eye.raw'))
        eye=e.full_expression("E=create_eye(v(d),0,'user',2n,1n,phase=-.5n)")
        self.assertIn(eye,e.eyes.objects)
        self.assertAlmostEqual(float(e.full_expression("measure_eyesize(E,.5,0,0,'CenterX')")),1.115e-9,delta=1e-16)
        self.assertAlmostEqual(float(e.full_expression(f"measure_aperture({eye},.5,0,0,'Jitter_RMS')")),1.48678e-11,delta=1e-16)
        self.assertEqual(e.full_expression('eye_mask(E,.3,.2,.1,center=1)'),'1')
        self.assertEqual(e.full_expression('eye_mask(E,.99,.99,.1,center=1)'),'0')
        self.assertGreater(float(e.full_expression("measure_eyeopen(E,'rectangle',1,.5,'width')")),7.7e-10)

    def test_desktop_plot_mask_export_and_session(self):
        from tcl_desktop import complete
        root=tk.Tk()
        try:
            v=Viewer(root)
            e=Interpreter(v)
            f=e.sources.open(str(REF/'eye.raw'))
            w=e.files[f].waves[0]
            view=e.charts.new()
            p=e.charts.panel(view,'eyediag','1:1')
            eye=e.eyes.create(w,'ui=2n','trigger=1n','phase=-.5n')
            e.eyes.display(eye,p)
            e.tk.call('sx_config_eye',eye,p,'NULL','-centermask','-showmask','-maskw','.3','-maskh','.2','-maskx','.1')
            e.charts.update(view)
            root.update()
            canvas=e.charts.views[view].canvas
            self.assertTrue(canvas.find_withtag('eye_mask'))
            marker=e.charts.cursor(p,'1.1n')
            self.assertAlmostEqual(float(e.tk.call('sx_get_eye_cursor_height',marker)),1)
            self.assertAlmostEqual(float(e.tk.call('sx_get_eye_cursor_width',marker)),7.7e-10,delta=1e-18)
            e.tk.call('sx_resize_window', '930','650')
            root.update()
            self.assertEqual(root.winfo_width(),930)
            e.tk.call('sx_set_wv_testbench',view,'divider')
            e.tk.call('sx_set_wv_userinfo',view,'run seven')
            with tempfile.TemporaryDirectory() as td:
                out=Path(td)/'view.jpg'
                e.tk.call('sx_dump_wv',view,str(out),'-maxheight',140,'-noheader')
                self.assertEqual(out.read_bytes()[:3],b'\xff\xd8\xff')
                from print_plots import jpeg_info
                self.assertEqual(jpeg_info(out.read_bytes())[1],140)
                session=Path(td)/'view.sx'
                e.charts.save_session(str(session))
                self.assertIn('eye_period=',session.read_text())
                e.charts.load_session(str(session))
                saved=next(k for k,r in e.charts.views.items() if r.metadata.get('testbench')=='divider')
                self.assertEqual(e.tk.call('sx_set_wv_userinfo',saved),'run seven')
            editor=tk.Text(root)
            editor.insert('1.0','my_completion_t')
            e.tk.call('sx_register_cmd','my_completion_test')
            complete(editor,e)
            self.assertEqual(editor.get('1.0','end-1c'),'my_completion_test ')
        finally:root.destroy()

    def test_stimuli_and_measure_export_against_waveview(self):
        from file_input import load_plots
        from analysis_tools import sample
        e=Interpreter()
        e.tk.call('sx_import_design','-design','bench','-spice',str(REF/'stimuli.sp'))
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'stim.pwl'
            e.tk.call('sx_convert_stimuli',str(target),'5n')
            datasets=[load_plots(p)[0][1] for p in (target,REF/'stimuli.pwl')]
            by_name=[{s.name:s for s in d.signals} for d in datasets]
            self.assertEqual(set(by_name[0]),{'Vclk','Vdata','Idc'})
            for name in by_name[0]:
                for i in range(101):
                    self.assertAlmostEqual(sample(by_name[0][name],i*5e-11),sample(by_name[1][name],i*5e-11),places=10)
            e.tk.call('sx_extract_PWL_source',str(target))
            self.assertEqual(load_plots(target)[0][1].signals[0].values,[0,0,1,.5])
            e.tk.call('sx_extract_meas',str(target))
            self.assertIn('*.PROBE V(in)',target.read_text())
            self.assertIn('.measure tran avg_in avg v(in)',target.read_text().lower())

    def test_polynomial_and_logarithmic_fits_and_perl(self):
        from waveview import Dataset,Signal
        from equation_builder import evaluate
        import math
        xs=[1,2,3,5,8]
        for mode,deg,ys in [('Polynomial fitting',2,[2*x*x-3*x+4 for x in xs]),
                            ('Exponential fitting',1,[2*math.exp(.3*x) for x in xs]),
                            ('Logarithmical fitting',1,[3+.4*math.log(x) for x in xs])]:
            d=Dataset([Signal('data',xs,ys)],1,8,'V')
            calculated=evaluate(f"bestfit(data,'{mode}',{deg})",d)
            for a,b in zip(calculated.values,ys):self.assertAlmostEqual(a,b)
        r=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_perl_no_gui',str(REF/'perl_ace.pl')],
                         cwd=REF,capture_output=True,text=True,timeout=20)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(r.stdout.splitlines(),['sources v(in) v(out)','peak 3','sample 1.5','points 0,1,2,3'])

    def test_ace_scripts_source_export_and_scan(self):
        from file_input import load_plots
        e=Interpreter()
        call=e.tk.call
        f=call('sx_open_wdf',str(REF/'ramp.raw'))
        a=call('sx_first_wave',f)
        b=call('sx_next_wave',a)
        self.assertEqual(call('sx_current_sim_file'),f)
        self.assertEqual(call('sx_get_wdf',a),f)
        self.assertIn(a,call('sx_find_wave_in_all_files','v(in)'))
        self.assertEqual(set(call('sx_signal','v(*)')),{a,b})
        self.assertTrue(call('sx_get_x_unit',a))
        self.assertAlmostEqual(float(call('sx_get_waveform_prop_between',a,'avg',0,2e-9)),1.)
        scan=call('sx_scan_data_points',a,'POINT')
        call('sx_scan_first',scan)
        self.assertEqual(float(call('sx_x_value',scan)),0)
        self.assertEqual(float(call('sx_y_value',scan)),0)
        call('sx_goto_x',scan,'1.5e-9')
        call('sx_jump_to_x',scan,'first')
        self.assertTrue(call('sx_wf_derivative',a))
        e.tk.eval('proc amplify {x y i tr} {return [expr {2*$y+$i}]}')
        w=call('sx_transport_wave',a,'amplify','-name','g')
        self.assertEqual(call('sx_get_wave_fullname',w),'USER.g')
        self.assertEqual(tuple(map(float,call('sx_wave_to_list',w))),(0,3,6,9))
        diff=call('sx_compare_waveform',a,b,'tol=0.01')
        self.assertGreater(len(call('sx_wave_to_list',diff)),0)
        with tempfile.TemporaryDirectory() as td:
            td=Path(td)
            proc=td/'script.tcl'
            proc.write_text('set private_var 31\n')
            self.assertEqual(str(call('sx_source_tcl_file',str(proc))),'31')
            call('sx_export_offset','0')
            call('sx_export_delimiter','/')
            call('sx_export_pwl_level','3.3','0')
            call('sx_export_pwl_slew','1e-11','1e-11')
            call('sx_export_vcd',str(td/'values.vcd'),a)
            call('sx_export_mfile',str(td/'values.m'),a)
            call('sx_export_out',str(td/'values.out'),a)
            self.assertTrue((td/'values.m').stat().st_size)
            self.assertTrue((td/'values.out').stat().st_size)
            self.assertEqual(len(load_plots(td/'values.vcd')[0][1].signals),1)
            settings=td/'keys'
            call('sx_save_keybinding',str(settings))
            call('sx_load_keybinding',str(settings))
        self.assertTrue(call('sx_version'))
        self.assertRegex(call('sx_cputime'),r'CPU Time : [0-9.e+-]+s')
        self.assertRegex(call('sx_mem'),r'Memory usage: [0-9.]+MB')
        call('sx_reload')
        call('sx_close_wdf',f)
        call('sx_close_all_wdf')
