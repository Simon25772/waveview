proc fields {s} {return [join [regexp -all -inline {\S+} $s] /]}
foreach opt {grid_brightness signame_align gui_font} {
    puts "CHECK initial [fields [sx_get_preference $opt]]"
}
sx_set_preference grid_brightness=low
sx_set_preference signame_align=right
sx_save_preference saved-preferences.rc
sx_set_preference grid_brightness=normal
sx_load_preference saved-preferences.rc
puts "CHECK restored [fields [sx_get_preference grid_brightness]]"
puts "CHECK alignment [fields [sx_get_preference signame_align]]"
foreach key {CTRL-U KEY-R KEY-F9} {puts "CHECK binding [fields [sx_get_keybinding $key]]"}
sx_set_keybinding KEY-T DOWN:menuUndoZoom
puts "CHECK assigned [fields [sx_get_keybinding KEY-T]]"
exit
