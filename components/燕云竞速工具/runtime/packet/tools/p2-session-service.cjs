'use strict';
// Local-only orchestration: read-only state snapshot + passive capture + unique
// framing/schema alignment. No injected code, game writes or replay-as-live.
const fs=require('fs'),path=require('path'),crypto=require('crypto'),{spawn}=require('child_process');
const {bindingReason}=require('./p1-binding-diagnostic.cjs');
const {TCP_FIELDS,tcpFlows,tcpFlowsForScope,tcpFilter}=require('./p1-tcp-flow.cjs');
const root=path.resolve(__dirname,'..'),data=path.resolve(process.argv[process.argv.indexOf('--data')+1]);
const wait=ms=>new Promise(r=>setTimeout(r,ms)),sha=b=>crypto.createHash('sha256').update(b).digest('hex');
async function backoff(ms){for(let left=ms;left>0&&!closing;left-=200)await wait(Math.min(left,200));}
fs.mkdirSync(data,{recursive:true});const stopFile=path.join(data,'stop');if(fs.existsSync(stopFile))fs.unlinkSync(stopFile);
const python=fs.existsSync(path.join(root,'runtime/python/python.exe'))?path.join(root,'runtime/python/python.exe'):'python.exe';
const tshark=fs.existsSync(path.join(root,'runtime/wireshark/tshark.exe'))?path.join(root,'runtime/wireshark/tshark.exe'):'C:/Program Files/Wireshark/tshark.exe';
const publisher=new (require('./p1-snapshot-publisher.cjs').SnapshotPublisher)();
const node=process.execPath;let current=null,latestPath=null,terminalFailure=null,established=false,unavailableSince=null;
const keepDiagnosticProbe=process.env.YYLOGS_FANHUA_DIAGNOSTIC==='1';
const bindingFile=process.argv[process.argv.indexOf('--binding')+1];
const binding=JSON.parse(fs.readFileSync(bindingFile,'utf8'));
if(!Number.isInteger(binding.pid)||binding.pid<=0||typeof binding.startedAt!=='string'||!binding.startedAt||typeof binding.path!=='string'||!binding.path)throw Error('请手动选择游戏进程');
const identityOption=process.argv.indexOf('--identity-cache');
const identityCache=identityOption<0?null:path.resolve(process.argv[identityOption+1]);
function seedIdentityCache(){
 if(!identityCache||fs.existsSync(identityCache))return;
 const {validIdentity}=require('./event-names.cjs'),names=new Map();
 const parent=path.dirname(path.dirname(data));
 try{
  const captures=fs.readdirSync(parent,{withFileTypes:true}).filter(e=>e.isDirectory()&&/^\d{8}_\d{6}_packet_[a-f0-9]+$/.test(e.name))
   .map(e=>e.name).sort().reverse().slice(0,64);
  for(const id of captures){
   try{
    const dir=path.join(parent,id,'packet'),file=path.join(dir,'identity-cache.json');
    if(fs.realpathSync(dir)!==dir)continue;
    const stat=fs.lstatSync(file);
    if(!stat.isFile()||stat.size>2*1024*1024)continue;
    for(const row of JSON.parse(fs.readFileSync(file,'utf8')).names || []){
     if(validIdentity(row)&&!names.has(row.idHash)&&names.size<1000)
      names.set(row.idHash,{idHash:row.idHash,name:row.name,nameSource:row.nameSource});
    }
   }catch{}
  }
  if(names.size)fs.writeFileSync(identityCache,JSON.stringify({names:[...names.values()].reverse()}),{flag:'wx'});
 }catch{}
}
seedIdentityCache();
const children=new Set(); let closing=false;
function killOwned(p){if(!p.pid||p.exitCode!==null||p.signalCode!==null)return;const killer=spawn('taskkill.exe',['/PID',String(p.pid),'/T','/F'],{windowsHide:true,stdio:'ignore'});killer.on('error',()=>p.kill());}
function stop(){if(closing)return;closing=true;fs.writeFileSync(path.join(data,'stop'),'');if(current)fs.writeFileSync(path.join(current.out,'stop'),'');for(const p of children)killOwned(p);}
process.stdin.on('data',stop);process.stdin.on('end',stop);process.stdin.resume();
process.on('SIGTERM',stop);process.on('SIGINT',stop);

function status(message,detail='',statusCode=null,discoveryDiagnostic=null){const value={at:new Date().toISOString(),message,detail,statusCode,latestPath,binding:{pid:binding.pid,startedAt:binding.startedAt}};if(discoveryDiagnostic)value.discoveryDiagnostic=discoveryDiagnostic;const f=path.join(data,'service.json');publisher.write(f,value);}
function recoveryStatus(failure,fallback){
 const code=failure?.code,reason=bindingReason(code);
 status('正在恢复采集',reason||fallback,reason?code:null);
}
function legacyConnectionFailure(value){
 const reason=typeof value?.reason==='string'?value.reason.trim():'';
 if(!/^connection changed$/i.test(reason)&&!/^connection changed;/i.test(reason))return null;
 return {code:'binding_transport_changed',reason:bindingReason('binding_transport_changed'),...(typeof value.at==='string'?{at:value.at}:{})};
}
function savedBindingFailure(out){
 // The pipeline can finish between service polls. Read the durable reason
 // before dropping the current session, even when its process already exited.
 for(const name of ['binding-failure.json','completion.json','health.json']){
  try{
   const value=JSON.parse(fs.readFileSync(path.join(out,name),'utf8'));
   const failure=name==='binding-failure.json'?value:value?.bindingFailure;
   if(bindingReason(failure?.code))return failure;
   if(name==='health.json'){
    const changed=legacyConnectionFailure(value);
    if(changed)return changed;
   }
  }catch{}
 }
 return null;
}
function run(exe,args,{input=null,timeout=60000}={}){return new Promise((resolve,reject)=>{let stdout='',stderr='';const p=spawn(exe,args,{cwd:root,windowsHide:true,stdio:['pipe','pipe','pipe']});children.add(p);p.once('close',()=>children.delete(p));const timer=setTimeout(()=>p.kill(),timeout);p.stdout.on('data',b=>{stdout+=b;if(stdout.length>16*1024*1024)p.kill();});p.stderr.on('data',b=>stderr+=b);p.on('error',reject);p.on('close',code=>{clearTimeout(timer);if(code!==0)reject(Error(stderr.slice(-1500)||'子进程退出 '+code));else resolve(stdout);});p.stdin.end(input);});}
async function discover(){return JSON.parse((await run('powershell.exe',['-NoProfile','-ExecutionPolicy','Bypass','-File',path.join(__dirname,'p2-discover.ps1'),'-GameProcessId',String(binding.pid),'-ExpectedStart',binding.startedAt,'-ExpectedPath',binding.path])).replace(/^\uFEFF/,''));}
async function bootstrap(m){
 const flows=tcpFlows(m);
 if(closing)throw Error('采集已停止');if(!flows.length&&!m.udpEndpoints?.length)throw Error('所选进程暂未发现可用连接；请确认所选实例仍在运行');
 const profiles=JSON.parse(fs.readFileSync(path.join(root,'config/client-build.json')));
 const imageHash=sha(fs.readFileSync(m.modulePath));
 const profile=require('./client-profile.cjs').selectProfile(profiles,imageHash);
 const unsupported=require('./client-profile.cjs').clientSupportError(m.modulePath,profile);
 if(unsupported){
  // Unsupported clients cannot recover through a connection retry.
  const report={at:new Date().toISOString(),pid:m.pid,processStartUtc:m.processStartUtc,modulePath:m.modulePath,imageSha256:imageHash,supportedBuilds:(profiles.builds||[profiles]).map(p=>p.id),connectionCounts:m.connectionCounts,statusCode:unsupported.code};
  publisher.write(path.join(data,'unsupported-build.json'),report);
  throw Object.assign(Error(unsupported.message),{code:unsupported.code});
 }
 const propertyResourceSha256=require('./property-resource.cjs').selectPropertyResource(m.modulePath,profile);
 const session=path.join(data,'sessions',new Date().toISOString().replace(/[:.]/g,'-')+'-'+m.pid),boot=path.join(session,'initialization');fs.mkdirSync(boot,{recursive:true});fs.writeFileSync(path.join(boot,'module.json'),JSON.stringify(m));
 status('正在初始化当前登录会话','正在采集连接并校验解码状态；此时请勿开始战斗。');
 const list=await run(tshark,['-D']);const available=list.split(/\r?\n/).map(l=>l.match(/^\d+\. (\\Device\\NPF_\S+)/)?.[1]).filter(Boolean);
 const interfaces=m.interfaces.filter(i=>available.some(a=>a.toLowerCase()===i.toLowerCase()));
 if(flows.some(f=>f.loopback)&&!interfaces.some(i=>i.toLowerCase()==='\\device\\npf_loopback'))throw Error('已识别游戏的本地转发连接，但 Npcap 没有提供回环采集接口');
 if(!interfaces.length)throw Error('没有可用抓包网卡，请检查 Npcap');
 const filter=tcpFilter(flows);
 const log=path.join(boot,'capture.private.tsv'),stream=fs.createWriteStream(log);
 const capture=spawn(tshark,['-l','-n','-f',filter,...interfaces.flatMap(i=>['-i',i]),'-a',keepDiagnosticProbe?'duration:200':'duration:120','-s','0','-T','fields','-E','separator=/t','-E','occurrence=f',...TCP_FIELDS.flatMap(f=>['-e',f])],{windowsHide:true,stdio:['ignore','pipe','pipe']});
 children.add(capture);capture.once('close',()=>children.delete(capture));let err='';capture.stdout.pipe(stream);capture.stderr.on('data',b=>{err+=b;});
 let probeStopped=false,recovery;
 const done=new Promise((res,rej)=>{capture.once('error',rej);capture.once('close',code=>stream.end(()=>code===0||probeStopped?res():rej(Error(err.slice(-1000)||'Capture failed'))));});done.catch(()=>{});
 if(keepDiagnosticProbe){const ended=()=>fs.writeFileSync(path.join(boot,'capture-ended'),'');done.then(ended,ended).catch(()=>{});}
 async function stopProbe(){if(capture.exitCode===null&&capture.signalCode===null){probeStopped=true;capture.kill();}await done;}
 const cancelled=()=>closing||fs.existsSync(stopFile);
 const captureEnded=()=>capture.exitCode!==null||capture.signalCode!==null;
 const tcp=require('./p2-tcp-bootstrap.cjs');
 const international=/(^|-)intl-/.test(String(profile.id||''))||path.basename(m.modulePath||'').toLowerCase()==='wwm.exe';
 const directScope=tcpFlowsForScope(m,'direct');
 const readState=async dir=>{await run(python,[path.join(__dirname,'p2-read-state.py'),dir]);return JSON.parse(fs.readFileSync(path.join(dir,'rpc-state-recovery.json')));};
 try{
  if(keepDiagnosticProbe&&flows.length){
   recovery=await tcp.waitDiagnosticInitialState({log,cancelled,captureEnded,readState:()=>readState(boot),
    checkConnection:async()=>tcp.tcpConnectionScope(m,await discover(),null,{restartOnAddedFlow:true}),
    onWaiting:()=>status('等待初始解码状态','正在观察所选进程的连接变化。','TCP_BOOTSTRAP_WAITING_INITIAL_STATE')});
  }else{
   await wait(6000);if(cancelled())throw Error('用户已关闭程序');
   recovery=await readState(boot);if(recovery.status!=='snapshot-ready')throw Error('解码状态尚未准备好：'+recovery.reason);
  }
 }catch(e){capture.kill();await done.catch(()=>{});throw e;}
 let config=null,bridge=null;
 // 国际服优先本地直连 TCP：即使游戏 Lua 当前报告 KCP，也先用现有 TCP 采样
 // 尝试直连解码；未通过对齐再切换到加速器（UU TCP/KCP）抓包。
 if(international&&recovery.transportProtocol==='KCP'&&tcpFlows(directScope).length){
  try{
   const directConfig=await tcp.alignTcpBootstrap({log,recovery,m:directScope,boot,interfaces,python,tshark,node,run,profile,data,keepDiagnosticProbe});
   if(directConfig){status('正在校验游戏连接','已通过本地直连 TCP 校验，优先使用本地 TCP 采集。');config=directConfig;await stopProbe();}
  }catch(e){fs.appendFileSync(path.join(boot,'alignment-errors.log'),'direct-tcp-priority '+String(e&&e.message||e)+'\n');}
 }
 if(!config&&recovery.transportProtocol==='KCP'){
  await stopProbe();
  status('正在初始化 KCP 游戏连接','已识别 UDP/KCP；正在验证当前角色连接，保持同一条捕获进行交接。');
  bridge=await require('./kcp-bootstrap.cjs').bootstrapKcp({m,recovery,boot,interfaces,python,tshark,node,run,children,profile,data,closing:()=>closing||fs.existsSync(stopFile)});
  config=bridge.config;
 }
 if(!config){
  try{
   config=await tcp.waitTcpBootstrap({m,boot,interfaces,python,tshark,node,run,profile,data,log,keepDiagnosticProbe,
    cancelled,captureEnded,
    checkConnection:async (selected,progress)=>tcp.tcpConnectionScope(m,await discover(),selected,
      {restartOnAddedFlow:progress?.waitingForPayload===true}),
    readState:async()=>{const stateDir=fs.mkdtempSync(path.join(boot,'state-refresh-'));fs.copyFileSync(path.join(boot,'module.json'),path.join(stateDir,'module.json'));return readState(stateDir);},
    onProgress:p=>{if(p.phase==='verified')return;status(p.phase==='verifying'?'正在校验游戏连接':'等待游戏数据',p.phase==='verifying'?'正在核对当前会话。':'请保持角色在线；收到足够数据后将自动继续。');}});
   if(!config.fanhuaTcpProbe)await stopProbe();
  }catch(e){
   const reasons={TCP_BOOTSTRAP_NO_PAYLOAD:`初始化数据不足：仅收到 ${e.payloadBytes} 字节有效 TCP 数据`,TCP_BOOTSTRAP_UNVERIFIED:'已收到 TCP 数据，但尚未通过会话解码校验',TCP_BOOTSTRAP_CHANGED:'游戏连接协议已变化，正在重新绑定',TCP_BOOTSTRAP_STATE:'当前会话解码状态未就绪，正在重试',TCP_BOOTSTRAP_CANCELLED:'用户已停止采集',TCP_BOOTSTRAP_CAPTURE_ENDED:'初始化抓包提前结束，正在重试',TCP_BOOTSTRAP_LIMIT:'初始化抓包超过安全大小，正在重新初始化'};
   if(reasons[e.code])e.message=reasons[e.code];capture.kill();await done.catch(()=>{});throw e;
  }
 }
 if(!config)throw Error('未找到唯一通过协议校验的解码状态；等待连接产生更多数据，证据已保留');
 try{
 const now=await discover();
 if(config.transport==='kcp'){
  const gamePorts=Array.isArray(config.bindingUdpPorts)?config.bindingUdpPorts:[];
  if(now.pid!==m.pid||now.processStartUtc!==m.processStartUtc||(gamePorts.length&&!now.udpEndpoints?.some(e=>gamePorts.includes(e.clientPort))))throw Error('初始化期间游戏连接改变');
 }else tcp.tcpConnectionScope(m,now,config.flow);
 if(propertyResourceSha256)config.propertyResourceSha256=propertyResourceSha256;
 if(identityCache)config.identityCacheFile=identityCache;
 const configFile=path.join(session,'session.private.json');fs.writeFileSync(configFile,JSON.stringify(config));const out=path.join(session,'capture');
 const child=spawn(node,[path.join(__dirname,'p1-live-pipeline.cjs'),'--config',configFile,'--out',out,'--duration','43200',
  '--buff-selection',path.join(data,'..','buff-monitor-selection.json')],{cwd:root,windowsHide:true,stdio:[bridge?'pipe':'ignore','ignore','pipe']});child.stderr.on('data',b=>fs.appendFileSync(path.join(session,'pipeline-errors.log'),b));child.on('error',e=>{bridge?.stop();status('采集启动失败',e.message)});
 bridge?.attach(child);
 if(config.fanhuaTcpProbe)child.once('close',()=>{void stopProbe().catch(()=>{});});
 try{require('os').setPriority(child.pid,require('os').constants.priority.PRIORITY_BELOW_NORMAL);}catch{}current={child,out};latestPath=path.join(out,'latest.json');established=true;unavailableSince=null;status('采集启动中','已验证当前会话解码状态。');
 }catch(e){bridge?.stop();if(config.fanhuaTcpProbe)await stopProbe().catch(()=>{});throw e;}
}
(async()=>{
 status('正在绑定所选进程','PID '+binding.pid+'；进入角色后初始化。');
 while(!closing&&!fs.existsSync(stopFile)){
  try{
   if(current){
    if(current.child.exitCode!==null||current.child.signalCode!==null){recoveryStatus(savedBindingFailure(current.out),'采集进程已退出；历史数据保留');current=null;await wait(1000);continue;}
    const complete=path.join(current.out,'completion.json');
    if(fs.existsSync(complete)){const c=JSON.parse(fs.readFileSync(complete));recoveryStatus(c.bindingFailure||legacyConnectionFailure(c),c.status);current=null;await wait(3000);continue;}
    const health=path.join(current.out,'health.json');let ready=false;
    if(fs.existsSync(health)){
     const h=JSON.parse(fs.readFileSync(health));ready=h.session==='valid';
     const failure=h.bindingFailure||legacyConnectionFailure(h);
     if(h.session==='invalid'&&bindingReason(failure?.code))recoveryStatus(failure);
     else status(ready?'采集已就绪':'正在校验会话',h.reason||'');
    }
    await wait(ready?2000:250);continue;
   }
   const m=await discover();
   if(m.status==='waiting-game'){
    if(established){
     if(unavailableSince===null)unavailableSince=Date.now();
     if(Date.now()-unavailableSince<20000){status('等待采集恢复','未找到运行中的游戏，等待自动恢复','game_not_running',m.diagnostic||null);await wait(2000);continue;}
    }
    terminalFailure=Error('未找到运行中的游戏，请启动游戏并进入角色后重试');status('无法采集',terminalFailure.message,'game_not_running',m.diagnostic||null);break;
   }
   if(m.status!=='running'){
    if(established){fs.appendFileSync(path.join(data,'service-errors.log'),new Date().toISOString()+' discovery-not-running '+JSON.stringify(m.diagnostic||{status:m.status})+'\n');status('等待采集恢复','暂时无法核验游戏进程，等待自动恢复',null,m.diagnostic||null);await wait(3000);continue;}
    terminalFailure=Error('游戏状态已变化，请重新选择游戏后开始采集');status('无法采集',terminalFailure.message,'game_binding_changed',m.diagnostic||{stage:'process_discovery',code:'unexpected_discovery_status',message:'Process discovery returned an unrecognized status.'});break;
   }
   unavailableSince=null;await bootstrap(m);
  }catch(e){
   if(e.code==='TCP_BOOTSTRAP_CANCELLED'&&(closing||fs.existsSync(stopFile)))break;
   fs.appendFileSync(path.join(data,'service-errors.log'),new Date().toISOString()+' '+e.stack+'\n');
   if(['unsupported_client_edition','unsupported_client_build','unsupported_property_resource'].includes(e.code)){terminalFailure=e;status('无法采集',e.message,e.code);break;}
   status('等待采集恢复',e.message,typeof e.code==='string'&&e.code.startsWith('TCP_BOOTSTRAP_')?e.code:null);
   const retryMs=e.code==='TCP_BOOTSTRAP_FLOW_SET_CHANGED'?250:e.code==='TCP_BOOTSTRAP_INITIAL_STATE_TIMEOUT'?1000:established?3000:15000;
   await backoff(retryMs);
  }
 }
 stop();
 if(current){fs.writeFileSync(path.join(current.out,'stop'),'');for(let i=0;i<40&&current.child.exitCode===null&&current.child.signalCode===null;i++)await wait(200);killOwned(current.child);}
 if(!terminalFailure)status('采集已停止','本地记录已保留。');await publisher.close();process.stdin.destroy();
})().catch(async e=>{stop();if(current)killOwned(current.child);status('采集服务错误',e.message);await publisher.close();process.stdin.destroy();process.exitCode=1;});
