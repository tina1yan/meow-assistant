using System;
using System.Collections.Generic;

namespace ZhaoyingHud {
  // Offline geometry in X,Z world units. X increases to the right, Z down.
  // Slots: top left, top right, center, bottom left, bottom right.
  // K=0,1,2,3 points +Z,-X,-Z,+X. One press increases K modulo four.
  public static class Planner {
    public sealed class Point {
      public double X,Z;
      public int K = -1;
      public bool Blocked,Rotating,Turning;
      public string Id,Goal;
      public Point() {}
      public Point(double x, double z) { X=x; Z=z; }
      internal Point Copy() { return (Point)MemberwiseClone(); }
    }
    public sealed class Route {
      public string Shop, Target;
      // Null interrupts the polyline at a portal, preventing a line across the arena.
      public Point[] Points;
      public int[] MirrorOrder;
      public double Length;
      public int PortalCount;
      internal Route Copy() {
        var r=(Route)MemberwiseClone();
        r.Points=Planner.CopyPoints(Points);
        r.MirrorOrder=(int[])MirrorOrder.Clone();
        return r;
      }
    }
    public sealed class Result {
      public string Status,Reason;
      public int[] Turns=new int[5],Required=Free();
      public bool[] Fog=new bool[5];
      public bool CacheHit;
      public int Peak,Total,Blocked,Choices;
      public Route[] Routes=new Route[0];
    }
    static int[] Free() {return new int[] {-1,-1,-1,-1,-1};}
    static Point[] CopyPoints(Point[] input){
      var result=new Point[input.Length];
      for(int i=0;i<result.Length;i++) if(input[i]!=null)result[i]=input[i].Copy();
      return result;
    }
    static Result Stop(string msg, string status="wait", bool hit=false){
      return new Result{Status=status,Reason=msg,CacheHit=hit};
    }
    static bool Valid(Point p) {
      return p!=null && Math.Abs(p.X)<1e9 && Math.Abs(p.Z)<1e9;
    }
    static bool Unique(Point[] list){
      var ids=new HashSet<string>(StringComparer.Ordinal);
      foreach(var p in list) if(!Valid(p)||String.IsNullOrWhiteSpace(p.Id)||!ids.Add(p.Id))return false;
      return true;
    }
    static int Side(double value) {return value>=0?1:-1;}
    static int Quad(double x, double z) {return (x>=0?1:0)+(z>=0?2:0);}
    static double Dist(Point a, Point b){
      double dx=b.X-a.X,dz=b.Z-a.Z;
      return Math.Sqrt(dx*dx+dz*dz);
    }
    static Point Unit(Point a, Point b){
      double distance=Dist(a,b);
      if(distance<0.00001)return null;
      return new Point((b.X-a.X)/distance,(b.Z-a.Z)/distance);
    }
    static Point Add(Point p, Point v, double distance){
      return new Point(p.X+v.X*distance,p.Z+v.Z*distance);
    }
    enum Kind { Mirror, Jump, Finish }
    sealed class Disc {
      public Kind Kind;
      public Point Position,Exit;
      public int Index;
      public bool Horizontal;
      public double Radius;
      // Unit ray against a circle. Ignore tangency noise and tiny self-hits.
      public double Hit(Point p,Point v){
        double x=Position.X-p.X,z=Position.Z-p.Z;
        double cross=x*v.Z-z*v.X;
        double h=Radius*Radius-cross*cross;
        if(h<-1e-9)return double.PositiveInfinity;
        double delta=Math.Sqrt(Math.Max(0,h)), dot=x*v.X+z*v.Z;
        if(dot-delta>0.05)return dot-delta;
        return dot+delta>0.05?dot+delta:double.PositiveInfinity;
      }
    }
    sealed class Candidate {
      public Route Path;
      public int[] Need;
    }
    sealed class Scene {
      public Point[] Mirrors,Shops,Targets,Portals;
      public Point Hub=new Point(), Start;
      public Point[] Corners=new Point[4];
      public List<Candidate>[] Choices;
      readonly List<Disc> objects=new List<Disc>();
      readonly List<int> order=new List<int>(9);
      readonly List<Point> line=new List<Point>(30);
      readonly int[] need=Free();
      readonly HashSet<int> seen=new HashSet<int>();
      List<Candidate> found;
      static bool Same(Point[] a,Point[] b,bool withId){
        if(a.Length!=b.Length)return false;
        for(int i=0;i<a.Length;i++){
          if(a[i].X!=b[i].X||a[i].Z!=b[i].Z||(withId&&a[i].Id!=b[i].Id))return false;
        }
        return true;
      }
      public bool Match(Point[] m,Point[] s,Point[] t,Point[] p){
        return Same(Mirrors,m,false)&&Same(Shops,s,true)&&Same(Targets,t,true)&&Same(Portals,p,false);
      }
      public bool Build(Point[] m,Point[] s,Point[] t,Point[] p){
        // Preserve only geometry and identifiers. The same trace remains valid
        // when a mirror turns, an assignment changes, or a cat moves.
        Mirrors=CopyPoints(m);Shops=CopyPoints(s);Targets=CopyPoints(t);Portals=CopyPoints(p);
        foreach(var q in Mirrors){Hub.X+=q.X/5;Hub.Z+=q.Z/5;}
        foreach(var q in Targets)objects.Add(new Disc {Kind=Kind.Finish,Position=q,Radius=2.6});
        int middle=0;
        for(int i=0;i<Mirrors.Length;i++){
          var q=Mirrors[i];
          if(Dist(q,Hub)<=4)middle++;
          else Corners[Quad(q.X-Hub.X,q.Z-Hub.Z)]=q;
          objects.Add(new Disc{Kind=Kind.Mirror,Position=q,Index=i,Radius=1});
        }
        if(middle!=1||Array.IndexOf(Corners,null)>=0)return false;
        for(int i=0;i<Portals.Length;i++){
          var q=Portals[i];
          double x=q.X-Hub.X,z=q.Z-Hub.Z;
          bool alongX=Math.Abs(x)>=Math.Abs(z);
          double a=alongX?x:z;
          double shift=-Side(a)*Math.Max(8,Math.Abs(a)-3);
          var exit=new Point(Hub.X+(alongX?shift:0),Hub.Z+(alongX?0:shift));
          objects.Add(new Disc{Kind=Kind.Jump,Position=q,Index=i,Radius=1.6,Horizontal=alongX,Exit=exit});
        }
        Choices=new List<Candidate>[Shops.Length];
        for(int i=0;i<Shops.Length;i++){
          Start=Shops[i];
          found=Choices[i]=new List<Candidate>();
          var aim=Corners[Quad(Start.X-Hub.X,Start.Z-Hub.Z)];
          line.Add(Start);
          Trace(Start,Unit(Start,aim),0,0);
          line.Clear();
        }
        return true;
      }
      void Trace(Point p,Point v,int jumps,double length){
        if(v==null||order.Count>9||seen.Count>18)return;
        double first=double.PositiveInfinity;
        Disc hit=null;
        foreach(var ob in objects){
          double d=ob.Hit(p,v);
          if(d<first){first=d;hit=ob;}
        }
        if(hit==null)return;
        if(hit.Kind==Kind.Finish){
          line.Add(Add(p,v,first));
          var path=new Route{Shop=Start.Id, Target=hit.Position.Id, Points=line.ToArray(),
            MirrorOrder=order.ToArray(), Length=length+first, PortalCount=jumps};
          found.Add(new Candidate{Path=path,Need=(int[])need.Clone()});
          line.RemoveAt(line.Count-1);
          return;
        }
        // The outgoing diagonal depends only on incoming signs and the
        // fixed face. Revisiting the same such state means a cycle.
        int i=hit.Index;
        int key=128*(int)hit.Kind+4*i+Quad(v.X,v.Z);
        if(!seen.Add(key))return;
        int count=line.Count;
        line.Add(hit.Position);
        double toHit=length+Dist(p,hit.Position);
        if(hit.Kind==Kind.Jump){
          var exit=hit.Exit;
          int q=hit.Horizontal?Quad(exit.X-Hub.X,-v.Z):Quad(-v.X,exit.Z-Hub.Z);
          line.Add(null);line.Add(exit);
          Trace(exit,Unit(exit,Corners[q]),jumps+1,toHit);
        } else {
          // Assign only a hit mirror, trying each front-facing choice once.
          // A later visit and the other lane must reuse that same orientation.
          int previous=need[i];
          order.Add(i);
          const double diag=0.7071067811865475244;
          for(int axis=0;axis<2;axis++){
            if(Math.Abs(axis==0?v.X:v.Z)<=0.02)continue;
            int k=axis==0?(v.X>0?1:3):(v.Z>0?2:0);
            if(previous!=-1&&previous!=k)continue;
            need[i]=k;
            var next=new Point(Side(v.X)*(axis==0?-diag:diag),Side(v.Z)*(axis==1?-diag:diag));
            Trace(Add(hit.Position,next,1.15),next,jumps,toHit+1.15);
          }
          need[i]=previous;order.RemoveAt(order.Count-1);
        }
        line.RemoveRange(count,line.Count-count);
        seen.Remove(key);
      }
    }
    static readonly List<Scene> memo=new List<Scene>();
    public static void Clear(){lock(memo)memo.Clear();}
    static bool Better(double[] a,double[] b){
      if(b==null)return true;
      for(int i=0;i<a.Length;i++)if(a[i]!=b[i])return a[i]<b[i];
      return false;
    }
    static bool Matches(Point shop,Candidate c){
      return String.IsNullOrWhiteSpace(shop.Goal)||c.Path.Target==shop.Goal;
    }
    static bool Compatible(Candidate a,Candidate b){
      if(a.Path.Target==b.Path.Target)return false;
      for(int i=0;i<5;i++)if(a.Need[i]>=0&&b.Need[i]>=0&&a.Need[i]!=b.Need[i])return false;
      return true;
    }

    public static Result Solve(Point[] mirrors,Point[] shops,Point[] targets,Point[] portals,bool parallel=true){
      if(mirrors==null||mirrors.Length!=5)return Stop("等待五面铜镜");
      foreach(var m in mirrors){
        if(m!=null&&m.Rotating)return Stop("转动中，等待稳定");
        if(!Valid(m)||m.K<0||m.K>3)return Stop("等待镜面朝向");
      }
      if(shops==null||shops.Length<1||shops.Length>2||!Unique(shops))return Stop("等待掌柜");
      if(targets==null||targets.Length<shops.Length||targets.Length>32||!Unique(targets))return Stop("等待目标");
      if(portals==null)portals=new Point[0];
      if(portals.Length>16)return Stop("飞天镜位置异常");
      foreach(var p in portals)if(!Valid(p))return Stop("等待飞天镜位置");
      foreach(var shop in shops){
        if(String.IsNullOrWhiteSpace(shop.Goal))continue;
        bool known=false;
        foreach(var t in targets)if(shop.Goal==t.Id)known=true;
        if(!known)return Stop("指定目标尚未出现");
      }
      bool dual=shops.Length==2;
      if(dual&&!String.IsNullOrWhiteSpace(shops[0].Goal)&&shops[0].Goal==shops[1].Goal)
        return Stop("两路不能共用目标","none");
      if(dual){
        for(int i=0;i<targets.Length;i++)for(int j=0;j<i;j++)
          if(Dist(targets[i],targets[j])<0.001)return Stop("目标重叠，等待分身位置","ambiguous");
      }
      Scene scene=null;
      bool cached=false;
      lock(memo){
        foreach(var item in memo)if(item.Match(mirrors,shops,targets,portals)){scene=item;cached=true;break;}
        if(scene==null){
          scene=new Scene();
          if(!scene.Build(mirrors,shops,targets,portals))return Stop("等待四角与中央镜");
          if(memo.Count>=16)memo.RemoveAt(0);
          memo.Add(scene);
        }
      }
      // Assignment is a hard constraint. Even a much cheaper path must not
      // win if two feasible allocations could swap the colors.
      var best=new Result{Status="ok",CacheHit=cached};
      double[] rank=null;
      Candidate pickA=null,pickB=null;
      foreach(var a in scene.Choices[0]){
        if(!Matches(shops[0],a))continue;
        int count=dual?scene.Choices[1].Count:1;
        for(int j=0;j<count;j++){
          Candidate b=dual?scene.Choices[1][j]:null;
          if(dual&&(!Matches(shops[1],b)||!Compatible(a,b)))continue;
          if(dual&&pickA!=null&&(a.Path.Target!=pickA.Path.Target||b.Path.Target!=pickB.Path.Target))
            return Stop("双路颜色未确认","ambiguous",cached);
          best.Choices++;
          var required=Free();
          var turns=new int[5];
          int peak=0,total=0,blocked=0;
          for(int i=0;i<5;i++){
            int k=required[i]=a.Need[i]>=0?a.Need[i]:(dual?b.Need[i]:-1);
            int t=turns[i]=k<0?0:(k+4-mirrors[i].K)%4;
            peak=Math.Max(peak,t);
            total+=t;
            if(t!=0&&mirrors[i].Blocked)blocked++;
          }
          // Compare joint paths by turns, fog cost and the number of collisions.
          int hops=0,throughCenter=0;
          foreach(var item in new[]{a,b})if(item!=null){
            hops+=item.Path.PortalCount+item.Path.MirrorOrder.Length+1;
            foreach(int index in item.Path.MirrorOrder)if(index==2)throughCenter++;
          }
          var next=new double[]{total==0?-1:total*4+blocked*3+hops*2,blocked,total,hops,throughCenter,0,0,0,0,0};
          int kIndex=5;
          foreach(int slot in new[]{2,3,4,0,1})next[kIndex++]=(mirrors[slot].K+turns[slot])%4;
          if(!Better(next,rank))continue;
          rank=next;pickA=a;pickB=b;
          best.Turns=turns;best.Required=required;
          best.Peak=peak;best.Total=total;best.Blocked=blocked;
        }
      }
      if(pickA==null)return Stop(dual?"双路冲突，未找到共同方案":"未找到可行路线","none",cached);
      for(int i=0;i<5;i++)best.Fog[i]=mirrors[i].Blocked;
      best.Routes=dual?new Route[]{pickA.Path.Copy(),pickB.Path.Copy()}:new Route[]{pickA.Path.Copy()};
      best.Reason=best.Blocked>0?"有黑雾，先确认镜面":best.Total==0?"方向正确，无需转镜":"按提示转镜";
      return best;
    }
  }
}

