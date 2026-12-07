package require Tk 8.6-
if {[info exists ::env(WAVEVIEW_TK_APPNAME)]} {tk appname $::env(WAVEVIEW_TK_APPNAME)} else {tk appname WaveformStudioRust}
set frameCount 0
set target .pane.chart
wm title . {Waveform Studio Rust}
wm geometry . 1080x700
fconfigure stdin -blocking 0 -encoding utf-8 -translation lf
fconfigure stdout -buffering line -encoding utf-8 -translation lf
proc request {args} {
    set fields {}
    foreach arg $args {lappend fields [binary encode hex [encoding convertto utf-8 $arg]]}
    puts [join $fields "\t"]
}
proc receive {} {
    while {[gets stdin cmd] >= 0} {
        if {[catch {uplevel #0 $cmd} err]} {set ::status $err}
    }
    if {[eof stdin]} {destroy .}
}
proc getfile {} {
    set paths [tk_getOpenFile -multiple 1 -title {打开波形或会话}]
    foreach path $paths {set ::status "正在打开 $path"; request open $path}
}
proc savefile {kind ext} {
    set path [tk_getSaveFile -defaultextension $ext]
    if {$path ne {}} {request $kind $path}
}
proc setnames {names selected} {
    set ::names $names
    set ::shown $selected
    populate
}
proc populate {} {
    set ::ids {}
    .pane.left.names delete 0 end
    set i -1
    foreach name $::names {
        incr i
        if {$::filter ne {} && [string first [string tolower $::filter] [string tolower $name]]<0 && ![string match -nocase $::filter $name]} {continue}
        lappend ::ids $i
        set prefix [expr {[lsearch -exact $::shown $i] >= 0 ? "✓  " : "    "}]
        .pane.left.names insert end "$prefix$name"
    }
}
proc refreshselected {index} {
    set pos [lsearch -exact $::ids $index]
    if {$pos < 0} {return}
    set box .pane.left.names
    set selected [$box curselection]
    set prefix [expr {$index in $::shown ? "✓  " : "    "}]
    set name [lindex $::names $index]
    set top [lindex [$box yview] 0]
    $box delete $pos
    $box insert $pos "$prefix$name"
    if {$pos in $selected} {$box selection set $pos}
    $box yview moveto $top
}
proc analyze {op} {
    set chosen [.pane.left.names curselection]
    if {[llength $chosen]} {set index [lindex $::ids [lindex $chosen 0]]} elseif {[llength $::shown]} {set index [lindex $::shown 0]} else {set ::status 请选择一个信号; return}
    if {$op eq "samples"} {request samples $index 0;return}
    if {$op eq "measure"} {request measure $index;return}
    if {$op ni {eye hist eq}} {request transform $index $op; return}
    catch {destroy .parameter}
    toplevel .parameter
    wm title .parameter 分析参数
    set ::parameter [expr {$op eq "eq" ? [format {'%s'} [lindex $::names $index]] : $op eq "hist" ? "64" : "1.0"}]
    ttk::label .parameter.label -text [expr {$op eq "eq" ? "计算器表达式" : $op eq "hist" ? "直方图分箱数" : "单位间隔（与横轴同单位）"}]
    ttk::entry .parameter.entry -textvariable ::parameter
    ttk::button .parameter.apply -text 确定 -command [list apply {{index op} {request transform $index $op $::parameter; destroy .parameter}} $index $op]
    pack .parameter.label .parameter.entry .parameter.apply -padx 12 -pady 5
    focus .parameter.entry
    bind .parameter.entry <Return> {.parameter.apply invoke}
}
proc measurements {name range rows} {
    catch {destroy .measure}
    toplevel .measure
    wm title .measure "$name · 区间测量"
    ttk::label .measure.range -text $range
    ttk::treeview .measure.rows -columns {metric value unit} -show headings -height [llength $rows]
    foreach {id label width} {metric 测量 170 value 值 130 unit 单位 90} {
        .measure.rows heading $id -text $label
        .measure.rows column $id -width $width
    }
    foreach row $rows {.measure.rows insert {} end -values $row}
    pack .measure.range .measure.rows -padx 8 -pady 4 -fill both -expand 1
}
proc sampletable {index name unit start end count rows} {
    if {![winfo exists .samples]} {
        toplevel .samples;wm title .samples 采样表
        ttk::label .samples.caption
        ttk::treeview .samples.table -columns {index x value} -show headings -height 16 -yscrollcommand {.samples.scroll set}
        ttk::scrollbar .samples.scroll -orient vertical -command {.samples.table yview}
        foreach {id txt} {index 序号 x 横轴 value 数值} {.samples.table heading $id -text $txt}
        ttk::frame .samples.controls
        ttk::button .samples.controls.prev -text 上一页
        ttk::button .samples.controls.next -text 下一页
        pack .samples.controls.prev .samples.controls.next -side left
        pack .samples.caption -side top;pack .samples.controls -side bottom
        pack .samples.scroll -side right -fill y;pack .samples.table -side left -fill both -expand 1
    }
    .samples.caption configure -text "$name · $unit  ($start–$end / $count)"
    .samples.table delete [.samples.table children {}]
    foreach row $rows {.samples.table insert {} end -values $row}
    .samples.controls.prev configure -state [expr {$start>0 ? "normal" : "disabled"}] -command [list request samples $index [expr {max(0,$start-128)}]]
    .samples.controls.next configure -state [expr {$end<$count ? "normal" : "disabled"}] -command [list request samples $index $end]
}
proc setrf {mode source z radius pairs} {
    set ::rfmode $mode;set ::rfsource $source;set ::rfz $z;set ::rfradius $radius;set ::rfpairs $pairs
}
proc rfdot {x y color} {drawitem oval [list [expr {$x-2}] [expr {$y-2}] [expr {$x+2}] [expr {$y+2}]] [list -fill $color -outline $color]}
proc rfadd {} {
    set r [.rf.real current];set j [.rf.imag current]
    if {$r<0 || $j<0} {return}
    foreach {a b} $::rfeditpairs {if {$a==$r && $b==$j} {return}}
    lappend ::rfeditpairs $r $j;rfpairlist
}
proc rfpairlist {} {
    .rf.pairs delete 0 end
    foreach {a b} $::rfeditpairs {.rf.pairs insert end "[lindex $::names $a]   /   [lindex $::names $b]"}
}
proc rfremove {} {
    set i [.rf.pairs curselection]
    if {$i ne {}} {set ::rfeditpairs [lreplace $::rfeditpairs [expr {2*$i}] [expr {2*$i+1}]];rfpairlist}
}
proc rfsetup {mode} {
    if {[llength $::names]<2} {showstatus {RF 视图至少需要两个模拟分量};return}
    if {[winfo exists .rf]} {destroy .rf}
    set ::rfeditpairs $::rfpairs
    set ::rfeditinput $::rfsource;set ::rfeditz $::rfz;set ::rfeditradius $::rfradius
    set r 0;set j 1
    if {[llength $::rfeditpairs]} {lassign $::rfeditpairs r j} else {
        set idx -1
        foreach n $::names {
            incr idx
            if {[string match {* · Re} $n]} {
                set other [lsearch -exact $::names "[string range $n 0 end-2]Im"]
                if {$other>=0} {set r $idx;set j $other;break}
            }
        }
    }
    toplevel .rf;wm title .rf "$mode · 复平面设置";wm transient .rf .
    ttk::label .rf.lr -text 实部;ttk::label .rf.li -text 虚部
    ttk::combobox .rf.real -values $::names -state readonly -width 30;.rf.real current $r
    ttk::combobox .rf.imag -values $::names -state readonly -width 30;.rf.imag current $j
    grid .rf.lr .rf.real -sticky ew -padx 5 -pady 3
    grid .rf.li .rf.imag -sticky ew -padx 5 -pady 3
    ttk::button .rf.add -text 添加轨迹 -command rfadd
    ttk::button .rf.remove -text 移除所选轨迹 -command rfremove
    grid .rf.add .rf.remove -sticky ew -padx 5 -pady 3
    listbox .rf.pairs -height 4 -exportselection 0
    grid .rf.pairs -columnspan 2 -sticky ew -padx 5 -pady 3
    rfpairlist
    if {$mode eq "Smith"} {
        ttk::label .rf.lt -text 输入量
        ttk::combobox .rf.source -state readonly -values {Reflection Impedance Admittance} -textvariable ::rfeditinput
        grid .rf.lt .rf.source -sticky ew -padx 5 -pady 3
        ttk::label .rf.lz -text {Z₀ (Ω)};ttk::entry .rf.z -textvariable ::rfeditz
        grid .rf.lz .rf.z -sticky ew -padx 5 -pady 3
    }
    ttk::label .rf.lrad -text {半径 (auto 或数值)};ttk::entry .rf.rad -textvariable ::rfeditradius
    grid .rf.lrad .rf.rad -sticky ew -padx 5 -pady 3
    ttk::button .rf.ok -text 绘制 -command [list rfapply $mode];ttk::button .rf.close -text 取消 -command {destroy .rf}
    grid .rf.ok .rf.close -sticky ew -padx 5 -pady 5
}
proc rfapply {mode} {
    if {![llength $::rfeditpairs]} {rfadd}
    request rf $mode $::rfeditinput $::rfeditz $::rfeditradius {*}$::rfeditpairs
    destroy .rf
}
proc toggle {} {
    set i [.pane.left.names curselection]
    if {$i ne {}} {request toggle [lindex $::ids [lindex $i 0]]}
}
proc dimensions {} {request draw [winfo width .pane.chart] [winfo height .pane.chart]}
proc redrawsoon {} {
    if {[info exists ::redrawtimer]} {after cancel $::redrawtimer}
    set ::redrawtimer [after 25 dimensions]
}
proc pick {x which} {request pick $x $which}
proc panstart {x} {set ::dragx $x}
proc panend {x} {if {[info exists ::dragx]} {request pan [expr {$::dragx-$x}]; unset ::dragx}}
proc beginframe {title} {
    set ::object 0
    set window [winfo toplevel $::target]
    if {![info exists ::plottitle($window)] || $title ne $::plottitle($window)} {wm title $window "$title — Waveform Studio Rust";set ::plottitle($window) $title}
}
proc drawitem {kind geometry options} {
    set i "$::target,[incr ::object]"; set canvas $::target
    if {[info exists ::item($i)] && $::kind($i) ne $kind} {$canvas delete $::item($i);unset ::item($i)}
    if {![info exists ::item($i)]} {
        set ::item($i) [$canvas create $kind {*}$geometry {*}$options -tags wave]
        set ::kind($i) $kind;set ::opts($i) $options;set ::geometry($i) $geometry
    } else {
        if {$geometry ne $::geometry($i)} {$canvas coords $::item($i) {*}$geometry;set ::geometry($i) $geometry}
        if {$options ne $::opts($i)} {$canvas itemconfigure $::item($i) {*}$options;set ::opts($i) $options}
    }
}
proc endframe {} {
    for {set n [expr {$::object+1}]} {[info exists ::item($::target,$n)]} {incr n} {
        set i "$::target,$n";$::target delete $::item($i);unset ::item($i) ::opts($i) ::geometry($i) ::kind($i)
    }
}
proc label {x y txt colour {anchor w}} {drawitem text [list $x $y] [list -text $txt -fill $colour -anchor $anchor]}
proc stroke {color coords} {if {[llength $coords]>=4} {drawitem line $coords [list -fill $color]}}
proc showstatus {message} {if {$::target eq ".pane.chart"} {set ::status $message}}
proc comparecanvas {w h} {
    if {![winfo exists .comparison]} {
        toplevel .comparison
        canvas .comparison.chart -bg #101e27 -highlightthickness 0
        pack .comparison.chart -fill both -expand 1
        wm protocol .comparison WM_DELETE_WINDOW {request compare off}
    }
    .comparison.chart configure -width $w -height $h
    set ::target .comparison.chart
}
proc closecompare {} {
    if {![winfo exists .comparison]} {return}
    destroy .comparison
    foreach array {item opts geometry kind} {array unset ::$array ".comparison.chart,*"}
    unset -nocomplain ::plottitle(.comparison)
}
proc choosecompare {} {
    set options [.bar.runs cget -values]
    if {[llength $options]<2} {set ::status 请先打开两个数据页;return}
    catch {destroy .comparechoice};toplevel .comparechoice;wm title .comparechoice 波形对比
    ttk::combobox .comparechoice.pick -values $options -state readonly
    .comparechoice.pick current [expr {([.bar.runs current]+1)%[llength $options]}]
    set ::comparelink 1
    ttk::checkbutton .comparechoice.link -text 同步横轴与游标 -variable ::comparelink
    ttk::button .comparechoice.ok -text 打开对比窗口 -command {request compare [.comparechoice.pick current] $::comparelink;destroy .comparechoice}
    pack .comparechoice.pick .comparechoice.link .comparechoice.ok -padx 12 -pady 5
}
proc movechoice {dir} {
    set selected [.pane.left.names curselection]
    if {[llength $selected]} {request move [lindex $::ids [lindex $selected 0]] $dir}
}
proc setfiles {files active} {.bar.runs configure -values $files; .bar.runs current $active}
proc network {} {fileevent stdin readable receive; request ready}
set status {}
set filter {}
set names {}
set shown {}
set active A
set overlay 0
setrf Waveform Reflection 50 auto {}
menu .menu
. configure -menu .menu
menu .menu.file -tearoff 0
.menu add cascade -label 文件 -menu .menu.file
.menu.file add command -label {打开波形或会话…} -accelerator Ctrl+O -command getfile
.menu.file add command -label {保存自包含工作区…} -accelerator Ctrl+S -command {savefile workspace .wvs}
.menu.file add command -label {保存视图会话…} -command {savefile save .wvr}
.menu.file add command -label {导出所选信号 CSV…} -command {savefile csv .csv}
.menu.file add command -label {导出所选信号 MATLAB v4…} -command {savefile mat .mat}
.menu.file add command -label {导出波形图 SVG…} -command {savefile svg .svg}
.menu.file add separator
.menu.file add command -label 退出 -command {destroy .}
menu .menu.view -tearoff 0
.menu add cascade -label 视图 -menu .menu.view
.menu.view add command -label {Polar 极坐标…} -command {rfsetup Polar}
.menu.view add command -label {Smith 圆图…} -command {rfsetup Smith}
.menu.view add command -label {返回波形坐标} -command {request rf Waveform}
.menu.view add separator
.menu.view add command -label 适合窗口 -accelerator F -command {request fit}
.menu.view add command -label 后退 -accelerator BackSpace -command {request back}
.menu.view add command -label {清除游标} -command {request clear}
.menu.view add command -label {向上移动信号} -command {movechoice up}
.menu.view add command -label {向下移动信号} -command {movechoice down}
.menu.view add checkbutton -label {游标吸附到采样点} -variable snap -command {request snap $snap}
.menu.view add checkbutton -label {对数横轴} -variable logx -command {request log $logx}
menu .menu.view.radix -tearoff 0
.menu.view add cascade -label {总线进制} -menu .menu.view.radix
foreach {value name} {Binary 二进制 Octal 八进制 Hex 十六进制 Unsigned 无符号十进制 Signed 有符号十进制} {
    .menu.view.radix add radiobutton -label $name -value $value -variable radix -command [list request radix $value]
}
.menu.view add command -label {对比另一个数据页…} -command choosecompare
.menu.view add command -label {结束对比} -command {request compare off}
menu .menu.analysis -tearoff 0
.menu add cascade -label 分析 -menu .menu.analysis
foreach {name op} {波形计算器 eq 采样表 samples 区间测量 measure 幅度频谱（FFT） fft 直方图 hist 眼图 eye 微分 deriv 积分 integ} {
    .menu.analysis add command -label $name -command [list analyze $op]
}
ttk::frame .bar -padding 5
pack .bar -side top -fill x
ttk::button .bar.open -text 打开 -command getfile
ttk::combobox .bar.runs -width 26 -state readonly
bind .bar.runs <<ComboboxSelected>> {request run [.bar.runs current]}
ttk::button .bar.fit -text 全图 -command {request fit}
ttk::button .bar.back -text 撤销缩放 -command {request back}
ttk::radiobutton .bar.a -text {游标 A} -variable active -value A
ttk::radiobutton .bar.b -text B -variable active -value B
ttk::checkbutton .bar.overlay -text 叠加 -variable overlay -command {request overlay $overlay}
pack .bar.open .bar.runs .bar.fit .bar.back .bar.a .bar.b .bar.overlay -side left -padx 3
ttk::panedwindow .pane -orient horizontal
pack .pane -fill both -expand 1
ttk::frame .pane.left
ttk::entry .pane.left.filter -textvariable filter
pack .pane.left.filter -fill x
trace add variable filter write {apply {{args} {populate}}}
listbox .pane.left.names -width 25 -activestyle dotbox -exportselection 0 -yscrollcommand {.pane.left.sb set}
ttk::scrollbar .pane.left.sb -command {.pane.left.names yview}
pack .pane.left.sb -side right -fill y
pack .pane.left.names -fill both -expand 1
bind .pane.left.names <Double-Button-1> toggle
bind .pane.left.names <Return> toggle
bind .pane.left.names <space> toggle
canvas .pane.chart -bg #101e27 -highlightthickness 0
.pane add .pane.left -weight 0
.pane add .pane.chart -weight 1
ttk::label .status -textvariable status -anchor w -padding 4
pack .status -side bottom -fill x
bind .pane.chart <Configure> redrawsoon
proc dragbegin {x mode} {set ::dragx $x;set ::dragmode $mode}
proc dragmove {x} {
    if {[info exists ::dragmode] && $::dragmode eq "box"} {
        .pane.chart delete selection
        .pane.chart create rectangle $::dragx 1 $x [winfo height .pane.chart] -outline #dbbd79 -dash {4 3} -tags selection
    }
}
proc dragfinish {x y} {
    if {![info exists ::dragmode]} {return}
    set offset [expr {$::dragx-$x}]
    if {abs($offset)<4} {
        set marker [expr {$::dragmode eq "box" ? "B" : $::active}]
        if {$::rfmode eq "Waveform"} {pick $x $marker} else {request pickrf $x $y $marker}
    } elseif {$::dragmode eq "box"} {request box $::dragx $x} else {request pan $offset}
    .pane.chart delete selection
    unset ::dragx ::dragmode
}
bind .pane.chart <ButtonPress-1> {dragbegin %x pan}
bind .pane.chart <Shift-ButtonPress-1> {dragbegin %x box}
bind .pane.chart <B1-Motion> {dragmove %x}
bind .pane.chart <ButtonRelease-1> {dragfinish %x %y}
bind .pane.chart <ButtonPress-2> {panstart %x}
bind .pane.chart <ButtonRelease-2> {panend %x}
bind .pane.chart <ButtonPress-3> {panstart %x}
bind .pane.chart <ButtonRelease-3> {panend %x}
bind .pane.chart <Button-4> {request zoom %x 0.8}
bind .pane.chart <Button-5> {request zoom %x 1.25}
bind .pane.chart <MouseWheel> {if {%D > 0} {request zoom %x 0.8} else {request zoom %x 1.25}}
bind . <Control-o> getfile
bind . <Control-s> {savefile workspace .wvs}
bind .pane.chart <Double-1> {request fit}
bind . <BackSpace> {if {[focus] ne ".pane.left.filter"} {request back}}
bind . <Key-f> {if {[focus] ne ".pane.left.filter"} {request fit}}
wm protocol . WM_DELETE_WINDOW {destroy .}
after idle network
