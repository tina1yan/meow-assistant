using System;
using System.Collections;
using System.Globalization;
using P=ZhaoyingHud.Planner.Point;
using Row=System.Collections.Generic.Dictionary<string,object>;

namespace ZhaoyingHud {
 // One tracker per delivery. Only positive evidence from the cat on its
 // planned path advances the last safely passed mirror. Time is not evidence.
 internal sealed class PathProgress {
  const double PositionTolerance=1.4, PastMirror=2.0, MirrorTolerance=.25;
  Planner.Route last;
  string catId="";
  int passed;
  internal bool Cleared {
   get{return catId!=""&&last!=null&&last.MirrorOrder.Length>0&&passed>=last.MirrorOrder.Length;}
  }

  static object Field(Row r,string key){
   object v;
   return r!=null&&r.TryGetValue(key,out v)?v:null;
  }
  static bool Coord(object o,out double value){
   return Double.TryParse(Convert.ToString(o,CultureInfo.InvariantCulture),
     NumberStyles.Float,CultureInfo.InvariantCulture,out value)&&Math.Abs(value)<1e7;
  }
  static P Pos(Row r){
   var p=Field(r,"pos") as IList;
   double x,z;
   if(p==null||p.Count<2||!Coord(p[0],out x)||!Coord(p[1],out z))return null;
   return new P(x,z);
  }
  static double Sq(double x,double z){return x*x+z*z;}
  static bool Same(Planner.Route a,Planner.Route b){
   if(a==null||a.Shop!=b.Shop||a.Target!=b.Target||a.Points.Length!=b.Points.Length||
      a.MirrorOrder.Length!=b.MirrorOrder.Length)return false;
   for(int i=0;i<a.MirrorOrder.Length;i++)
    if(a.MirrorOrder[i]!=b.MirrorOrder[i])return false;
   for(int i=0;i<a.Points.Length;i++){
    var x=a.Points[i];var y=b.Points[i];
    if(x==null||y==null){if(x!=y)return false;}
    else if(Sq(x.X-y.X,x.Z-y.Z)>.0001)return false;
   }
   return true;
  }
  // Locate every visit, including a second visit to a shared mirror.
  static int[] Visits(Planner.Route path,Row[] mirrors){
   if(mirrors==null||mirrors.Length!=5)return null;
   var result=new int[path.MirrorOrder.Length];
   int index=1;
   for(int i=0;i<result.Length;i++){
    P p=Pos(mirrors[path.MirrorOrder[i]]);
    if(p==null)return null;
    while(index<path.Points.Length-1){
     P q=path.Points[index];
     if(q!=null&&Sq(q.X-p.X,q.Z-p.Z)<MirrorTolerance*MirrorTolerance)break;
     index++;
    }
    if(index>=path.Points.Length-1)return null;
    result[i]=index++;
   }
   return result;
  }
  static int Project(P[] points,int[] visits,P cat){
   int confirmed=-1;
   for(int i=0;i+1<points.Length;i++){
    P a=points[i],b=points[i+1];
    // Teleportation has no segment across the arena.
    if(a==null||b==null)continue;
    double dx=b.X-a.X,dz=b.Z-a.Z,len2=Sq(dx,dz);
    if(len2<.001)continue;
    double t=Math.Max(0,Math.Min(1,((cat.X-a.X)*dx+(cat.Z-a.Z)*dz)/len2));
    if(Sq(cat.X-a.X-t*dx,cat.Z-a.Z-t*dz)>PositionTolerance*PositionTolerance)continue;
    int n=0;
    while(n<visits.Length&&(visits[n]<i||
      (visits[n]==i&&t*t*len2>PastMirror*PastMirror)))n++;
    // Crossing or superimposed paths can make the same coordinate mean
    // different progress. In that case keep the previous safe decision.
    if(confirmed>=0&&n!=confirmed)return -1;
    confirmed=n;
   }
   return confirmed;
  }
  internal bool[] Remaining(Planner.Route route,Row[] mirrors,Row cat,bool departed){
   if(route==null||route.MirrorOrder==null||route.Points==null||route.Points.Length<2)
    return new[]{true,true,true,true,true};
   foreach(int slot in route.MirrorOrder)if(slot<0||slot>4)return new[]{true,true,true,true,true};
   if(!departed||!Same(last,route)){passed=0;catId="";last=route;}
   if(departed&&cat!=null){
    string id=Convert.ToString(Field(cat,"actor"),CultureInfo.InvariantCulture);
    P p=Pos(cat);
    if(p!=null&&(catId==""||id==catId)){
     var visits=Visits(route,mirrors);
     if(visits!=null){
      int n=Project(route.Points,visits,p);
      if(n>=0){catId=id;passed=Math.Max(passed,n);}
     }
    }
   }
   var locked=new bool[5];
   for(int i=passed;i<route.MirrorOrder.Length;i++)locked[route.MirrorOrder[i]]=true;
   return locked;
  }
 }
}
