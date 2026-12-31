using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Text;
using Row = System.Collections.Generic.Dictionary<string,object>;

namespace ZhaoyingHud {
  // Read the application's published buff or action journal. No file is held open
  // between polls, and an incomplete line or zlib frame never advances the cursor.
  internal sealed class BattleLog {
    const int MaxFrame = 8 * 1024 * 1024, MaxLine = 128 * 1024;
    const int WindowMs = 75000;
    readonly bool actions;
    public BattleLog(bool actionEvents=false){actions=actionEvents;}
    const uint Magic = 0x315a4c59; // YLZ1 (little endian)
    string path;
    long offset, created, size, modified;
    byte[] tail;
    readonly HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
    readonly Queue<string> recent = new Queue<string>();

    public void Clear() {
      path = null; offset = created = size = modified = 0;
      tail = null; seen.Clear(); recent.Clear();
    }

    bool Lost() { bool reset = path != null; Clear(); return reset; }

    public bool Read(string eventsDir, List<Row> rows, long now) {
      bool reset = false;
      try {
        if (!J.SafeDir(eventsDir)) return Lost();
        string name = Path.Combine(eventsDir, actions?"action-events.jsonl":"buff-events.jsonl");
        bool packed = !J.SafeFile(name);
        if (packed) name += ".ylz";
        if (!J.SafeFile(name)) return Lost();
        var f = new FileInfo(name);
        long stamp = f.LastWriteTimeUtc.Ticks, born = f.CreationTimeUtc.Ticks;
        if (path != null && (!String.Equals(path, name, StringComparison.OrdinalIgnoreCase)
            || created != born || f.Length < size)) reset = Lost();
        if (path != null && size == f.Length && stamp == modified) return reset;
        using (var file = J.Open(name)) {
          long bound = file.Length;
          if (path != null && (bound < offset || !SameTail(file))) reset = Lost();
          path = name; created = born;
          long prior = offset;
          if (packed) ReadPacked(file, bound, rows, now);
          else ReadPlain(file, bound, rows, now);
          if (prior != offset) {
            int count = (int)Math.Min(48L, offset);
            file.Position = offset - count;
            tail = new byte[count];
            if (file.Read(tail, 0, count) != count) tail = null;
          }
          // If work was capped, drain remaining records on the following tick.
          size = bound;
          modified = offset < bound && offset > prior ? 0 : stamp;
        }
      } catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (ArgumentException) { }
      return reset;
    }

    bool SameTail(Stream file) {
      if (tail == null) return true;
      file.Position = offset - tail.Length;
      for (int i = 0; i < tail.Length; i++) if (file.ReadByte() != tail[i]) return false;
      return true;
    }

    void ReadPlain(Stream file, long bound, List<Row> rows, long now) {
      if (bound <= offset) return;
      if (bound - offset > 4L * MaxFrame) {
        file.Position = bound - 4L * 1024 * 1024;
        while (file.Position < bound && file.ReadByte() != 10) {}
        offset = file.Position;
      }
      file.Position = offset;
      int len = (int)Math.Min(bound - offset, 1024 * 1024);
      byte[] bytes = new BinaryReader(file).ReadBytes(len);
      int used = Lines(bytes, false, rows, now);
      if (used == 0 && bytes.Length > MaxLine) used = bytes.Length;
      offset += used;
    }

    void ReadPacked(Stream file, long bound, List<Row> rows, long now) {
      file.Position = offset;
      var r = new BinaryReader(file);
      int work = 0;
      while (bound - offset >= 12 && work < 16 * 1024 * 1024) {
        if (r.ReadUInt32() != Magic) return;
        int encoded = r.ReadInt32(), decoded = r.ReadInt32();
        if (encoded < 7 || encoded > MaxFrame || decoded <= 0 || decoded > MaxFrame) return;
        if (bound - file.Position < encoded) return;
        long end = file.Position + encoded;
        // On a late launch skip historical frames without expanding them.
        if (bound - end > 3L * 1024 * 1024) {
          offset = file.Position = end; work += encoded; continue;
        }
        byte[] src = r.ReadBytes(encoded);
        if (src.Length != encoded) return;
        byte[] bytes = Inflate(src, decoded);
        if (bytes == null) return;
        Lines(bytes, true, rows, now);
        offset = end; work += encoded + decoded;
      }
    }

    // Framework DeflateStream accepts raw DEFLATE, so validate the zlib
    // wrapper and its Adler-32 separately, including the advertised size.
    static byte[] Inflate(byte[] src, int len) {
      if ((src[0] & 15) != 8 || src[0] > 0x78 || (src[1] & 32) != 0
          || (256 * src[0] + src[1]) % 31 != 0) return null;
      byte[] data = new byte[len];
      try {
        using (var stream = new MemoryStream(src, 2, src.Length - 6, false))
        using (var z = new DeflateStream(stream, CompressionMode.Decompress)) {
          int pos = 0;
          while (pos < len) {
            int n = z.Read(data, pos, len - pos);
            if (n <= 0) return null;
            pos += n;
          }
          if (z.ReadByte() != -1) return null;
        }
      } catch (InvalidDataException) { return null; }
      uint a = 1, b = 0;
      for (int i = 0; i < len;) {
        int stop = Math.Min(i + 5552, len);
        while (i < stop) { a += data[i++]; b += a; }
        a %= 65521; b %= 65521;
      }
      int k = src.Length - 4;
      return (b >> 8) == src[k] && (b & 255) == src[k+1] &&
             (a >> 8) == src[k+2] && (a & 255) == src[k+3] ? data : null;
    }

    int Lines(byte[] bytes, bool framed, List<Row> rows, long now) {
      int start = 0;
      for (int i = 0; i < bytes.Length || (framed && i == bytes.Length); i++) {
        if (i < bytes.Length && bytes[i] != 10) continue;
        int count = i - start;
        if (count > 0 && count <= MaxLine) {
          string line = Encoding.UTF8.GetString(bytes, start, count);
          string id=actions?"rawSkillId":"buffNo", prefix=actions?"228000":"2050";
          int at = line.IndexOf(actions?"\"rawSkillId\"":"\"buffNo\"", StringComparison.Ordinal);
          if (at >= 0 && line.IndexOf(prefix, at, Math.Min(32, line.Length - at), StringComparison.Ordinal) >= 0) {
            var row = J.Parse(line);
            if (row != null && J.S(row, id).StartsWith(prefix, StringComparison.Ordinal)
                && (!actions||J.S(row,"actionKind")=="cast")
                && J.Fresh(now, J.Time(row, "observedAt"), actions?120000:WindowMs)) {
              string key = J.S(row, "sequence") + "|" + J.S(row, "observedAt") + "|" +
                J.S(row, "targetActorHash") + "|" + J.S(row,id) + "|" +
                J.S(row, "kind") + "|" + J.S(row, "charge_level") + "|" + J.S(row, "buffInstanceHash");
              if (seen.Add(key)) {
                recent.Enqueue(key);
                if (recent.Count > 1024) seen.Remove(recent.Dequeue());
                rows.Add(row);
              }
            }
          }
        }
        start = i + 1;
      }
      return start;
    }
  }
}
