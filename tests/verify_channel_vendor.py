"""Opt-in comparison using installed HSPICE and SPUTIL, local or via an authorized SSH host."""
import argparse
from pathlib import Path
import sys
from threading import Event

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Waveform Studio.app/Contents/Resources'))
from channel_jobs import Runset,execute
from formula_rf import Network
from touchstone_import import read_network


def main():
    args=argparse.ArgumentParser()
    args.add_argument('--host',help='authorized SSH host with hspice and sputil on PATH; default uses the local environment')
    host=args.parse_args().host
    folder=ROOT/'tests/fixtures'
    for mode,source,expected in (('SPICE','channel_sparam.sp','channel_sparam.s2p'),
                                  ('SPUTIL','channel_renorm.spu','channel_75.s2p')):
        rs=Runset(mode=mode,source=(folder/source).read_text(),base=str(folder),corners='nominal',
                  backend='ssh' if host else 'vendor',host=host or '',count=17)
        events=[]
        execute(rs,Event(),events.append)
        errors=[e[-1] for e in events if e[0] in ('failed','error')]
        if errors:raise SystemExit('; '.join(errors))
        got=next(e[2] for e in events if e[0]=='result')
        oracle=Network(read_network(folder/expected)[0][1])
        if got.frequency!=list(oracle.x) or got.refs!=oracle.refs:
            raise SystemExit(f'{mode}: frequency grid or port impedances differ')
        err=max(abs(a-b) for row,matrix in zip(got.scattering,oracle.matrices('S')) for a,b in zip(row,matrix[0]+matrix[1]))
        print(f'{mode}: {len(got.frequency)} frequencies, maximum complex error {err:.8g}')
        if err>1e-6:raise SystemExit(1)


if __name__=='__main__':main()
