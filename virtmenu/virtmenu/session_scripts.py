"""What is run on a MeshCentral computer to find out about it, and to stop or start something there. No GTK here.

MeshCentral's agent can list tasks and services by itself, but its lists lack what one needs to help somebody: how busy a task is, whether a service failed, how full and how healthy a disk is. So these
scripts ask the system itself, through the agent's "run commands", see session.run(). Nothing is installed there.

All of them answer in the same way, whatever the system: one thing in a line, its parts separated by tabs, and the first part says what it is. session.Facts reads that, so everything after it is the
same for Windows and Linux.

What holds for all scripts that only look:
- They change nothing there, and they wake no disk that sleeps.
- Every question stands alone. Where a program is missing or something fails, that one thing is missing in the answer, and all others come.
- Whatever could hang, such as a network drive whose server is gone, has a limit in seconds."""

# ------------------------------------------------ Linux. It is fed to "sh", with everything in one pair of brackets: sh then reads all of it first, and no program in it can eat the rest of the script

# say WORD part part…: one line of the answer. Tabs and line breaks inside a part become spaces. raw WORD: each line that comes in gets the word in front, for lists that Python takes apart better than sh.
LINUX_START = r"""{
export LC_ALL=C.UTF-8 PATH="$PATH:/usr/local/sbin:/usr/sbin:/sbin:/usr/bin:/bin"
say() { printf '%s' "$1"; shift; for x in "$@"; do printf '\t%s' "$(printf '%s' "$x" | tr '\t\r\n' '   ')"; done; echo; }
raw() { sed "s/^/$1	/"; }
has() { command -v "$1" >/dev/null 2>&1; }
"""
LINUX_END = r"""
echo end
} </dev/null 2>/dev/null
"""

LINUX_FACTS = r"""
say os "$(. /etc/os-release; echo "$PRETTY_NAME")" "$(uname -r)" "$(uname -m)"
d=/sys/class/dmi/id
say model "$(cat $d/sys_vendor)" "$(cat $d/product_name)" "$(cat $d/product_serial)"
say board "$(cat $d/board_vendor)" "$(cat $d/board_name)"
say bios "$(cat $d/bios_version)" "$(cat $d/bios_date)"
say cpu "$(sed -n 's/^model name[^:]*: //p' /proc/cpuinfo | head -n 1)" "$(lscpu -p=CORE,SOCKET | grep -v '^#' | sort -u | wc -l)" "$(nproc)"
raw meminfo </proc/meminfo
has dmidecode && timeout 10 dmidecode -t 17 | raw dimm
has lspci && timeout 10 lspci -k | grep -A3 -E 'VGA|3D controller|Display controller' | raw gpu
say time "$(date +%s)" "$(cut -d. -f1 /proc/uptime)" "$(cut -d' ' -f1-3 /proc/loadavg)"

has lsblk && timeout 10 lsblk -dbnP -o NAME,SIZE,ROTA,TYPE,TRAN,MODEL,SERIAL | raw disk
if has smartctl; then
    for n in $(lsblk -dnro NAME,TYPE | awk '$2=="disk" && $1 !~ /^(zram|loop|ram|nbd)/ {print $1}'); do
        # standby: a disk that sleeps is left asleep
        timeout 10 smartctl -n standby -H -A "/dev/$n" | raw "smart	$n"
    done
else
    say nosmart
fi
timeout 10 df -PkTl -x tmpfs -x devtmpfs -x squashfs -x overlay -x efivarfs -x iso9660 -x udf | tail -n +2 | raw volume
[ -r /proc/mdstat ] && raw raid </proc/mdstat
has zpool && timeout 10 zpool list -H -o name,health | raw zpool

has ip && { ip -o link | raw link; ip -o addr | raw addr; ip route show default | raw route; }
for n in /sys/class/net/*; do say speed "${n##*/}" "$(cat "$n/speed")"; done
if has resolvectl; then timeout 5 resolvectl dns | raw dns; else grep '^nameserver' /etc/resolv.conf | raw dns; fi

for t in /sys/class/hwmon/hwmon*/temp*_input; do
    [ -r "$t" ] && say heat "$(cat "${t%/*}/name")" "$(cat "${t%_input}_label")" "$(cat "$t")" "$(cat "${t%_input}_crit")"
done
who | raw user

if has apt-get; then
    # -s only pretends. It takes what the computer knew when it looked last, and asks nobody
    timeout 60 apt-get -s -o Debug::NoLocking=true --with-new-pkgs upgrade | grep '^Inst ' | raw apt
    say looked "$(stat -c %Y /var/lib/apt/periodic/update-success-stamp || stat -c %Y /var/cache/apt/pkgcache.bin)"
elif has dnf; then
    timeout 60 dnf -q -C check-update | raw dnf
elif has zypper; then
    timeout 60 zypper -q --no-refresh list-updates | raw zypper
elif has pacman; then
    pacman -Qu | raw pacman
else
    say noupdates
fi
[ -e /run/reboot-required ] && say restart "An update that is installed needs it"
has needs-restarting && { timeout 30 needs-restarting -r >/dev/null; [ $? = 1 ] && say restart "An update that is installed needs it"; }

if [ -d /run/systemd/system ]; then
    systemctl list-units --type=service --state=failed --plain --no-legend --no-pager | raw failed
    timeout 30 journalctl -q -p 3 -S -24h -n 300 -o short-unix --no-pager | raw log
else
    say nosystemd
fi
has ufw && say guard Firewall "$(ufw status | sed -n 's/^Status: //p')"
has firewall-cmd && say guard Firewall "$(timeout 5 firewall-cmd --state 2>&1)"
"""

# How busy a task is now takes two looks with a second between them. What ps calls %CPU is the average since the task began, which hides one that has just gone wild.
LINUX_TASKS = r"""
look() { cat /proc/[0-9]*/stat | sed 's/^\([0-9]*\) (.*) [A-Za-z] /\1 /' | awk -v w="$1" '{print w "\t" $1 "\t" $12+$13}'; }
say hertz "$(getconf CLK_TCK)" "$(nproc)"
ps -ww -eo pid=,user:32=,rss=,etimes=,args= | cut -c1-400 | raw ps
grep -H . /proc/[0-9]*/comm | sed 's|^/proc/\([0-9]*\)/comm:|name\t\1\t|'
look before
sleep 1
look after
"""

LINUX_SERVICES = r"""
if [ -d /run/systemd/system ]; then
    systemctl list-units --type=service --all --plain --no-legend --no-pager | raw unit
    systemctl list-unit-files --type=service --plain --no-legend --no-pager | raw file
else
    say nosystemd
fi
"""

# A number can belong to another task by now, so its name is compared first. {pid}, {name} and {signal} are filled in by session.py
LINUX_KILL = r"""
p={pid}
if [ "$(cat /proc/$p/comm)" != {name} ]; then say no "That task is gone already."
else
    why=$(kill -{signal} $p 2>&1)
    for i in 1 2 3 4 5 6; do [ -d /proc/$p ] || break; sleep .5; done
    # one that ended, but that nobody has asked about yet, still has its folder: a "zombie"
    if [ ! -d /proc/$p ] || grep -q '^State:.Z' /proc/$p/status; then say ok; else say no "${why:-It did not end when it was asked.}"; fi
fi
"""

LINUX_SERVICE = r"""
s={name}
why=$(timeout 80 systemctl {what} -- "$s" 2>&1); r=$?
if [ $r = 0 ]; then say ok; else say no "${why:-It took longer than 80 seconds.}"; timeout 10 journalctl -q -u "$s" -n 8 -o cat --no-pager | raw why; fi
"""

LINUX_LOG = r"""
timeout 20 journalctl -q -u {name} -n 200 -o short-iso --no-pager | raw line
"""

# ------------------------------------------------ Windows. PowerShell 3 or newer, which Windows 8 and later have. session.py packs it up so that no code page and no line break can spoil it

# The name VVOUT is that long because names in PowerShell ignore capitals, and a question below would otherwise hide it with a variable of its own.
# S word part…: one line of the answer. T name {…}: a question that may fail without taking the others along. U: a time as seconds since 1970.
WINDOWS_START = r"""
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
$VVOUT=New-Object Text.StringBuilder
function S { [void]$VVOUT.AppendLine((($args | ForEach-Object { ("$_") -replace '[\t\r\n]+',' ' }) -join "`t")) }
function T($n,$b) { try { . $b } catch { S 'missing' $n $_.Exception.Message } }
function U($d) { [int64](([datetime]$d).ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds }
function C($c,$f,$n='root/cimv2') { if ($f) { Get-CimInstance -Namespace $n -ClassName $c -Filter $f } else { Get-CimInstance -Namespace $n -ClassName $c } }
"""
WINDOWS_END = r"""
S 'end'
"""

WINDOWS_FACTS = r"""
T 'os' { $o=C Win32_OperatingSystem; $v=(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').DisplayVersion
    S 'os' $o.Caption "$v ($($o.Version))" $o.OSArchitecture
    S 'time' (U (Get-Date)) ([int64]((Get-Date)-$o.LastBootUpTime).TotalSeconds) ''
    S 'memory' ([int64]$o.TotalVisibleMemorySize*1024) ([int64]$o.FreePhysicalMemory*1024) }
T 'pagefile' { $p=@(C Win32_PageFileUsage); if ($p) { $a=($p|Measure-Object AllocatedBaseSize -Sum).Sum; $u=($p|Measure-Object CurrentUsage -Sum).Sum; S 'swap' ([int64]$a*1MB) ([int64]($a-$u)*1MB) } }
T 'model' { $c=C Win32_ComputerSystem; $b=C Win32_BIOS; S 'model' $c.Manufacturer $c.Model $b.SerialNumber; S 'bios' $b.SMBIOSBIOSVersion $b.ReleaseDate.ToString('yyyy-MM-dd') }
T 'board' { $b=C Win32_BaseBoard; S 'board' $b.Manufacturer $b.Product }
T 'cpu' { $c=@(C Win32_Processor); S 'cpu' $c[0].Name ($c|Measure-Object NumberOfCores -Sum).Sum ($c|Measure-Object NumberOfLogicalProcessors -Sum).Sum ($c|Measure-Object LoadPercentage -Average).Average }
T 'modules' { foreach ($m in C Win32_PhysicalMemory) { S 'module' $m.DeviceLocator $m.Capacity "$($m.Speed) MT/s" $m.Manufacturer } }
T 'gpu' { foreach ($g in C Win32_VideoController) { S 'card' $g.Name "driver $($g.DriverVersion)" } }

T 'disks' {
    try { $all=@(Get-PhysicalDisk) } catch { $all=@() }
    if ($all) { foreach ($d in $all) {
        $r=$null; try { $r=$d | Get-StorageReliabilityCounter } catch {}
        S 'drive' "Disk $($d.DeviceId)" $d.FriendlyName $d.Size $d.MediaType $d.BusType ("$($d.SerialNumber)".Trim()) $d.HealthStatus $r.Temperature $r.PowerOnHours $r.Wear $r.ReadErrorsUncorrected } }
    else { foreach ($d in C Win32_DiskDrive) { S 'drive' "Disk $($d.Index)" $d.Model $d.Size '' $d.InterfaceType ("$($d.SerialNumber)".Trim()) $(if ($d.Status -eq 'OK') {'Healthy'} else {$d.Status}) '' '' '' '' } } }
T 'volumes' { foreach ($v in C Win32_LogicalDisk 'DriveType=3') { S 'space' $v.DeviceID $v.FileSystem $v.Size $v.FreeSpace $v.VolumeName } }

T 'network' { $c=@{}; foreach ($x in C Win32_NetworkAdapterConfiguration) { $c[[int]$x.InterfaceIndex]=$x }
    foreach ($a in C Win32_NetworkAdapter 'PhysicalAdapter=TRUE') { $x=$c[[int]$a.InterfaceIndex]
        S 'net' $a.NetConnectionID $a.Name $a.MACAddress $(if ($a.NetConnectionStatus -eq 2) {'connected'} else {'not connected'}) $a.Speed ($x.IPAddress -join ', ') ($x.DefaultIPGateway -join ', ') ($x.DNSServerSearchOrder -join ', ') } }
T 'heat' { foreach ($z in C MSAcpi_ThermalZoneTemperature $null 'root/wmi') { S 'degrees' ($z.InstanceName -replace '^.*\\') ($z.CurrentTemperature/10-273.15) $(if ($z.CriticalTripPoint) {$z.CriticalTripPoint/10-273.15}) } }
T 'people' { foreach ($p in C Win32_Process "Name='explorer.exe'") { $o=Invoke-CimMethod -InputObject $p -MethodName GetOwner; S 'person' "$($o.Domain)\$($o.User)" (U $p.CreationDate) } }

T 'updates' { $s=(New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher(); $s.Online=$false
    foreach ($u in $s.Search('IsInstalled=0 and IsHidden=0').Updates) { S 'update' $u.Title '' (($u.KBArticleIDs|ForEach-Object {"KB$_"}) -join ', ') $(if ($u.MsrcSeverity) {1} else {0}) }
    $a=New-Object -ComObject Microsoft.Update.AutoUpdate; if ($a.Results.LastSearchSuccessDate) { S 'looked' (U ([datetime]::SpecifyKind($a.Results.LastSearchSuccessDate,'Utc'))) } }
T 'restart' { foreach ($k in 'Component Based Servicing\RebootPending','WindowsUpdate\Auto Update\RebootRequired') { if (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\$k") { S 'restart' 'An update that is installed needs it'; break } } }

T 'services' { foreach ($s in C Win32_Service "StartMode='Auto' AND State<>'Running'") { if ($s.ExitCode -notin 0,1077) { S 'fell' $s.Name $s.DisplayName "error $($s.ExitCode)" } } }
T 'log' { foreach ($e in @(Get-WinEvent -FilterHashtable @{LogName='System','Application';Level=1,2;StartTime=(Get-Date).AddDays(-1)} -MaxEvents 300 -ErrorAction SilentlyContinue)) { $m="$($e.Message)"; S 'event' (U $e.TimeCreated) $e.ProviderName $m.Substring(0,[Math]::Min(400,$m.Length)) } }
T 'virus' { foreach ($a in C AntiVirusProduct $null 'root/SecurityCenter2') { S 'guard' 'Virus scanner' $a.displayName } }
T 'defender' { $d=Get-MpComputerStatus; S 'guard' 'Microsoft Defender' $(if ($d.RealTimeProtectionEnabled) {'on'} else {'off'}) }
T 'firewall' { foreach ($f in Get-NetFirewallProfile) { S 'guard' "Firewall, $($f.Name)" $(if ("$($f.Enabled)" -eq 'True') {'on'} else {'off'}) } }
"""

WINDOWS_TASKS = r"""
$c=@{}; T 'command lines' { foreach ($p in C Win32_Process) { $c[[int]$p.ProcessId]=$p.CommandLine } }
$w=@{}; T 'users' { foreach ($p in Get-Process -IncludeUserName) { $w[$p.Id]=$p.UserName } }
$n=[Environment]::ProcessorCount; $a=@{}; $t=[Diagnostics.Stopwatch]::StartNew()
foreach ($p in Get-Process) { try { $a[$p.Id]=$p.TotalProcessorTime.TotalSeconds } catch {} }
Start-Sleep 1
$e=$t.Elapsed.TotalSeconds
foreach ($p in Get-Process) { if ($p.Id) { $b=''; $s=''
    try { if ($a.ContainsKey($p.Id)) { $b=100*($p.TotalProcessorTime.TotalSeconds-$a[$p.Id])/$e/$n } } catch {}
    try { $s=[int64]((Get-Date)-$p.StartTime).TotalSeconds } catch {}
    $l="$($c[$p.Id])"; S 'task' $p.Id $w[$p.Id] ([string]::Format([Globalization.CultureInfo]::InvariantCulture,'{0:0.0}',$b)) $p.WorkingSet64 $s $p.ProcessName $l.Substring(0,[Math]::Min(400,$l.Length)) } }
"""

WINDOWS_SERVICES = r"""
foreach ($s in C Win32_Service) { S 'service' $s.Name $s.DisplayName $s.State $s.StartMode $s.ExitCode }
"""

WINDOWS_KILL = r"""
try { $p=Get-Process -Id {pid}; if ($p.ProcessName -ne {name}) { throw 'gone' } } catch { $p=$null; S 'no' 'That task is gone already.' }
if ($p) { try { Stop-Process -InputObject $p -Force; if ($p.WaitForExit(5000)) { S 'ok' } else { S 'no' 'It did not end.' } } catch { S 'no' $_.Exception.Message } }
"""

# net.exe and sc.exe answer in the language of that Windows, so PowerShell's own commands do it
WINDOWS_SERVICE = r"""
try { {what}; S 'ok' } catch { S 'no' $_.Exception.Message }
"""

WINDOWS_LOG = r"""
$n={name}; $d=(Get-Service -Name $n).DisplayName
foreach ($e in @(Get-WinEvent -FilterHashtable @{LogName='System','Application';StartTime=(Get-Date).AddDays(-30)} -MaxEvents 5000 -ErrorAction SilentlyContinue | Where-Object { $_.ProviderName -eq $n -or $_.ProviderName -eq $d -or "$($_.Message)".Contains($d) } | Select-Object -First 100)) {
    S 'line' "$($e.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss'))  $($e.ProviderName)  $($e.Message)" }
"""
