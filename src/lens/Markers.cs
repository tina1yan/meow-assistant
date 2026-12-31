using System;
using System.Drawing;
using System.Drawing.Drawing2D;
namespace ZhaoyingHud {
 internal sealed class Markers {
  public Callouts Saved {get;private set;}
  public bool Open {get;private set;}
  public int[] Draft {get;private set;}
  public bool Editing {get{return Draft!=null;}}
  public bool Valid {get{return Editing&&Callouts.IsValid(Draft);}}
  public bool WriteFailed;
  readonly string file;
  public const int Extra=164, Mid=Extra/2;
  public const int TabWidth=36, MapOffset=99, TabsOffset=MapOffset+2*TabWidth;
  public Markers(string path){
   file=path;Saved=Callouts.Load(path);
  }
  public void Close(){Open=false;Cancel();}
  public void Cancel(){Draft=null;}
  public void SetDigit(int slot,int value){
   if(Editing&&slot>=0&&slot<Draft.Length&&value>=0&&value<=9)Draft[slot]=value;
  }
  public bool ErrorAt(int slot){
   if(!Editing)return false;
   if(Draft[slot]==0)return slot<5;
   for(int i=0;i<Draft.Length;i++)if(i!=slot&&Draft[i]==Draft[slot])return true;
   return false;
  }
  public void SaveEdit(){
   if(!Valid)return;
   var next=new Callouts(true,Draft);
   WriteFailed=!next.Save(file);
   if(!WriteFailed){Saved=next;Cancel();}
  }
  void Commit(Callouts next){
   if(ReferenceEquals(next,Saved)&&!WriteFailed)return;
   Cancel();
   Saved=next;WriteFailed=!next.Save(file);
  }
  public static Point Node(int width,int slot){
   int dx=slot==0||slot==3||slot==8?-48:slot==1||slot==4||slot==6?48:0;
   int dy=slot==0||slot==1||slot==5?-46:slot==3||slot==4||slot==7?46:0;
   return new Point(width/2+dx,Mid+dy);
  }
  public static bool Icon(float x,float y,int cx){return Math.Abs(x-cx)<=13&&Math.Abs(y-20)<=13;}
  public bool Handle(float x,float y,int width,int height){
   if(y<34&&x>=width-TabsOffset&&x<width-59){
    if(x<width-MapOffset)Commit(Saved.Mode(x>=width-TabsOffset+TabWidth));
    else if(Open)Close();else Open=true;
    return true;
   }
   if(!Open||y<height||y>=height+Extra)return false;
   if(!Saved.Numbered)return true;
   y-=height;
   if(Icon(x,y,width-21)){
    if(Editing)Cancel();else Draft=Saved.AllNumbers;
   }else if(Editing&&Icon(x,y,width-51))SaveEdit();
   return true;
  }
 }
 internal static partial class Theme {
  // Colours follow the in-game number, including after a pair is swapped.
  static readonly string[] PointColours={"43283B","FFDE86","AFE594","A6C1FF","E5A1F1","FC9F98","79E0B4","79DFFF","FF9ED0","FF7F84"};
  internal static Color DigitFill(int n){return C(PointColours[n]);}
  static void Pill(Graphics g,float x,float y,float w,float h,string bg){
   using(var p=Box(new RectangleF(x,y,w,h),Math.Min(8,h*.5f)))
   using(var b=new SolidBrush(C(bg)))g.FillPath(b,p);
  }
  static void Center(Graphics g,string label,float x,float y,float size,string color,bool bold=true){
   using(var sf=new StringFormat(StringFormat.GenericTypographic))
   using(var b=new SolidBrush(C(color)))
   using(var font=new Font("Microsoft YaHei UI",size,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel)){
    sf.Alignment=sf.LineAlignment=StringAlignment.Center;
    g.DrawString(label,font,b,new PointF(x,y),sf);
   }
  }
  static void ModeTabs(Graphics g,int w,int y,Markers ui){
   bool n=ui!=null&&ui.Saved.Numbered;
   int x=w-Markers.TabsOffset, tab=Markers.TabWidth, map=w-Markers.MapOffset;
   Pill(g,x,y-12,2*tab,24,"1D1220");
   Pill(g,x+(n?tab:0)+1,y-11,tab-2,22,"FFA5CD");
   Center(g,"文字",x+tab/2,y,13,n?"F2B8D4":"4B1430");
   Center(g,"数字",x+tab+tab/2,y,13,n?"4B1430":"F2B8D4");
   if(ui!=null&&ui.Open)Pill(g,map+4,y-11,34,22,"74334F");
   Center(g,ui!=null&&ui.WriteFailed?"临时":"地图",map+21,y,12,ui!=null&&ui.WriteFailed?"FFC58C":"FFBDDA");
  }
  static void ToolIcon(Graphics g,int x,int y,int kind,bool active){
   Pill(g,x-12,y-12,24,24,kind==1&&active?"FFA4CA":"503047");
   using(var p=new Pen(C(!active?"9E7B90":kind==1?"45132C":"FFDBEC"),1.8f)){
    p.StartCap=p.EndCap=LineCap.Round;p.LineJoin=LineJoin.Round;
    if(kind==0){
     g.DrawPolygon(p,new[]{new Point(x-6,y+6),new Point(x-5,y+2),new Point(x+3,y-6),new Point(x+6,y-3),new Point(x-2,y+5)});
     g.DrawLine(p,x+1,y-4,x+4,y-1);
    }else if(kind==1)g.DrawLines(p,new[]{new Point(x-6,y),new Point(x-2,y+4),new Point(x+6,y-5)});
    else{g.DrawLine(p,x-4,y-4,x+4,y+4);g.DrawLine(p,x-4,y+4,x+4,y-4);}
   }
  }
  internal static void Board(Graphics g,int width,int offset,Markers panel,bool fields=false){
   var state=g.Save();g.TranslateTransform(0,offset);
   int center=width/2, mid=Markers.Mid;
   using(var p=new Pen(C("724159"),1))g.DrawLine(p,12,0,width-12,0);
   using(var p=new Pen(C("8A506C"),1.15f)){
    g.DrawEllipse(p,center-70,mid-70,140,140);p.DashStyle=DashStyle.Dot;
    g.DrawLine(p,Markers.Node(width,0),Markers.Node(width,4));
    g.DrawLine(p,Markers.Node(width,1),Markers.Node(width,3));
   }
   if(panel.Saved.Numbered){
    ToolIcon(g,width-21,20,panel.Editing?2:0,true);
    if(panel.Editing)ToolIcon(g,width-51,20,1,panel.Valid);
   }
   var nums=panel.Draft??panel.Saved.AllNumbers;
   for(int i=0;i<(panel.Saved.Numbered?9:5);i++){
    Point pt=Markers.Node(width,i);
    if(!panel.Saved.Numbered){
     Pill(g,pt.X-23,pt.Y-15,46,30,"FFD0E4");
     Center(g,panel.Saved.Label(i),pt.X,pt.Y,15,"4B1430");
     continue;
    }
    int n=nums[i];
    if(panel.Editing){
     bool invalid=panel.ErrorAt(i);
     var cell=new RectangleF(pt.X-17,pt.Y-16,34,32);
     using(var path=Box(cell,7))
     using(var b=new SolidBrush(DigitFill(n)))
     using(var pen=new Pen(C(invalid?"FF476F":n==0?"BD8FA7":"FFF0F6"),invalid?3:1)){
      if(n==0&&!invalid)pen.DashStyle=DashStyle.Dash;
      g.FillPath(b,path);g.DrawPath(pen,path);
     }
     if(!fields&&n!=0)Center(g,n.ToString(),pt.X,pt.Y-1,18,"321C2D");
     continue;
    }
    if(n==0)continue;
    int radius=i<5?18:13;
    using(var b=new SolidBrush(DigitFill(n)))
    using(var p=new Pen(C("FFE4F0"),1)){
     g.FillEllipse(b,pt.X-radius,pt.Y-radius,2*radius,2*radius);
     g.DrawEllipse(p,pt.X-radius,pt.Y-radius,2*radius,2*radius);
    }
    Center(g,n.ToString(),pt.X,pt.Y-1,i<5?19:15,"321C2D");
   }
   g.Restore(state);
  }
 }
}
