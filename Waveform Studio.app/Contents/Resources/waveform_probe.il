; Load this file in the CIW of your own Virtuoso schematic editor.
; wvsProbeHighlight("request.wvp") selects matching figures in the current cell.
; wvsProbeExport("selected.wvp") writes the one net selected in the current cell.
procedure(wvsProbeReadLine(port)
  let((line)
    unless(gets(line port) error("Incomplete Waveform Studio probe file.\n"))
    car(parseString(line "\n\r"))
  )
)
procedure(wvsProbeHighlight(path)
  let((port header lib cell netName cv net count line)
    port=infile(path)
    unless(port error("Cannot read the requested probe file.\n"))
    unwindProtect(
      progn(header=wvsProbeReadLine(port) lib=wvsProbeReadLine(port)
            cell=wvsProbeReadLine(port) netName=wvsProbeReadLine(port))
      close(port))
    unless(header=="Waveform Studio Virtuoso probe 1" && lib && cell && netName
      error("Invalid Waveform Studio probe file.\n"))
    cv=geGetEditCellView()
    unless(cv && cv~>libName==lib && cv~>cellName==cell && cv~>cellViewType=="schematic"
      error("Open the matching schematic cell before probing.\n"))
    net=dbFindNetByName(cv netName)
    unless(net && net~>figs error("No visible net figures match %s.\n" netName))
    geDeselectAllFig()
    count=0
    foreach(fig net~>figs
      when(geSelectFig(fig) count=count+1))
    printf("Waveform Studio selected %d figure(s) on %s/%s/%s.\n" count lib cell netName)
    count
  )
)
procedure(wvsProbeExport(path)
  let((cv nets net port)
    cv=geGetEditCellView()
    unless(cv && cv~>cellViewType=="schematic" error("No current schematic.\n"))
    foreach(fig geGetSelSet()
      net=fig~>net
      when(net && !member(net nets) nets=cons(net nets)))
    unless(length(nets)==1 error("Select one net's wire figure(s).\n"))
    port=outfile(path)
    unless(port error("Cannot create probe file.\n"))
    unwindProtect(
      fprintf(port "Waveform Studio Virtuoso probe 1\n%s\n%s\n%s\n"
              cv~>libName cv~>cellName car(nets)~>name)
      close(port))
    car(nets)~>name
  )
)
