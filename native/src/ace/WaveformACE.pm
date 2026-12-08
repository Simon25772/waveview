package WaveformACE;
use strict;
use warnings;
use Encode qw(encode decode);
use IPC::Open3;
use IO::Select;
use IO::Socket::INET;

my ($rpc, $child, $close_window, $ready);
my %array_ref = map { $_ => 1 } qw(sx_signal sx_extract_trace sx_display sx_open_sim_file_read);
my %list_result = map { $_ => 1 } qw(sx_wave_to_list sx_get_x_range sx_get_y_range sx_get_signal_list sx_get_wave_list);

# Length-independent fields use ASCII hex so Tcl list syntax, Unicode and newlines round trip.
sub field {
    my ($value) = @_;
    return 'l' . unpack('H*', join(' ', map {field($_)} @$value)) if ref($value) eq 'ARRAY';
    die "ACE accepts scalars and arrays\n" if ref($value);
    return 's' . unpack('H*', encode('UTF-8', defined($value) ? "$value" : ''));
}
sub unfield { return decode('UTF-8', pack('H*', substr($_[0], 1))); }
sub dispatch {
    my ($cmd, @args) = @_;
    if ($cmd eq 'sx_exit') {
        $close_window = 1;
        CORE::exit($args[0] // 0);
    }
    if ($cmd eq 'sx_equation' && defined $args[0]) {
        $args[0] =~ s{(?<![\w.])_([A-Za-z]\w*)}{
            no strict 'refs';
            my $v = ${"CX::$1"};
            defined($v) && !ref($v) ? $v : "_$1"
        }ge;
    }
    my $list = $array_ref{$cmd} || $list_result{$cmd};
    print {$rpc} join(' ', $list ? 'list' : 'scalar', $cmd, map {field($_)} @args), "\n"
        or die "ACE command pipe closed\n";
    my $line = <$rpc>;
    defined $line or die "ACE interpreter closed\n";
    chomp($line);
    my ($status, @values) = split ' ', $line;
    @values = map {unfield($_)} @values;
    die "$values[0]\n" if $status eq 'error';
    return \@values if $array_ref{$cmd};
    return wantarray ? @values : \@values if $list;
    return $values[0];
}
sub import {
    # Windows subprocesses may retain copies of anonymous-pipe handles. A local
    # connected socket supports both explicit shutdown and Tcl's GUI fileevent.
    my $listen = IO::Socket::INET->new(LocalAddr => '127.0.0.1', LocalPort => 0,
        Proto => 'tcp', Listen => 1) or die "ACE could not listen: $!\n";
    local $ENV{WVS_PERL_PORT} = $listen->sockport;
    $child = open3(my $unused, '>&STDOUT', '>&STDERR', $ENV{WVS_PERL_NATIVE},
        $ENV{WVS_PERL_MODE}, $ENV{WVS_PERL_SERVER}, '-ace_cmd_arg', $ENV{WVS_PERL_ARG});
    close $unused;
    IO::Select->new($listen)->can_read(30) or die "ACE startup timed out\n";
    $rpc = $listen->accept or die "ACE could not accept the local session: $!\n";
    close $listen;
    binmode $rpc, ':raw';
    $rpc->autoflush(1);
    IO::Select->new($rpc)->can_read(10) or die "ACE handshake timed out\n";
    my $hello = <$rpc> // '';
    chomp $hello;
    die "ACE handshake failed\n" unless $hello eq $ENV{WVS_PERL_TOKEN};
    my $commands = <$rpc>;
    defined $commands or die "ACE initialization failed\n";
    $ready = 1;
    no strict 'refs';
    for my $name (split ' ', $commands) {
        next unless $name =~ /^sx_\w+$/;
        *{"CX::$name"} = sub { dispatch($name, @_) };
    }
}
END {
    my $status = $?;
    if ($child) {
        local $SIG{PIPE} = 'IGNORE';
        if ($ready) {
            my $keep = $ENV{WVS_PERL_MODE} eq '-ace_gui' && !$close_window && !$status;
            print {$rpc} ($keep ? "detach\n" : "close\n");
            shutdown $rpc, 2;
            close $rpc;
        } else {
            kill 'KILL', $child;
        }
        waitpid($child, 0);
        my $child_status = $?;
        $? = $status || ($child_status >> 8) || ($child_status & 127);
    }
}
1;
