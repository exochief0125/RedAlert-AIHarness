using System;
using System.IO;
using System.Diagnostics;
using System.Text;
using System.Windows.Forms;

static class Portable {
    public static string DefaultEngine="ask";
    public static bool Follow=true,Official=false;
    public static string Python(string root) {
        return Path.Combine(root,@"Runtime\Python\python.exe");
    }
    public static void EnvironmentFor(ProcessStartInfo psi,string root) {
        psi.EnvironmentVariables["TCL_LIBRARY"]=Path.Combine(root,@"Runtime\Python\tcl\tcl8.6");
        psi.EnvironmentVariables["TK_LIBRARY"]=Path.Combine(root,@"Runtime\Python\tcl\tk8.6");
        foreach(string name in new[]{"OPENAI_API_KEY","STRATA_API_KEY","PYTHONPATH","PYTHONHOME","VERA20K_MO_VIDEO","VERA_MO_AI_DIR","VERA_MO_ALLY","VERA20K_SPAWN_HIDDEN_WINDOW","VERA20K_SPAWN_LEAVE_AT_FRAME"})
            psi.EnvironmentVariables.Remove(name);
    }
    public static string Prepare(string root,string action) {
        var py=Python(root);
        var start=new ProcessStartInfo(py,"-B -X utf8 -u \""+Path.Combine(root,@"Tools\prepare.py")+"\" "+action) {
            WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,
            StandardOutputEncoding=Encoding.UTF8
        };
        EnvironmentFor(start,root);
        using(var p=Process.Start(start)) {
            string message=p.StandardOutput.ReadToEnd().Trim();
            p.WaitForExit();
            if(p.ExitCode!=0) throw new InvalidOperationException(message.Length>0?message:"无法初始化独立环境。");
            if(action!="check") {
                var parts=message.Split(' ');
                DefaultEngine=parts[0]; Follow=parts[1]=="1"; Official=parts[2]=="official";
            }
            return message;
        }
    }
#if BOOT
    [STAThread]
    static int Main(string[] args) {
        try {
            string root=AppDomain.CurrentDomain.BaseDirectory;
            if(args.Length==1 && args[0]=="--verify") { Prepare(root,"check");return 0; }
            if(args.Length==1 && args[0]=="--check") {
                MessageBox.Show(Prepare(root,"check"),"独立版配置");return 0;
            }
            Prepare(root,"start");
            string client=Path.Combine(root,"Client");
            var info=new ProcessStartInfo(Path.Combine(client,"MentalOmegaClient.exe")) {
                WorkingDirectory=client,UseShellExecute=false
            };
            EnvironmentFor(info,root);
            Process.Start(info);
            return 0;
        } catch(Exception ex) {
            if(args.Length==0 || args[0]!="--verify") MessageBox.Show(ex.Message,"心灵终结 · 独立版");
            return 1;
        }
    }
#endif
}
