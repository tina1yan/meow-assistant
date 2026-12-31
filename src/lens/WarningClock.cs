using System;
using Row=System.Collections.Generic.Dictionary<string,object>;

namespace ZhaoyingHud {
 // Short prompts in the idle strip. Use observed casts for mechanics,
 // never infer an exact HP trigger from a handful of training fights.
 internal sealed class WarningClock {
  long fan,mirror1,mirror2,mirror3,mirrorStart,offer,late;
  public bool Single(long roundStart){
   long single=Math.Max(mirror1,mirror2);
   return single>mirror3&&Math.Abs(roundStart-single)<1800;
  }
  public void Cast(string id,long at){
   if(at<=0)return;
   switch(id){
    case "2280001412":fan=Math.Max(fan,at);break;
    case "2280001407":mirror1=Math.Max(mirror1,at);break;
    case "2280001408":mirror2=Math.Max(mirror2,at);break;
    case "2280001409":mirror3=Math.Max(mirror3,at);break;
    case "2280001411":offer=Math.Max(offer,at);break;
   }
  }
  public void Buff(Row row){
   string kind=J.S(row,"kind");
   if(kind!="apply_candidate"&&kind!="snapshot")return;
   long at=J.Time(row,"observedAt");
   switch(J.S(row,"buffNo")){
    case "2050068":mirrorStart=Math.Max(mirrorStart,at);break;
    case "2050201":late=Math.Max(late,at);break;
   }
  }
  static bool Between(long t,long start,long a,long b){
   return start>0&&t-start>=a&&t-start<=b;
  }
  public string Cue(long now,long begin){
   if(begin<=0||now<begin)return "";
   long last=Math.Max(mirrorStart,Math.Max(mirror1,Math.Max(mirror2,mirror3)));
   if(Between(now,offer,0,6500))return "准备投钱";
   if(fan>last&&Between(now,fan,19000,24400))return "预计转镜";
   return "";
  }
 }
}
