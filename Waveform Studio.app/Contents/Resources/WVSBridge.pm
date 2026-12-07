package WVSBridge;
use strict;
use warnings;
use JSON::PP;
use IO::Handle;

my $json=JSON::PP->new->utf8->allow_nonref;
my $link;
my %array_ref=map {$_=>1} qw(sx_signal sx_extract_trace sx_display sx_open_sim_file_read);

sub dispatch {
    my ($cmd,@args)=@_;
    if ($cmd eq 'sx_equation' && defined($args[0])) {
        $args[0] =~ s{(?<![\w.])_([A-Za-z]\w*)}{
            no strict 'refs';
            my $value=${"CX::$1"};
            defined($value) && !ref($value) ? $value : "_$1"
        }ge;
    }
    print {$link} $json->encode([$cmd,@args]),"\n" or die "Waveform Studio connection lost";
    my $line=<$link>;
    defined($line) or die "Waveform Studio closed its command interface";
    my $answer=$json->decode($line);
    die "$answer->{error}\n" if exists($answer->{error});
    my $value=$answer->{value};
    if ($array_ref{$cmd}) {return ref($value) eq 'ARRAY' ? $value : [$value];}
    return @$value if wantarray && ref($value) eq 'ARRAY';
    return $value;
}

sub import {
    my $fd=delete $ENV{WVS_PERL_ACE_FD};
    defined($fd) && $fd =~ /^\d+$/ or die "Run this script with Waveform Studio";
    open($link,'+<&=',$fd) or die "Invalid ACE channel: $!";
    $link->autoflush(1);
    my $names=$json->decode(scalar <$link>);
    no strict 'refs';
    for my $cmd (@$names) {
        *{"CX::$cmd"}=sub {return dispatch($cmd,@_)};
    }
}
1;
