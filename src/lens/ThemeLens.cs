using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
namespace ZhaoyingHud {
 internal static partial class Theme {
  const int LensHeader=38;
  static bool HasLane(Frame f){return !String.IsNullOrEmpty(f.Lane)||f.Orders;}
  public static Size Layout(Frame f,bool expanded,Markers panel=null) {
   bool lane=HasLane(f);
   if(f.Quiet&&!expanded)return new Size(91,LensHeader);
   int width=lane?SlimWidth(f,expanded):Math.Max(expanded?330:184,(expanded?224:108)+18*Math.Min(27,f.Main.Length));
   int height=lane?(expanded?LensHeader:0)+RowHeight(f)*(f.Next==null?1:2):LensHeader;
   if(expanded&&panel!=null&&panel.Open)height+=Markers.Extra;
   return new Size(width,height);
  }
  static void LensButtons(Graphics g,int w) {
   using(var p=new Pen(C("EAC0D3"),1.65f)){
    p.StartCap=p.EndCap=LineCap.Round;
    p.LineJoin=LineJoin.Round;
    g.DrawLines(p,new[]{new Point(w-50,17),new Point(w-45,22),new Point(w-40,17)});
    g.DrawLine(p,w-20,15,w-12,23);
    g.DrawLine(p,w-12,15,w-20,23);
   }
  }
  public static void Draw(Graphics g,Frame f,float scale,bool mute,Markers panel,bool expanded) {
   var state=g.Save();
   try{
    g.ScaleTransform(scale,scale);
    g.SmoothingMode=SmoothingMode.AntiAlias;
    g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
    var size=Layout(f,expanded,panel);
    int w=size.Width,h=size.Height;
    bool lane=HasLane(f);
    bool open=expanded&&panel!=null&&panel.Open;
    using(var path=Box(new RectangleF(.75f,.75f,w-1.5f,h-1.5f),12))
    using(var bg=new LinearGradientBrush(new RectangleF(0,0,w,h),C(f.Orders?"49223B":"382031"),C("211722"),24f))
    using(var line=new Pen(C(f.Orders?"E782AF":"985371"),1.35f)){
     g.FillPath(bg,path);g.DrawPath(line,path);
    }
    if(!lane||expanded){
     if(f.Next==null)Star(g,17,19);
     if(!f.Quiet||expanded)Text(g,lane||f.Quiet?"转镜":f.Main,32,18,w-(expanded?212:91),16,"FFE4F2",true);
    }
    if(expanded){ModeTabs(g,w,19,panel);Toolbar(g,w,19,mute);}
    else LensButtons(g,w);
    var labels=panel==null?new Callouts(true,null):panel.Saved;
    if(lane)SlimBody(g,f,labels,w,expanded);
    if(open){
     if(panel.Editing||f.Map==null)Board(g,w,h-Markers.Extra,panel,true);
     else{
      using(var line=new Pen(C("724159")))g.DrawLine(line,12,h-Markers.Extra,w-12,h-Markers.Extra);
      DrawMini(g,(w-Markers.Extra)/2f,h-Markers.Extra,Markers.Extra,f.Map,labels);
      if(labels.Numbered)ToolIcon(g,w-21,h-Markers.Extra+20,0,true);
     }
    }
   }finally{g.Restore(state);}
  }
 }
}
