namespace eval ::waveformstudio::design {
    proc show {command code result op} {
        if {$code != 0 || ![winfo exists .]} return
        set parasitic [expr {[lindex $command 0] eq "sx_show_parasitic"}]
        set w .designprobe
        if {![winfo exists $w]} {
            toplevel $w
            ttk::label $w.net
            ttk::treeview $w.table -show headings -yscrollcommand [list $w.scroll set]
            ttk::scrollbar $w.scroll -orient vertical -command [list $w.table yview]
            grid $w.net -row 0 -column 0 -columnspan 2 -sticky w -padx 8 -pady 6
            grid $w.table -row 1 -column 0 -sticky nsew
            grid $w.scroll -row 1 -column 1 -sticky ns
            grid rowconfigure $w 1 -weight 1
            grid columnconfigure $w 0 -weight 1
        }
        wm title $w [expr {$parasitic ? "寄生参数" : "设计连接"}]
        $w.net configure -text [format {网络  %s} [lindex $command 1]]
        set cols [expr {$parasitic ? {器件 类型 对端网络 数值 位置} : {器件 引脚 位置}}]
        $w.table configure -columns $cols
        foreach col $cols {
            $w.table heading $col -text $col
            $w.table column $col -width [expr {$col eq "器件" ? 190 : ($col eq "位置" ? 155 : 100)}] -stretch 1
        }
        $w.table delete [$w.table children {}]
        foreach row $result {$w.table insert {} end -values $row}
        wm deiconify $w
        raise $w
    }
}
foreach op {sx_show_connections sx_show_parasitic} {
    trace add execution $op leave ::waveformstudio::design::show
}

namespace eval ::waveformstudio::report {
    variable rows
    variable marker
    proc populate {w} {
        variable rows
        set needle [string tolower [string trim [$w.find get]]]
        $w.table delete [$w.table children {}]
        set i 0
        set visible 0
        foreach row $rows($w) {
            if {$needle eq "" || [string first $needle [string tolower [join $row { }]]] >= 0} {
                $w.table insert {} end -id $i -values $row
                incr visible
            }
            incr i
        }
        $w.status configure -text [format {%d / %d 条诊断} $visible $i]
    }
    proc jump {w} {
        variable rows
        variable marker
        set index [lindex [$w.table selection] 0]
        if {$index eq ""} return
        lassign [lindex $rows($w) $index] n category signal ref unit t
        if {$unit ne "s" || $t eq ""} return
        set p [sx_current_panel]
        if {$p eq "NULL" || [set line [sx_first_line $p]] eq "NULL"} return
        if {[sx_get_x_unit [sx_get_wave $line]] ne "s"} return
        lassign [sx_get_x_full_range $p] low high
        if {$t<$low || $t>$high} {$w.status configure -text {诊断时间超出当前波形范围。}; return}
        if {![info exists marker($p)] || [catch {sx_set_cursor_value $marker($p) $t}]} {
            set marker($p) [sx_add_cursor $p $t]
        }
        lassign [sx_get_x_range $p] low high
        if {$t<$low || $t>$high} {
            set half [expr {($high-$low)/2.0}]
            sx_set_x_range $p [expr {$t-$half}] [expr {$t+$half}]
        }
        ::waveformstudio::refresh
    }
    proc show {command code handle op} {
        if {$code != 0 || ![winfo exists .]} return
        variable rows
        set w .diagnostic_$handle
        set rows($w) [wvs_error_report_rows $handle]
        toplevel $w
        wm title $w [format {仿真诊断 · %s} [file tail [lindex $command 1]]]
        ttk::label $w.label -text {筛选}
        ttk::entry $w.find
        grid $w.label -row 0 -column 0 -padx 6
        grid $w.find -row 0 -column 1 -sticky ew -pady 6 -padx 6
        ttk::treeview $w.table -show headings -columns {id category signal reference unit time ref_time detail} -yscrollcommand [list $w.scroll set]
        foreach col [$w.table cget -columns] title {编号 类型 信号 参考 单位 时间 参考时间 诊断详情} width {45 100 105 105 55 95 95 310} {
            $w.table heading $col -text $title
            $w.table column $col -width $width -stretch [expr {$col eq "detail"}]
        }
        ttk::scrollbar $w.scroll -orient vertical -command [list $w.table yview]
        ttk::label $w.status -padding 4
        grid $w.table -row 1 -column 0 -columnspan 2 -sticky nsew
        grid $w.scroll -row 1 -column 2 -sticky ns
        grid $w.status -row 2 -column 0 -columnspan 2 -sticky w
        grid columnconfigure $w 1 -weight 1
        grid rowconfigure $w 1 -weight 1
        bind $w.find <KeyRelease> [list ::waveformstudio::report::populate $w]
        bind $w.table <Double-1> [list ::waveformstudio::report::jump $w]
        bind $w <Destroy> [list ::waveformstudio::report::cleanup $w %W]
        populate $w
    }
    proc cleanup {w widget} {
        variable rows
        if {$w eq $widget} {unset -nocomplain rows($w)}
    }
    proc closed {command code result op} {
        if {$code != 0} return
        set id [lindex $command 1]
        if {[string match {wvs_report_*} $id] && [winfo exists .diagnostic_$id]} {destroy .diagnostic_$id}
    }
}
trace add execution sx_open_err_file leave ::waveformstudio::report::show
trace add execution sx_close_sim_file leave ::waveformstudio::report::closed
