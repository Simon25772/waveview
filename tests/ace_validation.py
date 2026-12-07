"""Record successful public ACE invocations from the regression suite and its child scripts."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parent
HOOK=r'''
import atexit, json, os, sys
from importlib.machinery import PathFinder
from pathlib import Path

# Homebrew's original sitecustomize adds _tkinter and other optional runtime extensions.
previous=PathFinder.find_spec('sitecustomize',[p for p in sys.path if Path(p).resolve()!=Path(__file__).parent.resolve()])
if previous and previous.origin:
    exec(compile(Path(previous.origin).read_bytes(),previous.origin,'exec'),
         {'__name__':'sitecustomize','__file__':previous.origin})

def evidence():
    frame=sys._getframe(1)
    while frame:
        path=Path(frame.f_code.co_filename)
        if path.name.startswith('test_') and frame.f_code.co_name.startswith('test_'):
            return path.name+'::'+frame.f_code.co_name
        frame=frame.f_back
    return next((Path(p).name for p in sys.argv if p.endswith(('.tcl','.pl'))),'CLI')

class RecordACE:
    def find_spec(self,fullname,path,target=None):
        if fullname!='batch_tcl':return None
        spec=PathFinder.find_spec(fullname,path)
        if spec is None:return None
        original=spec.loader.exec_module
        def install(module):
            original(module)
            register=module.Interpreter.register
            successes={}
            def traced(self,name,fn):
                def invoked(*args):
                    result=fn(*args)
                    if name not in successes:successes[name]=evidence()
                    return result
                return register(self,name,invoked)
            module.Interpreter.register=traced
            def save():
                Path(os.environ['WVS_AUDIT_LOGS'],str(os.getpid())+'.json').write_text(json.dumps(successes))
            atexit.register(save)
        spec.loader.exec_module=install
        return spec
sys.meta_path.insert(0,RecordACE())
'''


def run(destination):
    official=(ROOT/'reference/ace_commands.txt').read_text().split()
    with tempfile.TemporaryDirectory(prefix='waveform-ace-audit-') as tmp:
        path=Path(tmp)
        (path/'sitecustomize.py').write_text(HOOK)
        env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','WAVEFORM_STUDIO_PREFS':str(path/'prefs.json'),
             'WVS_AUDIT_LOGS':tmp,'PYTHONPATH':os.pathsep.join([tmp,os.getenv('PYTHONPATH','')]).rstrip(os.pathsep)}
        result=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests','-q'],cwd=ROOT.parent,env=env)
        if result.returncode:return result.returncode
        evidence={}
        for f in sorted(path.glob('*.json')):
            if not f.stem.isdecimal():continue
            for name,source in json.loads(f.read_text()).items():
                evidence.setdefault(name,set()).add(source)
    verified=set(evidence)&set(official)
    print(f'ACE commands exercised successfully through Tcl or Perl: {len(verified)}/{len(official)}')
    if destination:
        with Path(destination).open('w',encoding='utf-8',newline='') as stream:
            writer=csv.writer(stream,delimiter='\t',lineterminator='\n')
            writer.writerow(('command','observed','test_or_script'))
            for name in official:writer.writerow((name,int(name in verified),';'.join(sorted(evidence.get(name,())))))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',metavar='FILE')
    raise SystemExit(run(parser.parse_args().output))
