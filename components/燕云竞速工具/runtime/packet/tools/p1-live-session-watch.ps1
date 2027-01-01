param([Parameter(Mandatory=$true)][string]$Config)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$c=Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
Add-Type -TypeDefinition @'
using System;using System.Text;using System.Runtime.InteropServices;
public static class P1ProcessIdentity {
 [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint a,bool b,uint p);
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool QueryFullProcessImageName(IntPtr h,uint flags,StringBuilder b,ref uint n);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
 [DllImport("iphlpapi.dll",SetLastError=true)] static extern uint GetExtendedTcpTable(IntPtr table,ref int size,bool order,uint family,int tableClass,uint reserved);
 [DllImport("iphlpapi.dll",SetLastError=true)] static extern uint GetExtendedUdpTable(IntPtr table,ref int size,bool order,uint family,int tableClass,uint reserved);
 public static int UdpEndpoints(int pid,int[] ports,int family){
  if(family!=2&&family!=23)throw new ArgumentException("Unsupported UDP address family");
  int size=0;uint rc=GetExtendedUdpTable(IntPtr.Zero,ref size,false,(uint)family,1,0);
  if(rc!=122&&rc!=0)throw new System.ComponentModel.Win32Exception((int)rc);
  for(int attempt=0;attempt<3;attempt++){
   IntPtr table=Marshal.AllocHGlobal(size);
   try{rc=GetExtendedUdpTable(table,ref size,false,(uint)family,1,0);if(rc==122)continue;if(rc!=0)throw new System.ComponentModel.Win32Exception((int)rc);
    int count=Marshal.ReadInt32(table),matches=0;
    int stride=family==23?28:12,pidOffset=family==23?24:8,portOffset=family==23?20:4;
    for(int i=0;i<count;i++){IntPtr row=IntPtr.Add(table,4+stride*i);if(Marshal.ReadInt32(row,pidOffset)==pid&&Array.IndexOf(ports,Port(Marshal.ReadInt32(row,portOffset)))>=0)matches++;}return matches;
   }finally{Marshal.FreeHGlobal(table);}
  }throw new InvalidOperationException("UDP table changed during bounded read");
 }
 public static int UdpBoundPorts(int[] ports,int family){
  if(family!=2&&family!=23)throw new ArgumentException("Unsupported UDP address family");
  int size=0;uint rc=GetExtendedUdpTable(IntPtr.Zero,ref size,false,(uint)family,1,0);
  if(rc!=122&&rc!=0)throw new System.ComponentModel.Win32Exception((int)rc);
  for(int attempt=0;attempt<3;attempt++){
   IntPtr table=Marshal.AllocHGlobal(size);
   try{rc=GetExtendedUdpTable(table,ref size,false,(uint)family,1,0);if(rc==122)continue;if(rc!=0)throw new System.ComponentModel.Win32Exception((int)rc);
    int count=Marshal.ReadInt32(table),matches=0;
    int stride=family==23?28:12,portOffset=family==23?20:4;
    for(int i=0;i<count;i++){IntPtr row=IntPtr.Add(table,4+stride*i);if(Array.IndexOf(ports,Port(Marshal.ReadInt32(row,portOffset)))>=0)matches++;}return matches;
   }finally{Marshal.FreeHGlobal(table);}
  }throw new InvalidOperationException("UDP table changed during bounded read");
 }
 static int Port(int v){return ((v&255)<<8)|((v>>8)&255);}
 static System.Net.IPAddress Address(IntPtr row,int offset,bool ipv6){
  var bytes=new byte[ipv6?16:4];Marshal.Copy(IntPtr.Add(row,offset),bytes,0,bytes.Length);
  if(!ipv6)return new System.Net.IPAddress(bytes);
  // Native scope is a uint; compare it as part of the exact socket address.
  return new System.Net.IPAddress(bytes,unchecked((uint)Marshal.ReadInt32(row,offset+16)));
 }
 public static int Connections(int pid,string local,int localPort,string remote,int remotePort){
  var localIp=System.Net.IPAddress.Parse(local);var remoteIp=System.Net.IPAddress.Parse(remote);
  bool ipv6=localIp.AddressFamily==System.Net.Sockets.AddressFamily.InterNetworkV6;
  if(localIp.AddressFamily!=remoteIp.AddressFamily)throw new ArgumentException("Mixed TCP socket address families");
  uint family=ipv6?23u:2u;
  int size=0;uint rc=GetExtendedTcpTable(IntPtr.Zero,ref size,false,family,5,0);
  if(rc!=122&&rc!=0)throw new System.ComponentModel.Win32Exception((int)rc);
  for(int attempt=0;attempt<3;attempt++){
   IntPtr table=Marshal.AllocHGlobal(size);
   try{rc=GetExtendedTcpTable(table,ref size,false,family,5,0);if(rc==122)continue;if(rc!=0)throw new System.ComponentModel.Win32Exception((int)rc);
    int count=Marshal.ReadInt32(table),matches=0;
    // MIB_TCP6ROW_OWNER_PID stores two 16-byte addresses with scope IDs.
    int stride=ipv6?56:24,stateOffset=ipv6?48:0,pidOffset=ipv6?52:20;
    int localOffset=ipv6?0:4,remoteOffset=ipv6?24:12,localPortOffset=ipv6?20:8,remotePortOffset=ipv6?44:16;
    for(int i=0;i<count;i++){IntPtr row=IntPtr.Add(table,4+stride*i);
     if(Marshal.ReadInt32(row,stateOffset)==5&&Marshal.ReadInt32(row,pidOffset)==pid&&
        Port(Marshal.ReadInt32(row,localPortOffset))==localPort&&Port(Marshal.ReadInt32(row,remotePortOffset))==remotePort&&
        localIp.Equals(Address(row,localOffset,ipv6))&&remoteIp.Equals(Address(row,remoteOffset,ipv6)))matches++;
    }return matches;
   }finally{Marshal.FreeHGlobal(table);}
  }throw new InvalidOperationException("TCP table changed during bounded read");
 }
 public static string Image(uint p){IntPtr h=OpenProcess(0x1000,false,p);if(h==IntPtr.Zero)return null;try{var b=new StringBuilder(32768);uint n=32768;return QueryFullProcessImageName(h,0,b,ref n)?b.ToString():null;}finally{CloseHandle(h);}}
}
'@
function Get-ImagePathDifference([string]$observed,[string]$expected) {
 if(-not $expected){return 'expected_path_missing'}
 $left=$observed.Replace('/','\')
 $right=$expected.Replace('/','\')
 if($left -eq $right){return 'separator'}
 $dosPrefix='^(?:\\\\\?\\|\\\?\?\\)(?=[A-Za-z]:\\)'
 $left=$left -replace $dosPrefix
 $right=$right -replace $dosPrefix
 if($left -eq $right){return 'prefix'}
 $devicePrefix='^(?:\\Device\\|\\\\[.?]\\|\\\?\?\\)'
 if($left -match $devicePrefix -or $right -match $devicePrefix){return 'device_namespace'}
 $leftParts=$left.Split('\')
 $rightParts=$right.Split('\')
 if($leftParts[-1] -ne $rightParts[-1]){return 'file_name'}
 if($left -match '^[A-Za-z]:\\' -and $right -match '^[A-Za-z]:\\' -and $leftParts[0] -ne $rightParts[0]){return 'drive'}
 return 'directory'
}
function Get-BindingFailureCode([ref]$pathDifference) {
 $step='binding_process_unavailable'
 try{
  $game=Get-Process -Id $c.pid -ErrorAction Stop
  if(-not $game){return 'binding_process_missing'}
  $step='binding_start_time_unavailable'
  if($game.StartTime.ToUniversalTime().Ticks -ne [DateTime]::Parse($c.processStartUtc).ToUniversalTime().Ticks){return 'binding_start_time_changed'}
  $step='binding_image_path_unavailable'
  $image=[P1ProcessIdentity]::Image($c.pid)
  if([string]::IsNullOrEmpty($image)){return $step}
  if($image -ne $c.processPath){
   $pathDifference.Value=Get-ImagePathDifference $image $c.processPath
   return 'binding_image_path_changed'
  }
  $step='binding_transport_unavailable'
  if($c.transport -eq 'kcp'){
   if($c.kcpLoopbackRelay){
    $relayFamily=if($c.bindingRelayUdpFamily -eq 6){23}else{2}
    if([P1ProcessIdentity]::UdpBoundPorts([int[]]$c.bindingRelayUdpPorts,$relayFamily) -lt 1){return 'binding_transport_missing'}
   }
   $gamePorts=@($c.bindingUdpPorts | Where-Object { $_ })
   if($gamePorts.Count -gt 0){
    $family=if($c.bindingUdpFamily -eq 6){23}else{2}
    if([P1ProcessIdentity]::UdpEndpoints($c.pid,[int[]]$gamePorts,$family) -lt 1){return 'binding_transport_missing'}
   }
  }else{
   $count=[P1ProcessIdentity]::Connections($c.pid,$c.flow.clientAddress,$c.flow.clientPort,$c.flow.serverAddress,$c.flow.serverPort)
   if($count -eq 0){return 'binding_transport_missing'}
   if($count -ne 1){return 'binding_transport_ambiguous'}
  }
 }catch{
  if($step -eq 'binding_process_unavailable' -and $_.CategoryInfo.Category -eq 'ObjectNotFound'){return 'binding_process_missing'}
  return $step
 }
}
while($true){
 # Emit only fixed codes, never the paths or native exception details.
 $imagePathDifference=$null
 $code=Get-BindingFailureCode ([ref]$imagePathDifference)
 $report=@{valid=(-not $code);at=[DateTime]::UtcNow.ToString('o')}
 if($code){$report.code=$code}
 if($imagePathDifference){$report.imagePathDifference=$imagePathDifference}
 $report | ConvertTo-Json -Compress
 if($code){break}
 Start-Sleep -Seconds 1
}
