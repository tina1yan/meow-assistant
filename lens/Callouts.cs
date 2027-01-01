using System;
using System.Globalization;
using System.IO;
using System.Text;

namespace ZhaoyingHud {
  // Five mirrors (NW, NE, center, SW, SE), then optional markers (N, E, S, W).
  internal sealed class Callouts {
    const int Mirrors=5, Slots=9;
    static readonly int[] DefaultNumbers = {1,2,5,4,3,0,0,0,0};
    static readonly string[] Locations = {"左上","右上","中央","左下","右下"};
    static readonly int[] LocationClips = {18,19,0,21,20};
    readonly bool numbered;
    readonly int[] numbers;

    public bool Numbered { get { return numbered; } }
    public int[] Numbers { get {
      var result=new int[Mirrors];
      Array.Copy(numbers,result,Mirrors);
      return result;
    } }
    public int[] AllNumbers { get { return (int[])numbers.Clone(); } }

    public Callouts(bool numbered,int[] numbers) {
      this.numbered=numbered;
      var copy=new int[Slots];
      if(numbers!=null && (numbers.Length==Mirrors || numbers.Length==Slots))
        Array.Copy(numbers,copy,numbers.Length);
      this.numbers=IsValid(copy)?copy:(int[])DefaultNumbers.Clone();
    }
    public static bool IsValid(int[] values) {
      if(values==null || (values.Length!=Mirrors && values.Length!=Slots))return false;
      int used=0;
      for(int i=0;i<values.Length;i++) {
        int n=values[i];
        if(n==0 && i>=Mirrors)continue;
        if(n<1 || n>9 || (used&(1<<n))!=0)return false;
        used|=1<<n;
      }
      return true;
    }
    public Callouts Mode(bool numbered) {
      return this.numbered==numbered ? this : new Callouts(numbered,numbers);
    }
    public Callouts Swap(int slot1,int slot2) {
      if(slot1<0 || slot1>=Slots || slot2<0 || slot2>=Slots || numbers[slot1]==numbers[slot2])return this;
      if((slot1<Mirrors && numbers[slot2]==0)||(slot2<Mirrors && numbers[slot1]==0))return this;
      int[] swapped=AllNumbers;
      swapped[slot1]=numbers[slot2];
      swapped[slot2]=numbers[slot1];
      return new Callouts(numbered,swapped);
    }
    public string Label(int slot) {
      if(slot<0 || slot>=Mirrors)return "—";
      return numbered ? numbers[slot].ToString(CultureInfo.InvariantCulture)+"号" : Locations[slot];
    }
    public int Clip(int slot) {
      if(slot<0 || slot>=Mirrors)return -1;
      return numbered ? numbers[slot] : LocationClips[slot];
    }

    // A four-byte ASCII header and either five or nine digits, e.g. ZY1B12543.
    public static Callouts Load(string path) {
      var fallback=new Callouts(true,null);
      if(String.IsNullOrWhiteSpace(path))return fallback;
      try {
        string full=Path.GetFullPath(path);
        var attributes=File.GetAttributes(full);
        if((attributes&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=0)return fallback;
        byte[] data;
        using(var stream=new FileStream(full,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete)) {
          long size=stream.Length;
          if(size!=4+Mirrors && size!=4+Slots)return fallback;
          data=new byte[(int)size];
          int index=0;
          while(index<data.Length) {
            int read=stream.Read(data,index,data.Length-index);
            if(read==0)return fallback;
            index+=read;
          }
        }
        string row=Encoding.ASCII.GetString(data);
        if(!row.StartsWith("ZY1",StringComparison.Ordinal) || (row[3]!='A' && row[3]!='B'))return fallback;
        var slots=new int[row.Length-4];
        for(int i=0;i<slots.Length;i++)slots[i]=row[i+4]-'0';
        return IsValid(slots) ? new Callouts(row[3]=='B',slots) : fallback;
      } catch(IOException) { return fallback; }
        catch(ArgumentException) { return fallback; }
        catch(NotSupportedException) { return fallback; }
        catch(UnauthorizedAccessException) { return fallback; }
        catch(System.Security.SecurityException) { return fallback; }
    }

    public bool Save(string path) {
      if(String.IsNullOrWhiteSpace(path))return false;
      string ownedTemp=null;
      try {
        string full=Path.GetFullPath(path), parent=Path.GetDirectoryName(full);
        if(String.IsNullOrEmpty(parent) || String.IsNullOrEmpty(Path.GetFileName(full)) || Directory.Exists(full))return false;
        if(File.Exists(full)&&(File.GetAttributes(full)&FileAttributes.ReparsePoint)!=0)return false;
        Directory.CreateDirectory(parent);
        string temp=Path.Combine(parent,".zy-"+Guid.NewGuid().ToString("N")+".tmp");
        using(var stream=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
          ownedTemp=temp;
          byte[] header=Encoding.ASCII.GetBytes(numbered?"ZY1B":"ZY1A");
          stream.Write(header,0,header.Length);
          int count=Mirrors;
          for(int i=Mirrors;i<Slots;i++)if(numbers[i]!=0){count=Slots;break;}
          for(int i=0;i<count;i++)stream.WriteByte((byte)('0'+numbers[i]));
          stream.Flush(true);
        }
        if(File.Exists(full))File.Replace(temp,full,null);
        else File.Move(temp,full);
        ownedTemp=null;
        return true;
      } catch(IOException) { return false; }
        catch(ArgumentException) { return false; }
        catch(NotSupportedException) { return false; }
        catch(UnauthorizedAccessException) { return false; }
        catch(System.Security.SecurityException) { return false; }
      finally {
        if(ownedTemp!=null) {
          try { File.Delete(ownedTemp); }
          catch(IOException) { }
          catch(UnauthorizedAccessException) { }
          catch(System.Security.SecurityException) { }
        }
      }
    }
  }
}
