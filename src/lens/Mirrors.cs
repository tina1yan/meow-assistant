using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using P = ZhaoyingHud.Planner.Point;
using Record = System.Collections.Generic.Dictionary<string,object>;

namespace ZhaoyingHud {
  // Input-only adapter for a caller-supplied, deserialized arena snapshot.
  // No polling, file access, settings, color guessing or fallback to prior rounds.
  internal static class Mirrors {
    sealed class Row {
      public P Position;
      public string Color;
    }
    static readonly CultureInfo Inv=CultureInfo.InvariantCulture;
    static readonly DateTime Epoch=new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc);
    static Planner.Result Wait(string reason) {
      return new Planner.Result {Status="wait",Reason=reason};
    }
    static object Get(Record m, string key) {
      object value;
      return m!=null && m.TryGetValue(key,out value) ? value : null;
    }
    static bool Numeric(object item) {
      return item is int || item is long || item is double || item is decimal ||
        item is float || item is short || item is uint || item is ulong || item is byte;
    }
    static double Number(object item) {
      return Numeric(item) ? Convert.ToDouble(item,Inv) : Double.NaN;
    }
    static string Text(object item) {
      if (item==null) return null;
      if (!(item is string) && !Numeric(item)) throw new FormatException();
      string s=Convert.ToString(item,Inv).Trim();
      return s.Length==0 ? null : s;
    }
    static bool Flag(object item) {
      if (item==null) return false;
      if (item is bool) return (bool)item;
      if (Numeric(item)) return Number(item)!=0;
      string s=Text(item);
      if (s==null||s=="0"||String.Equals(s,"false",StringComparison.OrdinalIgnoreCase))return false;
      if (s=="1"||String.Equals(s,"true",StringComparison.OrdinalIgnoreCase))return true;
      throw new FormatException();
    }
    static bool Old(object timestamp,long start) {
      if (start<=0 || timestamp==null) return false;
      double ms;
      if (timestamp is DateTime) {
        DateTime dt=(DateTime)timestamp;
        if (dt.Kind==DateTimeKind.Unspecified)dt=DateTime.SpecifyKind(dt,DateTimeKind.Utc);
        ms=(dt.ToUniversalTime()-Epoch).TotalMilliseconds;
      } else {
        string text=Text(timestamp);
        if (Double.TryParse(text,NumberStyles.Float,Inv,out ms)) {
          if (!(ms>=0 && ms<1e15)) throw new FormatException();
          if (start>=100000000000L && ms<100000000000.0)ms*=1000.0;
        } else {
          DateTimeOffset when;
          if (!DateTimeOffset.TryParse(text,Inv,
            DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal,out when))
            throw new FormatException();
          ms=(when.UtcDateTime-Epoch).TotalMilliseconds;
        }
      }
      return ms<start-1500.0;
    }
    static List<Row> Read(Record d,string key,int limit,long start) {
      var rows=new List<Row>();
      object value=Get(d,key);
      if(value==null)return rows;
      var items=value as IList;
      if(items==null || items.Count>limit)throw new FormatException();
      var seen=new HashSet<string>(StringComparer.Ordinal);
      foreach(object item in items) {
        var rec=item as Record;
        if(rec==null)throw new FormatException();
        if(key=="targets"&&Old(Get(rec,"createdAt")??Get(rec,"observedAt"),start))continue;
        // A sealed portal can still have coordinates. It must not act as a jump.
        if(key=="portals"&&((Get(rec,"usable")!=null&&!Flag(Get(rec,"usable")))||
          Flag(Get(rec,"blocked_by_buff"))||Flag(Get(rec,"blocked"))))continue;
        var pos=Get(rec,"pos") as IList;
        if(pos!=null && pos.Count<2)throw new FormatException();
        double x=Number(pos==null?Get(rec,"x"):pos[0]);
        double z=Number(pos==null?Get(rec,"z"):pos[1]);
        if (!(Math.Abs(x)<1e7 && Math.Abs(z)<1e7))throw new FormatException();
        string id=Text(Get(rec,"actor"))??Text(Get(rec,"id"))??
          (key+":"+x.ToString("R",Inv)+","+z.ToString("R",Inv));
        if(!seen.Add(id))throw new FormatException();
        var pt=new P(x,z){Id=id};
        if(key=="mirrors"){
          bool rotating=Flag(Get(rec,"rotating"));
          object yaw=Get(rec,"yaw");
          // The destination is usable to plan the next action immediately.
          // Keep its animation flag separate from an unknown/conflicting face.
          pt.Turning=rotating;
          var target=Get(rec,"target_yaw");
          var rotation=Text(Get(rec,"rotation_id"));
          bool cancelled=rotation!=null&&rotation==Text(Get(rec,"cancelled_rotation_id"));
          if(rotating&&!cancelled&&Numeric(target))yaw=target;
          if(yaw!=null) {
            double raw=-Number(yaw)/(Math.PI/2);
            if(!(Math.Abs(raw)<1e7))throw new FormatException();
            double nearest=Math.Floor(raw+0.5);
            pt.K=(((int)nearest%4)+4)%4;
            pt.Rotating=Math.Abs(raw-nearest)>0.08;
          } else {
            double k=Number(Get(rec,"k"));
            if(k>=0&&k<=3&&k==Math.Floor(k))pt.K=(int)k;
          }
          pt.Rotating=pt.Rotating||(rotating&&(cancelled||pt.K<0));
          pt.Blocked=Flag(Get(rec,"blocked_by_buff"))||Flag(Get(rec,"blocked"));
        }
        if(key=="shops")pt.Goal=Text(Get(rec,"goal"));
        rows.Add(new Row{Position=pt,Color=(key=="shops"||key=="targets")?Text(Get(rec,"color")):null});
      }
      return rows;
    }
    static int CompareRows(Row a,Row b) {
      int z=a.Position.Z.CompareTo(b.Position.Z);
      return z==0 ? a.Position.X.CompareTo(b.Position.X):z;
    }
    static bool SameColor(Row s,Row t) {
      return s.Color!=null&&t.Color!=null&&String.Equals(s.Color,t.Color,StringComparison.OrdinalIgnoreCase);
    }
    static bool Mismatch(Row s,Row t) {
      return s.Color!=null&&t.Color!=null&&!SameColor(s,t);
    }
    static P[] Positions(List<Row> rows) {
      var pts=new P[rows.Count];
      for(int i=0;i<rows.Count;i++)pts[i]=rows[i].Position;
      return pts;
    }
    static P[] Sorted(Record doc,out double cx,out double cz,Record[] ordered) {
        cx=cz=0;
        var mirrors=Read(doc,"mirrors",5,0);
        if(mirrors.Count!=5)return null;
        foreach(var row in mirrors){cx+=row.Position.X;cz+=row.Position.Z;}
        cx/=5;cz/=5;
        var slots=new P[5];
        int i=0;
        foreach(var row in mirrors) {
          P m=row.Position;
          double x=m.X-cx,z=m.Z-cz;
          int slot=x*x+z*z<=16?2:(z<0?(x<0?0:1):(x<0?3:4));
          if(slots[slot]!=null)return null;
          slots[slot]=m;
          if(ordered!=null)ordered[slot]=(Record)((IList)Get(doc,"mirrors"))[i++];
        }
        return slots;
    }
    internal static MapData Map(Record doc,out Record[] ordered) {
      ordered=new Record[5];double cx,cz;
      try {
        var slots=Sorted(doc,out cx,out cz,ordered);
        if(slots==null)return null;
        var map=new MapData();
        for(int i=0;i<5;i++){
          map.Faces[i]=slots[i].Rotating?-1:slots[i].K;
          map.Turning[i]=slots[i].Turning;
          map.Fog[i]=slots[i].Blocked;
        }
        return map;
      } catch(FormatException){return null;}catch(OverflowException){return null;}
    }
    public static Planner.Result Plan(Dictionary<string,object> doc,string[] active,long roundStartMs,bool keepObstacle=false) {
      if(doc==null)return Wait("等待场地数据");
      try {
        double cx,cz;
        var slots=Sorted(doc,out cx,out cz,null);
        if(slots==null)return Wait("镜位未确认");
        var shops=Read(doc,"shops",16,0);
        var targets=Read(doc,"targets",16,roundStartMs);
        targets.RemoveAll(delegate(Row r){
          double x=r.Position.X-cx,z=r.Position.Z-cz;
          return x*x+z*z>1225.0;
        });
        var portals=Read(doc,"portals",12,0);
        if(shops.Count==0)return Wait("等待掌柜出现");
        if(targets.Count==0)return Wait("等待本轮目标");
        if(targets.Count>2)return Wait("等待本轮目标确认");
        shops.Sort(CompareRows);targets.Sort(CompareRows);
        var selected=new List<Row>();
        if(active==null||active.Length==0){
          if(shops.Count!=1||targets.Count!=1)return Wait("等待指定掌柜");
          selected.Add(shops[0]);
        }else{
          if(active.Length>2)return Wait("等待本轮掌柜确认");
          foreach(string raw in active){
            string id=(raw??"").Trim();
            Row picked=shops.Find(delegate(Row q){return q.Position.Id==id;});
            if(picked==null||selected.Contains(picked))return Wait("等待掌柜匹配");
            selected.Add(picked);
          }
        }
        if(selected.Count!=targets.Count&&!(keepObstacle&&selected.Count==1&&targets.Count==2&&selected[0].Position.Goal!=null))
          return Wait(selected.Count<targets.Count?"等待另一位掌柜":"等待另一目标");

        // Use actual IDs or matching values only. Do not infer a color from
        // list order or screen position. Explicit mismatches suppress prompts.
        foreach(var shop in selected) {
          Row explicitGoal=null,byColor=null;
          int hits=0;
          foreach(var target in targets) {
            if(shop.Position.Goal==target.Position.Id)explicitGoal=target;
            if(SameColor(shop,target)){hits++;byColor=target;}
          }
          if(shop.Position.Goal!=null && explicitGoal==null)return Wait("等待绑定目标出现");
          if(explicitGoal!=null && Mismatch(shop,explicitGoal))return Wait("目标颜色冲突");
          if(hits==1){
            if(explicitGoal!=null&&explicitGoal!=byColor)return Wait("目标绑定冲突");
            shop.Position.Goal=byColor.Position.Id;
          }
        }
        var result=Planner.Solve(slots,Positions(selected),Positions(targets),Positions(portals));
        if(result.Status=="ok"){
          foreach(var route in result.Routes){
            var s=selected.Find(delegate(Row r){return r.Position.Id==route.Shop;});
            var t=targets.Find(delegate(Row r){return r.Position.Id==route.Target;});
            if(s==null||t==null||Mismatch(s,t))return Wait("目标颜色未确认");
          }
        }
        return result;
      } catch(FormatException) {
        return Wait("等待完整快照");
      } catch(OverflowException) {
        return Wait("等待有效坐标");
      }
    }
  }
}

