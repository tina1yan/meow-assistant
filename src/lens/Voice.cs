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
 // Sample the currently visible cue on every UI tick. A rate-limited cue is
 // retried even when the frame is unchanged; a superseded one is never queued.
 internal sealed class VoiceGate {
  const int IntervalMs=180,RotationGraceMs=100;
  string last="";
  long playedAt,rotatingSince=-1;
  bool active;
  string Stop(){
   if(!active)return null;
   active=false;return "";
  }
  // null leaves playback alone, "" stops it, any other string replaces it.
  public string Step(string key,bool rotating,long now){
   if(rotating){
    if(rotatingSince<0)rotatingSince=now;
    // A transient rotation is not a round reset. Keep the last issued
    // instruction for deduplication and the eventual "path complete" cue.
    return now-rotatingSince>=RotationGraceMs?Stop():null;
   }
   rotatingSince=-1;
   if(String.IsNullOrEmpty(key)){last="";return Stop();}
   if(key==last||key=="15"&&last=="")return null;
   if(last!=""&&key!="15"&&now-playedAt<IntervalMs)return null;
   last=key;playedAt=now;active=true;
   return key;
  }
 }
 internal sealed class Voice : IDisposable {
  readonly Dictionary<int,byte[]> clips=new Dictionary<int,byte[]>();
  SoundPlayer player=new SoundPlayer();
  MemoryStream audio;
  readonly VoiceGate gate=new VoiceGate();
  string spokenLane="";
  internal static int CatClip(string tint){
   switch(tint){
    case "FFDC78":return 26;case "83CDFF":return 23;
    case "FF888C":return 24;case "A1EAC3":return 25;
   }
   return 0;
  }
  readonly System.Diagnostics.Stopwatch clock=System.Diagnostics.Stopwatch.StartNew();
  public Voice(){
   foreach(int n in new int[]{0,1,2,3,4,5,6,7,8,9,11,12,13,14,15,18,19,20,21,23,24,25,26}){
    using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("v"+n+".wav")){
     if(stream==null)continue;
     using(var rd=new BinaryReader(stream)){
      var b=rd.ReadBytes((int)stream.Length);
      int start=46,end=b.Length;
      while(start+2<end&&Math.Abs((int)BitConverter.ToInt16(b,start))<100)start+=2;
      while(end>start+2&&Math.Abs((int)BitConverter.ToInt16(b,end-2))<100)end-=2;
      start=Math.Max(46,start-560);end=Math.Min(b.Length,end+820);
      clips[n]=b.Skip(start).Take(end-start).ToArray();
     }
    }
   }
  }
  public void Change(Frame frame,bool muted){
   if(muted||frame.Lane==""&&!frame.Pending)spokenLane="";
   if(!muted&&frame.Orders&&spokenLane!=""&&spokenLane!=frame.Lane)gate.Step("",false,clock.ElapsedMilliseconds);
   bool pending=frame.Pending||(!frame.Quiet&&frame.Main=="");
   string key=gate.Step(muted?"":frame.Sound,!muted&&pending,clock.ElapsedMilliseconds);
   if(key==null)return;
   try{
    player.Stop();
    if(key=="")return;
    if(frame.Orders&&spokenLane!=frame.Lane){
     int color=frame.Map!=null&&!frame.Map.Dual?0:CatClip(frame.Tint);
     if(color>0&&clips.ContainsKey(color))key=color+","+key;
     spokenLane=frame.Lane;
    }
    var samples=key.Split(',').Select(x=>clips[int.Parse(x)]).ToArray();
    if(audio!=null)audio.Dispose();audio=new MemoryStream();
    int size=samples.Sum(i=>i.Length+480);
    using(var w=new BinaryWriter(audio,System.Text.Encoding.ASCII,true)){
     w.Write(0x46464952);w.Write(36+size);w.Write(0x45564157);w.Write(0x20746d66);
     w.Write(16);w.Write((short)1);w.Write((short)1);w.Write(17200);w.Write(34400);w.Write((short)2);w.Write((short)16);
     w.Write(0x61746164);w.Write(size);foreach(var s in samples){w.Write(s);w.Write(new byte[480]);}
    }
    audio.Position=0;player.Stream=audio;player.Load();player.Play();
   }catch{}
  }
  public void Dispose(){player.Stop();player.Dispose();if(audio!=null)audio.Dispose();}
 }
}
