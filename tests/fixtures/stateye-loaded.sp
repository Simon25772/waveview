* Matched single-ended link with a small RC load
.option post=2 post_version=2001
p1 tx 0 port=1
rline tx rx 35
cload rx 0 0.4p
p2 rx 0 port=2
.stateye t=0.8n trf=50p incident_port=1 probe_port=2 v_high=1.6 v_low=0
.probe stateye eye(2) ber(2) bathtubv(2,0.5) bathtubt(2,0.5n)
.end
