"""Public menu smoke and referential checks for the workflow-level inventory."""
import ast
import csv
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
import unittest

TEST=Path(__file__).resolve().parent
APP=TEST.parent/"Waveform Studio.app"/"Contents"
RES=APP/"Resources"
sys.path.insert(0,str(RES))
from waveview import Viewer


class WorkflowAudit(unittest.TestCase):
    def test_inventory_references(self):
        with (TEST/"workflow_inventory.tsv").open(encoding="utf-8",newline="") as src:
            rows=list(csv.DictReader(src,delimiter="\t"))
        self.assertEqual({r["chapter"] for r in rows},set("1 3 4 5 6 8 9 10".split()))
        self.assertEqual(len({r["id"] for r in rows}),len(rows))
        test_cases={}
        for path in TEST.glob("test_*.py"):
            tests=ast.parse(path.read_text())
            test_cases[path.stem.removeprefix("test_")]={m.name.removeprefix("test_") for m in ast.walk(tests)
                      if isinstance(m,ast.FunctionDef) and m.name.startswith("test_")}
        for row in rows:
            with self.subTest(row=row["id"]):
                self.assertTrue(all(row.values()))
                self.assertIn(row["status"],{"C","P","M"})
                for token in row["evidence"].replace(",", ";").split(";"):
                    if token.endswith((".py",".plist",".il",".md")):
                        self.assertTrue(any((p/token).is_file() for p in (RES,APP,TEST,TEST.parent)),token)
                    else:
                        module,case=token.split(".",1)
                        self.assertIn(case,test_cases[module])

    def test_menu_routes(self):
        try:
            root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        errors=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        viewer=Viewer(root)
        viewer.open_path(TEST/"reference"/"clock.raw")
        root.update()
        menu=root.nametowidget(root.cget("menu"))
        def open_menu(group,label):
            before=set(root.winfo_children())
            sub=menu.nametowidget(menu.entrycget(group,"menu"))
            sub.invoke(label)
            root.update()
            opened=[w for w in root.winfo_children() if w not in before and isinstance(w,tk.Toplevel)]
            self.assertTrue(opened,(group,label,errors))
            return opened[-1]
        def descendants(w):
            for child in w.winfo_children():
                yield child
                yield from descendants(child)
        tests=(("视图","交互测量面板…","交互测量"),("视图","多面板布局…","多面板"),
               ("视图","游标与监测器…","监测"),("视图","数据表…","数据表"),
               ("分析","方程与宏…","方程"),("分析","HSPICE 测量指令…","MEASURE"),
               ("分析","编辑并运行检查规则…","规则"),("分析","PWL 激励编辑器…","PWL"),
               ("分析","通道仿真分析…","通道"),("视图","显示与操作设置…","设置"))
        for group,label,title in tests:
            with self.subTest(label=label):
                window=open_menu(group,label)
                self.assertIn(title,window.title())
                self.assertGreater(len(list(descendants(window))),2)
        analysis=open_menu("分析","自动测量与波形计算…")
        tabs={book.tab(t,"text") for book in descendants(analysis) if isinstance(book,ttk.Notebook) for t in book.tabs()}
        self.assertTrue({"ADC","时序与抖动","测量重放","FFT 频谱"}<=tabs)
        spec=open_menu("分析","眼图、直方图与 X-Y 图…")
        buttons={w.cget("text"):w for w in descendants(spec) if isinstance(w,ttk.Button)}
        self.assertIn("模板与 DDR 采样…",buttons)
        self.assertIn("Pareto / Q-Q…",buttons)
        buttons["模板与 DDR 采样…"].invoke()
        root.update()
        self.assertTrue(any(isinstance(w,tk.Toplevel) and "DDR" in w.title() for w in root.winfo_children()))
        self.assertEqual(errors,[])
