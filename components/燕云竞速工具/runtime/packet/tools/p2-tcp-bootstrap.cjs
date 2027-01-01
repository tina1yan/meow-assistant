'use strict';
// The short probe and fallback use the same exact framing/round-trip proof.
const fs=require('fs'),path=require('path'),crypto=require('crypto');
const {captureAddress,flowKey,packetFlowKey,tcpFlows,parseTcpRow}=require('./p1-tcp-flow.cjs');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const tcpFlowKey=f=>JSON.stringify([flowKey(f),f.captureInterface?.toLowerCase()]);
function tcpConnectionScope(initial,fresh,selected=null,{restartOnAddedFlow=false}={}){
 const fail=()=>{throw Error('初始化期间游戏连接改变，正在重新绑定');};
 if(fresh.status!=='running'||fresh.pid!==initial.pid||fresh.processStartUtc!==initial.processStartUtc||fresh.modulePath!==initial.modulePath)fail();
 const liveKeys=tcpFlows(fresh).map(tcpFlowKey),live=new Set(liveKeys);
 if(restartOnAddedFlow&&!selected){
  const original=new Set(tcpFlows(initial).map(tcpFlowKey));
  // Short-lived web sockets are auxiliary and should not keep resetting the
  // initial probe while the original game-service flows remain available.
  const addedGameFlow=tcpFlows(fresh).some(flow=>!original.has(tcpFlowKey(flow))&&
   ![80,443].includes(flow.serverPort));
  if(addedGameFlow)throw Object.assign(Error('游戏进程新增 TCP 连接，正在重新绑定'),{code:'TCP_BOOTSTRAP_FLOW_SET_CHANGED'});
 }
 // Auxiliary HTTPS sockets may close while the game RPC connection survives.
 // Only original capture tuples still owned by this exact process may align.
 const scoped={...initial,flows:(initial.flows||[]).filter(f=>live.has(tcpFlowKey(f))),
  ipv6Flows:(initial.ipv6Flows||[]).filter(f=>live.has(tcpFlowKey(f)))};
 const flows=tcpFlows(scoped);
 if(!flows.length)fail();
 if(selected){
  const selectedKey=tcpFlowKey(selected);
  if(liveKeys.filter(k=>k===selectedKey).length!==1||flows.filter(f=>tcpFlowKey(f)===selectedKey).length!==1)fail();
 }
 return scoped;
}
async function waitDiagnosticInitialState({log,readState,checkConnection,captureEnded,cancelled,onWaiting=()=>{},
 wait=ms=>new Promise(resolve=>setTimeout(resolve,ms)),now=Date.now}){
 const began=now(),deadline=began+24000;
 let nextRead=began+6000;
 const fail=(code,message)=>{throw Object.assign(Error(message),{code});};
 const check=()=>{
  if(cancelled())fail('TCP_BOOTSTRAP_CANCELLED','用户已停止采集');
  if(captureEnded())fail('TCP_BOOTSTRAP_CAPTURE_ENDED','初始化抓包提前结束，正在重试');
  if((fs.statSync(log,{throwIfNoEntry:false})?.size||0)>32*1024*1024)fail('TCP_BOOTSTRAP_LIMIT','初始化抓包超过安全大小，正在重新初始化');
  if(now()>=deadline)fail('TCP_BOOTSTRAP_INITIAL_STATE_TIMEOUT','初始解码状态未就绪，正在重新观察');
 };
 // Keep the same narrow probe while the role-selection socket is idle.
 // A connection change invalidates even a newly returned state snapshot.
 for(;;){
  check();await checkConnection();check();
  if(now()>=nextRead){
   const state=await readState();check();await checkConnection();check();
   if(state.status==='snapshot-ready')return state;
   if(state.status!=='stopped')fail('TCP_BOOTSTRAP_STATE','当前会话解码状态未就绪，正在重试');
   nextRead=now()+6000;onWaiting();
  }
  const delay=Math.min(1500,nextRead-now(),deadline-now());
  if(delay>0)await wait(delay);
 }
}
async function alignTcpBootstrap({log,recovery,m,boot,interfaces,python,tshark,node,run,profile,data,keepDiagnosticProbe=false}){
 const raw=fs.readFileSync(log);
 const owned=tcpFlows(m).map(f=>[flowKey(f,captureAddress),f]);
 const groupsMap=new Map();
 for(const line of captureLines(raw)){
  const r=captureRow(line);if(!hasPayload(r))continue;
  const nic=interfaces[+r.iface];if(!nic)continue;
  const tuple=packetFlowKey(r),candidates=owned.filter(([key,f])=>key===tuple&&(!f.captureInterface||f.captureInterface.toLowerCase()===nic.toLowerCase()));
  if((m.flows||m.ipv6Flows)&&candidates.length!==1)continue;
  const k=JSON.stringify([r.iface,tuple]);if(!groupsMap.has(k))groupsMap.set(k,{rows:[],owner:candidates[0]?.[1]});
  groupsMap.get(k).rows.push({...r,data:Buffer.from(r.hex,'hex')});
 }
 const groups=[...groupsMap.values()].sort((a,b)=>
  Number(Boolean(b.owner&&!b.owner.loopback))-Number(Boolean(a.owner&&!a.owner.loopback)));
 for(const {rows:group,owner} of groups){
  try{
   group.sort((a,b)=>a.seq-b.seq||a.time-b.time);const first=group[0],origin=first.seq;let end=origin,bytes=Buffer.alloc(0),duplicates=0;
   for(const r of group){if(r.seq>end)throw Error('TCP gap');const overlap=Math.min(end-r.seq,r.data.length);if(overlap&&!bytes.subarray(r.seq-origin,r.seq-origin+overlap).equals(r.data.subarray(0,overlap)))throw Error('Conflicting overlap');duplicates+=overlap;bytes=Buffer.concat([bytes,r.data.subarray(overlap)]);end+=r.data.length-overlap;}
   if(bytes.length<64)continue;const at=Date.parse(recovery.snapshotAtUtc)/1000;const before=group.filter(r=>r.time<at-3),after=group.filter(r=>r.time<=at+3);if(!after.length)continue;
   const minCursor=before.length?Math.max(...before.map(r=>r.seq+r.data.length))-origin:0,maxCursor=Math.max(...after.map(r=>r.seq+r.data.length))-origin;
   const dir=fs.mkdtempSync(path.join(boot,'candidate-'));const cipherFile=path.join(dir,'cipher.private.bin');fs.writeFileSync(cipherFile,bytes);
   // Keep the socket addresses for owner checks (including IPv6 scope and mapped IPv4).
   const flow={serverAddress:owner?.serverAddress??first.src,serverPort:first.sport,clientAddress:owner?.clientAddress??first.dst,clientPort:first.dport};
   if(owner?.captureInterface)flow.captureInterface=owner.captureInterface;
   const iface=+first.iface;
   const align={stateFile:recovery.stateObject,expectedVtable:recovery.expectedVtable,cipherFile,minCursor,maxCursor,maxPrefix:256,python,outDir:path.join(dir,'aligned'),metadata:{pid:m.pid,flow,gaps:0,overlapsVerified:true,captureStartTcpSequence:origin,duplicateBytes:duplicates,sourceTsvSha256:sha(raw),snapshotAtUtc:recovery.snapshotAtUtc,interface:interfaces[iface]}};
   if(keepDiagnosticProbe)align.metadata.interfaceId=iface;
   const alignFile=path.join(dir,'align.private.json');fs.writeFileSync(alignFile,JSON.stringify(align));await run(node,[path.join(__dirname,'align-rc4-late-state.cjs'),alignFile],{timeout:120000});
   const report=path.join(align.outDir,'report.json'),r=JSON.parse(fs.readFileSync(report));if(!r.unique||!r.roundTrip)continue;
   return {identityCacheFile:path.join(data,'identity-cache.json'),clientBuildSha256:profile.imageSha256,pid:m.pid,processStartUtc:m.processStartUtc,processPath:m.modulePath,flow,captureInterface:interfaces[iface],python,tshark,serverEncryptedOrigin:origin,initialStateFile:path.join(align.outDir,r.anchor.stateFile),initialStateSha256:r.anchor.stateSha256,cipherStateKind:'validated-midstream',cipherAnchorReport:report,cipherAnchorReportSha256:sha(fs.readFileSync(report)),gapTimeoutMs:3000,knownAcquisitionGaps:[{kind:'joined-existing-session',note:'Initialization is not a claim that earlier combat was captured.'}],
    ...(keepDiagnosticProbe?{fanhuaTcpProbe:{interfaceId:iface,prefixBytes:r.anchor.discardedPrefixBytes}}:{})};
  }catch(e){fs.appendFileSync(path.join(boot,'alignment-errors.log'),e.message+'\n');}
 }
 return null;
}
function captureLines(raw){
 const lines=raw.toString('utf8').split(/\r?\n/);lines.pop();
 return lines;
}
function captureRow(line){
 try{return parseTcpRow(line);}catch{return null;}
}
function hasPayload(row){
 return row&&Number.isInteger(row.len)&&row.len>0&&row.hex.length===row.len*2&&/^[\da-f]+$/i.test(row.hex);
}
function tcpCaptureSummary(raw){
 const flows=new Map();let packets=0,payloadPackets=0,payloadBytes=0;
 for(const line of captureLines(raw)){
  const row=captureRow(line);if(!row)continue;
  packets++;if(!hasPayload(row))continue;
  const key=JSON.stringify([row.iface,packetFlowKey(row)]);
  flows.set(key,(flows.get(key)||0)+row.len);payloadPackets++;payloadBytes+=row.len;
 }
 return {packets,payloadPackets,payloadBytes,largestFlowBytes:Math.max(0,...flows.values())};
}
async function waitTcpBootstrap(options){
 const {boot,log,m,readState,checkConnection,captureEnded,cancelled,onProgress=()=>{},
  wait=ms=>new Promise(resolve=>setTimeout(resolve,ms)),now=Date.now,timeoutMs=90000}=options;
 const began=now(),deadline=began+timeoutMs;let attempts=0,lastAttemptBytes=-1,nextCheck=began;
 let summary={packets:0,payloadPackets:0,payloadBytes:0,largestFlowBytes:0};
 const diagnostic=(phase)=>{
  const result={phase,...summary,attempts,elapsedMs:now()-began,ipv6Connections:m.connectionCounts?.ipv6||0};
  fs.writeFileSync(path.join(boot,'tcp-bootstrap-diagnostic.json'),JSON.stringify(result,null,2));onProgress(result);
 };
 const fail=(code,message)=>{const e=Error(message);e.code=code;e.payloadBytes=summary.payloadBytes;throw e;};
 const check=()=>{if(cancelled())fail('TCP_BOOTSTRAP_CANCELLED','TCP initialization cancelled');};
 const sample=()=>{
  if(fs.statSync(log).size>32*1024*1024)fail('TCP_BOOTSTRAP_LIMIT','TCP initialization capture exceeded 32 MiB');
  const raw=fs.readFileSync(log);if(raw.length>32*1024*1024)fail('TCP_BOOTSTRAP_LIMIT','TCP initialization capture exceeded 32 MiB');summary=tcpCaptureSummary(raw);return raw;
 };
 for(;;){
  check();let raw=sample();
  if(now()>=nextCheck){
   await checkConnection(null,{waitingForPayload:summary.largestFlowBytes<64});
   nextCheck=now()+(options.keepDiagnosticProbe&&summary.largestFlowBytes<64?1500:6000);check();
  }
  if(now()<deadline&&summary.largestFlowBytes>=64&&summary.payloadBytes!==lastAttemptBytes){
   // A later manual start may be idle. Read a fresh state only after actual
   // payload arrives, while keeping the same bounded capture running.
   const recovery=await readState();check();
   if(recovery.status!=='snapshot-ready')fail('TCP_BOOTSTRAP_STATE','Current decoder state is unavailable');
   if(recovery.transportProtocol&&recovery.transportProtocol!=='TCP')fail('TCP_BOOTSTRAP_CHANGED','Game transport changed during initialization');
   const snapshotAt=Date.parse(recovery.snapshotAtUtc);
   if(!Number.isFinite(snapshotAt))fail('TCP_BOOTSTRAP_STATE','Invalid decoder snapshot time');
   diagnostic('verifying');
   while(now()<snapshotAt+3100&&now()<deadline&&!captureEnded()){
    await wait(Math.min(250,snapshotAt+3100-now(),deadline-now()));check();
   }
   const scoped=await checkConnection();check();raw=sample();
   const probe=path.join(boot,'probe.private.tsv');fs.writeFileSync(probe,raw);
   attempts++;lastAttemptBytes=summary.payloadBytes;
   const config=await alignTcpBootstrap({...options,m:scoped||m,recovery,log:probe});check();
   if(config){await checkConnection(config.flow);check();diagnostic('verified');return config;}
  }
  diagnostic(summary.largestFlowBytes<64?'waiting-payload':'waiting-valid-stream');
  if(captureEnded())fail('TCP_BOOTSTRAP_CAPTURE_ENDED','TCP initialization capture ended before verification');
  if(now()>=deadline){
   diagnostic('timed-out');
   fail(summary.largestFlowBytes<64?'TCP_BOOTSTRAP_NO_PAYLOAD':'TCP_BOOTSTRAP_UNVERIFIED',
    summary.largestFlowBytes<64?'Insufficient TCP payload for initialization':'No uniquely verified TCP decoder state');
  }
  await wait(Math.min(500,deadline-now()));
 }
}
module.exports={alignTcpBootstrap,tcpCaptureSummary,waitTcpBootstrap,tcpConnectionScope,waitDiagnosticInitialState};
