set f [sx_open_sim_file_read rf.s2p]
sx_equation_precision 14
proc record {expr} {
    set w [sx_equation $expr]
    set flat {}
    foreach pair [sx_wave_to_list $w -out xy] {lappend flat {*}$pair}
    puts "R\t$expr\t[join $flat ,]"
}
foreach op {sp zp yp hp} {
    foreach row {1 2} {foreach col {1 2} {
        foreach component {real imag} {
            record "${component}(rf('$op',$row,$col))"
        }
    }}
}
foreach expr {{real(rf('zp',1,1,50))} {imag(rf('hp',2,2,60))}
              {real(rf('zm',1))} {imag(rf('zm',2))}
              {rf('vswr',1)} {rf('vswr',2)} {rf('kf')} {rf('b1f')}
              {real(rf('mu1'))} {imag(rf('mu1'))} {real(rf('mu2'))} {imag(rf('mu2'))}
              {rf('gmsg')} {rf('gmax')} {rf('gumx')}
              {rf('ga',1)} {rf('gp',70,125)} {rf('gt',100)}} {record $expr}
exit
