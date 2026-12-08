package require Tk 8.6-
if {[info exists ::env(WAVEVIEW_TK_APPNAME)]} {tk appname $::env(WAVEVIEW_TK_APPNAME)} else {tk appname WaveformStudioRust}
set frameCount 0
set target .pane.chart
wm title . {Waveform Studio Rust}
wm geometry . 1080x700
fconfigure stdin -blocking 0 -encoding utf-8 -translation lf
fconfigure stdout -blocking 0 -buffering line -encoding utf-8 -translation lf
set requests {}
set requestBusy 0
proc request {args} {
    lappend ::requests $args
    sendrequests
}
proc sendrequests {} {
    if {$::requestBusy || ![llength $::requests]} return
    # Consecutive gestures share one paint. An export, open, or other action forms
    # a boundary so it always sees the preceding viewport and cursor state.
    set batch {}
    set count 0
    foreach args $::requests {
        set gesture [expr {[lindex $args 0] in {zoom pan box range draw pick pickrf}}]
        if {!$gesture && $count} break
        set fields {}
        foreach arg $args {lappend fields [binary encode hex [encoding convertto utf-8 $arg]]}
        lappend batch [join $fields "\t"]
        incr count
        if {!$gesture || $count >= 256} break
    }
    set ::requests [lrange $::requests $count end]
    set ::requestBusy 1
    puts [join $batch ";"]
}
proc requestdone {} {
    set ::requestBusy 0
    if {[llength $::requests]} {after 0 sendrequests}
}
proc receive {} {
    set deadline [expr {[clock microseconds]+8000}]
    while {[gets stdin cmd] >= 0} {
        if {[catch {uplevel #0 $cmd} err]} {set ::status $err}
        if {[clock microseconds]>=$deadline} break
    }
    if {[eof stdin]} {destroy .}
}
proc getfile {} {
    set paths [tk_getOpenFile -multiple 1 -title {打开波形或会话}]
    foreach path $paths {set ::status "正在打开 $path"; request browse_file $path}
}
proc savefile {kind ext} {
    set path [tk_getSaveFile -defaultextension $ext]
    if {$path ne {}} {
        if {$kind eq "pwl"} {
            set sel [.pane.left.names curselection]
            if {[llength $sel]} {set id [chartSignal [lindex $::ids [lindex $sel 0]]]} elseif {[llength $::shown]} {set id [lindex $::shown 0]} else {set ::status 请选择模拟信号;return}
            request pwl $path $id
        } else {request $kind $path}
    }
}
proc chartSignal {i} {
    if {![llength $::groupSignalMap]} {return $i}
    return [lindex $::groupSignalMap $i]
}
proc setnames {names labels selected} {
    set ::names $names
    set ::sourceNames $names
    set ::groupSignalMap {}
    set ::signalLabels [expr {[llength $labels] ? $labels : $names}]
    set ::shown $selected
}
proc populate {} {
    set box .pane.left.names
    set selected {}
    foreach i [browserSignalIds] {dict set selected $i 1}
    set shown {}
    foreach i $::shown {dict set shown $i 1}
    set entries {}
    set restore {}
    set ::ids {}
    set n [llength $::browserMembers]
    set query [string tolower $::filter]
    for {set pos 0} {$pos<$n} {incr pos} {
        set i [lindex $::browserMembers $pos]
        set name [lindex $::sourceNames $i]
        if {$query ne {} && [string first $query [string tolower $name]]<0 && ![string match -nocase $query $name]} continue
        if {[dict exists $selected $i]} {lappend restore [llength $::ids]}
        lappend ::ids $i
        lappend entries "[expr {[dict exists $shown [chartSignal $i]] ? {✓  } : {    }}][lindex $::signalLabels $i]"
    }
    set top [lindex [$box yview] 0]
    $box delete 0 end
    if {[llength $entries]} {$box insert end {*}$entries}
    foreach pos $restore {$box selection set $pos}
    $box yview moveto $top
}
proc refreshselected {index} {
    if {[llength $::groupSignalMap]} {populate;return}
    set pos [lsearch -exact $::ids $index]
    if {$pos < 0} {return}
    set box .pane.left.names
    set selected [$box curselection]
    set prefix [expr {$index in $::shown ? "✓  " : "    "}]
    set name [lindex $::signalLabels $index]
    set top [lindex [$box yview] 0]
    $box delete $pos
    $box insert $pos "$prefix$name"
    if {$pos in $selected} {$box selection set $pos}
    $box yview moveto $top
}
proc analyze {op} {
    set chosen [.pane.left.names curselection]
    if {[llength $chosen]} {set index [chartSignal [lindex $::ids [lindex $chosen 0]]]} elseif {[llength $::shown]} {set index [lindex $::shown 0]} else {set ::status 请选择一个信号; return}
    if {$op eq "pwl"} {request pwledit open $index;return}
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
proc pwleditor {name} {
    catch {destroy .pwl};toplevel .pwl;wm title .pwl {PWL 激励编辑器}
    set ::pwlname $name;set ::pwlx 0;set ::pwly 0;set ::pwlmsg {}
    ttk::entry .pwl.name -textvariable pwlname;pack .pwl.name -fill x
    canvas .pwl.plot -width 520 -height 180 -background #152027 -highlightthickness 0
    pack .pwl.plot
    bind .pwl.plot <ButtonPress-1> {set ::pwlpress [list %x %y];request pwledit nearest [expr {(%x-10)/500.}] [expr {(170-%y)/160.}]}
    bind .pwl.plot <ButtonRelease-1> {if {abs(%x-[lindex $::pwlpress 0])+abs(%y-[lindex $::pwlpress 1])>4} {request pwledit drag [expr {(%x-10)/500.}] [expr {(170-%y)/160.}]}}
    ttk::treeview .pwl.table -columns {i x y} -show headings -height 8
    foreach {id title} {i 序号 x 横轴 y 幅值} {.pwl.table heading $id -text $title}
    pack .pwl.table -fill x
    bind .pwl.table <ButtonRelease-1> {set row [.pwl.table identify row %y];if {$row ne {}} {request pwledit pick $row}}
    ttk::frame .pwl.edit;pack .pwl.edit
    foreach {id txt var} {x 横轴 pwlx y 幅值 pwly} {
        ttk::label .pwl.edit.label$id -text $txt;ttk::entry .pwl.edit.$id -textvariable $var -width 13
        pack .pwl.edit.label$id .pwl.edit.$id -side left
    }
    foreach {id txt} {insert 插入 change 修改 delete 删除 undo 撤销} {
        ttk::button .pwl.edit.$id -text $txt -command [list apply {{cmd} {request pwledit $cmd $::pwlx $::pwly}} $id]
        pack .pwl.edit.$id -side left
    }
    ttk::frame .pwl.files;pack .pwl.files
    ttk::button .pwl.files.prev -text 上一页;ttk::button .pwl.files.next -text 下一页
    ttk::button .pwl.files.apply -text {添加编辑后的轨道} -command {request pwledit apply $::pwlname}
    ttk::button .pwl.files.write -text {导出 PWL…} -command {set f [tk_getSaveFile -defaultextension .pwl];if {$f ne {}} {request pwledit write $::pwlname $f}}
    pack .pwl.files.prev .pwl.files.next .pwl.files.apply .pwl.files.write -side left
    ttk::label .pwl.message -textvariable pwlmsg;pack .pwl.message -fill x
}
proc pwlrefresh {start stop total rows coords selected} {
    if {![winfo exists .pwl]} {return}
    .pwl.table delete [.pwl.table children {}]
    foreach r $rows {.pwl.table insert {} end -id [lindex $r 0] -values $r}
    if {[llength $selected]} {
        lassign $selected i ::pwlx ::pwly
        if {[.pwl.table exists $i]} {.pwl.table selection set $i;.pwl.table see $i}
    }
    .pwl.plot delete all
    if {[llength $coords]>=4} {.pwl.plot create line $coords -fill #69dfb7}
    if {[llength $coords]<=300} {foreach {x y} $coords {.pwl.plot create oval [expr {$x-2}] [expr {$y-2}] [expr {$x+2}] [expr {$y+2}] -fill #69dfb7}}
    .pwl.files.prev configure -state [expr {$start>0 ? "normal" : "disabled"}] -command [list request pwledit page [expr {max(0,$start-100)}]]
    .pwl.files.next configure -state [expr {$stop<$total ? "normal" : "disabled"}] -command [list request pwledit page $stop]
    set ::pwlmsg "$total 个采样点"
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
proc stateyeimage {name ports mode threshold xlo xhi ylo yhi unit stats png} {
    set ::statEyePort $name; set ::statEyeMode $mode; set ::statEyeThreshold $threshold
    if {![winfo exists .stateye]} {
        toplevel .stateye; wm title .stateye {统计眼概率图}
        ttk::frame .stateye.opt; pack .stateye.opt -anchor w -padx 8 -pady 7
        ttk::combobox .stateye.opt.port -textvariable ::statEyePort -state readonly -width 12
        ttk::combobox .stateye.opt.mode -textvariable ::statEyeMode -values {Density BER} -state readonly -width 8
        ttk::label .stateye.opt.label -text {概率门限}
        ttk::entry .stateye.opt.threshold -textvariable ::statEyeThreshold -width 10
        ttk::button .stateye.opt.update -text {更新} -command {request stateye $::statEyePort $::statEyeMode $::statEyeThreshold}
        pack .stateye.opt.port .stateye.opt.mode .stateye.opt.label .stateye.opt.threshold .stateye.opt.update -side left -padx 4
        foreach widget {.stateye.opt.port .stateye.opt.mode} {bind $widget <<ComboboxSelected>> {.stateye.opt.update invoke}}
        bind .stateye.opt.threshold <Return> {.stateye.opt.update invoke}
        canvas .stateye.plot -width 720 -height 376 -background #101b24 -highlightthickness 0
        pack .stateye.plot
        ttk::label .stateye.stats -textvariable ::statEyeInfo
        pack .stateye.stats -anchor w -padx 8 -pady 5
    }
    .stateye.opt.port configure -values $ports
    set ::statEyeInfo $stats
    catch {image delete wvsStatEye}
    image create photo wvsStatEye -data [binary decode hex $png] -format png
    set c .stateye.plot; $c delete all
    $c create image 61 12 -anchor nw -image wvsStatEye -tags density
    $c create rectangle 61 12 701 332 -outline #8ba3ac
    for {set i 0} {$i<=4} {incr i} {
        set f [expr {$i/4.0}]
        $c create text [expr {61+640*$f}] 345 -fill white -text [format %.3g [expr {$xlo+$f*($xhi-$xlo)}]]
        $c create text 55 [expr {332-320*$f}] -anchor e -fill white -text [format %.3g [expr {$ylo+$f*($yhi-$ylo)}]]
    }
    $c create text 365 366 -fill white -text "时间 ($unit)"
    $c create text 10 161 -angle 90 -fill white -text {电压 (V)}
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
    if {$i ne {}} {
        set id [chartSignal [lindex $::ids [lindex $i 0]]]
        if {$id >= 0} {request toggle $id} else {browserPlotSelection}
    }
}
proc dimensions {} {request draw [winfo width .pane.chart] [winfo height .pane.chart]}
proc redrawsoon {} {
    if {[info exists ::redrawtimer]} {after cancel $::redrawtimer}
    set ::redrawtimer [after 25 dimensions]
}
proc pick {x which} {request pick $x $which}
proc stepcursor {direction} {
    set row [lindex [.pane.left.names curselection] 0]
    set signal -1
    if {$row ne {}} {set signal [chartSignal [lindex $::ids $row]]}
    request stepcursor $direction $::active $signal
}
proc panstart {x} {set ::dragx $x}
proc panend {x} {if {[info exists ::dragx]} {request pan [expr {$::dragx-$x}]; unset ::dragx}}
proc beginframe {title} {
    set ::object 0
    set window [winfo toplevel $::target]
    if {![info exists ::plottitle($window)] || $title ne $::plottitle($window)} {wm title $window "$title — Waveform Studio Rust";set ::plottitle($window) $title}
}
proc drawitem {kind geometry options} {
    set i "$::target,[incr ::object]"; set canvas $::target
    if {[info exists ::item($i)] && $::itemKind($i) ne $kind} {$canvas delete $::item($i);unset ::item($i)}
    if {![info exists ::item($i)]} {
        set ::item($i) [$canvas create $kind {*}$geometry {*}$options -tags wave]
        set ::itemKind($i) $kind;set ::opts($i) $options;set ::geometry($i) $geometry
    } else {
        if {$geometry ne $::geometry($i)} {$canvas coords $::item($i) {*}$geometry;set ::geometry($i) $geometry}
        if {$options ne $::opts($i)} {$canvas itemconfigure $::item($i) {*}$options;set ::opts($i) $options}
    }
}
proc endframe {} {
    for {set n [expr {$::object+1}]} {[info exists ::item($::target,$n)]} {incr n} {
        set i "$::target,$n";$::target delete $::item($i);unset ::item($i) ::opts($i) ::geometry($i) ::itemKind($i)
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
    foreach array {item opts geometry itemKind} {array unset ::$array ".comparison.chart,*"}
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
    if {[llength $selected]} {request move [chartSignal [lindex $::ids [lindex $selected 0]]] $dir}
}
proc network {} {fileevent stdin readable receive; request ready}
set status {}
set filter {}
set names {}
set sourceNames {}
set groupSignalMap {}
set shown {}
set active A
set overlay 0
setrf Waveform Reflection 50 auto {}
menu .menu
. configure -menu .menu
menu .menu.file -tearoff 0
.menu add cascade -label 文件 -menu .menu.file
.menu.file add command -label {打开波形或会话…} -accelerator Ctrl+O -command getfile
.menu.file add command -label {在 Tcl 控制台打开源文件…} -command {request console}
.menu.file add command -label {保存自包含工作区…} -accelerator Ctrl+S -command {savefile workspace .wvs}
.menu.file add command -label {保存视图会话…} -command {savefile save .wvr}
.menu.file add command -label {导出所选信号 CSV…} -command {savefile csv .csv}
.menu.file add command -label {导出所选信号 MATLAB v4…} -command {savefile mat .mat}
.menu.file add command -label {导出波形图 SVG…} -command {savefile svg .svg}
menu .menu.file.waveforms -tearoff 0
.menu.file add cascade -label {导出仿真信号} -menu .menu.file.waveforms
foreach {label kind} {VCD vcd {SPICE RAW} raw {所选波形 PWL} pwl} {
    .menu.file.waveforms add command -label $label -command [list savefile $kind ".$kind"]
}
menu .menu.file.formats -tearoff 0
.menu.file add cascade -label {导出位图或打印文件} -menu .menu.file.formats
foreach {label ext} {PNG .png JPEG .jpg BMP .bmp PDF .pdf PostScript .ps} {
    .menu.file.formats add command -label $label -command [list savefile svg $ext]
}
.menu.file add separator
.menu.file add command -label 退出 -command {destroy .}
menu .menu.view -tearoff 0
.menu add cascade -label 波形 -menu .menu.view
.menu.view add command -label {Polar 极坐标…} -command {rfsetup Polar}
.menu.view add command -label {Smith 圆图…} -command {rfsetup Smith}
.menu.view add command -label {返回波形坐标} -command {request rf Waveform}
.menu.view add separator
.menu.view add command -label {重置缩放} -accelerator X -command {request fit}
.menu.view add command -label {适配所有面板} -accelerator Ctrl+T -command dimensions
.menu.view add command -label {撤销缩放} -accelerator Ctrl+U -command {request back}
.menu.view add command -label {重做缩放} -accelerator R -command {request forward}
.menu.view add command -label {向左平移} -accelerator Left -command {request panstep left}
.menu.view add command -label {向右平移} -accelerator Right -command {request panstep right}
.menu.view add separator
.menu.view add command -label {游标移到前一样点} -accelerator B -command {stepcursor prev}
.menu.view add command -label {游标移到后一样点} -accelerator F -command {stepcursor next}
.menu.view add command -label {清除游标} -command {request clear}
.menu.view add command -label {向上移动信号} -command {movechoice up}
.menu.view add command -label {向下移动信号} -command {movechoice down}
.menu.view add checkbutton -label {对数横轴} -variable logx -command {request log $logx}
menu .menu.view.radix -tearoff 0
.menu.view add cascade -label {总线进制} -menu .menu.view.radix
foreach {value name} {Binary 二进制 Octal 八进制 Hex 十六进制 Unsigned 无符号十进制 Signed 有符号十进制} {
    .menu.view.radix add radiobutton -label $name -value $value -variable radix -command [list request radix $value]
}
.menu.view add command -label {对比另一个数据页…} -command choosecompare
.menu.view add command -label {结束对比} -command {request compare off}
menu .menu.analysis -tearoff 0
.menu add cascade -label 工具 -menu .menu.analysis
.menu.analysis add command -label {统计眼概率图…} -command {request stateye}
foreach {name op} {PWL激励编辑器 pwl 波形计算器 eq 采样表 samples 区间测量 measure 幅度频谱（FFT） fft 直方图 hist 眼图 eye 微分 deriv 积分 integ} {
    .menu.analysis add command -label $name -command [list analyze $op]
}
menu .menu.config -tearoff 0
.menu add cascade -label 配置 -menu .menu.config
.menu.config add checkbutton -label {显示波形浏览器} -accelerator Ctrl+H -variable ::browserVisible -command browserShow
.menu.config add checkbutton -label {游标吸附到采样点} -variable snap -command {request snap $snap}
bind . <Control-h> {if {[winfo class %W] ni {Entry TEntry Text TCombobox}} {set ::browserVisible [expr {!$::browserVisible}]; browserShow; break}}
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
pack .bar.open .bar.fit .bar.back .bar.a .bar.b .bar.overlay -side left -padx 3
ttk::panedwindow .pane -orient horizontal
pack .pane -fill both -expand 1
ttk::frame .pane.left
ttk::label .pane.left.fileLabel -text {文件与层级}
pack .pane.left.fileLabel -anchor w
ttk::frame .pane.left.treeFrame
ttk::treeview .pane.left.tree -show tree -selectmode browse -height 7
.pane.left.tree column #0 -width 225 -minwidth 100
ttk::scrollbar .pane.left.treeScroll -command {.pane.left.tree yview}
.pane.left.tree configure -yscrollcommand {.pane.left.treeScroll set}
pack .pane.left.treeScroll -in .pane.left.treeFrame -side right -fill y
pack .pane.left.tree -in .pane.left.treeFrame -expand 1 -fill both
pack .pane.left.treeFrame -fill x
bind .pane.left.tree <<TreeviewOpen>> browserOpenBranch
bind .pane.left.tree <<TreeviewSelect>> browserSelected
bind .pane.left.tree <ButtonPress-3> {browserFileMenu %W %x %y %X %Y; break}
ttk::label .pane.left.signalLabel -text {信号列表}
pack .pane.left.signalLabel -anchor w
ttk::entry .pane.left.filter -textvariable filter
pack .pane.left.filter -fill x
trace add variable filter write {apply {{args} {populate}}}
listbox .pane.left.names -selectmode extended -width 25 -activestyle dotbox -exportselection 0 -yscrollcommand {.pane.left.sb set}
ttk::scrollbar .pane.left.sb -command {.pane.left.names yview}
pack .pane.left.sb -side right -fill y
pack .pane.left.names -fill both -expand 1
bind .pane.left.names <Double-Button-1> {browserPlotSelection; break}
bind .pane.left.names <Return> {browserPlotSelection; break}
foreach widget {.pane.left.names .pane.left.tree} {
    bind $widget <ButtonPress-1> {browserPress %W %x %y}
    bind $widget <ButtonRelease-1> {browserRelease %X %Y}
}
bind .pane.left.names <space> toggle
canvas .pane.chart -bg #101e27 -highlightthickness 0
.pane add .pane.left -weight 0
.pane add .pane.chart -weight 1
ttk::label .status -textvariable status -anchor w -padding 4
pack .status -side bottom -fill x
bind .pane.chart <Configure> redrawsoon
set horizontalBox 0
proc armHorizontalBox {on} {
    set ::horizontalBox $on
    .pane.chart configure -cursor [expr {$on ? "crosshair" : ""}]
}
proc dragbegin {x mode} {
    focus .pane.chart
    set ::dragx $x
    set ::dragmode [expr {$::horizontalBox ? "box" : $mode}]
}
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
# Plain waveform keys yield modified chords to the application menu bindings.
bind .pane.chart <KeyPress-h> {if {!(%s & 0x4c)} {armHorizontalBox 1; break}}
bind .pane.chart <KeyRelease-h> {if {$::horizontalBox} {armHorizontalBox 0; break}}
bind .pane.chart <FocusOut> {armHorizontalBox 0}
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
foreach {key command} {
    <Key-r> {request forward} <Key-x> {request fit}
    <Left> {request panstep left} <Right> {request panstep right}
    <Key-f> {stepcursor next} <F9> {stepcursor next} <Key-b> {stepcursor prev}
} {bind .pane.chart $key "if {!(%s & 0x4c)} {$command; break}"}
bind .pane.chart <Control-u> {request back; break}
bind .pane.chart <Control-t> {dimensions; break}
focus .pane.chart
wm protocol . WM_DELETE_WINDOW {destroy .}
after idle network
