param([Parameter(Mandatory=$true)][ValidateRange(1,2147483647)][int]$GameProcessId,[Parameter(Mandatory=$true)][string]$ExpectedStart,[Parameter(Mandatory=$true)][string]$ExpectedPath)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$stage='process_lookup'
$code='process_lookup_failed'
function Get-SafeDiagnosticMessage([string]$message) {
 $value=[string]$message
 $value=[regex]::Replace($value,'(?i)\b[A-Z]:\\[^\r\n,;''"]*','[LOCAL_PATH]')
 $value=[regex]::Replace($value,'\\\\[^\\\s]+\\[^\r\n,;''"]*','[NETWORK_PATH]')
 if($value.Length -gt 400){$value=$value.Substring(0,400)}
 return $value
}
try {
 $stage='process_lookup'
 $game=Get-Process -Id $GameProcessId -ErrorAction SilentlyContinue
 if(-not $game){
  @{status='waiting-game';diagnostic=@{stage=$stage;code='process_not_found';message='The selected process is not running.'}}|ConvertTo-Json -Depth 4 -Compress
  exit
 }
 $stage='process_start_time';$code='process_start_time_unavailable'
 $actualStart=$game.StartTime.ToUniversalTime().Ticks
 if($actualStart -ne [DateTime]::Parse($ExpectedStart).ToUniversalTime().Ticks){$code='process_start_time_mismatch';throw 'Selected process changed; select the game process again'}
 $stage='process_module';$code='process_module_unavailable'
 $module=$game.MainModule
 if(-not $module){throw 'Game module is inaccessible; administrator launch required'}
 $stage='process_path';$code='process_path_check_failed'
 if($module.FileName -ne $ExpectedPath){$code='process_path_mismatch';throw 'Selected process image path changed; select the game process again'}
 $stage='tcp_connection_query';$code='tcp_connection_query_failed'
 try { $connections=@(Get-NetTCPConnection -OwningProcess $game.Id -ErrorAction Stop) }
 catch { if($_.CategoryInfo.Category -eq 'ObjectNotFound' -and $_.Exception.Message -notmatch 'invalid class|\u65e0\u6548\u7c7b|80041010'){$connections=@()}else{throw} }
 $stage='tcp_connection_parse';$code='tcp_connection_parse_failed'
 $established=@($connections | Where-Object {[int]$_.State -eq 5})
 # The chosen game may connect through a local accelerator/proxy. A loopback
 # peer is still the game's own socket; never substitute the proxy's process.
 # Keep 80/443 too: validated protocol alignment, not port numbers, selects RPC.
 $flows=@($established | Where-Object {$_.RemoteAddress -notmatch ':' -and $_.LocalAddress -notmatch ':'} | ForEach-Object {
  $isLoopback=[System.Net.IPAddress]::IsLoopback([System.Net.IPAddress]::Parse($_.RemoteAddress))
  @{clientAddress=$_.LocalAddress;clientPort=$_.LocalPort;serverAddress=$_.RemoteAddress;serverPort=$_.RemotePort;
    loopback=$isLoopback;direct=(-not $isLoopback)}
 })
 $ipv6Flows=@($established | Where-Object {$_.RemoteAddress -match ':' -or $_.LocalAddress -match ':'} | ForEach-Object {
  $local=[System.Net.IPAddress]::Parse($_.LocalAddress)
  $remote=[System.Net.IPAddress]::Parse($_.RemoteAddress)
  $peer=if($remote.IsIPv4MappedToIPv6){$remote.MapToIPv4()}else{$remote}
  $isLoopback=[System.Net.IPAddress]::IsLoopback($peer)
  $flow=@{clientAddress=$local.ToString();clientPort=$_.LocalPort;serverAddress=$remote.ToString();serverPort=$_.RemotePort;
    loopback=$isLoopback;direct=(-not $isLoopback)}
  if($local.AddressFamily -ne $remote.AddressFamily){$flow.captureUnavailable=$true}
  else{
   $scopes=@(@($local.ScopeId,$remote.ScopeId) | Where-Object {$_ -ne 0} | Select-Object -Unique)
   if($scopes.Count -gt 1 -or (($local.IsIPv6LinkLocal -or $remote.IsIPv6LinkLocal) -and $scopes.Count -eq 0)){$flow.captureUnavailable=$true}
   elseif($scopes.Count -eq 1){$flow.scopeId=$scopes[0]}
  }
  $flow
 })
 $tcpFlows=@($flows+$ipv6Flows | Where-Object {-not $_.captureUnavailable})
 $loopbackCount=@($tcpFlows | Where-Object {$_.loopback}).Count
 $stage='udp_endpoint_query';$code='udp_endpoint_query_failed'
 try { $udp=@(Get-NetUDPEndpoint -OwningProcess $game.Id -ErrorAction Stop | ForEach-Object {@{clientAddress=$_.LocalAddress;clientPort=$_.LocalPort}}) }
 catch { if($_.CategoryInfo.Category -eq 'ObjectNotFound' -and $_.Exception.Message -notmatch 'invalid class|\u65e0\u6548\u7c7b|80041010'){$udp=@()}else{throw} }
 $interfaces=@()
 $hasIpv4Udp=@($udp | Where-Object {$_.clientAddress -notmatch ':'}).Count -gt 0
 $loopbackUdpCount=@($udp | Where-Object {$_.clientAddress -match '^127\.'}).Count
 # IPv4 UDP can be relayed through a local accelerator on loopback even when the
 # game currently has no loopback TCP connection.
 if($loopbackCount -gt 0 -or $hasIpv4Udp){$interfaces+='\Device\NPF_Loopback'}
 if(@($tcpFlows | Where-Object {-not $_.loopback -or $_.scopeId}).Count -gt 0 -or $udp.Count -gt 0){
  $stage='network_adapter_query';$code='network_adapter_query_failed'
  $byIndex=@{}
  foreach($adapter in (Get-NetAdapter -ErrorAction Stop | Where-Object {$_.Status -eq 'Up'})){
   $captureInterface='\Device\NPF_{'+$adapter.InterfaceGuid.ToString().Trim('{}')+'}'
   $interfaces+=$captureInterface
   $byIndex[[long]$adapter.ifIndex]=$captureInterface
  }
  foreach($flow in $ipv6Flows){
   if($flow.scopeId){
    if($byIndex.ContainsKey($flow.scopeId)){$flow.captureInterface=$byIndex[$flow.scopeId]}
    else{$flow.captureUnavailable=$true}
   }
  }
 }
 @{status='running';pid=$game.Id;processStartUtc=$game.StartTime.ToUniversalTime().ToString('o');imageBase=('0x'+$module.BaseAddress.ToInt64().ToString('x'));modulePath=$module.FileName;flows=$flows;ipv6Flows=$ipv6Flows;interfaces=$interfaces;udpEndpoints=$udp;
   connectionCounts=@{established=$established.Count;ipv4=$flows.Count;ipv6=$established.Count-$flows.Count;loopback=$loopbackCount;direct=@($tcpFlows | Where-Object {-not $_.loopback}).Count};acceleratorDetected=($loopbackCount -gt 0 -or $loopbackUdpCount -gt 0)} | ConvertTo-Json -Depth 5 -Compress
} catch {
 $safeMessage=Get-SafeDiagnosticMessage $_.Exception.Message
 $diagnostic=@{
  stage=$stage
  code=$code
  message=$safeMessage
  exceptionType=$_.Exception.GetType().Name
  errorCategory=[string]$_.CategoryInfo.Category
  hresult=('0x{0:X8}' -f $_.Exception.HResult)
 }
 @{status='access-error';error=$safeMessage;diagnostic=$diagnostic}|ConvertTo-Json -Depth 5 -Compress
}
