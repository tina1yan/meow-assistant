using System;
using System.Linq;
using System.Collections.Generic;
using Row=System.Collections.Generic.Dictionary<string,object>;
namespace ZhaoyingHud {
 // Keep each delivery separate, even when helpers start the later one first.
 // Only corroborated events can release the next set of mirror instructions.
 internal sealed class MirrorRound {
  sealed class Mark {
   internal string Id,Goods="",Target="",Color="";
   internal long At,Committed,Departed,Discarded,MissingSince,ShopOff;
   internal int ShopNo;
   internal Planner.Result Aligned;
   internal AlignmentCheck Check=new AlignmentCheck();
   internal PathProgress Progress=new PathProgress();
   internal bool SawMovingCat;
   internal void Discard(long when){
    if(when<=Discarded)return;
    Discarded=when;Aligned=null;SawMovingCat=false;MissingSince=0;
    if(Committed<=when)Committed=0;
    if(Departed<=when)Departed=0;
    Check.ForgetInstructions();Progress=new PathProgress();
   }
  }
  sealed class Actor {
   internal string Item="";
   internal long ItemAt,GoalAt,GoalOff,CatAt,CatOff,ItemOff,LastCatOff;
  }
  readonly Dictionary<string,Mark> senders=new Dictionary<string,Mark>();
  readonly Dictionary<string,Actor> actors=new Dictionary<string,Actor>();
  // 2050068 is replicated per player. Switching to 2050069 removes just
  // one player's instance, even while both deliveries are still active.
  readonly Dictionary<string,string> participants=new Dictionary<string,string>();
  readonly List<Row> pending=new List<Row>();
  long start,closed,success;
  bool active;
  static string ItemOf(string b){
   switch(b){
    case "2050070": return "元宝龟";case "2050071":return "金丝绣球";
    case "2050072":return "金箱子";case "2050073":return "铃铛香炉";
   }
   return "";
  }
  static string Tint(string color){
   switch((color??"").ToLowerInvariant()){
    case "红":case "红色":case "red":return "FF888C";
    case "蓝":case "蓝色":case "blue":return "83CDFF";
    case "金":case "黄":case "黄色":case "金色":case "yellow":case "gold":return "FFDC78";
    case "紫":case "紫色":case "purple":return "D5AEFF";
    case "绿":case "绿色":case "green":return "A1EAC3";
   }
   return "";
  }
  static string ColorName(string tint){
   switch(tint){case "FF888C":return "红";case "83CDFF":return "蓝";case "FFDC78":return "金";
    case "D5AEFF":return "紫";case "A1EAC3":return "绿";}return "";
  }
  void End(long time){
   active=false;closed=time;start=success=0;senders.Clear();actors.Clear();participants.Clear();pending.Clear();
  }
  public void Eat(Row row){
   string kind=J.S(row,"kind"),code=J.S(row,"buffNo");
   long time=J.Time(row,"observedAt");
   bool off=kind=="remove"||kind=="remove_candidate";
   if(time<=0||time<closed||(!off&&kind!="snapshot"&&kind!="update"&&kind!="apply_candidate"))return;
   if(active&&time-start>75000)End(time-1501);
   if(code=="2050068"){
    string who=J.S(row,"targetActorHash"),instance=J.S(row,"buffInstanceHash");
    if(off){
     string current;
     if(!active||time<start||!participants.TryGetValue(who,out current))return;
     if(instance!=""&&current!=""&&instance!=current)return;
     participants.Remove(who);
     if(participants.Count==0)End(time);
     return;
    }
    if(active ? time<start : time<=closed+500)return;
    if(who!="")participants[who]=instance;
    if(active)return;
    start=time;active=true;
    foreach(var prior in pending)if(J.Time(prior,"observedAt")>=start-1500)Apply(prior);
    pending.Clear();return;
   }
   if(code=="2050107"||code=="2050108"){if(!off)End(time);return;}
   if(!active){
    if(!off){if(pending.Count>=180)pending.RemoveRange(0,50);pending.Add(row);}
    return;
   }
   if(time>=start-1500)Apply(row);
  }
  void Apply(Row row){
   long t=J.Time(row,"observedAt");
   string id=J.S(row,"targetActorHash"),kind=J.S(row,"kind"),code=J.S(row,"buffNo");
   bool off=kind=="remove"||kind=="remove_candidate";
   if(code=="2050094"&&!off){success=t;return;}
   if(id=="")return;
   bool picked=code=="2050122"||code=="2050123"||code=="2050124"||code=="2050126";
   if(picked||code=="2050047"||code=="2050084"){
    // A partial deposit can be made at any shop, even by mistake. It
    // neither selects a destination nor changes the recommended order.
    if(code=="2050084"&&(off||J.D(row,"charge_level")<16))return;
    Mark mark;
    if(!senders.TryGetValue(id,out mark)){
     if(off)return;
     mark=senders[id]=new Mark{Id=id,At=t};
    }
    if(t<=mark.Discarded)return;
    if(code=="2050047"){
     if(mark.Committed==0)mark.Committed=t;
     if(off)mark.Departed=t;
    }
    if(picked){
     if(!off&&mark.ShopNo==0)mark.At=t;
     mark.ShopOff=off?t:0;
     if(!off)mark.ShopNo=code=="2050122"?5:code=="2050123"?6:code=="2050124"?7:8;
    }
    if(code=="2050084"&&mark.Committed==0)mark.Committed=t;
    return;
   }
   string goods=ItemOf(code);
   bool goal=code=="2050039"||code=="2050040"||code=="2050038"||code=="2050041";
   bool cat=code=="2050048"||code=="2050086";
   if(!cat&&!goal&&goods=="")return;
   Actor a;
   if(!actors.TryGetValue(id,out a))a=actors[id]=new Actor();
   if(goods!=""){
    if(!off){a.Item=goods;if(a.ItemAt==0||a.ItemOff>0){a.ItemAt=t;a.ItemOff=0;}}
    else if(a.Item==goods)a.ItemOff=t;
   }
   if(goal){if(off)a.GoalOff=t;else if(a.GoalAt==0)a.GoalAt=t;}
   if(cat){
    if(off&&t>=a.CatAt){a.CatOff=t;if(a.CatAt>0)a.LastCatOff=t;}
    else if(!off&&(a.CatAt==0||a.CatOff>0&&t>a.CatOff)){a.CatAt=t;a.CatOff=0;}
   }
  }
  static long Created(Row goal){
   long t=J.Time(goal,"createdAt");return t==0?J.Time(goal,"observedAt"):t;
  }
  static string Position(Row shop,Row[] mirrors){
   if(mirrors.Length!=5)return "";
   var p=J.V(shop,"pos") as System.Collections.IList;
   if(p==null||p.Count<2)return "";
   var pos=mirrors.Select(x=>J.V(x,"pos") as System.Collections.IList).ToArray();
   if(pos.Any(x=>x==null||x.Count<2))return "";
   return (Convert.ToDouble(p[0])<pos.Average(x=>Convert.ToDouble(x[0]))?"左":"右")+
     (Convert.ToDouble(p[1])<pos.Average(x=>Convert.ToDouble(x[1]))?"上":"下");
  }
  // The sender and the item identify the lane. The *name* of the item
  // does not indicate its colour. Shop 7 is blue and shop 8 is gold.
  static string ItemCorner(string goods){
   switch(goods){
    case "铃铛香炉":return "左上";case "金箱子":return "右上";
    case "金丝绣球":return "左下";case "元宝龟":return "右下";
   }
   return "";
  }
  static string MarkerCorner(int serial){
   switch(serial){
    case 5:return "右下";case 6:return "左下";
    case 7:return "右上";case 8:return "左上";
   }
   return "";
  }
  internal static string ShopColor(string goods,string position){
   string item=ItemCorner(goods);
   if(position=="")position=item;
   if(item!=""&&position!=item)return "";
   switch(position){
    case "左上":return "金";case "右上":return "蓝";
    case "左下":return "红";case "右下":return "绿";
   }
   return "";
  }
  internal static string CornerInk(int index){
   string p=index==0?"左上":index==1?"右上":index==3?"左下":index==4?"右下":"";
   return Tint(ShopColor("",p));
  }
  void Bind(Mark lane,Row shop,Row[] targets,Mark[] order){
   Actor a;
   if(actors.TryGetValue(lane.Id,out a)&&a.Item!="")lane.Goods=a.Item;
   if(lane.Goods==""){
    var ids=actors.Values.Where(x=>x.GoalAt>0&&x.Item!=""&&Math.Abs(x.GoalAt-lane.At)<=1200
     &&order.Count(k=>Math.Abs(k.At-x.GoalAt)<=1200)==1).Select(x=>x.Item).Distinct().ToArray();
    if(ids.Length==1)lane.Goods=ids[0];
   }
   var color=ColorName(Tint(J.S(shop,"color")));
   if(color!="")lane.Color=color;
   var explicitGoal=J.S(shop,"goal");
   if(explicitGoal!=""){lane.Target=explicitGoal;return;}
   if(lane.Target!="")return;
   Row[] valid=targets.Where(x=>order.All(o=>o.Target!=J.S(x,"actor"))).ToArray();
   if(color!=""){
    var hits=valid.Where(x=>Tint(J.S(x,"color"))==Tint(color)).ToArray();
    if(hits.Length==1){lane.Target=J.S(hits[0],"actor");return;}
    if(valid.Any(x=>Tint(J.S(x,"color"))!=""))return;
   }
   var timed=valid.Where(x=>Created(x)-lane.At>=-180&&Created(x)-lane.At<=1250&&
    order.Count(k=>Math.Abs(k.At-Created(x))<=1250)==1).ToArray();
   if(timed.Length==1)lane.Target=J.S(timed[0],"actor");
   else if(order.Length==1&&valid.Length==1&&Math.Abs(Created(valid[0])-lane.At)<1500)
    lane.Target=J.S(valid[0],"actor");
  }
  bool Ended(Mark lane){
   if(lane.Goods=="")return false;
   var group=actors.Values.Where(a=>a.Item==lane.Goods).ToArray();
   // Some shops keep their marker until both deliveries finish. Retire a
   // target and its item together only after the last observed mirror pass
   // or a matching shop removal. A disappearing courier alone is a retry.
   if(lane.Departed>0&&group.Any(g=>g.GoalAt>0&&g.GoalOff>=lane.Departed&&g.ItemOff>=lane.Departed&&
     Math.Abs(g.GoalOff-g.ItemOff)<=500&&(lane.Progress.Cleared||
       (lane.ShopOff>=lane.Departed&&Math.Abs(g.GoalOff-lane.ShopOff)<=500))))return true;
   return group.Any(g=>g.GoalAt>0&&g.GoalOff>=g.GoalAt&&g.ItemOff>0&&Math.Abs(g.GoalOff-g.ItemOff)<=1200
    &&group.Any(c=>c.CatAt>0&&c.CatOff>=c.CatAt&&c.ItemOff>0&&Math.Abs(c.ItemOff-c.CatOff)<=1200
      &&c.CatAt<g.GoalOff&&Math.Abs(c.CatOff-g.GoalOff)<=1800));
  }
  long ReadyAt(Mark lane){
   if(lane.Committed>0)return lane.Committed;
   if(lane.Goods=="")return 0;
   return actors.Values.Where(a=>a.Item==lane.Goods&&a.CatAt>lane.Discarded&&a.CatOff==0).Select(a=>a.CatAt).DefaultIfEmpty(0L).Min();
  }
  // The courier can disappear before a retry. Keep the shop and the live
  // target, but re-solve from the shop with no mirrors marked as passed.
  // A new payment or spawn is not required to start adjusting mirrors.
  bool CurrentAttempt(Mark lane,Row doc,Row[] goals,long now){
   if(lane.Goods=="")return true;
   long removed=0;
   foreach(var a in actors.Values)if(a.Item==lane.Goods&&a.CatAt>0){
    removed=Math.Max(removed,a.LastCatOff);
   }
   if(removed>0)lane.Discard(removed);
   if(lane.Departed>0){
    if(Cat(doc,lane)!=null){lane.SawMovingCat=true;lane.MissingSince=0;}
    else if(lane.SawMovingCat&&J.V(doc,"cats") is System.Collections.IList){
     // Tolerate one short gap when the board arrives before the event log.
     // A confirmed removal above takes effect on the very first read.
     long at=J.Time(doc,"updatedAt");
     if(at>=lane.Departed&&lane.MissingSince==0)lane.MissingSince=at;
     if(lane.MissingSince>0&&now-lane.MissingSince>=150)lane.Discard(lane.MissingSince);
    }
   }
   return lane.Discarded==0||goals.Any(g=>J.S(g,"actor")==lane.Target);
  }
  Frame Heading(Frame f,Mark lane,Row shop,Row[] mirrors,Row goal,int index){
   string position=Position(shop,mirrors),mark=MarkerCorner(lane.ShopNo);
   string serial=MarkerCorner((int)J.D(shop,"serial_id")),item=ItemCorner(lane.Goods);
   var corners=new[]{position,mark,serial,item}.Where(x=>x!="").Distinct().ToArray();
   var colors=new[]{Tint(lane.Color),goal==null?"":Tint(J.S(goal,"color"))}
     .Where(x=>x!="").Distinct().ToArray();
   string place=corners.Length==1?corners[0]:"";
   // Labels follow the confirmed arena corners, independent of mirror
   // numbering. A goal's tint alone must not rename a known shop.
   string tint=corners.Length>1||colors.Length>1?"":place!=""?Tint(ShopColor(lane.Goods,place)):
               colors.Length==1?colors[0]:"";
   string label=tint!=""?ColorName(tint)+"猫":place!=""?place:"送货";
   f.Tint=tint;f.CatLabel=label;
   f.Lane=(index==0?"先送":"再送")+"  "+label+(lane.Goods==""?"":" · "+lane.Goods);
   if(f.Map!=null&&f.Map.Current>=0)f.Map.Ink[f.Map.Current]=tint;
   return f;
  }
  static int Corner(Row shop,Row[] mirrors){
   switch(Position(shop,mirrors)){case "左上":return 0; case "右上":return 1;
    case "左下":return 3; case "右下":return 4;}return -1;
  }
  Row Cat(Row doc,Mark k){
   if(k.Goods=="")return null;
   var cats=J.Rows(doc,"cats").Where(c=>{
    Actor a;
    return actors.TryGetValue(J.S(c,"actor"),out a)&&a.Item==k.Goods&&a.CatAt>=start-1500&&a.CatAt>k.Discarded&&a.CatOff==0;
   }).ToArray();
   return cats.Length==1?cats[0]:null;
  }
  Planner.Result Plan(Row m,Mark lane,Row shop,Row[] goals){
   Row board=new Row(m);var single=new Row(shop);single["goal"]=lane.Target;
   board["shops"]=new[]{single};board["targets"]=goals;
   return Mirrors.Plan(board,new[]{lane.Id},start,true);
  }
  Frame Route(Row m,Mark lane,Row shop,Row[] goals,MapData map,Row[] sorted){
   var plan=Plan(m,lane,shop,goals);
   if(map==null)return Frame.From(plan);
   bool moving=lane.Departed>0;
   // The planner needs all five angles. A previously verified lane only
   // needs its own mirrors: don't hide it while the other lane is turning.
   // Never reuse an alignment if a required face is moving or unreadable.
   if(!moving&&lane.Aligned!=null&&plan.Status=="wait"&&
      (plan.Reason??"").Contains("转动")){
    var old=lane.Aligned;
    var path=old.Routes[0];
    if(path.Shop==lane.Id&&path.Target==lane.Target&&path.MirrorOrder.All(i=>
       !map.Turning[i]&&map.Faces[i]>=0&&map.Faces[i]==old.Required[i]))
     plan=old;
   }
   if(!moving||lane.Aligned==null)
    lane.Aligned=plan.Status=="ok"&&plan.Total==0&&plan.Routes.Length==1&&
       !plan.Routes[0].MirrorOrder.Any(i=>map.Turning[i])?plan:null;
   if(lane.Aligned==null){
    // Protect the full primary route before alignment, too. The other
    // lane can still show its counts; only independent mirrors are bright.
    for(int i=0;i<5;i++)map.Locked[i]=plan.Status!="ok"||plan.Required[i]>=0;
    return Frame.From(plan);
   }
   var aligned=lane.Aligned;
   map.Locked=lane.Progress.Remaining(aligned.Routes[0],sorted,Cat(m,lane),moving);
   // Once a courier has started, turning a mirror behind it must not
   // re-open the first route. Ahead of it, correct even a one-turn slip.
   var still=new Planner.Result{Status="ok",Routes=aligned.Routes,Fog=map.Fog};
   for(int i=0;i<5;i++)if(map.Locked[i]){
    if(map.Faces[i]<0||aligned.Required[i]<0)return new Frame("转动中",true);
    still.Required[i]=aligned.Required[i];
    still.Turns[i]=(aligned.Required[i]+4-map.Faces[i])%4;
    still.Total+=still.Turns[i];
   }
   return Frame.From(still);
  }
  void SecondLane(Frame f,Row m,Mark first,Mark k,Row[] shops,Row[] mirrors,Row[] sorted,Row[] goals,long now){
   var nextShop=shops.First(s=>J.S(s,"actor")==k.Id);
   var target=goals.FirstOrDefault(t=>J.S(t,"actor")==k.Target);
   if(target==null||k.Color!=""&&J.S(target,"color")!=""&&Tint(k.Color)!=Tint(J.S(target,"color")))return;
   if(actors.Values.Any(a=>a.Item==k.Goods&&a.GoalAt>0&&a.GoalOff>=a.GoalAt))return;
   // Both plans use the same orientation snapshot. Keep the other goal
   // as an obstacle, and never share the two couriers' progress or locks.
   var second=new MapData{Faces=f.Map.Faces,Fog=f.Map.Fog,Turning=f.Map.Turning};
   var route=Route(m,k,nextShop,goals,second,sorted);
   var view=Heading(k.Check.Observe(route,second,k.Target,now),k,nextShop,mirrors,target,1);
   view.Sound="";
   f.Next=view;f.Map.Next=Corner(nextShop,mirrors);
   f.Map.PriorityBelow=first.At>k.At;
   if(f.Map.Next>=0)f.Map.Ink[f.Map.Next]=view.Tint;
   f.Map.Prioritize(view);
  }
  public long Started {get{return start;}}
  // In a late join the four static 22800016 rows can be absent. Recover a
  // selected corner only if this round's own shop mark and five live mirror
  // coordinates match the known 妙算 arena. Never use a previous room's IDs.
  Row[] FillCorners(Row m,Row[] shops,Row[] mirrors){
   if(shops.Length>=4||senders.Count==0||mirrors.Length!=5)return shops;
   Row[] sorted;
   if(Mirrors.Map(m,out sorted)==null||sorted.Any(x=>x==null))return shops;
   var pts=sorted.Select(x=>J.V(x,"pos") as System.Collections.IList).ToArray();
   if(pts.Any(p=>p==null||p.Count!=2))return shops;
   double cx=Convert.ToDouble(pts[2][0]),cz=Convert.ToDouble(pts[2][1]);
   for(int i=0;i<5;i++)if(i!=2){
    if(Math.Abs(Math.Abs(Convert.ToDouble(pts[i][0])-cx)-11)>.35||
       Math.Abs(Math.Abs(Convert.ToDouble(pts[i][1])-cz)-11)>.35)return shops;
   }
   var list=shops.ToList();
   foreach(var k in senders.Values){
    if(list.Any(x=>J.S(x,"actor")==k.Id))continue;
    int n=k.ShopNo;
    if(n<5||n>8||list.Any(x=>J.D(x,"serial_id")==n))continue;
    double x0=cx+(n==5||n==7?19:-19),z0=cz+(n<=6?19:-19);
    list.Add(new Row{{"actor",k.Id},{"serial_id",n},{"pos",new double[]{x0,z0}},{"inferred",true}});
   }
   return list.ToArray();
  }
  public Frame Describe(Row m,long now,long began,bool singleRound=false){
   if(!active||start<began-1500||!J.Fresh(now,start,75000))return new Frame("等出镜",true);
   if(m==null||J.Time(m,"updatedAt")<start-1500)return new Frame("等镜位",true);
   Row[] shops=J.Rows(m,"shops").ToArray(),mirrors=J.Rows(m,"mirrors").ToArray();
   if(shops.Length<4){
    int count=shops.Length;
    shops=FillCorners(m,shops,mirrors);
    if(shops.Length!=count){m=new Row(m);m["shops"]=shops;}
   }
   if(shops.Length==0){
    Row[] ordered;
    return new Frame("等本轮货物标记",true){Map=Mirrors.Map(m,out ordered)};
   }
   var goals=J.Rows(m,"targets").Where(x=>Created(x)>=start-1500&&J.S(x,"actor")!="").ToArray();
   // Every shop accepts deposits, including corners that have no destination.
   // Once the encounter picked shops, only those shops can claim a goal.
   // A payment at a different corner must not create a second delivery.
   var order=senders.Values.Where(k=>shops.Any(s=>J.S(s,"actor")==k.Id)).OrderBy(k=>k.At).ToArray();
   var picked=order.Where(k=>k.ShopNo>0).ToArray();
   if(picked.Length>0)order=picked;
   if(order.Length==0||order.Length>2)return new Frame("等掌柜",true);
   foreach(var k in order)Bind(k,shops.First(s=>J.S(s,"actor")==k.Id),goals,order);
   if(order.Length>1&&(order[0].At==order[1].At||(order[0].Target!=""&&order[0].Target==order[1].Target)))return new Frame("等顺序确认",true);
   // Spawn order is the recommendation. A completed payment/confirmed
   // courier overrides it, and a delivery in flight takes precedence.
   var remaining=order.Where(k=>!Ended(k)&&CurrentAttempt(k,m,goals,now))
    .Where(k=>k.Target!=""&&goals.Any(g=>J.S(g,"actor")==k.Target))
    .Select(k=>new{Lane=k,Ready=ReadyAt(k)})
    .OrderBy(x=>x.Lane.Departed>0?0:x.Ready>0?1:2)
    .ThenBy(x=>x.Lane.Departed>0?x.Lane.Departed:x.Ready)
    .ThenBy(x=>x.Lane.At).Select(x=>x.Lane).ToArray();
   if(remaining.Length==0 || success>0&&order.Length==1)return new Frame("本轮结束",true);
   int stage=order.Count(k=>Ended(k));
   var lane=remaining[0];var shop=shops.First(s=>J.S(s,"actor")==lane.Id);
   var goal=goals.FirstOrDefault(t=>J.S(t,"actor")==lane.Target);
   Frame f;
   Row[] sorted;
   var map=Mirrors.Map(m,out sorted);
   bool arriving=actors.Values.Any(a=>a.Item==lane.Goods&&a.GoalAt>0&&a.GoalOff>=a.GoalAt);
   if(arriving){
    // Removal of a target marker alone does not prove successful delivery.
    f=new Frame("核对中",true);
    if(map!=null&&lane.Aligned!=null)
     map.Locked=lane.Progress.Remaining(lane.Aligned.Routes[0],sorted,Cat(m,lane),lane.Departed>0);
    else if(map!=null)map.Locked=new[]{true,true,true,true,true};
   }
   else if(goal==null)f=new Frame("等目标确认",true);
   else if(lane.Color!=""&&J.S(goal,"color")!=""&&Tint(lane.Color)!=Tint(J.S(goal,"color")))f=new Frame("核对颜色",true);
   else {
    var targets=goals.Where(t=>!order.Any(k=>k!=lane&&k.Target==J.S(t,"actor")&&Ended(k))).ToArray();
    f=Route(m,lane,shop,targets,map,sorted);
   }
   f=lane.Check.Observe(f,map,lane.Target,now);
   if(map!=null){
    map.Aligned=f.Done;
    map.Current=Corner(shop,mirrors);map.FirstTurns=f.Counts;f.Map=map;
    map.Moving=lane.Departed>0;map.Dual=!singleRound&&order.Length==2&&order[0].Target!=""&&order[1].Target!="";
    // A pending arrival belongs only to the first lane. The second shop
    // still has its own valid target and must keep receiving board updates.
    if(map.Dual&&remaining.Length==2&&goal!=null&&goals.Length==2&&
       remaining[1].Target!=lane.Target&&(lane.Goods==""||lane.Goods!=remaining[1].Goods))
      SecondLane(f,m,lane,remaining[1],shops,mirrors,sorted,goals,now);
   }
   return Heading(f,lane,shop,mirrors,goal,stage);
  }
 }
}
