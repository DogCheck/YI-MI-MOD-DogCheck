// Windows .NET Framework, no external image codecs or bundled runtime.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;

internal sealed class OffClip : IDisposable
{
    // Opaque V61 LCD palette, high byte is the actual camera index.
    static readonly uint[] Colors={
        0x57000000,0x161a1a1a,0x302b2b2b,0x35333333,0x3d393939,0x83404040,
        0x974a4a4a,0xa8555555,0xb9666666,0xc26f6f6f,0xcc8e8e8e,0xceaaaaaa,
        0xd0b8b8b8,0xd2c7c7c7,0xd5d5d5d5,0xd6e3e3e3,0xd7f1f1f1,0xdbffffff,
        0x28212c1f,0x2d264a20,0x322d6a23,0x3b369226,0x7c3ca128,0x8742ba2a,
        0x9d4ce52e,0xed00ff00,0x2b241e1f,0xd4ffb81c,0xdcffc400,0xddff8e00,
        0xdeb4202b,0xdf222c92,0xe07e2ca0,0xe1664f1b,0xe2b3831b,0xe46c72b6,
        0xe5b5b9db,0xe6a972c0,0xe7d4b9df,0xe8b59131,0xea84ccff,0xf3ff0000,
        0xfd5d8cad,0xfef4e5c8,0xffd61a7e};
    readonly byte[] cache=new byte[32768];
    public readonly List<Bitmap> Frames=new List<Bitmap>();
    public readonly List<int> Delays=new List<int>();
    public byte[] Data;
    public int Scale;
    public string Name;
    public void Dispose() { foreach(var f in Frames)f.Dispose();Frames.Clear(); }

    byte ColorOf(int c)
    {
        int r=c>>16&255,g=c>>8&255,b=c&255,k=(r>>3)*1024+(g>>3)*32+(b>>3);
        if(cache[k]!=0)return cache[k];
        int best=Int32.MaxValue;
        foreach(uint p in Colors)
        {
            int dr=r-((int)(p>>16)&255),dg=g-((int)(p>>8)&255),db=b-((int)p&255);
            int cost=3*dr*dr+4*dg*dg+2*db*db;
            if(cost<best) {best=cost;cache[k]=(byte)(p>>24);}
        }
        return cache[k];
    }
    static void DrawImage(Graphics g,Image src,int w,int h,bool crop)
    {
        double sx=(double)w/src.Width,sy=(double)h/src.Height;
        double factor=crop?Math.Max(sx,sy):Math.Min(sx,sy);
        int dw=Math.Max(1,(int)Math.Round(src.Width*factor)),dh=Math.Max(1,(int)Math.Round(src.Height*factor));
        g.Clear(Color.Black);g.InterpolationMode=InterpolationMode.HighQualityBicubic;
        g.PixelOffsetMode=PixelOffsetMode.HighQuality;
        using(var attrs=new ImageAttributes())
        {
            attrs.SetWrapMode(WrapMode.TileFlipXY);
            g.DrawImage(src,new Rectangle((w-dw)/2,(h-dh)/2,dw,dh),0,0,src.Width,src.Height,GraphicsUnit.Pixel,attrs);
        }
    }
    static Bitmap Canvas(Image src,bool crop)
    {
        var image=new Bitmap(720,480,PixelFormat.Format32bppRgb);
        using(var g=Graphics.FromImage(image))DrawImage(g,src,720,480,crop);
        return image;
    }
    static Bitmap Example(double t)
    {
        var image=new Bitmap(720,480,PixelFormat.Format32bppRgb);
        using(var g=Graphics.FromImage(image))
        using(var ring=new Pen(Color.FromArgb(142,142,142),3))
        using(var ink=new Pen(Color.White,10))
        using(var edge=new Pen(Color.FromArgb(255,184,28),5))
        {
            g.Clear(Color.Black);g.SmoothingMode=SmoothingMode.AntiAlias;
            g.TranslateTransform(360,240);
            float f=(float)(t*t*(3-2*t));
            float r=104*(1-f);
            if(r>2)
            {
                g.DrawEllipse(ring,-r,-r,r*2,r*2);
                g.DrawArc(edge,-r,-r,r*2,r*2,-90+300*f,65);
                var state=g.Save();g.SetClip(new RectangleF(-r*.79f,-r*.70f,r*1.58f,r*1.40f));
                g.DrawLines(ink,new Point[]{new Point(-51,31),new Point(-51,-30),new Point(-22,5),new Point(7,-30),new Point(7,31)});
                g.DrawLines(ink,new Point[]{new Point(30,-16),new Point(48,-30),new Point(48,31)});
                g.Restore(state);
            }
            for(int j=0;j<4;j++)
            {
                g.RotateTransform(90);float a=126*(1-f);
                if(a>3)g.DrawLines(edge,new PointF[]{new PointF(a-26*(1-f),a),new PointF(a,a),new PointF(a,a-26*(1-f))});
            }
        }
        return image;
    }
    static void CheckImage(Image im)
    {
        if(im.Width>12000 || im.Height>12000 || (long)im.Width*im.Height>36000000 ||
           Math.Max(im.Width,im.Height)>64*Math.Min(im.Width,im.Height))
            throw new InvalidDataException("图片尺寸过大或比例过长，请先缩小或裁切。");
    }
    static void CheckFile(string path)
    {
        string ext=Path.GetExtension(path).ToLowerInvariant();
        if(!new[]{".png",".jpg",".jpeg",".bmp",".gif"}.Contains(ext))
            throw new InvalidDataException("仅支持 GIF、PNG、JPG、BMP 文件。");
        var info=new FileInfo(path);
        if(!info.Exists || info.Length<10 || info.Length>64*1024*1024)
            throw new InvalidDataException("文件不存在、为空或超过 64 MB。");
    }
    static int[] Times(Image gif,int n)
    {
        var times=new int[n];byte[] bytes=null;
        if(gif.PropertyIdList.Contains(0x5100))bytes=gif.GetPropertyItem(0x5100).Value;
        int total=0;
        for(int i=0;i<n;i++)
        {
            int v=bytes!=null && bytes.Length>=4*i+4?BitConverter.ToInt32(bytes,i*4):0;
            times[i]=total+=v>0 && v<=6000?v*10:100;
        }
        return times;
    }
    // Sample a GIF by elapsed time, or an image sequence in filename order.
    static void Read(List<Bitmap> frames,string[] files,int ms,bool crop,bool? fade)
    {
        int slots=Math.Min(12,ms/80);
        if(files.Length==0)
        {
            for(int i=0;i<slots;i++)frames.Add(Example(i/(slots-1.0)));
            return;
        }
        if(files.Length>512)throw new InvalidDataException("每次最多选择 512 个文件。");
        foreach(var path in files)CheckFile(path);
        if(files.Length>1)
        {
            if(files.Any(p=>Path.GetExtension(p).ToLowerInvariant()==".gif"))
                throw new InvalidDataException("请单独选择一个 GIF，或多选静态图片。");
            int n=Math.Min(files.Length,slots);
            for(int i=0;i<n;i++)
            {
                int index=(int)Math.Round((files.Length-1)*i/(n-1.0));
                using(var im=Image.FromFile(files[index])) {CheckImage(im);frames.Add(Canvas(im,crop));}
            }
        }
        else using(var im=Image.FromFile(files[0]))
        {
            CheckImage(im);
            int n=im.FrameDimensionsList.Contains(FrameDimension.Time.Guid)?im.GetFrameCount(FrameDimension.Time):1;
            if(n>512 || n>1 && (long)n*im.Width*im.Height>180000000)
                throw new InvalidDataException("GIF 帧数或尺寸过大，请先裁短或缩小。");
            if(n==1)
            {
                if(!fade.HasValue)fade=true;
                frames.Add(Canvas(im,crop));
                if(fade.Value)while(frames.Count<slots)frames.Add((Bitmap)frames[0].Clone());
            }
            else
            {
                int[] time=Times(im,n);int k=0;
                for(int i=0;i<slots;i++)
                {
                    int at=i*(time[n-1]-1)/(slots-1);
                    while(k<n-1 && time[k]<=at)k++;
                    im.SelectActiveFrame(FrameDimension.Time,k);frames.Add(Canvas(im,crop));
                }
            }
        }
        if(fade==true)for(int i=0;i<frames.Count;i++)
        {
            double amount=Math.Max(0,(double)i/(frames.Count-1)*1.6-.6);
            using(var g=Graphics.FromImage(frames[i]))
            using(var black=new SolidBrush(Color.FromArgb((int)Math.Round(amount*255),0,0,0)))
                g.FillRectangle(black,0,0,720,480);
        }
    }

    byte[] Quantize(Bitmap src,int w,int h)
    {
        var bytes=new byte[w*h];int[] raw=new int[w*h];
        using(var image=new Bitmap(w,h,PixelFormat.Format32bppRgb))
        {
            using(var g=Graphics.FromImage(image))DrawImage(g,src,w,h,false);
            var locked=image.LockBits(new Rectangle(0,0,w,h),ImageLockMode.ReadOnly,PixelFormat.Format32bppRgb);
            try {Marshal.Copy(locked.Scan0,raw,0,raw.Length);}finally {image.UnlockBits(locked);}
        }
        for(int j=0;j<bytes.Length;j++)bytes[j]=ColorOf(raw[j]);
        return bytes;
    }
    static Bitmap Preview(byte[] px,int w,int h)
    {
        int[] lut=new int[256];foreach(uint c in Colors)lut[c>>24]=unchecked((int)(c|0xff000000));
        var a=new int[px.Length];for(int j=0;j<a.Length;j++)a[j]=lut[px[j]];
        var b=new Bitmap(w,h,PixelFormat.Format32bppRgb);
        var d=b.LockBits(new Rectangle(0,0,w,h),ImageLockMode.WriteOnly,PixelFormat.Format32bppRgb);
        try {Marshal.Copy(a,0,d.Scan0,a.Length);}finally {b.UnlockBits(d);}
        return b;
    }
    static byte[] Pack(byte[] p,int width)
    {
        var data=new List<byte>();
        for(int y=0;y<p.Length;y+=width)
        {
            int x=y,last=y+width;
            while(x<last)
            {
                int start=x++;
                while(x<last && x-start<128 && p[x]==p[start])x++;
                if(x-start>=3) {data.Add((byte)(127+x-start));data.Add(p[start]);}
                else
                {
                    while(x<last && x-start<128 && !(x+2<last && p[x]==p[x+1] && p[x]==p[x+2]))x++;
                    data.Add((byte)(x-start-1));
                    for(int j=start;j<x;j++)data.Add(p[j]);
                }
            }
            if(data.Count>65535)return null;
        }
        return data.ToArray();
    }
    static uint Crc(byte[] data)
    {
        uint crc=0xffffffff;
        for(int i=8;i<data.Length;i++)
        {
            crc^=data[i];
            for(int j=0;j<8;j++)crc=(crc>>1)^((crc&1)!=0?0xedb88320u:0);
        }
        return ~crc;
    }
    bool Encode(List<Bitmap> source,int ms,int scale)
    {
        int w=720/scale,h=480/scale;
        var indices=new List<byte[]>();var times=new List<int>();var blocks=new List<byte[]>();
        int size=12;
        for(int i=0;i<source.Count;i++)
        {
            var px=Quantize(source[i],w,h);
            int delay=ms*(i+1)/source.Count-ms*i/source.Count;
            if(indices.Count>0 && px.SequenceEqual(indices.Last())) {times[times.Count-1]+=delay;continue;}
            byte[] b=Pack(px,w);
            if(b==null || (size+=b.Length+4)>65536)return false;
            blocks.Add(b);times.Add(delay);indices.Add(px);
        }
        using(var output=new MemoryStream())using(var bw=new BinaryWriter(output))
        {
            bw.Write(0x314f314d);bw.Write(0);bw.Write((byte)scale);bw.Write((byte)blocks.Count);bw.Write((ushort)0);
            for(int i=0;i<blocks.Count;i++)
            {
                bw.Write((ushort)blocks[i].Length);bw.Write((ushort)times[i]);bw.Write(blocks[i]);
                Frames.Add(Preview(indices[i],w,h));Delays.Add(times[i]);
            }
            while(output.Length%4!=0)bw.Write((byte)0);
            Data=output.ToArray();BitConverter.GetBytes(Crc(Data)).CopyTo(Data,4);Scale=scale;
        }
        return true;
    }
    public OffClip(string[] input,int ms,bool crop,bool? fade)
    {
        if(ms<600 || ms>1500)throw new ArgumentException("时长必须在 600 至 1500 毫秒之间。");
        string[] files=input.OrderBy(s=>s,StringComparer.OrdinalIgnoreCase).ToArray();
        Name=files.Length==0?"内置示例  /  合焦":files.Length==1?Path.GetFileName(files[0]):files.Length+" 张图片  /  "+Path.GetFileName(files[0]);
        var frames=new List<Bitmap>();
        try
        {
            Read(frames,files,ms,crop,fade);
            foreach(int s in new[]{1,2,3,4,5,6,8,10,12})if(Encode(frames,ms,s))return;
            throw new InvalidDataException("动画超出 64 KB，请减少帧数。");
        }
        catch {Dispose();throw;}
        finally {foreach(var f in frames)f.Dispose();}
    }
    public void Save(string folder)
    {
        if(String.IsNullOrWhiteSpace(folder))throw new ArgumentException("请选择输出目录。");
        Directory.CreateDirectory(folder);
        string path=Path.Combine(folder,"M1OFF.BIN"),tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try
        {
            using(var stream=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write))
            {stream.Write(Data,0,Data.Length);stream.Flush(true);}
            if(!Data.SequenceEqual(File.ReadAllBytes(tmp)))throw new IOException("写入校验失败。");
            bool old=File.Exists(path);
            if(old){File.Delete(path+".bak");File.Move(path,path+".bak");}
            try {File.Move(tmp,path);}
            catch {if(old && !File.Exists(path))File.Move(path+".bak",path);throw;}
        }
        finally {if(File.Exists(tmp))File.Delete(tmp);}
    }
}

internal sealed class OffWindow : Form
{
    static readonly Color Ink=Color.FromArgb(24,37,40),Accent=Color.FromArgb(0,111,101),
        Grey=Color.FromArgb(78,97,101),Line=Color.FromArgb(211,222,222);
    readonly PictureBox screen=new PictureBox();
    readonly TrackBar scrub=new TrackBar {AutoSize=false,TickStyle=TickStyle.None,BackColor=Color.White};
    readonly NumericUpDown ms=new NumericUpDown {Minimum=600,Maximum=1500,Increment=100,Value=1200};
    readonly ComboBox fit=new ComboBox(),finish=new ComboBox();
    readonly TextBox folder=new TextBox();
    readonly ToolTip tips=new ToolTip();
    readonly Timer player=new Timer(),update=new Timer {Interval=260};
    readonly Label source,details,status,counter;
    readonly Button play,save;
    string[] files=new string[0];
    OffClip clip;
    bool busy;
    T Put<T>(T t,int x,int y,int w,int h) where T:Control
    {
        t.SetBounds(x,y,w,h);Controls.Add(t);return t;
    }
    Label Caption(string text,int x,int y,int w,int size=14,bool bold=false)
    {
        return Put(new Label {Text=text,ForeColor=bold?Ink:Grey,AutoEllipsis=true,TextAlign=ContentAlignment.MiddleLeft,
            Font=new Font(Font.FontFamily,size,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel)},x,y,w,30);
    }
    Button ActionButton(string text,int x,int y,int w,Action action,bool primary=false)
    {
        var b=Put(new Button {Text=text,FlatStyle=FlatStyle.Flat,Cursor=Cursors.Hand,
            ForeColor=primary?Color.White:Ink,BackColor=primary?Accent:Color.White},x,y,w,36);
        b.FlatAppearance.BorderColor=primary?Accent:Line;
        b.Click+=delegate {Try(action);};return b;
    }
    void Try(Action f)
    {
        try {f();}
        catch(Exception e) {MessageBox.Show(this,e.Message,"M1 关机动画",MessageBoxButtons.OK,MessageBoxIcon.Warning);}
    }
    void SetPlaying(bool running)
    {
        player.Stop();
        if(running && clip!=null && clip.Frames.Count>1) {player.Interval=clip.Delays[scrub.Value];player.Start();}
        play.Text=player.Enabled?"\ue769":"\ue768";tips.SetToolTip(play,player.Enabled?"暂停":"播放");
    }
    void DrawFrame()
    {
        if(clip==null)return;
        counter.Text=(scrub.Value+1)+" / "+clip.Frames.Count;
        screen.Invalidate();
    }
    void ShowClip(OffClip next)
    {
        SetPlaying(false);
        if(clip!=null)clip.Dispose();
        clip=next;scrub.Value=0;scrub.Maximum=clip.Frames.Count-1;
        source.Text=clip.Name;tips.SetToolTip(source,String.Join(Environment.NewLine,files.Take(12)));
        details.Text=(720/clip.Scale)+" × "+(480/clip.Scale)+"    /    "+clip.Frames.Count+" 帧    /    "+
            (clip.Data.Length/1024.0).ToString("0.0")+" KB";
        status.Text="";save.Enabled=true;play.Enabled=scrub.Enabled=scrub.Maximum>0;
        fit.Enabled=finish.Enabled=files.Length!=0;
        DrawFrame();SetPlaying(true);
    }
    void QueueUpdate()
    {
        if(busy)return;
        update.Stop();save.Enabled=false;update.Start();
    }
    async void ConvertFiles(string[] next)
    {
        if(busy)return;
        busy=true;update.Stop();save.Enabled=false;SetPlaying(false);
        int length=(int)ms.Value;bool crop=fit.SelectedIndex==1;
        bool? fade=finish.SelectedIndex==0?(bool?)null:finish.SelectedIndex==1;
        status.Text="正在生成预览…";UseWaitCursor=true;
        foreach(Control c in Controls)if(c is Button || c is ComboBox || c==ms || c==scrub)c.Enabled=false;
        OffClip converted=null;Exception error=null;
        try {converted=await System.Threading.Tasks.Task.Run(()=>new OffClip(next,length,crop,fade));}
        catch(Exception e) {error=e;}
        if(IsDisposed) {if(converted!=null)converted.Dispose();return;}
        busy=false;UseWaitCursor=false;
        foreach(Control c in Controls)if(c is Button || c is ComboBox || c==ms || c==scrub)c.Enabled=true;
        if(error==null) {files=next;ShowClip(converted);}
        else
        {
            save.Enabled=false;status.Text="未转换，请重新选择素材。";
            play.Enabled=scrub.Enabled=clip!=null && clip.Frames.Count>1;
            MessageBox.Show(this,error is OutOfMemoryException?"无法读取图片，请检查文件格式和尺寸。":error.Message,
                "M1 关机动画",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        }
    }
    public OffWindow()
    {
        Text="小蚁 M1  |  关机动画工具";StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;ClientSize=new Size(792,548);
        BackColor=Color.White;ForeColor=Ink;Font=new Font("Microsoft YaHei UI",15,FontStyle.Regular,GraphicsUnit.Pixel);
        Caption("M1  /  关机动画",24,14,300,22,true);
        Caption("TNCS V61     /     LCD  720 × 480",420,16,348).TextAlign=ContentAlignment.MiddleRight;
        Put(screen,24,62,480,320);screen.BackColor=Color.Black;
        screen.Paint+=delegate(object sender,PaintEventArgs e) {
            if(clip==null)return;
            var g=e.Graphics;g.InterpolationMode=InterpolationMode.NearestNeighbor;g.PixelOffsetMode=PixelOffsetMode.Half;
            g.DrawImage(clip.Frames[scrub.Value],screen.ClientRectangle);
        };
        screen.Cursor=Cursors.Hand;screen.Click+=delegate {if(!busy)SetPlaying(!player.Enabled);};
        play=ActionButton("",24,392,40,delegate {SetPlaying(!player.Enabled);});
        play.Font=new Font("Segoe MDL2 Assets",15,GraphicsUnit.Pixel);play.FlatAppearance.BorderSize=0;
        Put(scrub,68,398,354,27);scrub.Scroll+=delegate {SetPlaying(false);DrawFrame();};
        counter=Caption("",426,394,76);counter.TextAlign=ContentAlignment.MiddleRight;
        player.Tick+=delegate {scrub.Value=scrub.Value==scrub.Maximum?0:scrub.Value+1;DrawFrame();player.Interval=clip.Delays[scrub.Value];};
        source=Caption("",528,59,240,16,true);
        details=Caption("",528,89,240,13);
        ActionButton("导入图片 / GIF",528,130,143,delegate {
            using(var dialog=new OpenFileDialog {Multiselect=true,Title="选择一个 GIF 或一组图片",
                Filter="图片和动画|*.png;*.jpg;*.jpeg;*.bmp;*.gif"})
                if(dialog.ShowDialog(this)==DialogResult.OK)ConvertFiles(dialog.FileNames);
        });
        ActionButton("示例",682,130,86,delegate {ConvertFiles(new string[0]);});
        Put(new Panel {BackColor=Line},528,190,240,1);
        Caption("时长",528,211,75,15,true);Put(ms,611,213,110,28);Caption("毫秒",727,211,42);
        Caption("画面",528,262,75,15,true);Caption("结尾",528,313,75,15,true);
        Put(fit,611,264,157,30);Put(finish,611,315,157,30);
        fit.DropDownStyle=finish.DropDownStyle=ComboBoxStyle.DropDownList;
        fit.Items.AddRange(new string[]{"完整显示","居中裁满"});
        finish.Items.AddRange(new string[]{"自动","淡出至黑","保持尾帧"});fit.SelectedIndex=finish.SelectedIndex=0;
        ms.ValueChanged+=delegate {QueueUpdate();};fit.SelectedIndexChanged+=delegate {QueueUpdate();};
        finish.SelectedIndexChanged+=delegate {QueueUpdate();};update.Tick+=delegate {ConvertFiles(files);};
        Caption("SD 卡文件",528,392,99,14,true);Caption("M1OFF.BIN",622,392,146).TextAlign=ContentAlignment.MiddleRight;
        Put(new Panel {BackColor=Line},24,439,744,1);
        Caption("输出目录",24,452,94,15,true);Put(folder,119,454,545,28);
        folder.Text=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"M1关机动画");
        ActionButton("浏览",678,449,90,delegate {
            using(var d=new FolderBrowserDialog {Description="选择输出文件夹或 SD 卡根目录",SelectedPath=folder.Text})
                if(d.ShowDialog(this)==DialogResult.OK)folder.Text=d.SelectedPath;
        });
        status=Caption("",24,498,530);status.ForeColor=Accent;
        save=ActionButton("生成 M1OFF.BIN",575,495,193,delegate {
            status.Text="";clip.Save(folder.Text);status.Text="已生成  M1OFF.BIN";
        },true);
        AllowDrop=true;
        DragEnter+=delegate(object sender,DragEventArgs e) {
            if(!busy && e.Data.GetDataPresent(DataFormats.FileDrop))e.Effect=DragDropEffects.Copy;
        };
        DragDrop+=delegate(object sender,DragEventArgs e) {Try(delegate {
            string[] items=e.Data.GetData(DataFormats.FileDrop) as string[];
            if(items!=null && items.Length>0)ConvertFiles(items);
        });};
        FormClosed+=delegate {player.Dispose();update.Dispose();tips.Dispose();if(clip!=null)clip.Dispose();};
    }
    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            if(args.Length>0 && args[0]=="--cli")
            {
                string dir=null;int duration=1200;bool crop=false,sample=false;bool? fade=null;
                var paths=new List<string>();
                for(int j=1;j<args.Length;j++)switch(args[j])
                {
                    case "--out":dir=args[++j];break;
                    case "--ms":duration=int.Parse(args[++j]);break;
                    case "--crop":crop=true;break;
                    case "--fade":fade=true;break;
                    case "--hold":fade=false;break;
                    case "--example":sample=true;break;
                    default:paths.Add(args[j]);break;
                }
                if(sample!=(paths.Count==0))return 2;
                using(var item=new OffClip(paths.ToArray(),duration,crop,fade))item.Save(dir);
                return 0;
            }
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            using(var app=new OffWindow())
            {
                if(args.Length>0 && args[0]=="--smoke-gui")
                {
                    app.files=args.Skip(2).ToArray();app.ShowClip(new OffClip(app.files,1200,false,null));app.SetPlaying(false);
                    app.StartPosition=FormStartPosition.Manual;app.Location=new Point(-10000,-10000);app.ShowInTaskbar=false;
                    app.Show();Application.DoEvents();
                    using(var b=new Bitmap(app.Width,app.Height))
                    {app.DrawToBitmap(b,new Rectangle(0,0,b.Width,b.Height));if(args.Length>1)b.Save(args[1],ImageFormat.Png);}
                    app.Close();return 0;
                }
                app.Shown+=delegate {app.ConvertFiles(args);};Application.Run(app);
            }
            return 0;
        }
        catch(Exception e) {Console.Error.WriteLine(e.Message);return 1;}
    }
}
