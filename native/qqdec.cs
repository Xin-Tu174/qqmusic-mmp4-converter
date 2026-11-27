// QQ 音乐 musicex 数据层解密（原生实现，供 Python 调用）
//
// 与 Python 参考实现（qmunlock/qmc2.py）逐位一致：
//   key 长度 > 300  → 分段「伪 RC4」（5120 字节一段，每段重算 skip）
//   key 长度 <= 300 → Map-XOR
// 前 128 字节始终走密钥表查找。
//
// 用法: qqdec.exe <inFile> <audioLength> <keyFile> <outFile>
//   audioLength 是要解密的音频字节数（不含 musicex footer）
//   keyFile     是派生好的原始密钥字节（Python 端 TEA 推导后落盘）
using System;
using System.Diagnostics;
using System.IO;

internal static class QQDec
{
    private const int SEG = 5120;
    private const int FIRST = 128;

    private static byte[] _key;
    private static int _n;
    private static byte[] _box0;
    private static uint _hash;

    private static void Init(byte[] key)
    {
        _key = key;
        _n = key.Length;
        _box0 = new byte[_n];
        for (int i = 0; i < _n; i++) _box0[i] = (byte)(i & 0xff);

        int j = 0;
        for (int i = 0; i < _n; i++)
        {
            j = (j + (_box0[i] & 0xff) + (_key[i % _n] & 0xff)) % _n;
            byte t = _box0[i];
            _box0[i] = _box0[j];
            _box0[j] = t;
        }

        uint h = 1;
        for (int i = 0; i < _n; i++)
        {
            uint v = _key[i];
            if (v == 0) continue;
            uint nxt = unchecked(h * v);
            if (nxt == 0 || nxt <= h) break;
            h = nxt;
        }
        _hash = h;
    }

    private static int SegSkip(long id)
    {
        int seed = _key[(int)(id % _n)] & 0xff;
        if (seed == 0) return 0;
        double ratio = (double)_hash / ((double)(id + 1) * (double)seed);
        long scaled = (long)Math.Truncate(ratio * 100.0);
        return (int)(scaled % _n);
    }

    private static void AInto(byte[] buf, int off, int length, long offset)
    {
        byte[] b = (byte[])_box0.Clone();
        int j = 0;
        int k = 0;
        int skipLen = (int)(offset % SEG) + SegSkip(offset / SEG);
        int i = -skipLen;
        while (i < length)
        {
            j = (j + 1) % _n;
            k = ((b[j] & 0xff) + k) % _n;
            byte t = b[j];
            b[j] = b[k];
            b[k] = t;
            if (i >= 0)
            {
                buf[off + i] ^= (byte)(b[((b[j] & 0xff) + (b[k] & 0xff)) % _n] & 0xff);
            }
            i++;
        }
    }

    private static void DecryptInto(byte[] buf, long off0)
    {
        long offset = off0;
        int to = buf.Length;
        int proc = 0;

        if (offset < FIRST)
        {
            int bs = Math.Min(to, FIRST - (int)offset);
            for (int i = 0; i < bs; i++)
            {
                buf[proc + i] ^= (byte)(_key[SegSkip(offset + i)] & 0xff);
            }
            offset += bs;
            to -= bs;
            proc += bs;
            if (to == 0) return;
        }

        if (offset % SEG != 0)
        {
            int bs = Math.Min(to, SEG - (int)(offset % SEG));
            AInto(buf, proc, bs, offset);
            offset += bs;
            to -= bs;
            proc += bs;
            if (to == 0) return;
        }

        while (to > SEG)
        {
            AInto(buf, proc, SEG, offset);
            offset += SEG;
            to -= SEG;
            proc += SEG;
        }
        if (to > 0) AInto(buf, proc, to, offset);
    }

    private static byte MapMask(int off0)
    {
        long off = off0;
        if (off > 0x7FFF) off %= 0x7FFF;
        int size = _key.Length;
        int idx = (int)((off * off + 71214) % size);
        byte v = _key[idx];
        int r = ((idx & 7) + 4) % 8;
        if (r == 0) return v;
        return (byte)(((v << r) | (v >> r)) & 0xff);
    }

    private static void MapDecrypt(byte[] buf)
    {
        for (int i = 0; i < buf.Length; i++) buf[i] ^= MapMask(i);
    }

    public static int Main(string[] args)
    {
        if (args.Length != 4)
        {
            Console.Error.WriteLine("usage: qqdec <inFile> <audioLength> <keyFile> <outFile>");
            return 2;
        }
        try
        {
            string inPath = args[0];
            long audioLen = long.Parse(args[1]);
            string keyPath = args[2];
            string outPath = args[3];

            byte[] key = File.ReadAllBytes(keyPath);
            if (key.Length == 0) throw new InvalidDataException("empty key");
            Init(key);

            using (FileStream fs = new FileStream(inPath, FileMode.Open, FileAccess.Read,
                                                  FileShare.Read, 1 << 16))
            {
                if (audioLen <= 0 || audioLen > fs.Length) audioLen = fs.Length;
                byte[] buf = new byte[audioLen];
                int read = 0;
                while (read < buf.Length)
                {
                    int got = fs.Read(buf, read, buf.Length - read);
                    if (got <= 0) break;
                    read += got;
                }
                if (read != buf.Length) Array.Resize(ref buf, read);

                if (key.Length > 300) DecryptInto(buf, 0);
                else MapDecrypt(buf);

                File.WriteAllBytes(outPath, buf);
            }
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("qqdec: " + ex.Message);
            return 1;
        }
    }
}