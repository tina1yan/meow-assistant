using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Windows.Forms;
using System.Linq;
using System.IO;
using System.Media;
using System.Reflection;
using System.Threading;
using System.Collections.Generic;
namespace ZhaoyingHud{
 internal static partial class Theme{
  public static Color C(string s){return ColorTranslator.FromHtml("#"+s);}
  static GraphicsPath Box(RectangleF r,float v){
   var p=new GraphicsPath();float d=v*2;
   p.AddArc(r.Left,r.Top,d,d,180,90);p.AddArc(r.Right-d,r.Top,d,d,270,90);
   p.AddArc(r.Right-d,r.Bottom-d,d,d,0,90);p.AddArc(r.Left,r.Bottom-d,d,d,90,90);p.CloseFigure();return p;
  }
  public static Region RegionFor(int w,int h,float scale){using(var p=Box(new RectangleF(0,0,w,h),13*scale))return new Region(p);}
  static void Text(Graphics g,string msg,float x,float y,float max,float px,string c,bool bold){
   if(String.IsNullOrEmpty(msg)||max<5)return;
   using(var b=new SolidBrush(C(c)))using(var sf=new StringFormat(StringFormat.GenericTypographic)){
    sf.FormatFlags|=StringFormatFlags.NoWrap;sf.LineAlignment=StringAlignment.Center;sf.Trimming=StringTrimming.EllipsisCharacter;
    for(float size=px;size>=10;size--){
     using(var font=new Font("Microsoft YaHei UI",size,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel)){
      if(size<=10||g.MeasureString(msg,font,new SizeF(2000,60),sf).Width<=max){
       g.DrawString(msg,font,b,new RectangleF(x,y-17,max,34),sf);break;
      }
     }
    }
   }
  }
  static void Star(Graphics g,float x,float y){
   using(var b=new SolidBrush(C("FF85BB"))){
    g.FillPolygon(b,new PointF[]{new PointF(x,y-8),new PointF(x+2.5f,y-2.5f),new PointF(x+8,y),new PointF(x+2.5f,y+2.5f),new PointF(x,y+8),new PointF(x-2.5f,y+2.5f),new PointF(x-8,y),new PointF(x-2.5f,y-2.5f)});
   }
  }
  static void Toolbar(Graphics g,int w,int y,bool mute){   using(var p=new Pen(C("F1C1D6"),1.55f)){
    p.StartCap=p.EndCap=LineCap.Round;
    g.DrawLine(p,w-21,y-4,w-13,y+4);g.DrawLine(p,w-13,y-4,w-21,y+4);
    int x=w-46;
    using(var b=new SolidBrush(p.Color))g.FillPolygon(b,new[]{new Point(x-5,y-2),new Point(x-2,y-2),new Point(x+2,y-6),new Point(x+2,y+6),new Point(x-2,y+2),new Point(x-5,y+2)});
    if(!mute)g.DrawArc(p,x-3,y-6,12,12,-46,92);
    else g.DrawLine(p,x-6,y+6,x+7,y-6);
   }
  }
 }
}
