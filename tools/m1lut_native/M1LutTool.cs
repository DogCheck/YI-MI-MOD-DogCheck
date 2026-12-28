using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace M1LutNative
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            if (args.Length > 0 && args[0] == "--cli")
            {
                try
                {
                    return RunCli(args, 1);
                }
                catch (Exception ex)
                {
                    TryWriteError(ex.Message);
                    return 1;
                }
            }

            bool smoke = false;
            List<string> initial = new List<string>();
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--smoke-gui") smoke = true;
                else initial.Add(args[i]);
            }

            Application.Run(new MainForm(initial.ToArray(), smoke));
            return 0;
        }

        private static void TryWriteError(string text)
        {
            try { Console.Error.WriteLine("ERROR: " + text); }
            catch { }
        }

        private static int RunCli(string[] args, int start)
        {
            string output = null;
            string existing = null;
            List<string> inputs = new List<string>();
            for (int i = start; i < args.Length; i++)
            {
                if (args[i] == "--out")
                {
                    if (i + 1 >= args.Length) throw new ArgumentException("--out 后面需要输出路径。");
                    output = args[++i];
                }
                else if (args[i] == "--append")
                {
                    if (i + 1 >= args.Length) throw new ArgumentException("--append 后面需要现有 M1LUT.BIN 路径。");
                    existing = args[++i];
                }
                else
                {
                    inputs.Add(args[i]);
                }
            }
            if (output == null) output = Path.Combine(Environment.CurrentDirectory, "M1LUT.BIN");
            List<string> files = LutEngine.CollectInputs(inputs);
            if (existing == null)
            {
                LutEngine.ConvertFiles(files, output, null);
            }
            else
            {
                LutEngine.ConvertAppend(existing, files, output, null);
            }
            return 0;
        }
    }

    internal sealed class Cube3D
    {
        public readonly int Size;
        public readonly double[] Lo;
        public readonly double[] Hi;
        private readonly double[] _data;

        public Cube3D(int size, double[] data, double[] lo, double[] hi)
        {
            Size = size;
            _data = data;
            Lo = lo;
            Hi = hi;
        }

        public static Cube3D Read(string path)
        {
            string text = File.ReadAllText(path, new UTF8Encoding(false, false));
            int size = 0;
            double[] lo = { 0.0, 0.0, 0.0 };
            double[] hi = { 1.0, 1.0, 1.0 };
            List<double> rows = new List<double>();
            string[] lines = text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
            for (int lineNo = 0; lineNo < lines.Length; lineNo++)
            {
                string line = lines[lineNo].Trim();
                if (line.Length == 0 || line[0] == '#') continue;
                if (line.StartsWith("TITLE", StringComparison.OrdinalIgnoreCase)) continue;
                string[] fields = line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                if (fields.Length == 0) continue;
                string word = fields[0].ToUpperInvariant();
                if (word == "LUT_3D_SIZE" || word == "LUT_1D_SIZE")
                {
                    if (fields.Length < 2) throw new FormatException("LUT 尺寸行格式不正确。");
                    size = int.Parse(fields[1], CultureInfo.InvariantCulture);
                    if (word == "LUT_1D_SIZE") throw new FormatException("需要三维 LUT（LUT_3D_SIZE），不支持 1D CUBE。");
                    if (size < 2 || size > 256) throw new FormatException("三维 LUT 尺寸超出范围。");
                }
                else if (word == "DOMAIN_MIN" || word == "DOMAIN_MAX")
                {
                    if (fields.Length < 4) throw new FormatException("DOMAIN 行格式不正确。");
                    double[] values = new double[3];
                    for (int k = 0; k < 3; k++)
                    {
                        if (!double.TryParse(fields[k + 1], NumberStyles.Float, CultureInfo.InvariantCulture, out values[k]))
                            throw new FormatException("DOMAIN 数值无效。");
                    }
                    if (word == "DOMAIN_MIN") lo = values; else hi = values;
                }
                else if (word == "LUT_3D_INPUT_RANGE" || word == "LUT_1D_INPUT_RANGE")
                {
                    if (fields.Length < 3) throw new FormatException("INPUT_RANGE 行格式不正确。");
                    double a = double.Parse(fields[1], CultureInfo.InvariantCulture);
                    double b = double.Parse(fields[2], CultureInfo.InvariantCulture);
                    lo = new double[] { a, a, a };
                    hi = new double[] { b, b, b };
                }
                else if (word.Length > 0 && (char.IsDigit(word[0]) || word[0] == '-' || word[0] == '+' || word[0] == '.'))
                {
                    if (fields.Length < 3) throw new FormatException("第 " + (lineNo + 1).ToString() + " 行需要三个数值。");
                    double r, g, b;
                    if (!double.TryParse(fields[0], NumberStyles.Float, CultureInfo.InvariantCulture, out r) ||
                        !double.TryParse(fields[1], NumberStyles.Float, CultureInfo.InvariantCulture, out g) ||
                        !double.TryParse(fields[2], NumberStyles.Float, CultureInfo.InvariantCulture, out b))
                        throw new FormatException("第 " + (lineNo + 1).ToString() + " 行包含无效数值。");
                    if (double.IsNaN(r) || double.IsInfinity(r) || double.IsNaN(g) || double.IsInfinity(g) ||
                        double.IsNaN(b) || double.IsInfinity(b))
                        throw new FormatException("CUBE 中包含非有限数值。");
                    rows.Add(r); rows.Add(g); rows.Add(b);
                }
            }
            if (size == 0) throw new FormatException("没有 LUT_3D_SIZE：不是有效的三维 CUBE 文件。");
            for (int k = 0; k < 3; k++)
            {
                if (hi[k] <= lo[k]) throw new FormatException("DOMAIN_MAX 必须大于 DOMAIN_MIN。");
            }
            long expected = (long)size * size * size * 3L;
            if (rows.Count != expected)
                throw new FormatException("CUBE 应有 " + (expected / 3).ToString() + " 组颜色，实际找到 " + (rows.Count / 3).ToString() + " 组。");
            return new Cube3D(size, rows.ToArray(), lo, hi);
        }

        public void Evaluate(double r, double g, double b, double[] output)
        {
            double xr = Clamp((r - Lo[0]) / (Hi[0] - Lo[0]), 0.0, 1.0) * (Size - 1);
            double xg = Clamp((g - Lo[1]) / (Hi[1] - Lo[1]), 0.0, 1.0) * (Size - 1);
            double xb = Clamp((b - Lo[2]) / (Hi[2] - Lo[2]), 0.0, 1.0) * (Size - 1);
            int ir = Math.Min((int)xr, Size - 2);
            int ig = Math.Min((int)xg, Size - 2);
            int ib = Math.Min((int)xb, Size - 2);
            double fr = xr - ir, fg = xg - ig, fb = xb - ib;

            int[] order = { 0, 1, 2 };
            double[] f = { fr, fg, fb };
            if (f[order[1]] > f[order[0]]) Swap(order, 0, 1);
            if (f[order[2]] > f[order[1]]) Swap(order, 1, 2);
            if (f[order[1]] > f[order[0]]) Swap(order, 0, 1);

            int[] p = { ib, ig, ir };
            double[] s = { f[order[0]], f[order[1]], f[order[2]] };
            int baseIndex = ((p[0] * Size + p[1]) * Size + p[2]) * 3;
            double scale0 = 1.0 - s[0];
            output[0] = _data[baseIndex] * scale0;
            output[1] = _data[baseIndex + 1] * scale0;
            output[2] = _data[baseIndex + 2] * scale0;
            for (int k = 0; k < 3; k++)
            {
                int axis = 2 - order[k];
                p[axis]++;
                int idx = ((p[0] * Size + p[1]) * Size + p[2]) * 3;
                double weight = s[k] - (k < 2 ? s[k + 1] : 0.0);
                output[0] += _data[idx] * weight;
                output[1] += _data[idx + 1] * weight;
                output[2] += _data[idx + 2] * weight;
            }
        }

        private static void Swap(int[] a, int i, int j)
        {
            int t = a[i]; a[i] = a[j]; a[j] = t;
        }

        private static double Clamp(double v, double lo, double hi)
        {
            return v < lo ? lo : (v > hi ? hi : v);
        }
    }

    internal struct BasePoint
    {
        public double Y;
        public double C;
        public double H;
        public int RingIndex;
        public double RingFraction;
    }

    internal sealed class FitContext
    {
        public const int SampleCount = 2711;
        public const int FadeCount = 4;
        public readonly double[] Want = new double[SampleCount * 3];
        public readonly double[] U = new double[SampleCount * 2];
        public readonly double[] Sl = new double[SampleCount];
        public readonly double[] Sc = new double[SampleCount];
        public readonly double[] Sh = new double[SampleCount];
        public readonly double[] Sw = new double[SampleCount];
        public readonly double[] SwL = new double[SampleCount];
        public readonly BasePoint[] Base = new BasePoint[SampleCount * FadeCount];
    }

    internal sealed class LutEngine
    {
        public const int BankMagic = 0x3141334C;
        public const int BankProfileSize = 352;
        public const int BankMax = 26;
        public const int BankLabelOffset = 132;
        public const int BankLabelSize = 220;
        private const double End = 4095.0 / 128.0;
        private const double HueUnit = 32.0 * 360.0 / 65536.0;
        private const double PenaltyWeight = 0.2;
        private const double CurveWeight = 3.0;
        private const double EdgeWeight = 40.0;
        private const double ChromaMax = 1.6;
        private const double HueMax = 127.0 * HueUnit;
        private const double DegreesToRadians = Math.PI / 180.0;
        private const double RadiansToDegrees = 180.0 / Math.PI;

        private static readonly int[] NodeOrigins =
        {
            2000, 7983, 13513, 19673, 23125, 23441, 23613, 24563,
            25913, 28125, 29563, 32925, 34735, 41233, 51291, 55819,
            57555, 57679, 59749, 59885, 60365, 62165, 62259, 64843
        };
        private static readonly double[] Deg = BuildDegrees();
        private static readonly double[] StdL = new double[24];
        private static readonly double[] StdC = new double[24];
        private static readonly double[] StdT = new double[24];
        private static readonly double[] OutH = new double[24];
        private static readonly double[] OutGap = new double[24];
        private static readonly double[] Smooth = { 8.0, 1.5, 2.2 };
        private static readonly double[] Keep = { 1.0, 0.03, 0.03 };
        private static readonly double[] A0 =
        {
            827.0, -330.0, 15.0,
            -69.0, 570.0, 11.0,
            28.0, -164.0, 648.0
        };
        private static readonly double[] B0 =
        {
            827.0, -330.0, 15.0,
            -39.0, 570.0, -19.0,
            48.0, -184.0, 648.0
        };
        private static readonly double[] Yc = { 1225.0 / 4096.0, 2404.0 / 4096.0, 467.0 / 4096.0 };
        private static readonly double[] Cc =
        {
            -90.0 / 512.0, 360.0 / 512.0,
            320.0 / 512.0, -42.0 / 512.0
        };
        private static readonly double[] ClipL =
        {
            872.0 / 4096.0, 1278.0 / 4096.0, 1685.0 / 4096.0, 1530.0 / 4096.0,
            1375.0 / 4096.0, 1220.0 / 4096.0, 2018.0 / 4096.0, 2817.0 / 4096.0,
            3615.0 / 4096.0, 2993.0 / 4096.0, 2395.0 / 4096.0, 2550.0 / 4096.0,
            2705.0 / 4096.0, 2860.0 / 4096.0, 1672.0 / 4096.0, 465.0 / 4096.0
        };
        private static readonly double[] ClipC =
        {
            7375.0 / 16384.0, 7545.0 / 16384.0, 8714.0 / 16384.0, 7634.0 / 16384.0,
            7718.0 / 16384.0, 7875.0 / 16384.0, 7440.0 / 16384.0, 7199.0 / 16384.0,
            8267.0 / 16384.0, 7292.0 / 16384.0, 8714.0 / 16384.0, 7650.0 / 16384.0,
            7762.0 / 16384.0, 8612.0 / 16384.0, 7263.0 / 16384.0, 8267.0 / 16384.0
        };
        private static readonly double[] ClipH =
        {
            1982.0, 6014.0, 9401.0, 12693.0, 16428.0, 19777.0, 23257.0, 27388.0,
            31087.0, 36789.0, 42169.0, 45461.0, 49196.0, 52545.0, 58072.0, 63855.0
        };

        private static readonly double[] SampleRgb;
        private static readonly double[] SampleWeight;
        private static readonly double[] Gamma;
        private static readonly double[] StdCurveOut;
        private static readonly double[] StdCurveChroma;
        private static readonly double[] StdCurveF;
        private static readonly uint[] CrcTable = BuildCrcTable();

        static LutEngine()
        {
            for (int i = 0; i < 24; i++)
            {
                StdL[i] = 1.0; StdC[i] = 1.0; StdT[i] = 0.0;
            }
            StdC[11] = 1.172; StdT[11] = 11.4;
            StdC[12] = 1.172; StdT[12] = 11.3;
            StdC[13] = 1.172;
            StdL[16] = 0.82; StdC[16] = 1.367;
            StdL[17] = 0.82; StdC[17] = 1.367;
            StdL[20] = 0.898; StdC[20] = 1.074;
            StdL[21] = 0.898; StdC[21] = 1.074;
            StdL[22] = 0.898; StdC[22] = 1.074;
            StdL[23] = 0.898; StdC[23] = 1.074;
            for (int i = 0; i < 24; i++) OutH[i] = Deg[i] + StdT[i];
            for (int i = 0; i < 24; i++)
                OutGap[i] = (i < 23 ? OutH[i + 1] : OutH[0] + 360.0) - OutH[i];
            for (int i = 0; i < 16; i++)
                ClipH[i] = ClipH[i] * 360.0 / 65536.0;

            LoadEmbeddedSamples(out SampleRgb, out SampleWeight, out Gamma);
            StdCurveF = new double[3600];
            StdCurveOut = new double[3600];
            StdCurveChroma = new double[3600];
            for (int i = 0; i < 3600; i++)
            {
                double f = i * 0.1;
                StdCurveF[i] = f;
                int idx; double frac;
                FindRing(Deg, f, out idx, out frac);
                int a = RingValueIndex(idx);
                int b = RingValueIndex(idx + 1);
                double l = StdL[a] + (StdL[b] - StdL[a]) * frac;
                double c = StdC[a] + (StdC[b] - StdC[a]) * frac;
                double t = StdT[a] + (StdT[b] - StdT[a]) * frac;
                StdCurveChroma[i] = c;
                StdCurveOut[i] = f + t;
            }
        }

        public static List<string> CollectInputs(IEnumerable<string> rawPaths)
        {
            List<string> files = new List<string>();
            foreach (string raw in rawPaths)
            {
                string expanded = raw;
                if (expanded.StartsWith("~", StringComparison.Ordinal))
                {
                    string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                    expanded = expanded.Length == 1 ? home : Path.Combine(home, expanded.Substring(2));
                }
                string full = Path.GetFullPath(expanded);
                if (Directory.Exists(full))
                {
                    List<string> candidates = new List<string>();
                    foreach (string f in Directory.GetFiles(full))
                    {
                        if (string.Equals(Path.GetExtension(f), ".cube", StringComparison.OrdinalIgnoreCase))
                            candidates.Add(f);
                    }
                    candidates.Sort(delegate(string a, string b)
                    {
                        return string.Compare(Path.GetFileName(a), Path.GetFileName(b), StringComparison.OrdinalIgnoreCase);
                    });
                    if (candidates.Count == 0) throw new ArgumentException("文件夹里没有 .cube 文件：" + full);
                    files.AddRange(candidates);
                }
                else if (File.Exists(full))
                {
                    if (!string.Equals(Path.GetExtension(full), ".cube", StringComparison.OrdinalIgnoreCase))
                        throw new ArgumentException("只支持 .cube 文件：" + Path.GetFileName(full));
                    files.Add(full);
                }
                else
                {
                    throw new ArgumentException("找不到文件：" + full);
                }
            }

            List<string> unique = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string f in files)
            {
                string full = Path.GetFullPath(f);
                if (seen.Add(full)) unique.Add(full);
            }
            if (unique.Count < 1 || unique.Count > BankMax) throw new ArgumentException("每次请选择 1～26 个 .cube 文件。");
            HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string f in unique)
            {
                string stem = Path.GetFileNameWithoutExtension(f);
                if (!names.Add(stem)) throw new ArgumentException("文件名不能重复（扩展名前的名称相同也算重复）。");
                if (string.Equals(stem, "徕卡m9", StringComparison.OrdinalIgnoreCase))
                    throw new ArgumentException("徕卡M9 已经内置在相机中，不需要再次添加。");
            }
            return unique;
        }

        public static int ConvertFiles(List<string> files, string outPath, Action<int, int, string> progress)
        {
            if (files.Count < 1 || files.Count > BankMax) throw new ArgumentException("每次请选择 1～26 个 .cube 文件。");
            if (!string.Equals(Path.GetFileName(outPath), "M1LUT.BIN", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("输出文件名必须是 M1LUT.BIN。");
            List<byte[]> entries = new List<byte[]>();
            for (int i = 0; i < files.Count; i++)
            {
                if (progress != null) progress(i, files.Count, "正在拟合 " + Path.GetFileName(files[i]));
                entries.Add(FitFile(files[i]));
                if (progress != null) progress(i + 1, files.Count, Path.GetFileName(files[i]) + " 已拟合");
            }
            byte[] data = BuildBank(entries);
            WriteBank(outPath, data, null);
            if (progress != null) progress(files.Count, files.Count, "M1LUT.BIN 已生成");
            return data.Length;
        }

        public static int ConvertAppend(string existingPath, List<string> files, string outPath, Action<int, int, string> progress)
        {
            if (files.Count < 1 || files.Count > BankMax) throw new ArgumentException("每次请选择 1～26 个 .cube 文件。");
            if (!string.Equals(Path.GetFileName(outPath), "M1LUT.BIN", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("输出文件名必须是 M1LUT.BIN。");
            List<byte[]> existing = ReadExistingBank(File.ReadAllBytes(existingPath));
            int remaining = BankMax - existing.Count;
            if (remaining <= 0) throw new ArgumentException("现有色表已有 " + existing.Count.ToString() + " 个 LUT，已达到最多 26 个的上限。");
            if (files.Count > remaining)
                throw new ArgumentException("现有色表已有 " + existing.Count.ToString() + " 个 LUT，还能添加 " + remaining.ToString() +
                                            " 个；本次选择了 " + files.Count.ToString() + " 个。");
            List<byte[]> entries = new List<byte[]>();
            for (int i = 0; i < files.Count; i++)
            {
                if (progress != null) progress(i, files.Count, "正在拟合 " + Path.GetFileName(files[i]));
                entries.Add(FitFile(files[i]));
                if (progress != null) progress(i + 1, files.Count, Path.GetFileName(files[i]) + " 已拟合");
            }
            HashSet<uint> keys = new HashSet<uint>();
            foreach (byte[] rec in existing)
            {
                keys.Add(BitConverter.ToUInt32(rec, 108));
            }
            List<string> duplicates = new List<string>();
            for (int i = 0; i < entries.Count; i++)
            {
                uint key = BitConverter.ToUInt32(entries[i], 108);
                bool duplicate = keys.Contains(key);
                if (!duplicate)
                {
                    foreach (byte[] old in existing)
                    {
                        if (LabelsMatch(old, entries[i])) { duplicate = true; break; }
                    }
                }
                if (duplicate) duplicates.Add(Path.GetFileName(files[i]));
            }
            if (duplicates.Count > 0)
                throw new ArgumentException("以下文件与现有色表中的 LUT 重复（同名或同一色彩）：\r\n" + string.Join("\r\n", duplicates.ToArray()));
            List<byte[]> merged = new List<byte[]>(existing);
            merged.AddRange(entries);
            byte[] data = BuildBank(merged);
            WriteBank(outPath, data, existingPath);
            if (progress != null) progress(files.Count, files.Count, "M1LUT.BIN 已更新");
            return data.Length;
        }

        public static List<byte[]> ReadExistingBank(byte[] data)
        {
            if (data.Length < 16 + BankProfileSize || (data.Length - 16) % BankProfileSize != 0)
                throw new ArgumentException("不是有效的 M1LUT.BIN：文件长度不正确。");
            uint magic = BitConverter.ToUInt32(data, 0);
            uint count = BitConverter.ToUInt32(data, 4);
            uint size = BitConverter.ToUInt32(data, 8);
            if (magic != BankMagic)
                throw new ArgumentException("不是有效的 M1LUT.BIN：文件头不匹配（请不要选择 M1PLUS.BIN 或 firmware.bin）。");
            if (count < 1 || count > BankMax) throw new ArgumentException("现有 M1LUT.BIN 中的 LUT 数量无效。");
            if (size != BankProfileSize || data.Length != 16 + count * BankProfileSize)
                throw new ArgumentException("现有 M1LUT.BIN 的长度与 LUT 数量不一致。");
            uint sum = 0;
            for (int i = 0; i < data.Length; i += 4) sum += BitConverter.ToUInt32(data, i);
            if (sum != 0) throw new ArgumentException("现有 M1LUT.BIN 校验失败，文件可能已损坏。");

            List<byte[]> profiles = new List<byte[]>();
            HashSet<uint> keys = new HashSet<uint>();
            for (int i = 0; i < count; i++)
            {
                byte[] rec = new byte[BankProfileSize];
                Buffer.BlockCopy(data, 16 + i * BankProfileSize, rec, 0, BankProfileSize);
                ValidateProfile(rec, i);
                uint key = BitConverter.ToUInt32(rec, 108);
                if (!keys.Add(key)) throw new ArgumentException("现有 M1LUT.BIN 中存在重复的 LUT 标识。");
                profiles.Add(rec);
            }
            return profiles;
        }

        private static void ValidateProfile(byte[] rec, int index)
        {
            uint mode = BitConverter.ToUInt32(rec, 104);
            uint key = BitConverter.ToUInt32(rec, 108);
            uint black = BitConverter.ToUInt32(rec, 92);
            uint matrix = BitConverter.ToUInt32(rec, 96);
            uint gamma = BitConverter.ToUInt32(rec, 100);
            if ((key >> 24) != 0x6C || mode != 40 || rec[89] != 0 || black != 0 || matrix != 0 || gamma != 0)
                throw new ArgumentException("现有色表第 " + (index + 1).ToString() + " 项不是兼容的 M1 外置 LUT。");
            int last = -1;
            for (int i = 0; i < 24; i++)
            {
                int turn = rec[3 * i + 2];
                if (turn >= 128) turn -= 256;
                int h = NodeOrigins[i] + 32 * turn;
                if (h <= last || h > 65535)
                    throw new ArgumentException("现有色表第 " + (index + 1).ToString() + " 项的色相数据无效。");
                last = h;
            }
            int curveSum = 0;
            for (int i = 72; i < 88; i++) curveSum += rec[i] + rec[i + 1];
            if (curveSum != 4095)
                throw new ArgumentException("现有色表第 " + (index + 1).ToString() + " 项的亮度曲线无效。");
            bool anyLabel = false;
            for (int i = BankLabelOffset; i < BankLabelOffset + BankLabelSize; i++)
                if (rec[i] != 0) { anyLabel = true; break; }
            if (!anyLabel)
                throw new ArgumentException("现有色表第 " + (index + 1).ToString() + " 项缺少图标文字。");
        }

        private static byte[] BuildBank(List<byte[]> items)
        {
            if (items.Count < 1 || items.Count > BankMax) throw new ArgumentException("请选择 1～26 个外置色表。");
            HashSet<uint> keys = new HashSet<uint>();
            foreach (byte[] item in items)
            {
                if (item.Length != BankProfileSize) throw new ArgumentException("色表记录长度不正确。");
                if (!keys.Add(BitConverter.ToUInt32(item, 108))) throw new ArgumentException("重复的 LUT 标识。");
            }
            byte[] data = new byte[16 + items.Count * BankProfileSize];
            PutUInt32(data, 0, BankMagic);
            PutUInt32(data, 4, (uint)items.Count);
            PutUInt32(data, 8, BankProfileSize);
            PutUInt32(data, 12, 0);
            for (int i = 0; i < items.Count; i++)
                Buffer.BlockCopy(items[i], 0, data, 16 + i * BankProfileSize, BankProfileSize);
            uint sum = 0;
            for (int i = 0; i < data.Length; i += 4) sum += BitConverter.ToUInt32(data, i);
            PutUInt32(data, 12, unchecked(0u - sum));
            return data;
        }

        private static void WriteBank(string outPath, byte[] data, string sourceExisting)
        {
            string fullOut = Path.GetFullPath(outPath);
            string directory = Path.GetDirectoryName(fullOut);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);
            if (sourceExisting != null && string.Equals(fullOut, Path.GetFullPath(sourceExisting), StringComparison.OrdinalIgnoreCase))
            {
                string source = Path.GetFullPath(sourceExisting);
                string candidate = source + ".bak";
                byte[] sourceBytes = File.ReadAllBytes(source);
                if (!File.Exists(candidate))
                {
                    File.Copy(source, candidate);
                }
                else
                {
                    byte[] oldBackup = File.ReadAllBytes(candidate);
                    if (!BytesEqual(oldBackup, sourceBytes))
                    {
                        string stem = Path.GetFileNameWithoutExtension(source);
                        string ext = Path.GetExtension(source);
                        string stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss", CultureInfo.InvariantCulture);
                        candidate = Path.Combine(Path.GetDirectoryName(source), stem + ".bak_" + stamp + ext);
                        int n = 1;
                        while (File.Exists(candidate))
                            candidate = Path.Combine(Path.GetDirectoryName(source), stem + ".bak_" + stamp + "_" + n.ToString() + ext);
                        File.Copy(source, candidate);
                    }
                }
            }
            string tmp = fullOut + ".tmp";
            try
            {
                File.WriteAllBytes(tmp, data);
                if (File.Exists(fullOut)) File.Delete(fullOut);
                File.Move(tmp, fullOut);
            }
            finally
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); }
                catch { }
            }
        }

        private static byte[] FitFile(string path)
        {
            Cube3D cube = Cube3D.Read(path);
            FitContext ctx = BuildContext(cube);
            double[] grey = GreyStart(cube);
            double[] v = Solve(ctx, grey);
            byte[] rec = Quantise(v);
            string name = Path.GetFileNameWithoutExtension(path);
            byte[] profile = new byte[BankProfileSize];
            Buffer.BlockCopy(rec, 0, profile, 0, 89);
            PutUInt32(profile, 104, 40);
            uint crc = Crc32(Encoding.UTF8.GetBytes(name), rec);
            uint key = 0x6C000000u | (crc & 0x00FFFFFFu);
            PutUInt32(profile, 108, key);
            byte[] mask = RenderLabel(name);
            Buffer.BlockCopy(mask, 0, profile, BankLabelOffset, mask.Length);
            return profile;
        }

        private static FitContext BuildContext(Cube3D cube)
        {
            FitContext ctx = new FitContext();
            double[] outColor = new double[3];
            double weightSum = 0.0;
            for (int i = 0; i < FitContext.SampleCount; i++)
            {
                double r = SampleRgb[3 * i], g = SampleRgb[3 * i + 1], b = SampleRgb[3 * i + 2];
                cube.Evaluate(r, g, b, outColor);
                double l, aa, bb;
                ToLab(Clamp(outColor[0], 0.0, 1.0), Clamp(outColor[1], 0.0, 1.0), Clamp(outColor[2], 0.0, 1.0),
                    out l, out aa, out bb);
                ctx.Want[3 * i] = l; ctx.Want[3 * i + 1] = aa; ctx.Want[3 * i + 2] = bb;
                double chroma = Math.Sqrt(aa * aa + bb * bb);
                if (chroma > 1e-6) { ctx.U[2 * i] = aa / chroma; ctx.U[2 * i + 1] = bb / chroma; }
                else { ctx.U[2 * i] = 1.0; ctx.U[2 * i + 1] = 0.0; }
                double dl = l - 50.0;
                ctx.Sl[i] = 1.0 + 0.015 * dl * dl / Math.Sqrt(20.0 + dl * dl);
                ctx.Sc[i] = 1.0 + 0.045 * chroma;
                ctx.Sh[i] = 1.0 + 0.015 * chroma;
                weightSum += SampleWeight[i];
            }
            for (int i = 0; i < FitContext.SampleCount; i++)
            {
                ctx.Sw[i] = Math.Sqrt(SampleWeight[i] / weightSum / FitContext.FadeCount);
                ctx.SwL[i] = ctx.Sw[i];
                for (int fade = 0; fade < FitContext.FadeCount; fade++)
                {
                    double r = SampleRgb[3 * i], g = SampleRgb[3 * i + 1], b = SampleRgb[3 * i + 2];
                    BasePoint bp = UndoStandard(r, g, b, fade);
                    ctx.Base[i * FitContext.FadeCount + fade] = bp;
                }
            }
            return ctx;
        }

        private static BasePoint UndoStandard(double r, double g, double b, int fade)
        {
            double y = 0.299 * r + 0.587 * g + 0.114 * b;
            double cb = 0.564 * (b - y);
            double cr = 0.713 * (r - y);
            double c = Math.Sqrt(cb * cb + cr * cr);
            double h = Math.Atan2(cr, cb) * RadiansToDegrees;
            if (h < 0.0) h += 360.0;

            double[] xp = new double[10800];
            double[] fp = new double[10800];
            for (int k = 0; k < 10800; k++)
            {
                int j = k % 3600;
                int band = k / 3600;
                xp[k] = StdCurveOut[j] + (band - 1) * 360.0;
                fp[k] = StdCurveF[j] + (band - 1) * 360.0;
            }
            double h0 = Interp(h, xp, fp);
            h0 %= 360.0;
            if (h0 < 0.0) h0 += 360.0;

            int idx; double frac;
            FindRing(Deg, h0, out idx, out frac);
            int ia = RingValueIndex(idx), ib = RingValueIndex(idx + 1);
            double sl = StdL[ia] + (StdL[ib] - StdL[ia]) * frac;
            double sc = StdC[ia] + (StdC[ib] - StdC[ia]) * frac;
            double c0 = c / sc;
            double fadeValue;
            if (fade == 0) fadeValue = Math.Min(c0 / 0.0625, 1.0);
            else if (fade == 1) fadeValue = Math.Min(c0 / 0.15, 1.0);
            else if (fade == 2) fadeValue = Math.Min(c0 / 0.25, 1.0);
            else fadeValue = Math.Min(c0 / 0.25, 2.0);
            double y0 = Clamp(y / (1.0 + (sl - 1.0) * fadeValue), 0.0, 1.0);
            BasePoint bp;
            bp.Y = y0; bp.C = c0; bp.H = h0;
            FindRing(Deg, h0, out bp.RingIndex, out bp.RingFraction);
            return bp;
        }

        private static double[] GreyStart(Cube3D cube)
        {
            const int N = 257;
            double[] y = new double[N];
            double[] g = new double[N];
            double maxSoFar = 0.0;
            double[] outColor = new double[3];
            for (int i = 0; i < N; i++)
            {
                y[i] = i / 256.0;
                cube.Evaluate(y[i], y[i], y[i], outColor);
                double luma = outColor[0] * 0.299 + outColor[1] * 0.587 + outColor[2] * 0.114;
                luma = Clamp(luma, 0.0, 1.0);
                if (luma > maxSoFar) maxSoFar = luma;
                g[i] = maxSoFar;
            }
            double[] p = new double[17];
            for (int i = 0; i < 17; i++) p[i] = Interp(i / 16.0, y, g);
            double p0 = p[0], p16 = p[16];
            for (int i = 0; i < 17; i++) p[i] = (p[i] - p0) / (p16 - p0);

            double[,] rows = new double[31, 17];
            double[] rhs = new double[31];
            for (int i = 0; i < 15; i++)
            {
                for (int k = 0; k <= i; k++) rows[i, k] += 1.0;
                for (int k = 1; k <= i + 1; k++) rows[i, k] += 1.0;
                rhs[i] = p[i + 1] * End;
            }
            for (int k = 0; k < 17; k++) rows[15, k] = 0.0;
            for (int k = 0; k <= 15; k++) rows[15, k] += 100.0;
            for (int k = 1; k <= 16; k++) rows[15, k] += 100.0;
            rhs[15] = End * 100.0;
            for (int i = 0; i < 15; i++)
            {
                rows[16 + i, i] = 1.0;
                rows[16 + i, i + 1] = -2.0;
                rows[16 + i, i + 2] = 1.0;
                rhs[16 + i] = 0.0;
            }
            double[] solution = LeastSquares(rows, rhs, 31, 17);
            for (int i = 0; i < 17; i++) solution[i] = Clamp(solution[i], 0.05, 1.98);
            return solution;
        }

        private static double[] Solve(FitContext ctx, double[] startSlopes)
        {
            double[] v = new double[89];
            for (int i = 0; i < 24; i++)
            {
                v[3 * i] = 1.0; v[3 * i + 1] = 1.0; v[3 * i + 2] = 0.0;
            }
            Buffer.BlockCopy(startSlopes, 0, v, 72 * sizeof(double), 17 * sizeof(double));
            int m = ctx.Want.Length / 3 * FitContext.FadeCount * 4 + 318;
            double[] r = new double[m];
            v = Limits(v);
            FillCost(ctx, v, r);
            double e = Dot(r, r);
            double mu = 1e-2;
            int n = v.Length;
            double[][] cols = new double[n][];
            for (int j = 0; j < n; j++) cols[j] = new double[m];
            double[] h = new double[n * n];
            double[] b = new double[n];
            double[] a = new double[n * n];
            double[] delta = new double[n];
            double[] rq = new double[m];

            for (int iter = 0; iter < 30; iter++)
            {
                Parallel.For(0, n, delegate(int j)
                {
                    double[] q = (double[])v.Clone();
                    q[j] += 1e-3;
                    FillCost(ctx, q, cols[j]);
                });
                Parallel.For(0, n * n, delegate(int flat)
                {
                    int j = flat / n, k = flat % n;
                    if (k < j) return;
                    double sum = 0.0;
                    double[] cj = cols[j], ck = cols[k];
                    for (int z = 0; z < m; z++)
                    {
                        double dj = cj[z] - r[z];
                        double dk = ck[z] - r[z];
                        sum += dj * dk;
                    }
                    sum *= 1e6;
                    h[j * n + k] = sum;
                    h[k * n + j] = sum;
                });
                Parallel.For(0, n, delegate(int j)
                {
                    double sum = 0.0;
                    double[] cj = cols[j];
                    for (int z = 0; z < m; z++) sum += (cj[z] - r[z]) * r[z];
                    b[j] = sum * 1000.0;
                });
                bool accepted = false;
                double eq = e;
                double[] qBest = null;
                for (int attempt = 0; attempt < 8; attempt++)
                {
                    Buffer.BlockCopy(h, 0, a, 0, n * n * sizeof(double));
                    for (int j = 0; j < n; j++) a[j * n + j] += mu * (h[j * n + j] + 1e-7);
                    if (!SolveLinear(a, b, delta, n)) { mu *= 5.0; continue; }
                    double[] q = new double[n];
                    for (int j = 0; j < n; j++) q[j] = v[j] - delta[j];
                    q = Limits(q);
                    FillCost(ctx, q, rq);
                    eq = Dot(rq, rq);
                    if (eq < e) { accepted = true; qBest = q; break; }
                    mu *= 5.0;
                }
                if (!accepted) break;
                double gain = e - eq;
                v = qBest;
                double[] tmp = r; r = rq; rq = tmp;
                e = eq;
                mu = Math.Max(mu / 6.0, 1e-6);
                if (gain < 3e-5 * e) break;
            }
            return v;
        }

        private static double[] Limits(double[] v)
        {
            double[] q = (double[])v.Clone();
            for (int i = 0; i < 24; i++)
            {
                double lum = Clamp(q[3 * i], 0.70, 1.30);
                double chroma = Clamp(q[3 * i + 1], 0.25, ChromaMax / StdC[i]);
                double targetHue = StdT[i] + 60.0 * q[3 * i + 2];
                targetHue = Clamp(targetHue, -HueMax, HueMax);
                targetHue = Clamp(targetHue, 1.0 - Deg[i], 359.0 - Deg[i]);
                q[3 * i] = lum;
                q[3 * i + 1] = chroma;
                q[3 * i + 2] = (targetHue - StdT[i]) / 60.0;
            }
            for (int i = 72; i < 89; i++) q[i] = Clamp(q[i], 0.05, 1.98);
            return q;
        }

        private static void FillCost(FitContext ctx, double[] v, double[] residual)
        {
            double[] nodeL = new double[24], nodeC = new double[24], nodeT = new double[24];
            for (int i = 0; i < 24; i++)
            {
                nodeL[i] = StdL[i] * v[3 * i];
                nodeC[i] = StdC[i] * v[3 * i + 1];
                nodeT[i] = StdT[i] + 60.0 * v[3 * i + 2];
            }
            double[] s = new double[17];
            double[] curveP = new double[17];
            for (int i = 0; i < 17; i++) s[i] = v[72 + i];
            for (int i = 0; i < 16; i++) curveP[i + 1] = curveP[i] + (s[i] + s[i + 1]) / 32.0 * (4096.0 / 4095.0);
            int pos = 0;
            for (int n = 0; n < FitContext.SampleCount; n++)
            {
                double wantL = ctx.Want[3 * n], wantA = ctx.Want[3 * n + 1], wantB = ctx.Want[3 * n + 2];
                double ux = ctx.U[2 * n], uy = ctx.U[2 * n + 1];
                double sl = ctx.Sl[n], sc = ctx.Sc[n], sh = ctx.Sh[n], sw = ctx.Sw[n];
                for (int fade = 0; fade < FitContext.FadeCount; fade++)
                {
                    BasePoint bp = ctx.Base[n * FitContext.FadeCount + fade];
                    int ia = RingValueIndex(bp.RingIndex), ib = RingValueIndex(bp.RingIndex + 1);
                    double frac = bp.RingFraction;
                    double tl = nodeL[ia] + (nodeL[ib] - nodeL[ia]) * frac;
                    double tc = nodeC[ia] + (nodeC[ib] - nodeC[ia]) * frac;
                    double tt = nodeT[ia] + (nodeT[ib] - nodeT[ia]) * frac;
                    double fadeValue;
                    if (fade == 0) fadeValue = Math.Min(bp.C / 0.0625, 1.0);
                    else if (fade == 1) fadeValue = Math.Min(bp.C / 0.15, 1.0);
                    else if (fade == 2) fadeValue = Math.Min(bp.C / 0.25, 1.0);
                    else fadeValue = Math.Min(bp.C / 0.25, 2.0);
                    double y = Clamp(bp.Y * (1.0 + (tl - 1.0) * fadeValue), 0.0, 1.0);
                    double x = y * 4095.0 / 256.0;
                    int ci = Math.Min((int)x, 15);
                    double d = x - ci;
                    y = curveP[ci] + (s[ci] * d + (s[ci + 1] - s[ci]) * d * d / 2.0) / 16.0 * (4096.0 / 4095.0);
                    y = Clamp(y, 0.0, 1.0);
                    double h = bp.H + tt;
                    h %= 360.0;
                    if (h < 0.0) h += 360.0;
                    double cRaw = bp.C * tc;
                    double c = LimitChroma(y, cRaw, h);
                    double over = cRaw - c;

                    double rad = h * DegreesToRadians;
                    double cb = c * Math.Cos(rad), cr = c * Math.Sin(rad);
                    double rr = y + cr / 0.713;
                    double bb = y + cb / 0.564;
                    double gg = (y - 0.299 * rr - 0.114 * bb) / 0.587;
                    rr = Clamp(rr, 0.0, 1.0); gg = Clamp(gg, 0.0, 1.0); bb = Clamp(bb, 0.0, 1.0);
                    double gotL, gotA, gotB;
                    ToLab(rr, gg, bb, out gotL, out gotA, out gotB);
                    double dL = gotL - wantL, da = gotA - wantA, db = gotB - wantB;
                    double r0 = dL / sl;
                    double r1 = (da * ux + db * uy) / sc;
                    double r2 = (db * ux - da * uy) / sh;
                    double denom = Math.Sqrt(1.0 + (r0 * r0 + r1 * r1 + r2 * r2) / 144.0);
                    residual[pos++] = r0 / denom * sw;
                    residual[pos++] = r1 / denom * sw;
                    residual[pos++] = r2 / denom * sw;
                    residual[pos++] = EdgeWeight * Math.Min(over, 0.15) * sw;
                }
            }
            FillPenalty(v, residual, ref pos);
            if (pos != residual.Length) throw new InvalidOperationException("内部残差长度错误：" + pos.ToString() + "/" + residual.Length.ToString());
        }

        private static double LimitChroma(double y, double c, double hue)
        {
            double h = hue % 360.0;
            if (h < 0.0) h += 360.0;
            int idx; double frac;
            FindRing(ClipH, h, out idx, out frac);
            int a = (idx - 1 + 16) % 16, b = idx % 16;
            double l = ClipL[a] + (ClipL[b] - ClipL[a]) * frac;
            double cc = ClipC[a] + (ClipC[b] - ClipC[a]) * frac;
            double edge = y < l ? y / l : (1.0 - y) / (1.0 - l);
            double m = cc * edge;
            if (m < 0.0) m = 0.0;
            return Math.Min(c, m);
        }

        private static void FillPenalty(double[] v, double[] residual, ref int pos)
        {
            double[] nv = new double[72];
            double[] dv = new double[72];
            double[] cv = new double[72];
            for (int i = 0; i < 24; i++)
            {
                nv[3 * i] = (v[3 * i] - 1.0) * Smooth[0];
                nv[3 * i + 1] = (v[3 * i + 1] - 1.0) * Smooth[1];
                nv[3 * i + 2] = v[3 * i + 2] * Smooth[2];
            }
            for (int i = 0; i < 24; i++)
            {
                int nx = (i + 1) % 24;
                for (int k = 0; k < 3; k++) dv[3 * i + k] = (nv[3 * nx + k] - nv[3 * i + k]) / OutGap[i];
            }
            for (int i = 0; i < 24; i++)
            {
                int pv = (i + 23) % 24;
                double denom = Math.Sqrt((OutGap[i] + OutGap[pv]) / 2.0);
                for (int k = 0; k < 3; k++) cv[3 * i + k] = (dv[3 * i + k] - dv[3 * pv + k]) / denom;
            }
            for (int i = 0; i < 72; i++) residual[pos++] = cv[i] * 60.0 * PenaltyWeight;
            for (int i = 0; i < 24; i++)
            {
                double factor = Math.Sqrt(OutGap[i]) * 1.2 * PenaltyWeight;
                residual[pos++] = dv[3 * i] * factor;
                residual[pos++] = dv[3 * i + 1] * factor;
                residual[pos++] = dv[3 * i + 2] * factor;
            }
            for (int i = 0; i < 24; i++)
            {
                residual[pos++] = nv[3 * i] * Keep[0] * PenaltyWeight;
                residual[pos++] = nv[3 * i + 1] * Keep[1] * PenaltyWeight;
                residual[pos++] = nv[3 * i + 2] * Keep[2] * PenaltyWeight;
            }
            double[] t = new double[24];
            for (int i = 0; i < 24; i++) t[i] = Deg[i] + StdT[i] + 60.0 * v[3 * i + 2];
            double[] g0 = new double[24];
            for (int i = 0; i < 24; i++) g0[i] = (i < 23 ? Deg[i + 1] : Deg[0] + 360.0) - Deg[i];
            for (int i = 0; i < 24; i++)
            {
                int nx = (i + 1) % 24;
                double st = ((t[nx] + (i == 23 ? 360.0 : 0.0)) - t[i]) / g0[i];
                double ch = StdC[i] * v[3 * i + 1];
                double chNext = StdC[nx] * v[3 * nx + 1];
                double amp = (ch + chNext) / 2.0 * st;
                double w = Math.Sqrt(Math.Min(g0[i], 12.0) / 12.0);
                residual[pos++] = Math.Max(amp - 2.2, 0.0) * w * 1.5 * PenaltyWeight;
                residual[pos++] = Math.Max(0.45 - st, 0.0) * w * 4.0 * PenaltyWeight;
                residual[pos++] = Math.Max(ch - 1.45, 0.0) * 1.5 * PenaltyWeight;
            }
            double[] s = new double[17];
            for (int i = 0; i < 17; i++) s[i] = v[72 + i];
            for (int i = 0; i < 15; i++)
                residual[pos++] = (s[i + 2] - 2.0 * s[i + 1] + s[i]) * CurveWeight * PenaltyWeight;
            for (int i = 0; i < 14; i++)
                residual[pos++] = (s[i + 3] - 3.0 * s[i + 2] + 3.0 * s[i + 1] - s[i]) * CurveWeight / 2.0 * PenaltyWeight;
            double sum = s[0] + s[16];
            for (int i = 1; i < 16; i++) sum += 2.0 * s[i];
            residual[pos++] = (sum - End) * 40.0 * PenaltyWeight;
        }

        private static byte[] Quantise(double[] v)
        {
            int[] qL = new int[24], qC = new int[24], qT = new int[24];
            for (int i = 0; i < 24; i++)
            {
                qL[i] = ClampInt((int)Math.Round(StdL[i] * v[3 * i] * 128.0), 0, 255);
                qC[i] = ClampInt((int)Math.Round(StdC[i] * v[3 * i + 1] * 128.0), 0, 255);
                qT[i] = ClampInt((int)Math.Round((StdT[i] + 60.0 * v[3 * i + 2]) / HueUnit), -127, 127);
            }
            double[] sf = new double[17];
            int[] si = new int[17];
            for (int i = 0; i < 17; i++)
            {
                sf[i] = v[72 + i] * 128.0;
                si[i] = (int)Math.Round(sf[i]);
            }
            int total = si[0] + si[16];
            for (int i = 1; i < 16; i++) total += 2 * si[i];
            int rest = 4095 - total;
            if (rest != 0)
            {
                double[] score = new double[15];
                int[] order = new int[15];
                int sign = rest > 0 ? 1 : -1;
                for (int i = 0; i < 15; i++)
                {
                    score[i] = -(sf[i + 1] - si[i + 1]) * sign;
                    order[i] = i;
                }
                StableDescendingSort(order, score);
                int moves = Math.Abs(rest) / 2;
                for (int i = 0; i < moves; i++) si[1 + order[i % 15]] += sign;
                if ((rest & 1) != 0) si[16] += sign;
            }
            byte[] rec = new byte[89];
            int pos = 0;
            for (int i = 0; i < 24; i++)
            {
                rec[pos++] = (byte)qL[i];
                rec[pos++] = (byte)qC[i];
                rec[pos++] = unchecked((byte)qT[i]);
            }
            for (int i = 0; i < 17; i++) rec[pos++] = (byte)si[i];
            return rec;
        }

        private static void StableDescendingSort(int[] order, double[] score)
        {
            for (int i = 1; i < order.Length; i++)
            {
                int value = order[i];
                double key = score[value];
                int j = i - 1;
                while (j >= 0 && (score[order[j]] < key || (score[order[j]] == key && order[j] > value)))
                {
                    order[j + 1] = order[j];
                    j--;
                }
                order[j + 1] = value;
            }
        }

        private static byte[] RenderLabel(string name)
        {
            for (int i = 0; i < name.Length; i++)
                if (name[i] < 32) throw new ArgumentException("文件名包含无效字符。");
            FontFamily family;
            try { family = new FontFamily("Microsoft YaHei"); }
            catch { family = FontFamily.GenericSansSerif; }
            GraphicsPath chosenPath = null;
            RectangleF chosenBounds = RectangleF.Empty;
            for (int size = 20; size >= 11; size--)
            {
                GraphicsPath path = new GraphicsPath();
                path.AddString(name, family, (int)FontStyle.Regular, size, new PointF(0, 0), StringFormat.GenericTypographic);
                RectangleF bounds = path.GetBounds();
                if (bounds.Width <= 86.0f && bounds.Height <= 20.0f)
                {
                    chosenPath = path;
                    chosenBounds = bounds;
                    break;
                }
                path.Dispose();
            }
            if (chosenPath == null) throw new ArgumentException("图标文字太长，请缩短文件名：" + name);
            using (Bitmap bmp = new Bitmap(88, 20, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.Black);
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                float dx = (88.0f - chosenBounds.Width) / 2.0f - chosenBounds.Left;
                float dy = (20.0f - chosenBounds.Height) / 2.0f - chosenBounds.Top;
                using (Matrix transform = new Matrix())
                {
                    transform.Translate(dx, dy);
                    chosenPath.Transform(transform);
                    g.FillPath(Brushes.White, chosenPath);
                }
                chosenPath.Dispose();
                byte[] mask = new byte[BankLabelSize];
                int bit = 0;
                for (int y = 0; y < 20; y++)
                {
                    for (int x = 0; x < 88; x++)
                    {
                        Color c = bmp.GetPixel(x, y);
                        int gray = (c.R + c.G + c.B) / 3;
                        if (gray >= 128) mask[bit >> 3] |= (byte)(1 << (bit & 7));
                        bit++;
                    }
                }
                return mask;
            }
        }

        private static uint Crc32(byte[] prefix, byte[] record)
        {
            uint crc = 0xFFFFFFFFu;
            for (int i = 0; i < prefix.Length; i++) crc = CrcTable[(crc ^ prefix[i]) & 0xFF] ^ (crc >> 8);
            for (int i = 0; i < record.Length; i++) crc = CrcTable[(crc ^ record[i]) & 0xFF] ^ (crc >> 8);
            return crc ^ 0xFFFFFFFFu;
        }

        private static uint[] BuildCrcTable()
        {
            uint[] table = new uint[256];
            for (uint i = 0; i < 256; i++)
            {
                uint c = i;
                for (int k = 0; k < 8; k++) c = (c & 1) != 0 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
                table[i] = c;
            }
            return table;
        }

        private static void LoadEmbeddedSamples(out double[] rgb, out double[] weight, out double[] gamma)
        {
            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream stream = asm.GetManifestResourceStream("samples.npz"))
            {
                if (stream == null) throw new InvalidOperationException("内嵌样本数据缺失。");
                using (ZipArchive zip = new ZipArchive(stream, ZipArchiveMode.Read))
                {
                    rgb = ReadNpy(zip.GetEntry("rgb.npy"));
                    weight = ReadNpy(zip.GetEntry("weight.npy"));
                    gamma = ReadNpy(zip.GetEntry("gamma.npy"));
                }
            }
            if (rgb.Length != FitContext.SampleCount * 3 || weight.Length != FitContext.SampleCount || gamma.Length != 2048)
                throw new InvalidOperationException("内嵌样本数据尺寸不正确。");
        }

        private static double[] ReadNpy(ZipArchiveEntry entry)
        {
            if (entry == null) throw new InvalidOperationException("内嵌 NPY 文件缺失。");
            using (Stream s = entry.Open())
            using (MemoryStream ms = new MemoryStream())
            {
                s.CopyTo(ms);
                byte[] bytes = ms.ToArray();
                if (bytes.Length < 10 || bytes[0] != 0x93 || bytes[1] != (byte)'N' || bytes[2] != (byte)'U' ||
                    bytes[3] != (byte)'M' || bytes[4] != (byte)'P' || bytes[5] != (byte)'Y')
                    throw new InvalidOperationException("NPY 文件头无效。");
                int major = bytes[6];
                int headerLength = major == 1 ? BitConverter.ToUInt16(bytes, 8) : (int)BitConverter.ToUInt32(bytes, 8);
                int dataStart = (major == 1 ? 10 : 12) + headerLength;
                int count = (bytes.Length - dataStart) / 8;
                double[] data = new double[count];
                Buffer.BlockCopy(bytes, dataStart, data, 0, count * 8);
                if (!BitConverter.IsLittleEndian)
                {
                    for (int i = 0; i < count; i++)
                    {
                        long bits = BitConverter.DoubleToInt64Bits(data[i]);
                        bits = ((bits & 0xFF) << 56) | ((bits & 0xFF00) << 40) | ((bits & 0xFF0000) << 24) |
                               ((bits & 0xFF000000L) << 8) | ((bits >> 8) & 0xFF000000L) |
                               ((bits >> 24) & 0xFF0000L) | ((bits >> 40) & 0xFF00L) | ((bits >> 56) & 0xFF);
                        data[i] = BitConverter.Int64BitsToDouble(bits);
                    }
                }
                return data;
            }
        }

        private static void ToLab(double r, double g, double b, out double l, out double a, out double bb)
        {
            r = r <= 0.04045 ? r / 12.92 : Math.Pow((r + 0.055) / 1.055, 2.4);
            g = g <= 0.04045 ? g / 12.92 : Math.Pow((g + 0.055) / 1.055, 2.4);
            b = b <= 0.04045 ? b / 12.92 : Math.Pow((b + 0.055) / 1.055, 2.4);
            double x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047;
            double y = r * 0.2126729 + g * 0.7151522 + b * 0.0721750;
            double z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883;
            double fx = LabCurve(x), fy = LabCurve(y), fz = LabCurve(z);
            l = 116.0 * fy - 16.0;
            a = 500.0 * (fx - fy);
            bb = 200.0 * (fy - fz);
        }

        private static double LabCurve(double t)
        {
            return t > 216.0 / 24389.0 ? CubeRoot(t) : (24389.0 / 27.0 * t + 16.0) / 116.0;
        }

        private static double CubeRoot(double value)
        {
            if (value == 0.0) return 0.0;
            double y = Math.Exp(Math.Log(value) / 3.0);
            y = (2.0 * y + value / (y * y)) / 3.0;
            y = (2.0 * y + value / (y * y)) / 3.0;
            return y;
        }

        private static double[] LeastSquares(double[,] a, double[] b, int rows, int cols)
        {
            double[,] normal = new double[cols, cols];
            double[] rhs = new double[cols];
            for (int i = 0; i < cols; i++)
            {
                for (int j = 0; j <= i; j++)
                {
                    double sum = 0.0;
                    for (int r = 0; r < rows; r++) sum += a[r, i] * a[r, j];
                    normal[i, j] = sum;
                    normal[j, i] = sum;
                }
                double bs = 0.0;
                for (int r = 0; r < rows; r++) bs += a[r, i] * b[r];
                rhs[i] = bs;
            }
            return SolveLinearMatrix(normal, rhs, cols);
        }

        private static double[] SolveLinearMatrix(double[,] a, double[] b, int n)
        {
            double[] x = new double[n];
            double[,] m = (double[,])a.Clone();
            double[] rhs = (double[])b.Clone();
            for (int k = 0; k < n; k++)
            {
                int pivot = k;
                for (int i = k + 1; i < n; i++)
                    if (Math.Abs(m[i, k]) > Math.Abs(m[pivot, k])) pivot = i;
                if (Math.Abs(m[pivot, k]) < 1e-20) throw new InvalidOperationException("线性方程组无解。");
                if (pivot != k)
                {
                    for (int j = k; j < n; j++) { double t = m[k, j]; m[k, j] = m[pivot, j]; m[pivot, j] = t; }
                    double tb = rhs[k]; rhs[k] = rhs[pivot]; rhs[pivot] = tb;
                }
                for (int i = k + 1; i < n; i++)
                {
                    double f = m[i, k] / m[k, k];
                    m[i, k] = 0.0;
                    for (int j = k + 1; j < n; j++) m[i, j] -= f * m[k, j];
                    rhs[i] -= f * rhs[k];
                }
            }
            for (int i = n - 1; i >= 0; i--)
            {
                double sum = rhs[i];
                for (int j = i + 1; j < n; j++) sum -= m[i, j] * x[j];
                x[i] = sum / m[i, i];
            }
            return x;
        }

        private static bool SolveLinear(double[] a, double[] b, double[] x, int n)
        {
            double[] m = (double[])a.Clone();
            double[] rhs = (double[])b.Clone();
            for (int k = 0; k < n; k++)
            {
                int pivot = k;
                double best = Math.Abs(m[k * n + k]);
                for (int i = k + 1; i < n; i++)
                {
                    double v = Math.Abs(m[i * n + k]);
                    if (v > best) { best = v; pivot = i; }
                }
                if (best < 1e-20) return false;
                if (pivot != k)
                {
                    for (int j = k; j < n; j++)
                    {
                        double t = m[k * n + j]; m[k * n + j] = m[pivot * n + j]; m[pivot * n + j] = t;
                    }
                    double tb = rhs[k]; rhs[k] = rhs[pivot]; rhs[pivot] = tb;
                }
                double diag = m[k * n + k];
                for (int i = k + 1; i < n; i++)
                {
                    double f = m[i * n + k] / diag;
                    if (f == 0.0) continue;
                    m[i * n + k] = 0.0;
                    for (int j = k + 1; j < n; j++) m[i * n + j] -= f * m[k * n + j];
                    rhs[i] -= f * rhs[k];
                }
            }
            for (int i = n - 1; i >= 0; i--)
            {
                double sum = rhs[i];
                for (int j = i + 1; j < n; j++) sum -= m[i * n + j] * x[j];
                x[i] = sum / m[i * n + i];
            }
            return true;
        }

        private static double Dot(double[] a, double[] b)
        {
            double sum = 0.0;
            for (int i = 0; i < a.Length; i++) sum += a[i] * b[i];
            return sum;
        }

        private static double Interp(double x, double[] xp, double[] fp)
        {
            if (x <= xp[0]) return fp[0];
            if (x >= xp[xp.Length - 1]) return fp[fp.Length - 1];
            int lo = 0, hi = xp.Length - 1;
            while (hi - lo > 1)
            {
                int mid = (lo + hi) >> 1;
                if (xp[mid] <= x) lo = mid; else hi = mid;
            }
            double f = (x - xp[lo]) / (xp[hi] - xp[lo]);
            return fp[lo] + (fp[hi] - fp[lo]) * f;
        }

        private static void FindRing(double[] x, double h, out int idx, out double frac)
        {
            int n = x.Length;
            double xp0 = x[n - 1] - 360.0;
            double xpn = x[0] + 360.0;
            if (h < xp0)
            {
                idx = 0;
                frac = (h - xp0) / (x[0] - xp0);
                return;
            }
            if (h >= x[n - 1])
            {
                idx = n;
                frac = (h - x[n - 1]) / (xpn - x[n - 1]);
                return;
            }
            int lo = 0, hi = n;
            while (lo < hi)
            {
                int mid = (lo + hi) >> 1;
                if (x[mid] <= h) lo = mid + 1; else hi = mid;
            }
            int search = lo - 1;
            if (search < 0) { idx = 0; frac = (h - xp0) / (x[0] - xp0); }
            else { idx = search + 1; double right = search + 1 < n ? x[search + 1] : xpn; frac = (h - x[search]) / (right - x[search]); }
        }

        private static int RingValueIndex(int extendedIndex)
        {
            if (extendedIndex == 0) return 23;
            if (extendedIndex == 25) return 0;
            return extendedIndex - 1;
        }

        private static double[] BuildDegrees()
        {
            double[] d = new double[NodeOrigins.Length];
            for (int i = 0; i < d.Length; i++) d[i] = NodeOrigins[i] * 360.0 / 65536.0;
            return d;
        }

        private static double Clamp(double v, double lo, double hi)
        {
            return v < lo ? lo : (v > hi ? hi : v);
        }

        private static int ClampInt(int v, int lo, int hi)
        {
            return v < lo ? lo : (v > hi ? hi : v);
        }

        private static void PutUInt32(byte[] data, int offset, uint value)
        {
            data[offset] = (byte)value;
            data[offset + 1] = (byte)(value >> 8);
            data[offset + 2] = (byte)(value >> 16);
            data[offset + 3] = (byte)(value >> 24);
        }

        private static bool BytesEqual(byte[] a, byte[] b)
        {
            if (a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
            return true;
        }

        private static bool LabelsMatch(byte[] a, byte[] b)
        {
            int intersection = 0;
            int union = 0;
            for (int i = 0; i < BankLabelSize; i++)
            {
                int av = a[BankLabelOffset + i];
                int bv = b[BankLabelOffset + i];
                int both = av & bv;
                int either = av | bv;
                while (both != 0) { intersection++; both &= both - 1; }
                while (either != 0) { union++; either &= either - 1; }
            }
            // Old builds used FreeType/Pillow masks; the native build uses GDI+.
            // The same text has IoU around 0.66, while unrelated names stay well below 0.58.
            return union > 0 && intersection * 100 >= union * 58;
        }

    }

    internal sealed class MainForm : Form
    {
        private readonly Color Bg = Color.FromArgb(244, 246, 248);
        private readonly Color Card = Color.White;
        private readonly Color Ink = Color.FromArgb(23, 33, 43);
        private readonly Color Muted = Color.FromArgb(100, 116, 139);
        private readonly Color Accent = Color.FromArgb(224, 90, 43);
        private readonly Color Border = Color.FromArgb(219, 226, 234);
        private readonly ListView _list;
        private readonly Label _count;
        private readonly Label _empty;
        private readonly Label _status;
        private readonly ProgressBar _progress;
        private readonly Button _add;
        private readonly Button _remove;
        private readonly Button _clear;
        private readonly Button _run;
        private readonly Button _append;
        private readonly Button _open;
        private readonly List<Row> _rows = new List<Row>();
        private string _lastOutput;
        private ListViewItem _bank;
        private bool _busy;
        private bool _smoke;

        private sealed class Row
        {
            public string Path;
            public ListViewItem Item;
        }

        public MainForm(string[] initial, bool smoke)
        {
            _smoke = smoke;
            Text = "小蚁 M1 · LUT 转换工具";
            BackColor = Bg;
            ForeColor = Ink;
            Font = new Font("Microsoft YaHei UI", 9.5f);
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(780, 610);
            MinimumSize = new Size(720, 570);
            AllowDrop = true;
            try
            {
                string iconPath = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "M1LUT转换工具.ico");
                if (File.Exists(iconPath)) Icon = new Icon(iconPath);
            }
            catch { }

            Panel header = new Panel();
            header.Dock = DockStyle.Top;
            header.Height = 96;
            header.BackColor = Color.FromArgb(24, 36, 48);
            Controls.Add(header);
            Label title = new Label();
            title.Text = "小蚁 M1 · LUT 转换工具";
            title.ForeColor = Color.White;
            title.BackColor = header.BackColor;
            title.Font = new Font("Microsoft YaHei UI", 19f, FontStyle.Bold);
            title.AutoSize = true;
            title.Location = new Point(26, 17);
            header.Controls.Add(title);
            Label subtitle = new Label();
            subtitle.Text = "将 .cube 转换并打包成相机可用的 M1LUT.BIN";
            subtitle.ForeColor = Color.FromArgb(203, 213, 225);
            subtitle.BackColor = header.BackColor;
            subtitle.AutoSize = true;
            subtitle.Location = new Point(29, 60);
            header.Controls.Add(subtitle);

            Panel body = new Panel();
            body.Dock = DockStyle.Fill;
            body.Padding = new Padding(24, 17, 24, 16);
            body.BackColor = Bg;
            Controls.Add(body);
            body.BringToFront();

            Label section = new Label();
            section.Text = "待转换的 CUBE 文件";
            section.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold);
            section.AutoSize = true;
            section.Location = new Point(24, 17);
            body.Controls.Add(section);
            _count = new Label();
            _count.Text = "已选 0 / 26";
            _count.AutoSize = true;
            _count.ForeColor = Muted;
            _count.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            _count.Location = new Point(684, 19);
            body.Controls.Add(_count);

            Panel listBox = new Panel();
            listBox.BackColor = Card;
            listBox.Location = new Point(24, 48);
            listBox.Size = new Size(732, 270);
            listBox.Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right;
            body.Controls.Add(listBox);

            _list = new ListView();
            _list.Dock = DockStyle.Fill;
            _list.View = View.Details;
            _list.FullRowSelect = true;
            _list.HideSelection = false;
            _list.MultiSelect = true;
            _list.BorderStyle = BorderStyle.FixedSingle;
            _list.BackColor = Card;
            _list.Columns.Add("文件名", 455);
            _list.Columns.Add("大小", 110);
            _list.Columns.Add("状态", 145);
            _list.SelectedIndexChanged += delegate { UpdateButtons(); };
            listBox.Controls.Add(_list);
            _empty = new Label();
            _empty.Text = "拖入 M1LUT.BIN 或 CUBE 文件";
            _empty.TextAlign = ContentAlignment.MiddleCenter;
            _empty.ForeColor = Color.FromArgb(148, 163, 184);
            _empty.BackColor = Card;
            _empty.Font = new Font("Microsoft YaHei UI", 11f);
            _empty.AutoSize = true;
            _empty.Location = new Point(260, 108);
            _empty.Anchor = AnchorStyles.None;
            listBox.Controls.Add(_empty);
            _empty.BringToFront();

            _add = MakeButton("添加 CUBE 文件", true);
            _add.Location = new Point(24, 330);
            _add.Click += delegate { AddDialog(); };
            body.Controls.Add(_add);
            _remove = MakeButton("移除所选", false);
            _remove.Location = new Point(171, 330);
            _remove.Click += delegate { RemoveSelected(); };
            body.Controls.Add(_remove);
            _clear = MakeButton("清空列表", false);
            _clear.Location = new Point(276, 330);
            _clear.Click += delegate { ClearAll(); };
            body.Controls.Add(_clear);

            Label tip = new Label();
            tip.Text = "可同时拖入一个现有色表和多个 .cube 文件。徕卡 M9 已内置，无需添加。";
            tip.ForeColor = Muted;
            tip.AutoSize = true;
            tip.Location = new Point(24, 374);
            body.Controls.Add(tip);

            Panel footer = new Panel();
            footer.BackColor = Card;
            footer.Location = new Point(24, 408);
            footer.Size = new Size(732, 66);
            footer.Anchor = AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom;
            body.Controls.Add(footer);
            _run = MakeButton("生成 M1LUT.BIN", true);
            _run.Location = new Point(14, 13);
            _run.Click += delegate { StartConvert(false); };
            footer.Controls.Add(_run);
            _append = MakeButton("添加到现有 M1LUT.BIN", false);
            _append.Location = new Point(170, 13);
            _append.Click += delegate { StartConvert(true); };
            footer.Controls.Add(_append);
            _open = MakeButton("打开输出文件夹", false);
            _open.Location = new Point(390, 13);
            _open.Click += delegate { OpenOutput(); };
            footer.Controls.Add(_open);

            _status = new Label();
            _status.Text = "请选择 1–26 个三维 CUBE 文件，再生成新色表或添加到现有 M1LUT.BIN。";
            _status.AutoEllipsis = true;
            _status.Location = new Point(24, 492);
            _status.Size = new Size(732, 28);
            _status.Anchor = AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom;
            body.Controls.Add(_status);
            _progress = new ProgressBar();
            _progress.Location = new Point(24, 526);
            _progress.Size = new Size(732, 18);
            _progress.Anchor = AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom;
            _progress.Maximum = 100;
            body.Controls.Add(_progress);

            DragEnter += HandleDragEnter;
            DragDrop += HandleDragDrop;
            EnableChildDrops(this);

            if (initial != null && initial.Length > 0)
            {
                AddPaths(initial, true);
            }
            UpdateView();
            if (_smoke)
            {
                System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
                timer.Interval = 900;
                timer.Tick += delegate { timer.Stop(); Close(); };
                timer.Start();
            }
        }

        private Button MakeButton(string text, bool primary)
        {
            Button b = new Button();
            b.Text = text;
            b.AutoSize = false;
            b.Height = 34;
            b.Width = Math.Max(110, TextRenderer.MeasureText(text, Font).Width + 34);
            b.FlatStyle = FlatStyle.Flat;
            b.FlatAppearance.BorderSize = 0;
            b.BackColor = primary ? Accent : Color.FromArgb(232, 237, 243);
            b.ForeColor = primary ? Color.White : Ink;
            b.Font = new Font("Microsoft YaHei UI", 9.5f, primary ? FontStyle.Bold : FontStyle.Regular);
            b.Cursor = Cursors.Hand;
            b.UseVisualStyleBackColor = false;
            return b;
        }

        private void EnableChildDrops(Control parent)
        {
            foreach (Control c in parent.Controls)
            {
                c.AllowDrop = true;
                c.DragEnter += HandleDragEnter;
                c.DragDrop += HandleDragDrop;
                EnableChildDrops(c);
            }
        }

        private void HandleDragEnter(object sender, DragEventArgs e)
        {
            if (!_busy && e.Data.GetDataPresent(DataFormats.FileDrop)) e.Effect = DragDropEffects.Copy;
            else e.Effect = DragDropEffects.None;
        }

        private void HandleDragDrop(object sender, DragEventArgs e)
        {
            if (_busy) return;
            string[] paths = e.Data.GetData(DataFormats.FileDrop) as string[];
            if (paths != null) AddPaths(paths, false);
        }

        private void AddDialog()
        {
            if (_busy) return;
            using (OpenFileDialog d = new OpenFileDialog())
            {
                d.Title = "选择 CUBE 文件（最多 26 个）";
                d.Filter = "CUBE 色彩查找表 (*.cube)|*.cube|所有文件 (*.*)|*.*";
                d.Multiselect = true;
                if (d.ShowDialog(this) == DialogResult.OK) AddPaths(d.FileNames, false);
            }
        }

        private void LoadBank(string path)
        {
            string full = Path.GetFullPath(path);
            if (new FileInfo(full).Length > 16 + LutEngine.BankMax * LutEngine.BankProfileSize)
                throw new ArgumentException("文件过大，请选择 M1LUT.BIN 色表，不能使用相机模块或固件。");
            int count = LutEngine.ReadExistingBank(File.ReadAllBytes(full)).Count;
            if (_bank != null) _list.Items.Remove(_bank);
            _bank = new ListViewItem(new string[] { full, SizeText(full), "已有 " + count + " 个 LUT" });
            _bank.ForeColor = Accent;
            _list.Items.Insert(0, _bank);
            _status.Text = "已载入 " + count + " 个 LUT，还可追加 " + (LutEngine.BankMax-count) + " 个。";
            UpdateView();
        }

        private void AddPaths(string[] paths, bool quiet)
        {
            if (_busy) return;
            List<string> files;
            try
            {
                string bank = null;
                List<string> inputs = new List<string>();
                foreach (string path in paths)
                {
                    if (!Directory.Exists(path) && string.Equals(Path.GetExtension(path), ".bin", StringComparison.OrdinalIgnoreCase))
                    {
                        if (bank != null) throw new ArgumentException("一次只能载入一个现有色表。");
                        bank = path;
                    }
                    else inputs.Add(path);
                }
                files = inputs.Count == 0 ? new List<string>() : LutEngine.CollectInputs(inputs);
                if (bank != null) LoadBank(bank);
            }
            catch (Exception ex)
            {
                _status.Text = ex.Message;
                if (!quiet) MessageBox.Show(this, ex.Message, "无法添加", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            HashSet<string> existingPaths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            HashSet<string> existingNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (Row row in _rows)
            {
                existingPaths.Add(Path.GetFullPath(row.Path));
                existingNames.Add(Path.GetFileNameWithoutExtension(row.Path));
            }
            List<string> rejected = new List<string>();
            int added = 0;
            foreach (string file in files)
            {
                string full = Path.GetFullPath(file);
                string name = Path.GetFileNameWithoutExtension(full);
                if (_rows.Count >= LutEngine.BankMax) { rejected.Add("最多 26 个，已忽略：" + Path.GetFileName(full)); continue; }
                if (existingPaths.Contains(full) || existingNames.Contains(name)) continue;
                if (string.Equals(name, "徕卡m9", StringComparison.OrdinalIgnoreCase))
                {
                    rejected.Add("徕卡 M9 已内置：" + Path.GetFileName(full));
                    continue;
                }
                ListViewItem item = new ListViewItem(new string[] { Path.GetFileName(full), SizeText(full), "等待转换" });
                _list.Items.Add(item);
                Row row = new Row(); row.Path = full; row.Item = item;
                _rows.Add(row);
                existingPaths.Add(full);
                existingNames.Add(name);
                added++;
            }
            UpdateView();
            if (rejected.Count > 0)
                MessageBox.Show(this, string.Join("\r\n", rejected.ToArray()), "部分文件未加入", MessageBoxButtons.OK, MessageBoxIcon.Information);
            else if (added > 0)
                _status.Text = "已加入 " + added + " 个文件。" + (_bank == null ? "可生成新色表或追加到已有色表。" : "点击「添加到现有 M1LUT.BIN」确认追加。");
        }

        private void RemoveSelected()
        {
            if (_busy) return;
            if (_bank != null && _bank.Selected) { _list.Items.Remove(_bank); _bank = null; }
            List<Row> keep = new List<Row>();
            foreach (Row row in _rows)
            {
                if (row.Item.Selected) _list.Items.Remove(row.Item);
                else keep.Add(row);
            }
            _rows.Clear();
            _rows.AddRange(keep);
            UpdateView();
            _status.Text = "还剩 " + _rows.Count.ToString() + " 个文件。";
        }

        private void ClearAll()
        {
            if (_busy) return;
            _rows.Clear();
            _bank = null;
            _list.Items.Clear();
            UpdateView();
            _status.Text = "列表已清空。";
        }

        private void StartConvert(bool append)
        {
            if (_busy) return;
            if (append && _bank == null)
            {
                using (OpenFileDialog d = new OpenFileDialog())
                {
                    d.Title = "选择现有的 M1LUT.BIN";
                    d.Filter = "M1 LUT 色表 (*.bin)|*.bin";
                    if (d.ShowDialog(this) != DialogResult.OK) return;
                    AddPaths(d.FileNames, false);
                    if (_bank == null) return;
                }
            }
            if (append && _rows.Count == 0) AddDialog();
            if (_rows.Count == 0) return;
            List<string> files;
            try
            {
                List<string> raw = new List<string>();
                foreach (Row row in _rows) raw.Add(row.Path);
                files = LutEngine.CollectInputs(raw);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, ex.Message, "无法添加", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            string existing = null;
            List<byte[]> existingProfiles = null;
            if (append)
            {
                existing = _bank.Text;
                try { existingProfiles = LutEngine.ReadExistingBank(File.ReadAllBytes(existing)); }
                catch (Exception ex)
                {
                    MessageBox.Show(this, ex.Message, "无法读取现有色表", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return;
                }
                int remaining = LutEngine.BankMax - existingProfiles.Count;
                if (remaining <= 0)
                {
                    MessageBox.Show(this, "现有色表已有 " + existingProfiles.Count.ToString() + " 个外置 LUT，最多只能有 26 个。", "已达到上限", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
                if (files.Count > remaining)
                {
                    MessageBox.Show(this, "现有色表已有 " + existingProfiles.Count.ToString() + " 个 LUT，还能添加 " + remaining.ToString() +
                        " 个；本次选择了 " + files.Count.ToString() + " 个。", "数量超出上限", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
            }
            string outPath = null;
            using (SaveFileDialog d = new SaveFileDialog())
            {
                d.Title = append ? "保存添加后的 M1LUT.BIN" : "保存新的 M1LUT.BIN";
                d.FileName = "M1LUT.BIN";
                d.Filter = "M1 LUT 色表 (*.bin)|*.bin|所有文件 (*.*)|*.*";
                d.OverwritePrompt = false;
                if (append)
                {
                    d.InitialDirectory = Path.GetDirectoryName(existing);
                }
                if (d.ShowDialog(this) != DialogResult.OK) return;
                outPath = d.FileName;
            }
            if (!string.Equals(Path.GetFileName(outPath), "M1LUT.BIN", StringComparison.OrdinalIgnoreCase))
            {
                MessageBox.Show(this, "输出文件必须命名为 M1LUT.BIN。", "文件名不正确", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            if (append)
            {
                int total = existingProfiles.Count + files.Count;
                string prompt = string.Equals(Path.GetFullPath(outPath), Path.GetFullPath(existing), StringComparison.OrdinalIgnoreCase)
                    ? "将写回现有 M1LUT.BIN，覆盖前会自动保留一份备份。\r\n\r\n"
                    : "将保存到：\r\n" + outPath + "\r\n\r\n";
                if (MessageBox.Show(this, prompt + "现有 " + existingProfiles.Count.ToString() + " 个 LUT，新增 " + files.Count.ToString() +
                    " 个，共 " + total.ToString() + " 个。继续？", "确认添加", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            }
            else if (File.Exists(outPath) &&
                MessageBox.Show(this, "文件已存在，是否覆盖？\r\n" + outPath, "确认覆盖", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            {
                return;
            }

            _lastOutput = null;
            SetBusy(true);
            _progress.Value = 0;
            foreach (Row row in _rows) row.Item.SubItems[2].Text = "排队中";
            _status.Text = append ? "正在读取现有色表并准备转换引擎…" : "正在准备转换引擎…";
            Action<int, int, string> progress = delegate(int done, int total, string text)
            {
                if (IsDisposed) return;
                try
                {
                    BeginInvoke((Action)delegate
                    {
                        _progress.Value = Math.Min(100, (int)(100.0 * done / Math.Max(1, total)));
                        _status.Text = text;
                        for (int i = 0; i < Math.Min(done, _rows.Count); i++)
                            _rows[i].Item.SubItems[2].Text = i + 1 < done ? "已完成" : "正在转换";
                    });
                }
                catch { }
            };
            Task.Factory.StartNew(delegate
            {
                try
                {
                    int size;
                    if (append) size = LutEngine.ConvertAppend(existing, files, outPath, progress);
                    else size = LutEngine.ConvertFiles(files, outPath, progress);
                    string full = Path.GetFullPath(outPath);
                    if (!IsDisposed)
                    {
                        BeginInvoke((Action)delegate
                        {
                            _lastOutput = full;
                            SetBusy(false);
                            _progress.Value = 100;
                            if (append)
                            {
                                ClearAll();
                                AddPaths(new string[] { full }, false);
                            }
                            else foreach (Row row in _rows) row.Item.SubItems[2].Text = "已完成";
                            _status.Text = "完成：" + full + "（" + size.ToString() + " 字节）";
                            UpdateButtons();
                        });
                    }
                }
                catch (Exception ex)
                {
                    if (!IsDisposed)
                    {
                        BeginInvoke((Action)delegate
                        {
                            SetBusy(false);
                            _status.Text = "转换失败：" + ex.Message;
                            MessageBox.Show(this, ex.Message, "转换失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                        });
                    }
                }
            });
        }

        private void OpenOutput()
        {
            if (string.IsNullOrEmpty(_lastOutput)) return;
            string folder = Path.GetDirectoryName(_lastOutput);
            if (Directory.Exists(folder)) System.Diagnostics.Process.Start("explorer.exe", "\"" + folder + "\"");
        }

        private void SetBusy(bool busy)
        {
            _busy = busy;
            _add.Enabled = !busy;
            _remove.Enabled = !busy;
            _clear.Enabled = !busy;
            _list.Enabled = !busy;
            UpdateButtons();
        }

        private void UpdateView()
        {
            _empty.Visible = _list.Items.Count == 0;
            _count.Text = "已选 " + _rows.Count.ToString() + " / 26";
            UpdateButtons();
        }

        private void UpdateButtons()
        {
            bool ready = !_busy && _rows.Count > 0;
            _run.Enabled = ready && _bank == null;
            _append.Enabled = !_busy;
            _open.Enabled = !_busy && !string.IsNullOrEmpty(_lastOutput);
            _remove.Enabled = !_busy;
            _clear.Enabled = !_busy;
        }

        private static string SizeText(string path)
        {
            try
            {
                long n = new FileInfo(path).Length;
                return n >= 1024 * 1024 ? (n / 1048576.0).ToString("0.0", CultureInfo.InvariantCulture) + " MB"
                                       : (n / 1024.0).ToString("0", CultureInfo.InvariantCulture) + " KB";
            }
            catch { return "-"; }
        }
    }
}
