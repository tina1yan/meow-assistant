using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Row=System.Collections.Generic.Dictionary<string,object>;

namespace ZhaoyingHud {
 // Require two reads separated by a short stable interval for a success
 // cue only. A changed face or an outstanding turn is actionable immediately.
 internal sealed class AlignmentCheck {
  const int StableMs=150;
  long since,last,seen;
  string goal="";
  int[] remaining,slots,lastFaces;
  // The failed courier's progress is gone. A settled mirror is still
  // settled if its current face and target survive the full-route check.
  public void ForgetInstructions(){slots=remaining=null;}
  Frame Hold(MapData map,string reason){
   var held=new Frame(reason,true){Pending=true};
   if(slots!=null){
    held.Slots=slots;held.Counts=remaining;held.Fog=map.Fog;
   }
   return held;
  }
  public Frame Observe(Frame view,MapData map,string target,long now){
   if(goal!=target||now<seen||now-seen>750||map==null){
    slots=remaining=lastFaces=null;goal=target;
   }
   seen=now;
   if(!view.Done||map==null||String.IsNullOrEmpty(target)){
    lastFaces=null;since=last=0;
    if(view.Orders){slots=view.Slots;remaining=view.Counts;}
    else if(map!=null&&view.Main=="转动中")return Hold(map,view.Main);
    else slots=remaining=null;
    return view.Done?new Frame("等镜位",true):view;
   }
   // A mirror behind this cat, or used only by the other cat, must not
   // blank either row. Only the remaining path can delay confirmation.
   bool turning=false,changed=lastFaces==null||now<last||now-last>650;
   for(int i=0;i<5;i++){
    if(view.Required!=null&&view.Required[i]<0)continue;
    if(!changed&&lastFaces[i]!=map.Faces[i])changed=true;
    if(map.Turning[i])turning=true;
   }
   if(changed)since=now;
   last=now;lastFaces=map.Faces;
   // The animation time counts toward stability, but a destination alone
   // can never confirm alignment. Wait for the settled published angle.
   if(turning)return Hold(map,"转动中");
   if(now-since<StableMs)return Hold(map,"核对中");
   slots=remaining=null;
   return view;
  }
 }
 internal sealed class MapData {
  public int Current=-1, Next=-1;
  public string[] Ink=new string[5];
  public int[] Faces={-1,-1,-1,-1,-1}, FirstTurns=new int[5],NextTurns=new int[5];
  public bool[] Locked=new bool[5],Released=new bool[5],Fog=new bool[5];
  public bool[] Turning=new bool[5];
  public bool Moving,Dual,Aligned,PriorityBelow;
  public void Prioritize(Frame next){
   NextTurns=next.Counts;
   foreach(int i in next.Slots){
    Released[i]=!Locked[i]&&!next.Fog[i]&&Faces[i]>=0&&!next.Pending;
   }
  }
  public string Key {get{
   return Current+"/"+Next+":"+Dual+":"+PriorityBelow+":"+Moving+":"+Aligned+":"+String.Join("",Enumerable.Range(0,5).Select(i=>
    Faces[i]+(Locked[i]?"L":Released[i]?"R":"_")+(Fog[i]?"F":"")+(Turning[i]?"T":"")));
  }}
 }
 internal sealed class Frame {
  public MapData Map;
  public Frame Next;
  public string Main, Sound="", Lane="", Tint="", CatLabel="";
  public int[] Slots=new int[0], Counts=new int[5], Required;
  public bool[] Fog=new bool[5];
  public bool Ready, Done, Quiet, Pending;
  public bool Orders {get{return Slots.Length>0;}}
  // The primary frame owns voice and collision priority. The screen order
  // follows spawn order independently, even if the second cat is funded first.
  public Frame Top {get{return Next!=null&&Map!=null&&Map.PriorityBelow?Next:this;}}
  public Frame Bottom {get{return Top==this?Next:this;}}
  public Frame(string status,bool ready=false){Main=status;Ready=ready;}
  public static Frame From(Planner.Result result){
   if(result==null||result.Status!="ok"||result.Routes.Length==0){
    if(result!=null && (result.Reason??"").Contains("转动"))return new Frame("转动中",true);
    if(result!=null && result.Status=="ambiguous")return new Frame("等分身配对",true);
    if(result!=null && result.Status=="none")return new Frame("路线未确认",true);
    return new Frame("等镜位",true);
   }
   if(result.Total==0)return new Frame("已通",true){Done=true,Sound="15",Required=result.Required};
   var f=new Frame("转镜",true){Counts=result.Turns,Fog=result.Fog};
   // Keep the live counts for the next read, but ask for light before a
   // blocked turn. Unrelated dark mirrors never create an instruction.
   f.Slots=new[]{2,3,4,0,1}.Where(i=>f.Counts[i]>0).OrderByDescending(i=>f.Fog[i]).ToArray();
   return f;
  }
  // Keep all diagnostics and intermediate states inside the solver. Only
  // actionable turns and confirmed alignment reach the live HUD and voice.
  public Frame Race(){
   Frame view=(Frame)MemberwiseClone();
   view.Next=Next!=null&&Map!=null?Next.Race():null;
   if(view.Next!=null&&view.Next.Quiet)view.Next=null;
   if(!Done&&!view.Orders){
    if(view.Next!=null){
     // During a brief check on one route, the independent route still has
     // useful visual information. Do not voice it as a priority change.
     var other=view.Next;
     other.Map=Map;other.Sound="";other.VisualOnly=true;
     return other;
    }
    view.Quiet=true;
    view.Pending=Main=="转动中"||Main=="核对中";
    view.Main=view.Lane=view.CatLabel=view.Sound="";
    return view;
   }
   view.Main=Done?"已通":"转镜";
   return view;
  }
  public bool VisualOnly;
  public string Key { get {return Lane+":"+Tint+":"+Main+":"+Ready+":"+Quiet+":"+Pending+":"+VisualOnly+":"+String.Join(",",Slots.Select(i=>i+"-"+Counts[i]+"-"+Fog[i]))+
   (Map==null?"":"|"+Map.Key)+(Next==null?"":"|"+Next.Key);}}
  public Frame Label(Callouts map){
   if(!Orders||Pending||VisualOnly)return this;
   Frame view=(Frame)MemberwiseClone();
   var clips=new List<int>();
   // v14 is the existing “先驱雾” cue. Never speak a rotation count for
   // a blocked mirror, even if its required orientation is already known.
   foreach(int i in Slots){clips.Add(map.Clip(i));clips.Add(Fog[i]?14:10+Counts[i]);}
   view.Sound=String.Join(",",clips);
   return view;
  }
 }

}
