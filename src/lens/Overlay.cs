using System;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace ZhaoyingHud {
 internal sealed class Overlay:Form {
  static readonly string Home=Path.Combine(Environment.GetEnvironmentVariable("MEOW_HOME")??Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"MeowAssistant"),"lens");
  static readonly string PositionFile=Path.Combine(Home,"Zhaoying-position.txt");
  readonly Markers panel=new Markers(Path.Combine(Home,"Zhaoying-points.txt"));
  readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();
  readonly ToolTip tips=new ToolTip{InitialDelay=320,ReshowDelay=100};
  readonly LensFeed reader=new LensFeed();
  readonly Voice voice=new Voice();
  volatile bool done;
  volatile Frame incoming=new Frame("等记录");
  Frame showing=new Frame("等记录"),original=new Frame("等记录");
  NumberEditor editor;
  static readonly string ViewFile=Path.Combine(Home,"Meow-view.txt");
  float scale,desktopScale;
  DateTime seenView;
  int viewFrame;
  void LoadView(){
   try{
    if(!J.SafeFile(ViewFile)||new FileInfo(ViewFile).Length>64)return;
    var parts=File.ReadAllText(ViewFile,Encoding.ASCII).Split(',');
    int percent,alpha;
    if(parts.Length!=2||!Int32.TryParse(parts[0],out percent)||!Int32.TryParse(parts[1],out alpha))return;
    scale=desktopScale*Math.Max(75,Math.Min(160,percent))/100f;
    Opacity=Math.Max(30,Math.Min(100,alpha))/100.0;
    anchor=InitialPosition();seenView=File.GetLastWriteTimeUtc(ViewFile);
   }catch(IOException){}catch(UnauthorizedAccessException){}
  }
  void WatchView(){
   if(held||panel.Editing||++viewFrame<25)return;
   viewFrame=0;
   try{
    if(File.GetLastWriteTimeUtc(ViewFile)!=seenView&&File.Exists(ViewFile)){
      LoadView();SizeFor();Invalidate();
    }
   }catch(IOException){}catch(UnauthorizedAccessException){}
  }
  bool muted=true,expanded,held;
  Point grip,anchor;

  // Only the draft editor opened with the pencil can accept keyboard focus.
  protected override bool ShowWithoutActivation {get{return true;}}
  protected override CreateParams CreateParams {
   get {var cp=base.CreateParams;cp.ExStyle|=0x08000000|0x00000080;return cp;}
  }
  protected override void WndProc(ref Message m) {
   if(m.Msg==0x21){m.Result=(IntPtr)3;return;}
   base.WndProc(ref m);
  }
  public Overlay() {
   Text="喵喵小助手 · 独立版转镜";
   FormBorderStyle=FormBorderStyle.None;StartPosition=FormStartPosition.Manual;
   AutoScaleMode=AutoScaleMode.None;ShowInTaskbar=false;TopMost=true;
   DoubleBuffered=true;BackColor=Theme.C("352131");
   using(var g=Graphics.FromHwnd(IntPtr.Zero))scale=Math.Max(1f,Math.Min(2.5f,g.DpiX/96f));
   desktopScale=scale;anchor=InitialPosition();LoadView();
   SizeFor();
   timer.Interval=20;
   timer.Tick+=delegate{
    WatchView();
    Frame next=incoming;
    if(!ReferenceEquals(original,next)){
     int interval=next.Map==null?20:15;
     if(timer.Interval!=interval)timer.Interval=interval;
     bool changed=next.Key!=original.Key||next.Lane!=original.Lane||next.Tint!=original.Tint||
                  next.Sound!=original.Sound||next.Done!=original.Done;
     original=next;
     if(changed){Present(false);return;}
    }
    voice.Change(showing,muted);
   };
   Shown+=delegate{
    timer.Start();
    var worker=new Thread(ReadLoop){IsBackground=true,Name="喵喵小助手 · 镜位"};
    worker.Start();
   };
   FormClosed+=delegate{
    done=true;timer.Stop();timer.Dispose();tips.Dispose();voice.Dispose();
    if(editor!=null)editor.Dispose();
   };
  }
  static Point InitialPosition(){
   try{
    if(J.SafeFile(PositionFile)&&new FileInfo(PositionFile).Length<64){
     string[] parts=File.ReadAllText(PositionFile,Encoding.ASCII).Split(',');
     int x,y;
     if(parts.Length==2&&Int32.TryParse(parts[0],out x)&&Int32.TryParse(parts[1],out y)){
      var p=new Point(x,y);
      foreach(var screen in Screen.AllScreens)if(screen.WorkingArea.Contains(p))return p;
     }
    }
   }catch(IOException){}catch(UnauthorizedAccessException){}
   var b=Screen.PrimaryScreen.WorkingArea;
   return new Point(b.Left+(int)(b.Width*.63),b.Top+(int)(b.Height*.15));
  }
  void SavePosition(){
   try{
    if(File.Exists(PositionFile)&&!J.SafeFile(PositionFile))return;
    File.WriteAllText(PositionFile,anchor.X+","+anchor.Y,Encoding.ASCII);
   }catch(IOException){}catch(UnauthorizedAccessException){}
  }
  static Point Fit(Point p,int width,int height){
   Rectangle b=Screen.FromPoint(p).WorkingArea;
   return new Point(Math.Max(b.Left,Math.Min(p.X,b.Right-width)),Math.Max(b.Top,Math.Min(p.Y,b.Bottom-height)));
  }
  void SizeFor(){
   Size s=Theme.Layout(showing,expanded,panel);
   int w=(int)Math.Ceiling(s.Width*scale),h=(int)Math.Ceiling(s.Height*scale);
   Point p=Fit(anchor,w,h);
   bool resize=Width!=w||Height!=h;
   if(resize||Location!=p)SetBounds(p.X,p.Y,w,h);
   if(resize||Region==null){
    var old=Region;
    Region=Theme.RegionFor(w,h,scale);
    if(old!=null)old.Dispose();
   }
  }
  void SyncEditor(){
   if(!panel.Editing){
    if(editor!=null){var old=editor;editor=null;old.Dispose();}
    return;
   }
   bool first=editor==null;
   if(first){
    tips.SetToolTip(this,null);
    editor=new NumberEditor(panel,scale,delegate{Present(true);});
   }
   var s=Theme.Layout(showing,expanded);
   editor.Place(Location,s.Width,s.Height);
   if(first){editor.Show(this);editor.StartEditing();}
  }
  void Present(bool modeChange){
   var frame=original.Label(panel.Saved);
   if(modeChange&&frame.Sound!=showing.Sound)voice.Change(showing,true);
   showing=frame;
   SizeFor();SyncEditor();Invalidate();voice.Change(showing,muted);
  }
  void ReadLoop(){
   while(!done){
    if(reader.Ended){try{BeginInvoke(new Action(Close));}catch(InvalidOperationException){} return;}
    try{incoming=reader.Poll(J.Now());}
    catch{reader.Reset();incoming=new Frame("等记录");Thread.Sleep(240);}
    Thread.Sleep(incoming.Map!=null?15:incoming.Ready?45:110);
   }
  }
  protected override void OnPaint(PaintEventArgs e){
   Theme.Draw(e.Graphics,showing,scale,muted,panel,expanded);
  }
  protected override void OnMouseDown(MouseEventArgs e){
   if(e.Button!=MouseButtons.Left)return;
   float x=e.X/scale,y=e.Y/scale;
   var s=Theme.Layout(showing,expanded);
   tips.SetToolTip(this,null);
   if(y<35){
    if(x>=s.Width-30){Close();return;}
    if(x>=s.Width-59){
     if(!expanded){expanded=true;Present(false);}
     else {muted=!muted;voice.Change(showing,muted);Invalidate();}
     return;
    }
    if(expanded&&x<=31){panel.Close();expanded=false;Present(false);return;}
   }
   if(expanded&&panel.Handle(x,y,s.Width,s.Height)){Present(true);return;}
   held=true;grip=e.Location;Capture=true;
  }
  protected override void OnMouseMove(MouseEventArgs e){
   if(held&&e.Button==MouseButtons.Left){
    Point p=PointToScreen(e.Location);
    Location=anchor=Fit(new Point(p.X-grip.X,p.Y-grip.Y),Width,Height);
    if(editor!=null)SyncEditor();
    return;
   }
   float x=e.X/scale,y=e.Y/scale;
   var s=Theme.Layout(showing,expanded);
   string tip="";
   if(y<35){
    if(x>=s.Width-30)tip="关闭";
    else if(x>=s.Width-59)tip=!expanded?"展开":muted?"开启语音":"静音";
    else if(expanded&&x<=31)tip="收起";
    else if(expanded&&x>=s.Width-Markers.TabsOffset)
     tip=x>=s.Width-Markers.MapOffset?(panel.Open?"收起地图":"打开地图"):x>=s.Width-Markers.TabsOffset+Markers.TabWidth?"数字标点":"文字标点";
   }else if(expanded&&panel.Open&&panel.Saved.Numbered&&!panel.Editing&&Markers.Icon(x,y-s.Height,s.Width-21))tip="编辑标点";
   Cursor=tip.Length>0?Cursors.Hand:Cursors.Default;
   if(tips.GetToolTip(this)!=tip)tips.SetToolTip(this,tip);
  }
  protected override void OnMouseUp(MouseEventArgs e){
   if(!held||e.Button!=MouseButtons.Left)return;
   held=false;Capture=false;SavePosition();
  }
  protected override void OnMouseCaptureChanged(EventArgs e){
   if(!Capture)held=false;
   base.OnMouseCaptureChanged(e);
  }
 }
 internal static class Boot {
  // The window belongs to the desktop process that created the pipe.
  // A child must not remain on screen when the parent is no longer alive.
  static void FollowParent() {
   int pid;
   if(Environment.GetEnvironmentVariable("MEOW_PIPE")!="1")return;
   if(!int.TryParse(Environment.GetEnvironmentVariable("MEOW_OWNER"),out pid)||pid<=0)return;
   new Thread(delegate(){
    try{
     using(var parent=System.Diagnostics.Process.GetProcessById(pid))parent.WaitForExit();
    }catch(ArgumentException){}catch(InvalidOperationException){}
    catch(System.ComponentModel.Win32Exception){return;}
    Environment.Exit(0);
   }){IsBackground=true,Name="喵喵 · 主窗口"}.Start();
  }
  [STAThread] public static void Main(string[] args){
   FollowParent();
   if(args.Length==1&&args[0]=="--self-test"){
    if(Environment.GetEnvironmentVariable("MEOW_PIPE")!="1"){Environment.Exit(65);return;}
    var test=new LensFeed();
    long end=J.Now()+5000;
    bool seen=false;
    while(J.Now()<end) {
     var answer=test.Poll(J.Now());
     if(answer.Main=="双猫先送")seen=true;
     if(test.Ended){Environment.Exit(seen?0:66);return;}
     Thread.Sleep(15);
    }
    Environment.Exit(seen?68:67);return;
   }
   AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling",false);
   AppContext.SetSwitch("Switch.System.IO.BlockLongPaths",false);
   Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
   bool created;
   using(var one=new Mutex(true,@"Local\喵喵小助手 · 独立版转镜",out created)){
    if(!created)return;
    try{Application.Run(new Overlay());}
    finally{one.ReleaseMutex();}
   }
  }
 }
}
