// .NET Framework 4.x. This executable belongs only in the private client copy.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

sealed class Ini {
    readonly Dictionary<string, Dictionary<string,string>> data =
        new Dictionary<string, Dictionary<string,string>>(StringComparer.OrdinalIgnoreCase);
    public IEnumerable<string> Sections { get { return data.Keys; } }
    public Dictionary<string,string> this[string name] {
        get {
            if (!data.ContainsKey(name)) data[name] = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            return data[name];
        }
    }
    public string Get(string group,string key,string fallback="") {
        string value;
        return data.ContainsKey(group) && data[group].TryGetValue(key, out value) ? value : fallback;
    }
    public string Read(string key,string fallback="") { return Get("Settings",key,fallback); }
    public bool On(string key) { return Regex.IsMatch(Read(key), "^(1|true|yes|on)$",RegexOptions.IgnoreCase); }
    public int Num(string key,int def) {
        int value;
        return Int32.TryParse(Read(key,def.ToString()),out value) ? value : -999;
    }
    public static Ini Parse(string text) {
        var ini=new Ini();
        string group="";
        foreach(string raw in text.TrimStart('\ufeff').Split('\n')) {
            var line=raw.Split(';')[0].Trim();
            if(line.StartsWith("[") && line.EndsWith("]")) {
                group=line.Substring(1,line.Length-2).Trim();
                var section=ini[group];
            } else {
                int equals=line.IndexOf('=');
                if(equals>0) ini[group][line.Substring(0,equals).Trim()]=line.Substring(equals+1).Trim();
            }
        }
        return ini;
    }
    public override string ToString() {
        var text=new StringBuilder();
        foreach(var row in data) {
            text.AppendLine("["+row.Key+"]");
            foreach(var kv in row.Value) text.AppendLine(kv.Key+"="+kv.Value);
        }
        return text.ToString();
    }
}

sealed class Match {
    // MO 3.3.6 uses Ares uimd.ini slots, while both installed VERA builds
    // use the priority table reported by --probe --mod MO336. Never pass
    // source IDs through or translate the result a second time.
    // Teal, Red, Aqua, Lime, Purple, Gold, NeonBlue, Orange,
    // Magenta, Russet, DarkGreen, Crimson, Sky. 8 is VERA's observer.
    static readonly int[] VeraColor = {22,0,23,18,1,4,7,6,30,2,16,5,27};
    public string Block, Title;
    public bool Network, LocalAI, LanAI;
    public string CoopEntry, CoopMode;
    public string MapName;
    public const string TeamHelp="请选择至少 3 人的地图。你和第一名电脑同队，其他电脑可加入任一队。至少留一名对手。";
    const string NoOpponent="全员已在同一队，请至少留一名电脑作为对手。";
    const string InvalidTeams="房间结盟关系不完整，请给同队成员选择相同的队伍。";

    // The model is bound to Multi2. Additional allies retain their native AI.
    public string LocalBlock() {
        if(Block!=null) return Block;
        if(!LocalAI || Map==null || Spawn.Num("AIPlayers",0)<2 ||
           Spawn.Get("HouseHandicaps","Multi2","-1")=="-1") return TeamHelp;
        bool teams=Spawn.Sections.Any(g=>Same(g,"HouseTeams"));
        if(teams && Spawn.Sections.Any(g=>g.EndsWith("_Alliances",StringComparison.OrdinalIgnoreCase)))
            return "房间包含两种不同的组队设置，请重新组队。";
        bool[] active=Enumerable.Range(0,8).Select(i=>i==0 ||
            Spawn.Get("HouseHandicaps","Multi"+(i+1),"-1")!="-1").ToArray();
        if(teams) {
            string team=Spawn.Get("HouseTeams","Multi1");
            if(!Regex.IsMatch(team,"^[0-7]$") || Spawn.Get("HouseTeams","Multi2")!=team)
                return TeamHelp;
            return Enumerable.Range(2,6).Any(i=>active[i] &&
                Spawn.Get("HouseTeams","Multi"+(i+1))!=team) ? null : NoOpponent;
        }

        // CnCNet targets are zero-based. VERA requires disjoint, complete teams.
        bool[,] allied=new bool[8,8];
        string[] keys={"One","Two","Three","Four","Five","Six","Seven","Eight"};
        for(int i=0;i<8;i++) {
            allied[i,i]=true;
            foreach(string key in keys) {
                int target;
                if(!Int32.TryParse(Spawn.Get("Multi"+(i+1)+"_Alliances","HouseAlly"+key,"-1"),out target)
                   || target < -1 || target>7) return InvalidTeams;
                if(target<0) continue;
                if(!active[i] || !active[target]) return InvalidTeams;
                allied[i,target]=true;
            }
        }
        if(!allied[0,1] || !allied[1,0]) return TeamHelp;
        for(int i=0;i<8;i++) for(int j=0;j<8;j++) {
            if(!allied[i,j]) continue;
            for(int k=0;k<8;k++)
                if(allied[i,k]!=allied[j,k]) return InvalidTeams;
        }
        return Enumerable.Range(2,6).Any(i=>active[i] && !allied[0,i]) ? null : NoOpponent;
    }
    public byte[] Map;
    public Ini Spawn=new Ini();
    public readonly List<string> Notes=new List<string>();
    Match Original(string reason) { Block=reason; return this; }
    static bool Same(string a,string b) { return String.Equals(a,b,StringComparison.OrdinalIgnoreCase); }
    static bool Flag(string s) { return Regex.IsMatch(s,"^(yes|1|true|on)$",RegexOptions.IgnoreCase); }

    // No copied launcher arguments or network credentials go to VERA.
    public Match Translate(string folder) {
        var s=Ini.Parse(File.ReadAllText(Path.Combine(folder,"spawn.ini")));
        string scenario=s.Read("Scenario");
        bool peers=s.Num("PlayerCount",1)>1 ||
            s.Sections.Any(g=>Regex.IsMatch(g,@"^(Other\d+|Relay|Tunnel|Network)$",RegexOptions.IgnoreCase)) ||
            new[]{"TunnelId","TunnelIP","HostIP","IPAddress"}.Any(k=>s.Read(k)!="");
        Network=peers || s.On("ForceMultiplayer") || s.Read("Port")!="" || s.Read("GameID")!="";
        // A one-human LAN host still writes Host, GameID and Port. Only an explicit
        // request from that host may cross into the isolated VERA runtime.
        LanAI=s.On("VeraLanAI") && Same(scenario,"spawnmap.ini") && !s.On("IsSinglePlayer")
            && !s.On("LoadSaveGame") && s.Read("SaveGameName")=="";
        if(LanAI) {
            if(peers || s.Num("PlayerCount",0)!=1 || !s.On("Host") || s.Num("Port",0)!=1234 ||
               s.Read("GameID")=="" || s.On("ForceMultiplayer"))
                return Original("本地AI目前支持一名真人建房并添加电脑盟友。多人联机请取消勾选，使用原版引擎。");
            Network=false;
        }
        if(Network) return Original("联机对局沿用原版网络协议");
        if(s.On("LoadSaveGame") || s.Read("SaveGameName")!="") return Original("MO 存档需要原版引擎");
        LocalAI=LanAI || !s.On("IsSinglePlayer") && Same(scenario,"spawnmap.ini") && s.On("VeraLocalAI");
        MapName=s.Read("UIMapName","常规作战");
        if(s.Num("PlayerCount",1)!=1 || s.On("IsSpectator") || s.On("ReadMissionSection") ||
           s.On("Ra2Mode") || (!LanAI && s.On("IsCoopMission")) || s.On("CoachMode"))
            return Original("当前对局包含未适配的启动选项");
        if(s.Num("GameSpeed",2)<0 || s.Num("GameSpeed",2)>6) return Original("当前速度无法转换");
        var settings=Spawn["Settings"];
        settings["Scenario"]=scenario;
        settings["Ares"]="On";
        settings["Phobos"]="Off";
        foreach(string k in new[]{"GameSpeed","BuildOffAlly","Seed","Side"})
            if(s.Read(k)!="") settings[k]=s.Read(k);
        if(s.On("IsSinglePlayer")) {
            if(!Regex.IsMatch(scenario,@"^[a-zA-Z0-9_-]+\.map$",RegexOptions.IgnoreCase))
                return Original("当前战役场景不在内置目录中");
            Ini list=Ini.Parse(File.ReadAllText(Path.Combine(folder,@"INI\BattleClient.ini")));
            string entry=list.Sections.FirstOrDefault(g=>Same(list.Get(g,"Scenario"),scenario));
            if(entry==null) return Original("未识别的任务");
            int human=s.Num("DifficultyModeHuman",1), ai=s.Num("DifficultyModeComputer",2-human);
            if(human<0 || human>2 || ai!=2-human || s.Num("Side",0)<0 || s.Num("Side",0)>3)
                return Original("任务使用独立难度或特殊阵营");
            settings["IsSinglePlayer"]="Yes";
            settings["DifficultyModeHuman"]=human.ToString();
            settings["DifficultyModeComputer"]=ai.ToString();
            if(s.Read("CampaignID")!="") settings["CampaignID"]=s.Read("CampaignID");
            Title=list.Get(entry,"Description",scenario);
            Notes.Add("任务进度和存档由各自引擎保管。");
            return this;
        }
        if(!Same(scenario,"spawnmap.ini") || s.On("SpecialHouseIsAlly"))
            return Original("特殊地图或中立方联盟需要原版引擎");
        string prefs=Path.Combine(folder,@"Client\SkirmishSettings.ini");
        string mode=s.Read("UIGameMode");
        if(mode=="" && File.Exists(prefs)) mode=Ini.Parse(File.ReadAllText(prefs)).Read("GameMode");
        if(LanAI && new[]{"合作任务-休闲","合作任务-普通","合作任务-终结","Co-Op Casual","Co-Op Normal","Co-Op Mental","Co-Op Easy","Co-Op Medium","Co-Op Hard"}.Contains(mode)) {
            var catalog=Ini.Parse(File.ReadAllText(Path.Combine(folder,@"INI\MentalOmegaMaps.ini")));
            CoopMode=mode;
            CoopEntry=catalog.Sections.FirstOrDefault(g=>Regex.IsMatch(g,@"^MapsMO\\Cooperative\\[\w-]+$",RegexOptions.IgnoreCase)
                && Same(catalog.Get(g,"Description"),MapName) && Flag(catalog.Get(g,"IsCoopMission")));
            if(CoopEntry==null) return Original("没有在心灵终结合作任务列表中找到这张地图。");
            settings["Bases"]="No";
            settings["ShortGame"]="False";
        } else if(!Same(mode,"Standard") && mode!="常规作战" && mode!="常规战斗")
            return Original("此模式不支持 VERA。请选择常规作战或局域网合作任务，或取消本地AI。");
        if(s.Num("GameMode",1)!=1 || s.On("FogOfWar") || s.On("AutoSurrender") ||
           s.Num("TechLevel",10)<0 || s.Num("TechLevel",10)>10)
            return Original("当前规则无法无损转换");
        var mapPath=Path.Combine(folder,"spawnmap.ini");
        if(!File.Exists(mapPath) || new FileInfo(mapPath).Length>32*1024*1024)
            return Original("没有可读取的客户端合成地图");
        Map=File.ReadAllBytes(mapPath);
        var map=Ini.Parse(Encoding.UTF8.GetString(Map));
        if(map.Get("Map","Size")=="" || map.Get("Map","LocalSize")=="" ||
           (CoopEntry==null && (Flag(map.Get("Basic","IsCoopMission")) || Flag(map.Get("Basic","MultiplayerOnly","yes"))==false ||
           Regex.IsMatch(map.Get("Basic","Name"),"challenge|co-?op|挑战|合作",RegexOptions.IgnoreCase))))
            return Original("地图标记为特殊任务或缺少尺寸");
        int count=s.Num("AIPlayers",0);
        if(count<1 || count>7) return Original("需有 1 至 7 名电脑对手");
        settings["PlayerCount"]="1";
        settings["AIPlayers"]=count.ToString();
        settings["GameMode"]="1";
        settings["SpecialHouseIsAlly"]="No";
        foreach(var k in new[]{"Name","Credits","UnitCount","TechLevel","ShortGame","Bases","BridgeDestroy",
                 "Superweapons","Crates","MCVRedeploy","MultiEngineer","HarvesterTruce","Color"})
            if(s.Read(k)!="") settings[k]=s.Read(k);
        // Retain original map code and options. Never apply Standard.ini twice.
        foreach(string group in s.Sections.Where(k=>Regex.IsMatch(k,
                    @"^(HouseHandicaps|HouseCountries|HouseColors|SpawnLocations|HouseTeams|Multi[1-8]_Alliances)$",
                    RegexOptions.IgnoreCase))) {
            foreach(var kv in s[group]) Spawn[group][kv.Key]=kv.Value;
        }
        if(s.Sections.Any(g=>Same(g,"CreditsFactor") || Same(g,"HandicapDifficulty") ||
                            Same(g,"IsSpectator") || Same(g,"HouseBots"))) return Original("存在特殊席位设置");
        int active=0;
        var colors=new HashSet<int>();
        for(int i=1;i<=8;i++) {
            string slot="Multi"+i;
            if(i>1) {
                string v=s.Get("HouseHandicaps",slot,"-1");
                if(v=="-1") continue;
                if(!Regex.IsMatch(v,"^[0-2]$")) return Original("未知电脑难度");
                active++;
            }
            int side,color;
            if(!int.TryParse(i==1?s.Read("Side"):s.Get("HouseCountries",slot),out side) || side<0 || side>11)
                return Original("未确定的子阵营");
            if(!int.TryParse(i==1?s.Read("Color"):s.Get("HouseColors",slot),out color) || color<0 || color>=VeraColor.Length)
                return Original("未确定的玩家颜色");
            color=VeraColor[color];
            if(i==1) settings["Color"]=color.ToString();
            else Spawn["HouseColors"][slot]=color.ToString();
            if(!colors.Add(color)) return Original("重复的玩家颜色");
        }
        if(active!=count) return Original("电脑席位与人数不一致");
        Title=CoopEntry==null?"常规遭遇战  ·  "+count+" 名电脑":CoopMode+"  ·  "+MapName;
        Notes.Add("使用启动器合成地图。特殊选项和结算可能有差异。");
        return this;
    }
}

static class Engine {
    static readonly string Client=AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    static readonly string Home=Directory.GetParent(Client).FullName;
    static readonly string Vera=Path.Combine(Home,"Vera");
    static void Log(string text) {
        File.AppendAllText(Path.Combine(Home,"engine.log"),DateTime.Now.ToString("s")+"  "+text+Environment.NewLine);
    }
    public static void Stage(Match match,string path) {
        if(match.Block!=null) throw new InvalidOperationException(match.Block);
        if(match.Map!=null) File.WriteAllBytes(Path.Combine(path,"spawnmap.ini"),match.Map);
        File.WriteAllText(Path.Combine(path,"spawn.ini"),match.Spawn.ToString(),new UTF8Encoding(false));
        var result=Path.Combine(path,"spawn_result.json");
        if(File.Exists(result)) File.Copy(result,Path.Combine(path,"previous_result.json"),true);
    }
    public static ProcessStartInfo VeraStart(string home,bool menu) {
        var path=Path.Combine(home,"Vera");
        var exe=Portable.Official?Path.Combine(path,"vera20k.exe"):Path.Combine(home,@"AI\bin\vera20k-bot-rules.exe");
        if(!File.Exists(exe)) throw new FileNotFoundException("找不到独立版 VERA 引擎。",exe);
        var info=new ProcessStartInfo(exe,"--settings-dir \""+path+"\" --mod MO336"+(menu?"":" -SPAWN")) {
            WorkingDirectory=path,UseShellExecute=false
        };
        Portable.EnvironmentFor(info,home);
        if(Portable.Follow) info.EnvironmentVariables["VERA20K_MO_VIDEO"]=Path.Combine(home,"Client","RA2MO.ini");
        info.EnvironmentVariables.Remove("VERA_MO_AI_DIR");
        info.EnvironmentVariables.Remove("VERA_MO_ALLY");
        return info;
    }
    // The MO client assigns mask 2 to the legacy game after Process.Start.
    // It launches this selector in its place. Recover only that exact mask
    // from our own launcher, without assuming a CPU count or changing the
    // client, a native game, or a user's other affinity settings.
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct ProcessEntry {
        public uint size,usage,pid;
        public UIntPtr heap;
        public uint module,threads,parent;
        public int priority;
        public uint flags;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)] public string name;
    }
    [DllImport("kernel32.dll")]
    static extern IntPtr CreateToolhelp32Snapshot(uint flags,uint pid);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)]
    static extern bool Process32First(IntPtr snapshot,ref ProcessEntry entry);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)]
    static extern bool Process32Next(IntPtr snapshot,ref ProcessEntry entry);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    static IntPtr LauncherMask(Process selector) {
        var snapshot=CreateToolhelp32Snapshot(2,0); // TH32CS_SNAPPROCESS
        if(snapshot==new IntPtr(-1)) return IntPtr.Zero;
        var parents=new Dictionary<int,int>();
        try {
            var e=new ProcessEntry { size=(uint)Marshal.SizeOf(typeof(ProcessEntry)) };
            for(bool ok=Process32First(snapshot,ref e);ok;ok=Process32Next(snapshot,ref e))
                parents[(int)e.pid]=(int)e.parent;
        } finally { CloseHandle(snapshot); }

        int pid=selector.Id;
        var created=selector.StartTime;
        for(int depth=0;depth<2;depth++) {
            if(!parents.TryGetValue(pid,out pid) || pid<=0) break;
            using(var p=Process.GetProcessById(pid)) {
                if(p.StartTime>created) break; // PID was reused.
                string path=Path.GetFullPath(p.MainModule.FileName);
                if(depth==0 && String.Equals(path,Path.Combine(Client,"qres.dat"),StringComparison.OrdinalIgnoreCase)
                        && p.ProcessorAffinity.ToInt64()==2) {
                    created=p.StartTime;
                    continue;
                }
                foreach(var name in new[]{"clientdx.exe","clientogl.exe","clientxna.exe"})
                    if(String.Equals(path,Path.Combine(Client,"Resources",name),StringComparison.OrdinalIgnoreCase))
                        return p.ProcessorAffinity;
                break;
            }
        }
        return IntPtr.Zero;
    }

    static void RestoreVeraCpu(Process child=null) {
        try {
            using(var me=Process.GetCurrentProcess()) {
                if(me.ProcessorAffinity.ToInt64()!=2) return;
                var mask=LauncherMask(me);
                if(mask==IntPtr.Zero || mask.ToInt64()==2) return;
                me.Refresh();
                if(me.ProcessorAffinity.ToInt64()!=2) return;
                me.ProcessorAffinity=mask;
                // A late single-core assignment can coincide with creating
                // the child. Only touch our own still-pinned, newly born child.
                if(child!=null && !child.HasExited && child.ProcessorAffinity.ToInt64()==2)
                    child.ProcessorAffinity=mask;
                Log("VERA CPU mask 0x2 -> 0x"+mask.ToInt64().ToString("X")+
                    (child==null?" before launch":" after launch"));
            }
        } catch(Exception ex) {
            // Failure to inspect a restricted parent must not block the game.
            try { Log("VERA CPU affinity unchanged or unavailable: "+ex.GetType().Name); }
            catch(IOException) {}
            catch(UnauthorizedAccessException) {}
        }
    }
    static int Run(ProcessStartInfo info,bool vera=false) {
        if(vera) RestoreVeraCpu();
        using(var p=Process.Start(info)) {
            if(vera) RestoreVeraCpu(p);
            Log(Path.GetFileName(info.FileName)+" started pid="+p.Id);
            p.WaitForExit();
            Log(Path.GetFileName(info.FileName)+" exited "+p.ExitCode);
            return p.ExitCode;
        }
    }
    public static ProcessStartInfo NativeStart(string client) {
        // Exact offline and network command line from this MO 3.3.6 profile.
        return new ProcessStartInfo(Path.Combine(client,"Syringe.exe"),
            "\"gamemd.exe\" -SPAWN -CD -SPEEDCONTROL -LOG -AFFINITY:65535") {
            WorkingDirectory=client,UseShellExecute=false
        };
    }
    public static ProcessStartInfo LocalStart(string home,Match m,bool coop,string lobby=null,int factor=0) {
        var ai=Path.Combine(home,"AI");
        string python=Portable.Python(home);
        if(!Path.IsPathRooted(python) || !File.Exists(python))
            throw new InvalidOperationException("找不到独立版 Runtime 下的 Python。");
        string mode="coop";
        if(!coop) {
            string error=m.LocalBlock();
            if(error!=null) throw new InvalidOperationException(error);
            string folder=Directory.CreateDirectory(lobby??Path.Combine(ai,"lobby")).FullName;
            Stage(m,folder);
            File.WriteAllText(Path.Combine(folder,"map-name.txt"),m.MapName,new UTF8Encoding(false));
            if(m.CoopEntry!=null)
                File.WriteAllLines(Path.Combine(folder,"coop.txt"),new[]{m.CoopEntry,m.CoopMode},new UTF8Encoding(false));
            mode=(m.CoopEntry!=null?"coop":"team")+" --lobby \""+folder+"\"";
        }
        var start=new ProcessStartInfo(python,"-B -X utf8 -u \""+Path.Combine(ai,"launch.py")+"\" "+mode+" --client") {
            WorkingDirectory=ai,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
        };
        if(factor<0 || factor>10) throw new ArgumentOutOfRangeException("factor");
        if(factor!=0) start.Arguments+=" --money-factor "+factor;
        Portable.EnvironmentFor(start,home);
        start.EnvironmentVariables["PYTHONUTF8"]="1";
        start.EnvironmentVariables.Remove("VERA20K_SPAWN_HIDDEN_WINDOW");
        start.EnvironmentVariables.Remove("VERA20K_SPAWN_LEAVE_AT_FRAME");
        return start;
    }
    public static int RunLocal(ProcessStartInfo info,string file) {
        using(var log=new StreamWriter(file,false,new UTF8Encoding(false)))
        using(var p=new Process { StartInfo=info }) {
            log.AutoFlush=true;
            DataReceivedEventHandler write=(sender,args)=>{
                if(args.Data!=null) lock(log) log.WriteLine(args.Data);
            };
            p.OutputDataReceived+=write;
            p.ErrorDataReceived+=write;
            RestoreVeraCpu();
            p.Start();
            RestoreVeraCpu(p);
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            p.WaitForExit();
            return p.ExitCode;
        }
    }
    internal static int ReadMoney(string home) {
        string value=Ini.Parse(File.ReadAllText(Path.Combine(home,"Launcher.ini"),Encoding.UTF8))
            .Get("LocalAI","MoneyMultiplier","1");
        int factor;
        return Int32.TryParse(value,out factor) && factor>=1 && factor<=10 ? factor : 1;
    }
    internal static Form LocalDialog(Match m,int initial,out TrackBar slider) {
        string error=m.LocalBlock();
        var form=new Form();
        {
            form.Text="心灵终结  ·  本地AI";
            form.Font=new Font("Microsoft YaHei UI",10);
            form.AutoScaleDimensions=new SizeF(96f,96f);
            form.AutoScaleMode=AutoScaleMode.Dpi;
            form.SuspendLayout();
            form.StartPosition=FormStartPosition.CenterScreen;
            form.FormBorderStyle=FormBorderStyle.FixedDialog;
            form.MinimizeBox=form.MaximizeBox=false;
            form.TopMost=true;
            form.ClientSize=new Size(560,m.LanAI?308:366);
            var room=new Button {Text=m.LanAI?"按局域网房间开始":"按当前房间开始",Left=20,Top=240,Width=252,Height=46,
                Enabled=error==null,DialogResult=DialogResult.Yes};
            var coop=new Button {Text="合作任务  ·  流浪车手",Left=286,Top=240,Width=252,Height=46,
                Visible=!m.LanAI,
                DialogResult=DialogResult.No};
            var cancel=new Button {Text="返回房间",Left=424,Top=m.LanAI?240:306,Width=114,Height=m.LanAI?46:38,DialogResult=DialogResult.Cancel};
            var multiplier=new TrackBar {Name="money",AccessibleName="本地 AI 金钱倍率",Left=24,Top=137,
                Width=510,AutoSize=false,Height=42,Minimum=1,Maximum=10,TickFrequency=1,SmallChange=1,LargeChange=1,Value=initial};
            slider=multiplier;
            var amount=new Label {Name="factor",Left=413,Top=102,Width=117,Height=30,ForeColor=Color.FromArgb(0,86,158),
                Font=new Font(form.Font.FontFamily,13,FontStyle.Bold),TextAlign=ContentAlignment.MiddleRight};
            Action changed=delegate { amount.Text=multiplier.Value+" ×"; };
            multiplier.ValueChanged+=delegate { changed(); };
            changed();
            form.Controls.AddRange(new Control[]{
                new Label {Text="本地AI   /   "+m.MapName,Font=new Font(form.Font.FontFamily,13,FontStyle.Bold),
                    Left=20,Top=14,Width=516,Height=30,AutoEllipsis=true},
                new Label {Text=error??"本地模型指挥第一名电脑盟友。倍率只对该席位生效，你和其他电脑的资金不变。",
                    Left=21,Top=47,Width=516,Height=48},
                new Label {Text="本地 AI 金钱倍率",Font=new Font(form.Font,FontStyle.Bold),
                    Left=21,Top=102,Width=310,Height=30,TextAlign=ContentAlignment.MiddleLeft},
                multiplier,amount,
                new Label {Text="1 ×  标准",Left=24,Top=173,Width=180,Height=23},
                new Label {Text="10 ×",Left=420,Top=173,Width=110,Height=23,TextAlign=ContentAlignment.TopRight},
                new Label {Text="开局资金、采矿和油井等产钱建筑收入均按倍率计算。",Left=21,Top=202,Width=516,Height=29},
                room,coop,cancel,
                new Label {Text="《流浪车手》使用休闲预设，沿用上方倍率。\n两种玩法均由 VERA 离线运行。",Visible=!m.LanAI,
                    Left=21,Top=301,Width=395,Height=56}
            });
            form.AcceptButton=error==null?room:cancel;
            form.CancelButton=cancel;
            form.ResumeLayout(false);
            return form;
        }
    }
    static DialogResult Choose(Match m) {
        using(var form=new Form()) {
            form.Text="心灵终结 3.3.6  ·  选择引擎";
            form.Font=new Font("Microsoft YaHei UI",10);
            form.StartPosition=FormStartPosition.CenterScreen;
            form.FormBorderStyle=FormBorderStyle.FixedDialog;
            form.MinimizeBox=form.MaximizeBox=false;
            form.TopMost=true;
            form.AutoScaleMode=AutoScaleMode.Dpi;
            form.ClientSize=new Size(536,248);
            form.Controls.Add(new Label {Text=m.Title??"原版专用对局",Left=20,Top=18,Width=496,Height=32,
                Font=new Font(form.Font.FontFamily,13,FontStyle.Bold),AutoEllipsis=true});
            form.Controls.Add(new Label {Text=m.Block??String.Join("\n",m.Notes),Left=21,Top=62,Width=495,Height=56});
            var original=new Button {Text="原版 MO  ·  Ares",Left=21,Top=125,Width=238,Height=54,DialogResult=DialogResult.Yes};
            var rust=new Button {Text="VERA20K  ·  单机测试",Left=275,Top=125,Width=240,Height=54,
                DialogResult=DialogResult.No,Enabled=m.Block==null};
            var cancel=new Button {Text="取消",Left=425,Top=195,Width=90,Height=34,DialogResult=DialogResult.Cancel};
            var menu=new Button {Text="打开 VERA 菜单 / 读档",Left=21,Top=195,Width=238,Height=34,DialogResult=DialogResult.Retry};
            form.Controls.AddRange(new Control[]{original,rust,cancel,menu});
            form.AcceptButton=original;
            form.CancelButton=cancel;
            return form.ShowDialog();
        }
    }
    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        try {
            if(!args.Any(a=>String.Equals(a,"-SPAWN",StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("请从双引擎版 MentalOmegaClient 选择游戏，再点击开始。");
            using(var guard=new Mutex(false,@"Local\MO336_VERA20K_EngineSelector")) {
                try { if(!guard.WaitOne(0)) throw new InvalidOperationException("已有对局在运行。"); }
                catch(AbandonedMutexException) {}
                Portable.Prepare(Home,"sync");
                var m=new Match().Translate(Client);
                Log(m.Block??m.Title);
                if(m.LanAI && m.Block!=null) throw new InvalidOperationException(m.Block);
                if(m.Network) return Run(NativeStart(Client));
                if(m.LocalAI) {
                    if(m.LanAI && m.LocalBlock()!=null)
                        throw new InvalidOperationException(m.CoopEntry!=null ?
                            "合作任务需要你和一名电脑盟友，请在房间第二行添加一名电脑。":m.LocalBlock());
                    TrackBar slider;
                    DialogResult local;
                    int factor;
                    using(var dialog=LocalDialog(m,ReadMoney(Home),out slider)) {
                        local=dialog.ShowDialog();
                        factor=slider.Value;
                    }
                    if(local!=DialogResult.Yes && local!=DialogResult.No) return 0;
                    string file=Path.Combine(Home,@"AI\launcher.log");
                    Log(m.LanAI?"LAN host + Local AI: "+m.MapName:local==DialogResult.No?"Local AI: coop":"Local AI: lobby");
                    var start=LocalStart(Home,m,local==DialogResult.No,factor:factor);
                    Log("Local AI Multi2 money x"+factor);
                    int status=RunLocal(start,file);
                    Log("Local AI exited "+status);
                    if(status!=0 && (status<10 || status>13))
                        MessageBox.Show((status==3?"无法连接本地模型，请检查 Launcher.ini 中的 BaseURL 及服务状态。":
                            "本地AI启动或运行失败，退出码 "+status+"。")+"\n日志位于 "+file,
                            "心灵终结 · 本地AI",MessageBoxButtons.OK,MessageBoxIcon.Warning);
                    return status;
                }
                var choice=Portable.DefaultEngine=="native"?DialogResult.Yes:Portable.DefaultEngine=="vera" && m.Block==null?DialogResult.No:Choose(m);
                if(choice==DialogResult.Cancel) return 0;
                if(choice==DialogResult.Yes) return Run(NativeStart(Client));
                if(choice!=DialogResult.No && choice!=DialogResult.Retry) return 0;
                bool menu=choice==DialogResult.Retry;
                if(!menu) Stage(m,Vera);
                int code=Run(VeraStart(Home,menu),true);
                if(code!=0 && (code<10 || code>13)) {
                    MessageBox.Show("VERA 启动或运行失败，退出码 "+code+"。\n可回到客户端重新选择原版 MO。\n日志位于 "+Vera+@"\logs\ra2.log",
                        "心灵终结", MessageBoxButtons.OK,MessageBoxIcon.Warning);
                }
                return code;
            }
        } catch(Exception ex) {
            MessageBox.Show(ex.Message,"心灵终结 · 引擎选择",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
