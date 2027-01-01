using System;
using System.IO;
using System.Text;
using System.Threading;
using System.Linq;
using System.Collections.Concurrent;
using System.Collections.Generic;
using Row=System.Collections.Generic.Dictionary<string,object>;
namespace ZhaoyingHud {
 // The parent app supplies only the replay clock, mechanic IDs and local actor indexes.
 internal sealed class LensFeed {
  readonly BlockingCollection<string> input=new BlockingCollection<string>(6);
  readonly bool owned;
  volatile bool ended;
  public bool Ended {get{return owned&&ended;}}
  MirrorRound round;
  WarningClock clock;
  long begin,t,previous,castAt;
  string cast="",status="转镜待命";
  CombatMirror live;
  int next;
  Frame saved;
  Row[] events=new Row[0];
  public LensFeed(bool listen=true) {
   owned=Environment.GetEnvironmentVariable("MEOW_PIPE")=="1";
   Reset();
   if(listen&&owned)new Thread(Listen){IsBackground=true,Name="喵喵 · 本地时间轴"}.Start();
  }
  void Listen(){
   try{
    using(var file=new StreamReader(Console.OpenStandardInput(),new UTF8Encoding(false),false,4096)){
     string line;
     while((line=file.ReadLine())!=null)if(line.Length<256000)input.Add(line);
    }
   }catch(IOException){}finally{ended=true;}
  }
  void Rewind(){
   round=new MirrorRound();clock=new WarningClock();next=0;previous=-1;
   cast="";castAt=0;saved=null;Planner.Clear();
  }
  public void Reset(){
   live=null;
   Rewind();events=new Row[0];t=begin=0;status="转镜待命";
  }
  internal void Apply(string text){
   var doc=J.Parse(text);
   if(doc==null)return;
   string mode=J.S(doc,"type");
   if(mode=="quit"){ended=true;return;}
   if(mode=="combat"){
    Reset();
    live=new CombatMirror(J.S(doc,"capture"),J.S(doc,"session"));
    return;
   }
   if(mode=="clear"){
    Reset();
   }else{
    if(mode=="load"){
     Reset();
     begin=J.Time(doc,"start");
     events=(J.V(doc,"rows") as object[]??new object[0]).OfType<Row>().Take(2048)
       .Where(r=>J.Time(r,"observedAt")>=begin-500).OrderBy(r=>J.Time(r,"observedAt")).ToArray();
    }else if(mode!="time")return;
    t=J.Time(doc,"now");
   }
  }
  public Frame Poll(long now){
   string line;
   while(input.TryTake(out line)) Apply(line);
   if(live!=null)return live.Poll(now).Race();
   if(begin<=0||t<begin)return new Frame(status);
   if(previous>t)Rewind();
   if(previous==t&&saved!=null)return saved;
   previous=t;
   while(next<events.Length&&J.Time(events[next],"observedAt")<=t){
    Row row=events[next++];
    string skill=J.S(row,"rawSkillId");
    if(skill!=""){
     long at=J.Time(row,"observedAt");
     clock.Cast(skill,at);
     switch(skill){
      case "2280001407":case "2280001408":castAt=at;cast="单猫投钱";break;
      case "2280001409":castAt=at;cast="双猫先送";break;
      case "2280001423":castAt=at;cast="投币驱雾";break;
     }
    }else{
     round.Eat(row);clock.Buff(row);
    }
   }
   // A saved event list contains no mirror geometry. Never infer a turn count from a buff.
   var current=round.Describe(null,t,begin,clock.Single(round.Started));
   if(castAt>0&&t-castAt<6000)current.Main=cast;
   else if(current.Main=="等出镜"){
    var note=clock.Cue(t,begin);
    if(note!="")current.Main=note;
   }else if(current.Main=="等镜位")current.Main="缺镜位";
   return saved=current;
  }
 }
}
