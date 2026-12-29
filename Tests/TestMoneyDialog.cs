using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

static class TestMoneyDialog {
    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        foreach(bool lan in new[]{false,true}) {
            var m=new Match {MapName=lan?"Soviet Op: Intoxicated":"(6) 金属狂潮",
                LocalAI=true,LanAI=lan,Map=new byte[1]};
            if(lan) {
                m.CoopEntry=@"MapsMO\Cooperative\coop_ala";
                m.CoopMode="Co-Op Normal";
            }
            m.Spawn=Ini.Parse("[Settings]\nAIPlayers=2\n[HouseHandicaps]\nMulti2=1\nMulti3=1\n"+
                              "[HouseTeams]\nMulti1=0\nMulti2=0\nMulti3=1\n");
            TrackBar slider;
            using(var form=Engine.LocalDialog(m,Engine.ReadMoney(args[0]),out slider)) {
                if(slider.Minimum!=1 || slider.Maximum!=10 || ((Button)form.AcceptButton).DialogResult!=DialogResult.Yes
                    || !((Button)form.AcceptButton).Enabled)
                    throw new Exception("Invalid controls");
                for(int i=1;i<=10;i++) {
                    slider.Value=i;
                    if(form.Controls["factor"].Text!=i+" ×") throw new Exception("Display");
                }
                slider.Value=lan?10:5;
                var info=Engine.LocalStart(args[0],m,false,Path.Combine(args[1],"money-test-lobby"),slider.Value);
                if(!info.Arguments.Contains((lan?"coop":"team")+" --lobby") ||
                   !info.Arguments.EndsWith("--client --money-factor "+slider.Value)) throw new Exception("Route");
                if(!lan && !Engine.LocalStart(args[0],m,true,factor:slider.Value).Arguments.EndsWith(
                    "coop --client --money-factor 5")) throw new Exception("Preset");
                using(var bmp=new Bitmap(form.ClientSize.Width,form.ClientSize.Height)) {
                    using(var g=Graphics.FromImage(bmp)) g.Clear(form.BackColor);
                    foreach(Control c in form.Controls) {
                        if(lan && c.Text.Contains("流浪车手")) continue;
                        if(c.Right>bmp.Width || c.Bottom>bmp.Height) throw new Exception("Bounds");
                        c.DrawToBitmap(bmp,c.Bounds);
                    }
                    bmp.Save(Path.Combine(args[1],lan?"money-lan.png":"money-skirmish.png"));
                }
                Console.WriteLine("PASS Local AI dialog LAN={0} range 1..10",lan);
            }
        }
        return 0;
    }
}
