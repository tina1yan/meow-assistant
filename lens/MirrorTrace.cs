using System;
using System.IO;
using System.Text;
using System.Globalization;

namespace ZhaoyingHud {
 // Compact local diagnostics for a changing board. No actor IDs, player
 // names, positions, raw events or session identifiers are recorded.
 internal sealed class MirrorTrace {
  const int Limit=192*1024;
  readonly string folder;
  string previous="";
  long started;
  bool disabled;
  public MirrorTrace(){
   var root=J.Local(Environment.GetEnvironmentVariable("MEOW_HOME"));
   if(root!=null)folder=Path.Combine(root,"lens");
  }
  static string Faces(int[] slots){
   var chars=new StringBuilder();
   foreach(int n in slots)chars.Append(n<0?'?':(char)('0'+n));
   return chars.ToString();
  }
  static string Flags(bool[] items){
   var chars=new StringBuilder();
   foreach(bool flag in items)chars.Append(flag?'1':'0');
   return chars.ToString();
  }
  public void Observe(Frame frame,long now,long begin,long opened,long published){
   if(folder==null||disabled)return;
   var m=frame.Map;
   if(m==null&&started==0)return;
   long at=opened>0?opened:started;
   if(at<=0||begin<=0||now<at)return;
   string state=m==null?"镜位结束":String.Join("\t",new[]{
    frame.CatLabel,frame.Done?"已通":frame.Main,
    Faces(m.Faces),Faces(frame.Counts),Flags(m.Fog),Flags(m.Locked),
    m.Dual?"双":"单",m.Moving?"已出发":"未出发",
    frame.Next==null?"-":Faces(frame.Next.Counts),Flags(m.Turning),frame.Pending?"1":"0"});
   if(started==at&&state==previous)return;
   previous=state;started=m==null?0:at;
   try{
    if(!J.SafeDir(folder))return;
    string file=Path.Combine(folder,"mirror-steps-v2.tsv");
    bool exists=File.Exists(file);
    if(exists&&!J.SafeFile(file))return;
    if(exists&&new FileInfo(file).Length>Limit){
     string backup=Path.Combine(folder,"mirror-steps-v2.previous.tsv");
     if(File.Exists(backup)&&!J.SafeFile(backup))return;
     if(File.Exists(backup))File.Replace(file,backup,null);
     else File.Move(file,backup);
     exists=false;
    }
    using(var fs=new FileStream(file,exists?FileMode.Append:FileMode.CreateNew,FileAccess.Write,FileShare.Read))
    using(var w=new StreamWriter(fs,new UTF8Encoding(false))){
     if(fs.Length==0)w.WriteLine("时间UTC\t战斗毫秒\t本轮毫秒\t快照毫秒前\t猫\t提示\t朝向\t剩余转数\t雾\t尚需通过\t模式\t出发\t第二路\t转动\t保留上一步");
     var stamp=new DateTime(621355968000000000L+now*10000,DateTimeKind.Utc);
     string stats=m!=null?state:"-\t镜位结束\t-\t-\t-\t-\t-\t-\t-\t-\t-";
     w.WriteLine(stamp.ToString("yyyy-MM-ddTHH:mm:ss.fffZ",CultureInfo.InvariantCulture)+"\t"+
      (now-begin)+"\t"+(now-at)+"\t"+(published>0?now-published:-1)+"\t"+stats);
    }
   }catch(IOException){disabled=true;}
    catch(UnauthorizedAccessException){disabled=true;}
    catch(ArgumentException){disabled=true;}
    catch(NotSupportedException){disabled=true;}
    catch(System.Security.SecurityException){disabled=true;}
  }
 }
}
