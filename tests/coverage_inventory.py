"""Compare locally registered interfaces with S-2021.09 discovery results."""
from pathlib import Path
import sys
import tkinter as tk

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'Waveform Studio.app/Contents/Resources'))
from batch_tcl import Interpreter
from formula_math import _MATH,_STATS
from waveview import Viewer


def command_names(interpreter):
    return set(interpreter.tk.splitlist(interpreter.tk.call("info","commands","sx_*")))


VENDOR_WRITERS={'sx_write_open','sx_write_add_signal','sx_write_close','sx_export_fsdb'}


def emit(label,available,original):
    n=len(available & original)
    print(f"{label}: {n}/{len(original)} ({100*n/len(original):.1f}%)")
    if '--missing' in sys.argv:print("  missing:",", ".join(sorted(original-available)))


def main():
    official=set((ROOT/'reference/ace_commands.txt').read_text().split())
    eq=set((ROOT/'reference/calculator_functions.txt').read_text().split())
    batch=command_names(Interpreter())
    emit("ACE names in batch",batch,official)
    root=tk.Tk()
    try:
        root.withdraw()
        combined=command_names(Interpreter(Viewer(root)))|batch
        emit("ACE names across GUI and batch",combined,official)
        emit("ACE names without a commercial WaveView/Verdi writer",combined-VENDOR_WRITERS,official)
        graphical={n for n in official if n.startswith("sx_gmeas_")}
        emit("Graphical measurement commands",combined,graphical)
    finally:
        root.destroy()
    functions=set(_MATH)|_STATS|{
        "where","clip","integral","derivative","average","root","cross","xval","flip",
        "xscale","xshift","yvalue","sample"}
    from formula_dsp import DSP_FUNCTIONS
    from formula_rf import RF_FUNCTIONS
    from formula_curves import CURVE_FUNCTIONS
    from formula_sweeps import SWEEP_FUNCTIONS
    from formula_regression import REGRESSION_FUNCTIONS
    from formula_eye import EYE_FUNCTIONS
    functions.update(EYE_FUNCTIONS)
    functions.update(REGRESSION_FUNCTIONS)
    functions.update(SWEEP_FUNCTIONS)
    functions.update(CURVE_FUNCTIONS)
    from rf_circles import CIRCLE_OPS
    functions.update(CIRCLE_OPS)
    functions.update(RF_FUNCTIONS)
    functions.update(DSP_FUNCTIONS)
    from formula_spectral import SPECTRAL_NAMES
    functions.update(SPECTRAL_NAMES)
    emit("Calculator function names",functions,eq)
    print("These counts check callable names. Options, values and desktop gestures require separate acceptance cases.")


if __name__=="__main__":
    main()
