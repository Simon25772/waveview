set f [sx_open_sim_file_read curves.raw]
sx_equation_precision 12
proc row {exp} {
  if {[catch {sx_equation $exp} out] || $out eq ""} {puts "BAD $exp <$out>"; return}
  if {![string is double -strict $out]} {
    set fields {}
    foreach pair [sx_wave_to_list $out -out xy] {lappend fields [format "%.7g/%.7g" {*}$pair]}
    set out [join $fields ,]
  }
  puts "CHECK $exp $out"
}
foreach exp {
{median(v(t),1)} {median(v(t),2)} {smooth(v(t),1n)} {smooth(v(t),.5n)} {smooth(v(r),2n)}
{pwc(v(t))} {repeat(v(t),2n,1)} {repeat(v(t),6n,1)}
{peak(v(t))} {peak(v(t),0,6n,0,0,1)} {peak(v(t),0,6n,2n,1)}
{x_at_y(v(t),3)} {correlation(v(t))} {correlation(v(r))}
{tangent(v(t))} {tangent(v(t),1n)} {tangent(v(t),1n,5,1e9)}
{pavg(v(t),0,6n,2n)} {pavg(v(t),0,6n,2n,2)} {prms(v(t),0,6n,2n,2)}
{pstddev(v(t),0,6n,2n,2)} {pavg(v(t),1n,5n,1.5n,2)} {pavg(v(t),0,6n)}
{join(clip(v(t),0,2n),clip(v(r),1n,5n))} {concat(1,3,v(t))}
{func(v(t),v(r))} {slope(v(t),.8n)} {slope(v(t),1n)} {slope(v(t),4.4n)}
} {row $exp}
exit
