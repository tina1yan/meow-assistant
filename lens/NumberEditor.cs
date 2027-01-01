using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
namespace ZhaoyingHud {
 // Only this temporary, board-sized window accepts keyboard focus. The HUD
 // itself stays non-activating, and never listens for input outside the boxes.
 internal sealed class NumberEditor:Form {
  readonly Markers panel;
  readonly float scale;
  readonly Action changed;
  readonly ToolTip tips=new ToolTip{InitialDelay=300,ReshowDelay=90};
  readonly TextBox[] digits=new TextBox[9];
  readonly Font numberFont;
  int boardWidth;
  protected override bool ShowWithoutActivation{get{return true;}}
  int Px(float value){return (int)Math.Round(value*scale);}
  public NumberEditor(Markers markers,float dpi,Action onChange){
   panel=markers;scale=dpi;changed=onChange;
   Text="照影 · 编辑标点";FormBorderStyle=FormBorderStyle.None;
   AutoScaleMode=AutoScaleMode.None;StartPosition=FormStartPosition.Manual;
   ShowInTaskbar=false;TopMost=true;DoubleBuffered=true;BackColor=Theme.C("291B28");
   numberFont=new Font("Microsoft YaHei UI",18*scale,FontStyle.Bold,GraphicsUnit.Pixel);
   int[] order={0,2,4,6,8,1,5,7,3};
   string[] labels={"左上","右上","中央","左下","右下","上","右","下","左"};
   for(int i=0;i<digits.Length;i++){
    int slot=i,n=panel.Draft[i];
    var box=new TextBox{
     BorderStyle=BorderStyle.None,MaxLength=1,ShortcutsEnabled=false,ImeMode=ImeMode.Disable,
     TextAlign=HorizontalAlignment.Center,Font=numberFont,Width=Px(25),
     AccessibleName=labels[i]+(i<5?"镜位":"辅助位"),TabIndex=order[i],
     BackColor=Theme.DigitFill(n),ForeColor=Theme.C(n==0?"FFE4F1":"321C2D"),
     Text=n==0?"":n.ToString()
    };
    box.Enter+=delegate{box.SelectAll();Invalidate();};
    box.MouseUp+=delegate{box.SelectAll();};
    box.KeyPress+=delegate(object sender,KeyPressEventArgs e){
     if(e.KeyChar>='1'&&e.KeyChar<='9'){
      e.Handled=true;box.Text=e.KeyChar.ToString();box.SelectAll();
     }else if(e.KeyChar=='0'||e.KeyChar=='\b'){e.Handled=true;box.Clear();}
     else if(!Char.IsControl(e.KeyChar))e.Handled=true;
    };
    box.KeyDown+=delegate(object sender,KeyEventArgs e){
     if(e.KeyCode==Keys.Delete){box.Clear();e.SuppressKeyPress=true;}
    };
    box.TextChanged+=delegate{
     if(!panel.Editing)return;
     int val=box.Text.Length==1?box.Text[0]-'0':0;
     if(val<0||val>9){box.Clear();return;}
     panel.SetDigit(slot,val);
     box.BackColor=Theme.DigitFill(val);
     box.ForeColor=Theme.C(val==0?"FFE4F1":"321C2D");
     Invalidate();
    };
    digits[i]=box;Controls.Add(box);
    tips.SetToolTip(box,box.AccessibleName+(i<5?"":" · 可留空"));
   }
  }
  public void Place(Point origin,int width,int offset){
   var bounds=new Rectangle(origin.X,origin.Y+(int)Math.Ceiling(offset*scale),
      (int)Math.Ceiling(width*scale),(int)Math.Ceiling((offset+Markers.Extra)*scale)-(int)Math.Ceiling(offset*scale));
   if(Bounds!=bounds)Bounds=bounds;
   if(boardWidth==width)return;
   boardWidth=width;
   var old=Region;Region=Theme.RegionFor(Width,Height,scale);if(old!=null)old.Dispose();
   for(int i=0;i<digits.Length;i++){
    Point p=Markers.Node(width,i);var b=digits[i];
    b.Location=new Point(Px(p.X)-b.Width/2,Px(p.Y)-b.Height/2);
   }
   Invalidate();
  }
  public void StartEditing(){Activate();digits[0].Focus();digits[0].SelectAll();}
  protected override void OnPaint(PaintEventArgs e){
   if(!panel.Editing)return;
   var g=e.Graphics;g.SmoothingMode=SmoothingMode.AntiAlias;
   g.ScaleTransform(scale,scale);
   using(var background=new LinearGradientBrush(new RectangleF(0,0,boardWidth,Markers.Extra),
    Theme.C("31202F"),Theme.C("211821"),18f))g.FillRectangle(background,0,0,boardWidth,Markers.Extra);
   Theme.Board(g,boardWidth,0,panel,true);
   for(int i=0;i<9;i++)if(digits[i].Focused){
    var p=Markers.Node(boardWidth,i);
    using(var pen=new Pen(Theme.C("FFADCE"),1.4f))g.DrawLine(pen,p.X-10,p.Y+19,p.X+10,p.Y+19);
   }
  }
  void Finish(bool save){
   if(save)panel.SaveEdit();else panel.Cancel();
   if(panel.Editing){
    for(int i=0;i<9;i++)if(panel.ErrorAt(i)){digits[i].Focus();digits[i].SelectAll();break;}
    tips.Show(panel.Valid?"保存失败，请重试":"镜位必填，编号不能重复",this,Px(8),Px(7),1800);
    Invalidate();return;
   }
   changed();
  }
  protected override bool ProcessCmdKey(ref Message msg,Keys keys){
   if(keys==Keys.Escape||keys==(Keys.Alt|Keys.F4)){Finish(false);return true;}
   if(keys==Keys.Enter){Finish(true);return true;}
   return base.ProcessCmdKey(ref msg,keys);
  }
  int ActionAt(MouseEventArgs e){
   float x=e.X/scale,y=e.Y/scale;
   return Markers.Icon(x,y,boardWidth-21)?2:Markers.Icon(x,y,boardWidth-51)?1:0;
  }
  protected override void OnMouseMove(MouseEventArgs e){
   int action=ActionAt(e);
   Cursor=action==0?Cursors.Default:Cursors.Hand;
   var tip=action==2?"取消":action==1?(panel.Valid?"保存":"镜位必填，编号不能重复"):"";
   if(tips.GetToolTip(this)!=tip)tips.SetToolTip(this,tip);
  }
  protected override void OnMouseDown(MouseEventArgs e){
   if(e.Button!=MouseButtons.Left)return;
   int action=ActionAt(e);
   if(action!=0){Finish(action==1);return;}
   for(int i=0;i<digits.Length;i++){
    var p=Markers.Node(boardWidth,i);
    if(Math.Abs(e.X/scale-p.X)<=17&&Math.Abs(e.Y/scale-p.Y)<=16){
     digits[i].Focus();digits[i].SelectAll();return;
    }
   }
  }
  protected override void Dispose(bool disposing){
   if(disposing){tips.Dispose();numberFont.Dispose();}
   base.Dispose(disposing);
  }
 }
}
