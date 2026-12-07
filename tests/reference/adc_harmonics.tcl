set f [sx_open_sim_file_read adch.raw]
sx_equation_precision 14
foreach op {snr sndr thd sfdr enb} {
    foreach band {200000 500000} {
        set expr "${op}(v(a),0,128u,128,39062.5,$band)"
        puts "V\t$expr\t[sx_equation $expr]"
    }
}
exit
