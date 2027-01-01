using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;

namespace ZhaoyingHud {
 internal static partial class Theme {
  // World slots are fixed. The user's custom numbers affect only the labels.
  static readonly Point[] MiniSlots={
   new Point(-44,-44),new Point(44,-44),Point.Empty,new Point(-44,44),new Point(44,44)
  };
  static readonly string[] MiniCatInk=Array.ConvertAll(new[]{0,1,2,3,4},MirrorRound.CornerInk);

  internal static void DrawMini(Graphics g,float x,float y,int side,MapData map,Callouts labels){
   if(side<=0||map==null)return;
   var state=g.Save();
   try{
    g.TranslateTransform(x+side*.5f,y+side*.5f);
    g.ScaleTransform(side/198f,side/198f);
    g.SmoothingMode=SmoothingMode.AntiAlias;
    g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
    using(var floor=new SolidBrush(Color.FromArgb(88,20,9,22)))
    using(var edge=new Pen(C("8C536D"),1.15f)){
     g.FillEllipse(floor,-89,-89,178,178);
     g.DrawEllipse(edge,-89,-89,178,178);
    }
    if(labels==null)labels=new Callouts(true,null);
    var nums=labels.Numbers;
    for(int i=0;i<5;i++){
     Point p=MiniSlots[i];
     string ink=map.Ink[i]??MiniCatInk[i];
     if(i!=2)MiniCat(g,Math.Sign(p.X)*81,Math.Sign(p.Y)*81,C(ink==""?"CBD3DD":ink),map.Current==i,map.Next==i);
     int face=map.Faces!=null&&i<map.Faces.Length?map.Faces[i]:-1;
     bool held=map.Next>=0&&map.Locked!=null&&i<map.Locked.Length&&map.Locked[i];
     bool ready=!held&&map.Released!=null&&i<map.Released.Length&&map.Released[i];
     bool active=map.FirstTurns!=null&&i<map.FirstTurns.Length&&map.FirstTurns[i]>0;
     var local=g.Save();
     g.TranslateTransform(p.X,p.Y);
     MiniMirror(g,face,active,ready,labels.Numbered?nums[i]:0,labels.Label(i),map.Aligned&&map.Locked[i]);
     if(held||ready)MiniStatus(g,held);
     g.Restore(local);
    }
   }finally{g.Restore(state);}
  }

  static void MiniCat(Graphics g,float x,float y,Color ink,bool current,bool next){
   var saved=g.Save();
   g.TranslateTransform(x,y);
   if(current||next){
    using(var bg=new SolidBrush(Color.FromArgb(current?53:22,ink)))
    using(var line=new Pen(ink,current?2.1f:1.4f)){
     if(!current)line.DashStyle=DashStyle.Dash;
     g.FillEllipse(bg,-15,-15,30,30);
     g.DrawEllipse(line,-15,-15,30,30);
    }
   }else g.ScaleTransform(.84f,.84f);
   using(var head=new GraphicsPath())
   using(var fur=new SolidBrush(Color.FromArgb(current||next?255:175,ink)))
   using(var dark=new SolidBrush(C("301428"))){
    head.AddLines(new PointF[]{new PointF(-9,-1),new PointF(-8.5f,-9),new PointF(-3,-5.5f),
     new PointF(3,-5.5f),new PointF(8.5f,-9),new PointF(9,-1)});
    head.AddBezier(9,-1,13,11,-13,11,-9,-1);
    head.CloseFigure();
    g.FillPath(fur,head);
    g.FillEllipse(dark,-5,-1.1f,2.25f,3.3f);
    g.FillEllipse(dark,2.75f,-1.1f,2.25f,3.3f);
    g.FillPolygon(dark,new[]{new PointF(-1.6f,2),new PointF(1.6f,2),new PointF(0,3.9f)});
   }
   g.Restore(saved);
  }

  static void MiniMirror(Graphics g,int face,bool active,bool ready,int digit,string name,bool aligned){
   float r=digit==0?17:15;
   bool known=face>=0&&face<4;
   var saved=g.Save();
   // Local down is the reflective edge. In the screen coordinate system a
   // clockwise quarter turn maps down -> left -> up -> right.
   if(known)g.RotateTransform(90*face);
   Color light=C(aligned?"7EF0BE":"F1EFF8");
   var circle=new RectangleF(-r,-r,r*2,r*2);
   if(active||ready){
    using(var rim=new Pen(C(ready?"78EAC4":"FF80B8"),2.3f))
     g.DrawEllipse(rim,-r-3,-r-3,2*r+6,2*r+6);
   }
   using(var glass=new LinearGradientBrush(circle,C("171221"),C(known?"603B4A":"392332"),90f))
   using(var rim=new Pen(C("96617B"),1.45f)){
    g.FillEllipse(glass,circle);
    g.DrawEllipse(rim,circle);
   }
   if(known){
    using(var pen=new Pen(light,3.1f))
    {
     pen.StartCap=pen.EndCap=LineCap.Round;
     g.DrawArc(pen,circle,26,128);
    }
   }
   g.Restore(saved);
   if(digit>0)Center(g,digit.ToString(),0,-.6f,20,PointColours[digit]);
   else Center(g,name,0,-.5f,12.4f,"FFE4F1");
  }

  // Leave the bright rim visible.
  static void MiniStatus(Graphics g,bool held){
   var saved=g.Save();
   g.TranslateTransform(15.4f,-15.4f);
   using(var disk=new SolidBrush(C(held?"FFADBC":"85F2CC")))
   using(var dark=new SolidBrush(C("2E1425")))
   using(var pen=new Pen(dark,1.65f)){
    g.FillEllipse(dark,-8,-8,16,16);
    g.FillEllipse(disk,-7,-7,14,14);
    pen.StartCap=pen.EndCap=LineCap.Round;
    if(held){
     g.DrawArc(pen,-2.2f,-4.1f,4.4f,6,180,180);
     g.FillRectangle(dark,-3.8f,-1.1f,7.6f,5);
    }else{
     g.DrawLines(pen,new[]{new PointF(-3.5f,.2f),new PointF(-1,2.6f),new PointF(3.6f,-2.5f)});
    }
   }
   g.Restore(saved);
  }
 }
}
