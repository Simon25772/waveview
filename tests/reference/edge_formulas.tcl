set f [sx_open_sim_file_read timing.raw];sx_equation_precision 14
proc record {expr} {
    set h [sx_equation $expr]
    set flat {}
    foreach pair [sx_wave_to_list $h -out xy] {lappend flat {*}$pair}
    puts "W\t$expr\t[join $flat ,]"
}
foreach e {{setup_times(v(d),v(c),4n,.5,rise,rise)} {hold_times(v(d),v(c),4n,.5,rise,rise)}
    {setup_times2(v(d),v(c),4n,.5,.5,both,rise)} {hold_times2(v(d),v(c),4n,.5,.5,both,rise)}
    {setup_times2(v(d),v(c),4n,.5,.5,both,both)} {hold_times2(v(d),v(c),4n,.5,.5,both,both)}
    {setup_times2(v(d),v(c),0,.5,.5,rise,rise)} {setup_times2(v(d),v(c),1n,.5,.5,rise,rise)}
    {setup_times2(v(d),v(c),1n,.5,.5,both,rise)} {hold_times2(v(d),v(c),1n,.5,.5,both,rise)}
    {setup_times2(v(d),v(c),4n,.5,.5,both,rise,2n,19n)} {hold_times2(v(d),v(c),4n,.5,.5,both,rise,2n,19n)}
    {setup_times(v(d),v(c),4n,.8,both,rise)} {setup_times2(v(d),v(c),4n,.8,.5,both,rise)}
    {delayvst(v(d),v(c),.5,.5)} {delayvst(v(d),v(c),.5,.5,0,rise,rise)}
    {delayvst(v(d),v(c),.5,.5,0,rise,same)} {delayvst(v(d),v(c),.5,.5,0,rise,opposite)}
    {delayvst(v(d),v(c),.5,.5,0,rise,rise,0,24n,0,24n,positive)}
    {delayvst(v(d),v(c),.5,.5,0,rise,rise,0,24n,0,24n,negative)}
    {slewratevst(v(d),.1,.9)} {slewratevst(v(d),.9,.1)} {slewratevst(v(d),.1,.9,0,0,24n,fall)}} {record $e}
foreach j {trigger width period cycle} {
    foreach e [list "jvst_refsig(v(d),$j,v(c),.5,.5,rise,rise,.5,.5)" "jvst_ideal(v(d),$j,1n,4n,2n,.5,.5,rise,rise)" "jvst_freq(v(d),$j,250meg,.5,.5,rise,rise)" "jvst_llse(v(d),$j,.5,.5,rise,rise)"] {record $e}
}
foreach e {{jvst_llse(v(c),trigger,.5,.5,rise,rise)} {jvst_llse(v(c),trigger,.5,.5,fall,fall)}
    {jvst_freq(v(d),trigger,250meg,.5,.5,fall,fall)}
    {jvst_ideal(v(d),trigger,1n,4n,2n,.5,.5,both,same)} {jvst_refsig(v(d),width,v(c),.5,.5,fall,fall,.5,.5)}
    {jvst_freq(v(d),nperiod,250meg,.5,.5,rise,rise,2)} {jvst_freq(v(d),ncycle,250meg,.5,.5,rise,rise,2)}
    {jvst_freq(v(d),trigger,250meg,.5,.5,rise,rise,1,1,1n,0)}
    {jvst_refsig(v(d),trigger,v(c),.5,.5,rise,rise,.5,.5,1,0,1n,1)}
    {jvst_refsig(v(d),trigger,v(c),.5,.5,both,same,.5,.5)}
    {jvst_refsig(v(d),trigger,v(c),.5,.5,rise,fall,.5,.5)}
    {jvst_freq(v(d),nperiod,250meg,.5,.5,rise,rise,3)}
    {jvst_llse(v(c),trigger,.5,.5,both,same)} {jvst_llse(v(d),trigger,.5,.5,fall,fall)}
    {jvst_refsig(v(d),trigger,v(c),.5,.5,rise,rise,.5,.5,1,1,2n,0)}} {record $e}
exit
