// Standalone Windows converter for the V61 SD sound slots. No external codecs.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Media;
using System.Windows.Forms;

internal sealed class Clip
{
    public const int Hz = 48000;
    public readonly string Name;
    public readonly int Rate;
    public readonly float[] Samples;
    public int LengthMs { get { return (int)((long)Samples.Length * 1000 / Rate); } }

    static void Check(bool valid, string reason)
    {
        if (!valid) throw new InvalidDataException(reason);
    }

    public Clip(string path)
    {
        Name = Path.GetFullPath(path);
        using (var reader = new BinaryReader(File.OpenRead(Name)))
        {
            Stream f = reader.BaseStream;
            Check(f.Length >= 44 && reader.ReadUInt32() == 0x46464952, "请选择未压缩的 WAV 文件。");
            long end = reader.ReadUInt32() + 8L;
            Check(end <= f.Length && reader.ReadUInt32() == 0x45564157, "WAV 文件损坏或不完整。");
            int format = 0, channels = 0, bits = 0, stride = 0;
            long offset = 0, bytes = 0;
            for (int chunks=0; f.Position + 8 <= end; ++chunks)
            {
                Check(chunks < 4096, "WAV 块过多。");
                uint id = reader.ReadUInt32(), size = reader.ReadUInt32();
                long next = f.Position + size;
                Check(next <= end, "WAV 数据长度错误。");
                if (id == 0x20746d66)
                {
                    Check(format == 0 && size >= 16, "WAV 格式块无效。");
                    format = reader.ReadUInt16(); channels = reader.ReadUInt16(); Rate = reader.ReadInt32();
                    reader.ReadUInt32(); stride = reader.ReadUInt16(); bits = reader.ReadUInt16();
                    if (format == 65534 && size >= 40)
                    {
                        Check(reader.ReadUInt16() >= 22, "WAV 扩展格式无效。");
                        reader.ReadUInt16(); reader.ReadUInt32();
                        Guid codec = new Guid(reader.ReadBytes(16));
                        if (codec == new Guid("00000001-0000-0010-8000-00aa00389b71")) format=1;
                        if (codec == new Guid("00000003-0000-0010-8000-00aa00389b71")) format=3;
                    }
                }
                else if (id == 0x61746164 && offset == 0) { offset = f.Position; bytes = size; }
                f.Position = next + (size & 1);
            }
            Check((channels==1 || channels==2) && Rate>=8000 && Rate<=192000 &&
                  ((format==1 && (bits==8 || bits==16 || bits==24 || bits==32)) || (format==3 && bits==32)),
                  "支持单声道或双声道 WAV，PCM 8/16/24/32 位或 32 位浮点，8 至 192 kHz。");
            Check(stride == channels*bits/8 && bytes>=stride && bytes%stride==0, "缺少完整音频数据。");
            Check(bytes/stride <= Math.Min(120L*Rate, 12000000L), "音频过长，请先截取一小段声音。");
            f.Position = offset;
            Samples = new float[bytes/stride];
            for (int i=0; i<Samples.Length; ++i)
            {
                double v=0;
                for (int k=0; k<channels; ++k)
                {
                    if (format==3) v+=reader.ReadSingle();
                    else if (bits==8) v+=(reader.ReadByte()-128)/128.0;
                    else if (bits==16) v+=reader.ReadInt16()/32768.0;
                    else if (bits==24) v+=(reader.ReadByte()+(reader.ReadInt16()<<8))/8388608.0;
                    else v+=reader.ReadInt32()/2147483648.0;
                }
                Check(Math.Abs(v) <= 64, "音频包含无效采样值。");
                Samples[i]=(float)(v/channels);
            }
        }
    }

    // Windowed sinc, with the cutoff and support scaled for downsampling.
    double Read(double pos)
    {
        if (Rate==Hz) return Samples[(int)pos];
        double ratio=Math.Min(1, (double)Hz/Rate), radius=12/ratio, total=0, weight=0;
        int hi=Math.Min(Samples.Length-1,(int)(pos+radius));
        for (int j=Math.Max(0,(int)Math.Ceiling(pos-radius)); j<=hi; ++j)
        {
            double x=(j-pos)*ratio*Math.PI;
            double w=(Math.Abs(x)<1e-9?1:Math.Sin(x)/x)*(.5+.5*Math.Cos(x/12));
            total+=Samples[j]*w;weight+=w;
        }
        return total/weight;
    }

    public byte[] Render(int startMs, int gainDb, int limitMs)
    {
        Check(startMs>=0 && startMs<=120000 && gainDb>=-30 && gainDb<=12, "截取位置或增益超出范围。");
        double start=(double)startMs*Rate/1000.0;
        int count=Math.Min(limitMs*48,(int)Math.Floor((Samples.Length-start)*Hz/Rate));
        Check(count>=2,"起点太靠近结尾，请向前移动。");
        var data=new double[count];
        double peak=0;
        for (int i=0;i<count;++i)
        {
            double fade=Math.Min(1,Math.Min(i/48.0,(count-1-i)/240.0));
            double s=Read(start+i*(double)Rate/Hz)*fade;
            data[i]=s;peak=Math.Max(peak,Math.Abs(s));
        }
        double scale=32767*Math.Min(Math.Pow(10,gainDb/20.0),.99/Math.Max(.001,peak));
        byte[] pcm=new byte[Math.Max(960,(count+1)&~1)*2];
        for (int i=0;i<count;++i)
        {
            int s=(int)Math.Round(scale*data[i]);
            pcm[i*2]=(byte)s;pcm[i*2+1]=(byte)(s>>8);
        }
        return pcm;
    }

    public static byte[] Package(byte[] pcm, bool wav)
    {
        using (var buf=new MemoryStream())
        using (var w=new BinaryWriter(buf))
        {
            if (wav)
            {
                w.Write(0x46464952);w.Write(36+pcm.Length);w.Write(0x45564157);w.Write(0x20746d66);
                w.Write(16);w.Write(0x10001);w.Write(Hz);w.Write(Hz*2);w.Write(0x100002);
                w.Write(0x61746164);w.Write(pcm.Length);
            }
            else
            {
                uint crc=0xffffffff;
                foreach(byte b in pcm)
                {
                    crc^=b;
                    for (int k=0;k<8;k++) crc=(crc>>1)^((crc&1)!=0?0xedb88320u:0);
                }
                w.Write(0x31533159);w.Write(~crc);
            }
            w.Write(pcm);return buf.ToArray();
        }
    }
}

internal static class Export
{
    public static readonly string[] Files={"M1SHOT.BIN","M1FOCUS.BIN"};
    public static readonly int[] Limit={325,160};
    public static string Save(string folder, Clip[] clips, int[] starts, int[] gains)
    {
        if (String.IsNullOrWhiteSpace(folder)) throw new ArgumentException("请选择输出文件夹。");
        if (clips[0]==null && clips[1]==null) throw new ArgumentException("请先选择快门或对焦声音。");
        var paths=new List<string>();var temp=new List<string>();
        var result=new List<string>();var replaced=new bool[2];
        Directory.CreateDirectory(folder);
        try
        {
            for(int i=0;i<2;i++) if(clips[i]!=null)
            {
                string path=Path.GetFullPath(Path.Combine(folder,Files[i]));
                foreach(Clip c in clips) if(c!=null && (String.Equals(path,c.Name,StringComparison.OrdinalIgnoreCase) ||
                    String.Equals(path+".bak",c.Name,StringComparison.OrdinalIgnoreCase))) throw new IOException("不能覆盖源文件。");
                var pcm=clips[i].Render(starts[i],gains[i],Limit[i]);
                var pack=Clip.Package(pcm,false);
                string stage=path+"."+Guid.NewGuid().ToString("N")+".tmp";
                paths.Add(path);temp.Add(stage);result.Add(Files[i]+"  "+pcm.Length/96+" ms");
                using (var stream=new FileStream(stage,FileMode.CreateNew,FileAccess.Write))
                { stream.Write(pack,0,pack.Length);stream.Flush(true); }
                if (!System.Linq.Enumerable.SequenceEqual(pack,File.ReadAllBytes(stage))) throw new IOException("写入校验失败。");
            }
            // Rename on the same FAT/exFAT volume, retaining the last good copy.
            int done=0;
            try
            {
                for(;done<paths.Count;done++)
                {
                    string p=paths[done];bool old=File.Exists(p);
                    if(old) { File.Delete(p+".bak");File.Move(p,p+".bak"); }
                    try { File.Move(temp[done],p); }
                    catch { if(old && !File.Exists(p)) File.Move(p+".bak",p);throw; }
                    replaced[done]=old;temp[done]=null;
                }
            }
            catch
            {
                while(done>0)
                {
                    string p=paths[--done];File.Delete(p);
                    if(replaced[done]) File.Move(p+".bak",p);
                }
                throw;
            }
            return String.Join("     ",result);
        }
        finally { foreach(string p in temp) if(p!=null && File.Exists(p)) File.Delete(p); }
    }
}

internal sealed class SoundWindow : Form
{
    static readonly Color Ink=Color.FromArgb(28,42,47), Muted=Color.FromArgb(77,98,103), Accent=Color.FromArgb(0,111,101);
    readonly Clip[] clips=new Clip[2];
    readonly Label[] names=new Label[2];
    readonly NumericUpDown[] starts=new NumericUpDown[2], gains=new NumericUpDown[2];
    readonly PictureBox[] waves=new PictureBox[2];
    readonly Button[] play=new Button[2],clear=new Button[2];
    readonly TextBox path=new TextBox();
    readonly ToolTip tips=new ToolTip();
    readonly Label message;
    readonly Button save;
    SoundPlayer player;

    T Add<T>(T t,int x,int y,int w,int h) where T:Control
    {
        t.SetBounds(x,y,w,h);Controls.Add(t);return t;
    }
    Label TextAt(string text,int x,int y,int width,float size,bool bold)
    {
        return Add(new Label { Text=text, AutoEllipsis=true, TextAlign=ContentAlignment.MiddleLeft,
            Font=new Font(Font.FontFamily,size,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel),
            ForeColor=bold?Ink:Muted },x,y,width,30);
    }
    Button Command(string text,int x,int y,int w,Action action,bool primary=false)
    {
        Button b=Add(new Button {Text=text,FlatStyle=FlatStyle.Flat,Cursor=Cursors.Hand,
            BackColor=primary?Accent:Color.White,ForeColor=primary?Color.White:Ink},x,y,w,34);
        b.FlatAppearance.BorderColor=primary?Accent:Color.FromArgb(196,209,210);
        b.Click+=delegate { Try(action); };return b;
    }
    void Try(Action action)
    {
        try { action(); }
        catch(Exception e) { MessageBox.Show(this,e.Message,Text,MessageBoxButtons.OK,MessageBoxIcon.Warning); }
    }
    void AddSlot(int i,int y)
    {
        string title=i==0?"快门声音":"对焦声音";
        TextAt(title,26,y,120,18,true);
        TextAt(Export.Files[i]+"   /   "+Export.Limit[i]+" ms",148,y,235,14,false);
        Command("选择 WAV",386,y,112,delegate {
            using(var d=new OpenFileDialog {Title=title,Filter="WAV 音频|*.wav", CheckFileExists=true})
                if (d.ShowDialog(this)==DialogResult.OK) LoadFile(i,d.FileName);
        });
        play[i]=Command("试听",510,y,78,delegate {
            StopAudio();byte[] data=Clip.Package(clips[i].Render((int)starts[i].Value,(int)gains[i].Value,Export.Limit[i]),true);
            player=new SoundPlayer(new MemoryStream(data)); player.Load(); player.Play();
        });
        clear[i]=Command("清除",600,y,78,delegate { LoadFile(i,null); });
        var wave=waves[i]=Add(new PictureBox {BackColor=Color.FromArgb(231,239,238),AllowDrop=true},26,y+44,652,60);
        wave.Paint+=delegate(object sender,PaintEventArgs e) { DrawWave(i,e.Graphics); };
        wave.MouseDown+=delegate(object sender,MouseEventArgs e) { Seek(i,e); };
        wave.MouseMove+=delegate(object sender,MouseEventArgs e) { Seek(i,e); };
        tips.SetToolTip(wave,"拖入 WAV，或在波形上选择截取起点");
        names[i]=TextAt("未选取文件",26,y+111,302,14,false);
        TextAt("起点 (ms)",338,y+111,76,14,false);
        starts[i]=Add(new NumericUpDown {Minimum=0,Maximum=0,TextAlign=HorizontalAlignment.Right},416,y+114,85,28);
        TextAt("增益 (dB)",524,y+111,78,14,false);
        gains[i]=Add(new NumericUpDown {Minimum=-30,Maximum=12,TextAlign=HorizontalAlignment.Right},606,y+114,72,28);
        starts[i].ValueChanged+=delegate { wave.Invalidate(); };
        play[i].Enabled=clear[i].Enabled=starts[i].Enabled=gains[i].Enabled=false;
        foreach(Control surface in new Control[]{wave,names[i]})
        {
            surface.AllowDrop=true;
            surface.DragEnter+=EnterFile;
            surface.DragDrop+=delegate(object s,DragEventArgs e) { Try(delegate { LoadFile(i,((string[])e.Data.GetData(DataFormats.FileDrop))[0]); }); };
        }
    }
    static void EnterFile(object sender,DragEventArgs e)
    {
        string[] files=e.Data.GetData(DataFormats.FileDrop) as string[];
        e.Effect=files!=null && files.Length==1 && File.Exists(files[0])?DragDropEffects.Copy:DragDropEffects.None;
    }
    void Seek(int i,MouseEventArgs e)
    {
        if (e.Button!=MouseButtons.Left || clips[i]==null) return;
        starts[i].Value=Math.Max(0,Math.Min(starts[i].Maximum,(long)clips[i].LengthMs*e.X/waves[i].Width));
    }
    void DrawWave(int i,Graphics g)
    {
        Clip clip=clips[i];PictureBox w=waves[i];
        if(clip==null)
        {
            TextRenderer.DrawText(g,"拖入 WAV",Font,w.ClientRectangle,Muted,TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter);
            return;
        }
        int x0=(int)starts[i].Value*w.Width/Math.Max(1,clip.LengthMs);
        int x1=Math.Min(w.Width,((int)starts[i].Value+Export.Limit[i])*w.Width/Math.Max(1,clip.LengthMs));
        int mid=w.Height/2;float[] samples=clip.Samples;
        using(var bg=new SolidBrush(Color.FromArgb(190,226,218)))
        using(var pen=new Pen(Accent))
        {
            g.FillRectangle(bg,x0,0,Math.Max(2,x1-x0),w.Height);
            for(int x=0;x<w.Width;x++)
            {
                int a=(int)((long)x*samples.Length/w.Width),b=(int)((long)(x+1)*samples.Length/w.Width);
                float peak=Math.Abs(samples[a]);
                for(int j=a+1;j<b;j+=Math.Max(1,(b-a)/128)) peak=Math.Max(peak,Math.Abs(samples[j]));
                int h=1+(int)(Math.Min(1,peak)*(mid-3));
                g.DrawLine(x>=x0 && x<x1?pen:Pens.DarkGray,x,mid-h,x,mid+h);
            }
            g.DrawLine(Pens.DarkOrange,x0,0,x0,w.Height);
        }
    }
    void StopAudio()
    {
        if(player==null) return;
        player.Stop();player.Stream.Dispose();player.Dispose();player=null;
    }
    void LoadFile(int i,string file)
    {
        Clip clip=file==null?null:new Clip(file);StopAudio();clips[i]=clip;
        names[i].Text=clip==null?"未选取文件":Path.GetFileName(file)+"   /   "+clip.LengthMs+" ms";
        tips.SetToolTip(names[i],file??"");
        starts[i].Value=0;starts[i].Maximum=clip==null?0:Math.Max(0,clip.LengthMs-1);gains[i].Value=0;
        play[i].Enabled=clear[i].Enabled=starts[i].Enabled=gains[i].Enabled=clip!=null;
        waves[i].Invalidate();save.Enabled=clips[0]!=null || clips[1]!=null;message.Text="";
    }
    public SoundWindow()
    {
        Text="小蚁 M1  |  声音转换工具";ClientSize=new Size(704,540);StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;BackColor=Color.White;ForeColor=Ink;
        Font=new Font("Microsoft YaHei UI",15,FontStyle.Regular,GraphicsUnit.Pixel);
        TextAt("M1  /  自定义声音",26,14,360,23,true);
        TextAt("V61   /   48 kHz   /   16 bit   /   单声道",372,16,306,14,false).TextAlign=ContentAlignment.MiddleRight;
        foreach(int y in new int[]{58,232,406}) Add(new Panel {BackColor=Color.FromArgb(216,226,226)},26,y,652,1);
        AddSlot(0,74);AddSlot(1,248);
        TextAt("输出目录",26,424,85,15,true);
        Add(path,118,426,460,28);path.Text=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"M1声音");
        Command("浏览",590,421,88,delegate {
            using(var d=new FolderBrowserDialog {Description="选择输出文件夹或 SD 卡根目录",SelectedPath=path.Text})
                if(d.ShowDialog(this)==DialogResult.OK)path.Text=d.SelectedPath;
        });
        message=TextAt("",26,480,480,14,false);message.ForeColor=Accent;
        save=Command("生成声音文件",516,478,162,delegate {
            message.Text="";
            message.Text="已生成   "+Export.Save(path.Text,clips,new int[]{(int)starts[0].Value,(int)starts[1].Value},
                new int[]{(int)gains[0].Value,(int)gains[1].Value});
        },true);save.Enabled=false;
        AllowDrop=true;DragEnter+=EnterFile;
        DragDrop+=delegate(object s,DragEventArgs e) { Try(delegate {
            LoadFile(PointToClient(new Point(e.X,e.Y)).Y<232?0:1,((string[])e.Data.GetData(DataFormats.FileDrop))[0]);
        }); };
        FormClosed+=delegate { StopAudio();tips.Dispose(); };
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            if(args.Length>0 && args[0]=="--cli")
            {
                if((args.Length&1)==0) return 2;
                Clip[] c=new Clip[2];int[] start=new int[2],db=new int[2];string folder=null;
                for(int j=1;j<args.Length;j+=2)
                {
                    string opt=args[j],v=args[j+1];int i=opt.StartsWith("--focus")?1:0;
                    switch(opt)
                    {
                        case "--out":folder=v;break;
                        case "--shutter":case "--focus":c[i]=new Clip(v);break;
                        case "--shutter-start":case "--focus-start":start[i]=Int32.Parse(v);break;
                        case "--shutter-db":case "--focus-db":db[i]=Int32.Parse(v);break;
                        default:return 2;
                    }
                }
                Console.WriteLine(Export.Save(folder,c,start,db));return 0;
            }
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            using(var app=new SoundWindow())
            {
                if(args.Length>0 && args[0]=="--smoke-gui")
                {
                    if(args.Length>2)app.LoadFile(0,args[2]);if(args.Length>3)app.LoadFile(1,args[3]);
                    app.StartPosition=FormStartPosition.Manual;app.Location=new Point(-10000,-10000);
                    app.ShowInTaskbar=false;app.Show();Application.DoEvents();
                    using(var bmp=new Bitmap(app.Width,app.Height))
                    { app.DrawToBitmap(bmp,new Rectangle(0,0,app.Width,app.Height));if(args.Length>1)bmp.Save(args[1],System.Drawing.Imaging.ImageFormat.Png); }
                    app.Close();
                    return 0;
                }
                if(args.Length>0)app.Try(delegate {app.LoadFile(0,args[0]);});
                Application.Run(app);
            }
            return 0;
        }
        catch(Exception e) { Console.Error.WriteLine(e.Message);return 1; }
    }
}
