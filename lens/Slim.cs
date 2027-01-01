using System;
using System.Drawing;
namespace ZhaoyingHud {
 internal static partial class Theme {
  const int CatWidth=57,GroupWidth=101,StarSpace=18;
  static int RowHeight(Frame f){return f.Next==null?42:37;}
  internal static string CatName(Frame f){
   if(!String.IsNullOrEmpty(f.CatLabel))return f.CatLabel;
   int i=f.Lane.IndexOf("猫",StringComparison.Ordinal);
   return i>0?f.Lane.Substring(i-1,2):"送货";
  }
  internal static string PlainState(Frame row,bool moving){
   return row.Done?"已通":row.Main;
  }
  internal static bool HoldPoint(MapData map,int i){
   return map==null||map.Locked[i]||!map.Released[i];
  }
  internal static bool Soft(Frame f,Frame row,int i){
   if(row.Pending)return true;
   if(row!=f.Next&&!row.VisualOnly)return false;
   return row.Fog[i] ? f.Map==null||f.Map.Locked[i] : HoldPoint(f.Map,i);
  }
  static int LineWidth(Frame row){
   return CatWidth+4+(row.Orders?row.Slots.Length*GroupWidth:64);
  }
  static int SlimWidth(Frame f,bool open){
   int top=LineWidth(f.Top)+(open?0:56);
   int bottom=f.Bottom==null?0:LineWidth(f.Bottom);
   return Math.Max(open?324:168,Math.Max(top,bottom)+(f.Next==null?0:StarSpace));
  }
  static void PriorityStar(Graphics g,float cx,float cy){
   var points=new PointF[10];
   for(int i=0;i<points.Length;i++){
    double a=i*Math.PI/5-Math.PI/2;
    float r=i%2==0?9.4f:4.5f;
    points[i]=new PointF(cx+r*(float)Math.Cos(a),cy+r*(float)Math.Sin(a));
   }
   using(var b=new SolidBrush(C("FFD35F")))
   using(var rim=new Pen(C("FFF1B9"),1.1f)){
    rim.LineJoin=System.Drawing.Drawing2D.LineJoin.Round;
    g.FillPolygon(b,points);g.DrawPolygon(rim,points);
   }
  }
  static void SlimLine(Graphics g,Frame f,Frame row,Callouts labels,float y){
   string tint=String.IsNullOrEmpty(row.Tint)?"FFE0ED":row.Tint;
   int shift=f.Next==null?0:StarSpace;
   if(f.Next!=null&&row==f)PriorityStar(g,16,y);
   Text(g,CatName(row),12+shift,y,42,18,tint,true);
   if(!row.Orders){
    Text(g,PlainState(row,false),CatWidth+5+shift,y,62,18,row.Done?"9AF0CD":"FFE4F0",true);
    return;
   }
   int x=CatWidth+shift;
   foreach(int i in row.Slots){
    bool soft=Soft(f,row,i);
    string ink=soft?"BCA7B6":"FFE4F0";
    using(var line=new Pen(C("795067")))g.DrawLine(line,x-2,y-8,x-2,y+8);
    Text(g,labels.Label(i),x+7,y,38,18,soft?ink:"FFF3F9",true);
    int at=x+(labels.Numbered?39:45);
    if(row.Fog[i]){
     Text(g,"先点亮",at,y,GroupWidth-(at-x)-3,17,soft?ink:"FFD87D",true);
     x+=GroupWidth;
     continue;
    }
    Text(g,"转",at,y,19,17,ink,true);
    Center(g,row.Counts[i].ToString(),at+26,y-1,23,soft?ink:"FFA9D1");
    Text(g,"次",at+36,y,20,17,ink,true);
    x+=GroupWidth;
   }
  }
  static void SlimBody(Graphics g,Frame f,Callouts labels,int w,bool open){
   int top=open?LensHeader:0,height=RowHeight(f);
   SlimLine(g,f,f.Top,labels,top+height/2f);
   if(f.Bottom==null)return;
   using(var pen=new Pen(C("78465E")))g.DrawLine(pen,12,top+height,w-12,top+height);
   SlimLine(g,f,f.Bottom,labels,top+height*1.5f);
  }
 }
}
