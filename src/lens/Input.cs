using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Globalization;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Row=System.Collections.Generic.Dictionary<string,object>;
namespace ZhaoyingHud {
 internal static class J {
  static JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength=3*1024*1024, RecursionLimit=38 };
  public static Row Parse(string text) {
   try{return json.DeserializeObject(text.TrimStart('\ufeff')) as Row;}catch{return null;}
  }
  public static object V(Row o,string k) {object v;return o!=null&&o.TryGetValue(k,out v)?v:null;}
  public static Row Obj(Row o,string k){return V(o,k) as Row;}
  public static string S(Row o,string k) {return Convert.ToString(V(o,k),CultureInfo.InvariantCulture)??"";}
  public static bool B(Row o,string k){return true.Equals(V(o,k));}
  public static double D(Row o,string k,double fallback=-1){
   double x;return double.TryParse(S(o,k),NumberStyles.Float,CultureInfo.InvariantCulture,out x)&&!double.IsInfinity(x)&&!double.IsNaN(x)?x:fallback;
  }
  public static IEnumerable<Row> Rows(Row o,string k){return (V(o,k) as object[]??new object[0]).OfType<Row>().Take(256);}
  public static long Time(Row o,string k){
   string s=S(o,k);double v;
   if(double.TryParse(s,NumberStyles.Float,CultureInfo.InvariantCulture,out v)&&v>1e9&&v<1e14)return (long)(v<1e11?v*1000:v);
   DateTimeOffset dt;
   if(!DateTimeOffset.TryParse(s,CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal,out dt))return 0;
   return Unix(dt.UtcDateTime);
  }
  public static long Unix(DateTime t){return t.Ticks/10000L-62135596800000L;}
  public static long Now(){return Unix(DateTime.UtcNow);}
  public static bool Fresh(long now,long t,long max){return t>0&&now>=t-1000&&now-t<=max;}
  public static bool SafeFile(string p){
   return !String.IsNullOrEmpty(p)&&File.Exists(p)&&(File.GetAttributes(p)&FileAttributes.ReparsePoint)==0;
  }
  public static bool SafeDir(string p){return !String.IsNullOrEmpty(p)&&Directory.Exists(p)&&(File.GetAttributes(p)&FileAttributes.ReparsePoint)==0;}
  public static string Local(string p){
   try{if(String.IsNullOrEmpty(p)||p.Length<3||!char.IsLetter(p[0])||p[1]!=':'||!(p[2]=='\\'||p[2]=='/'))return null;
    if(new DriveInfo(p.Substring(0,3)).DriveType!=DriveType.Fixed)return null;
    return Path.GetFullPath(p).TrimEnd('\\');}catch{return null;}
  }
  public static string Under(string root,string path){
   if(String.IsNullOrEmpty(root)||String.IsNullOrEmpty(path))return null;
   var p=Local(path);
   if(p==null||!p.StartsWith(root+"\\",StringComparison.OrdinalIgnoreCase))return null;
   string cursor=root;foreach(var part in p.Substring(root.Length+1).Split('\\')){
    cursor=Path.Combine(cursor,part);
    if(Directory.Exists(cursor)&& !SafeDir(cursor))return null;
   }
   return p;
  }
  public static FileStream Open(string p){return new FileStream(p,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);}
  public static Row FileDoc(string p,int max=262144){
   if(!SafeFile(p))return null;
   using(var f=Open(p)){
    if(f.Length<2||f.Length>max)return null;
    var data=new byte[(int)f.Length];int n=0;
    while(n<data.Length){var a=f.Read(data,n,data.Length-n);if(a<=0)break;n+=a;}
    if(f.Length!=n)return null;
    return Parse(Encoding.UTF8.GetString(data,0,n));
   }
  }
 }
 internal sealed class Sheet {
  public Row Doc; public long Written,Version;
  long ticks,len,check;
  public void Update(string dir,string name,long now,long maxAge){
   try{
    string p=Path.Combine(dir,name);
    var f=new FileInfo(p);
    if(!f.Exists||(f.Attributes&FileAttributes.ReparsePoint)!=0){Reset();return;}
    var t=f.LastWriteTimeUtc;
    if(!J.Fresh(now,J.Unix(t),maxAge)){Reset();return;}
    if(t.Ticks==ticks&&f.Length==len&&now<check&&Doc!=null)return;
    var d=J.FileDoc(p,3*1024*1024);
    if(d==null){Reset();return;}
    if(len!=f.Length||ticks!=t.Ticks||Doc==null||now>=check)Version++;
    len=f.Length;ticks=t.Ticks;Doc=d;Written=J.Unix(t);check=now+750;
   }catch{Reset();}
  }
  public void Reset(){if(Doc!=null)Version++;Doc=null;Written=ticks=len=check=0;}
 }
 internal sealed class Source {
  public string Capture="",Events="";
  public bool Packed;
  public static string Root(){
   string home=Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
   string data=Path.Combine(home,@"AppData\Local");
   return At(data);
  }
  internal static string At(string data){
   foreach(var location in new[]{Path.Combine(data,"战鉴"),Path.Combine(data,"ZhanJian"),Path.Combine(data,"YYLogs")}){
    if(!J.SafeDir(location))continue;
    var config=J.FileDoc(Path.Combine(location,"storage.json"));
    string root=J.S(config,"schema")=="yylogs.storage/1"?J.Local(J.S(config,"root")):null;
    foreach(var r in new[]{root,location}){
     if(r==null||!J.SafeDir(r))continue;
     var baseDir=Path.Combine(r,@"logs_research\manual_captures");
     if(!J.SafeDir(baseDir))continue;
     var active=J.FileDoc(Path.Combine(baseDir,"active_session.json"));
     var path=J.S(active,"folder");if(path.Length==0)continue;
     string session=J.Under(baseDir,Path.IsPathRooted(path)?path:Path.Combine(baseDir,path));
     if(session==null||!J.SafeDir(session))continue;
     var state=J.S(J.FileDoc(Path.Combine(session,"controller_status.json")),"state");
     if(state!="recording" && state!="preparing")continue;
     var packet=Path.Combine(session,"packet");if(!J.SafeDir(packet))continue;
     var service=J.FileDoc(Path.Combine(packet,"service.json"));
     if(service==null)continue;
     var sessions=Path.Combine(packet,"sessions");if(!J.SafeDir(sessions))continue;
     string latest=J.Under(sessions,J.S(service,"latestPath"));
     if(latest==null||!Path.GetFileName(latest).Equals("latest.json",StringComparison.OrdinalIgnoreCase))continue;
     string folder=Path.GetDirectoryName(latest);
     if(Path.GetFileName(folder)!="capture"||!J.SafeDir(folder)||!String.Equals(Path.GetDirectoryName(Path.GetDirectoryName(folder)),sessions,StringComparison.OrdinalIgnoreCase))continue;
     return folder;
    }
   }
   return "";
  }
  public void Locate(string offline){
   Capture=offline??Root();Events="";Packed=false;
   if(Capture=="")return;
   var root=Path.Combine(Capture,"battles");
   if(!J.SafeDir(root))return;
   long best=0;
   foreach(var b in Directory.EnumerateDirectories(root).Take(256)){
    if(!J.SafeDir(b))continue;
    var e=Path.Combine(b,"events");if(!J.SafeDir(e))continue;
    long t=Directory.GetCreationTimeUtc(e).Ticks;
    bool packed=false;
    foreach(var name in new[]{"buff-events.jsonl","action-events.jsonl","encounter-events.jsonl"}){
     var full=Path.Combine(e,name);
     if(File.Exists(full))t=Math.Max(t,File.GetLastWriteTimeUtc(full).Ticks);
     else if(File.Exists(full+".ylz")){t=Math.Max(t,File.GetLastWriteTimeUtc(full+".ylz").Ticks);if(name=="buff-events.jsonl")packed=true;}
    }
    if(t>best){best=t;Events=e;Packed=packed;}
   }
  }
 }
}

