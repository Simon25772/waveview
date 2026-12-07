set f [sx_open_sim_file_read dac_static.raw]
sx_equation_precision 14
foreach op {dnl inl} {
 foreach sampler {{3n} {4.1n} {1.2n,rising,npts=4} {1.1n,npts=200} {3n,npts=2} {3n,npts=3}
            {3n,rising,user,0,0,end,lsb,5} {3n,rising,auto,0,1n,fit,abs,5}
            {3n,rising,user,0,0,fit,lsb,4} {3n,method='fit',unit='lsb',npts=5}
            {v(clock)} {v(clock),rising,user,.3} {v(clock),rising,user,.3,4n}
            {v(clock),falling,user,.3} {v(clock),falling} {v(clock),falling,auto,0,0,fit,lsb,4}
            {v(clock),rising,user,.3,delay=4n,npts=3} {v(clock),rising,auto,.8}
            {'2n 4n 6n 8n 10n'} {'2e-9 3e-9 5e-9 8e-9'} {'1n 3n 6n 22n'}} {
  set expr "${op}(v(dac),$sampler)";set h [sx_equation $expr];set xy {}
  foreach pair [sx_wave_to_list $h -out xy] {lappend xy {*}$pair}
  puts "W\t$expr\t[join $xy ,]"
 }
}
exit
