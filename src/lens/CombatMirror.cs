using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Row=System.Collections.Generic.Dictionary<string,object>;

namespace ZhaoyingHud {
 internal sealed class CombatMirror {
  readonly string capture,expected;
  public CombatMirror(string folder,string session){
   string path=J.Local(folder);
   if(path!=null&&path.IndexOf(@"\logs_research\manual_captures\",StringComparison.OrdinalIgnoreCase)>=0&&
      path.EndsWith(@"\capture",StringComparison.OrdinalIgnoreCase)&&J.SafeDir(path))capture=path;
   expected=session;
  }
  readonly Sheet latest=new Sheet(), mirror=new Sheet();
  readonly BattleLog log=new BattleLog();
  readonly BattleLog casts=new BattleLog(true);
  readonly MirrorTrace trace=new MirrorTrace();
  WarningClock clock=new WarningClock();
  long nextCast;
  Source source=new Source();
  MirrorRound round=new MirrorRound();
  string identity="";
  long discover,refresh,begin;
  bool InScope(Row row,long now) {
   string session=J.S(J.Obj(row,"source"),"sessionId");
   long stamp=J.Time(row,"observedAt");
   return (session==""||session==expected)&&stamp>=begin-500&&stamp<=now+500;
  }
  void ResetRound(){
   log.Clear();casts.Clear();clock=new WarningClock();nextCast=0;
   round=new MirrorRound();mirror.Reset();identity="";begin=0;Planner.Clear();
  }
  public void Reset(){source=new Source();ResetRound();latest.Reset();discover=refresh=0;}
  Frame Idle(string s){
   if(identity!="")ResetRound();
   return new Frame(s);
  }
  public Frame Poll(long now){
   if(string.IsNullOrEmpty(capture)||string.IsNullOrEmpty(expected))return Idle("等待 YYLOGS");
   if(now>=discover){
    var next=new Source();next.Locate(capture);
    if(source.Capture!=next.Capture||source.Events!=next.Events)Reset();
    source=next;discover=now+(source.Capture==""?800:375);
   }
   if(source.Capture=="")return Idle("等记录");
   if(now>=refresh){latest.Update(source.Capture,"latest.json",now,4000);refresh=now+115;}
   var d=latest.Doc;var scene=J.Obj(d,"encounterScene");var status=J.Obj(d,"health");
   var origin=J.Obj(d,"source");var res=J.Obj(d,"bossResources");string sid=J.S(origin,"sessionId");
   var location=J.S(scene,"spaceHash");string phase=J.S(J.Obj(d,"battleTimer"),"phase");
   if(sid!=expected||J.S(origin,"mode")!="live"||J.S(status,"session")!="valid"||J.B(status,"gap")||J.B(status,"stale")
     ||!J.Fresh(now,J.Time(d,"lastPacketObservedAt"),3700)||!new[]{"healthy","waiting"}.Contains(J.S(status,"status")))return Idle("等记录");
   if(!J.B(scene,"present")||location=="")return Idle("等进本");
   var enc=J.Obj(d,"encounterIdentity");
   bool boss=J.Rows(enc,"npcs").Any(r=>J.S(r,"npcTemplateNo")=="22800014");
   if(!boss&&!new[]{"284","285","288"}.Contains(J.S(enc,"dungeonSid"))&&J.S(d,"npcNo")!="157")return Idle("等待妙算");
   if(phase!="active"||J.D(res,"hp")==0)return Idle("等开怪");
   long opened=J.Time(J.Obj(d,"battleTimer"),"startObservedAt");
   if(opened<=0)opened=J.Time(res,"startObservedAt");
   string scope=J.S(res,"spaceHash");
   if(opened<=0||(scope!=""&&location!=scope)||source.Events=="")return Idle("等待 YYLOGS 事件");
   string key=sid+"|"+location;
   if(key!=identity||opened!=begin){ResetRound();identity=key;begin=opened;}
   var events=new List<Row>();
   if(log.Read(source.Events,events,now))round=new MirrorRound();
   foreach(var r in events.OrderBy(i=>J.Time(i,"observedAt")))if(InScope(r,now)){
    round.Eat(r);clock.Buff(r);
   }
   mirror.Update(source.Capture,"maoniang-mirror.json",now,60000);
   if(now>=nextCast){
    nextCast=now+(round.Started==0?95:450);
    events.Clear();
    if(casts.Read(source.Events,events,now))clock=new WarningClock();
    foreach(var r in events.OrderBy(i=>J.Time(i,"observedAt")))if(InScope(r,now))
     clock.Cast(J.S(r,"rawSkillId"),J.Time(r,"observedAt"));
   }
   var geometry=mirror.Doc;
   string owner=J.S(J.Obj(geometry,"source"),"sessionId");
   if(geometry!=null&&((owner!=""&&owner!=expected)||J.Time(geometry,"updatedAt")<begin-500||!J.Fresh(now,J.Time(geometry,"updatedAt"),60000)))geometry=null;
   Frame current=round.Describe(geometry,now,begin,clock.Single(round.Started));
   trace.Observe(current,now,begin,round.Started,J.Time(geometry,"updatedAt"));
   if(current.Main=="等镜位")current.Main="等待镜位和朝向";
   if(current.Main=="等出镜"&&current.Lane==""){
    string note=clock.Cue(now,begin);
    if(note!="")current.Main=note;
   }
   return current;
  }
 }
}

