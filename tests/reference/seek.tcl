set f [sx_open_sim_file_read curves.raw]
set s [sx_create_scan [sx_first_wave $f] POINT]
foreach x {-1n 1.25n 8n} {
 foreach step {sx_scan_next sx_scan_prev} {
  set ok [sx_goto_x $s $x]
  puts [format "CHECK seek %s %d %.7g %.7g" $x $ok [sx_fetch_x $s] [sx_fetch_real $s]]
  puts [format "CHECK move %s %d %.7g %.7g" $step [$step $s] [sx_fetch_x $s] [sx_fetch_real $s]]
 }
}
exit
