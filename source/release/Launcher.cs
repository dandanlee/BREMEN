using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Windows.Forms;

class Launcher {
    [STAThread] static void Main() {
        try {
            string root=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"BREMEN Distribution");
            string v=File.ReadAllText(Path.Combine(root,"current")).Trim();
            if (!Regex.IsMatch(v,@"^\d+\.\d+\.\d+$")) throw new InvalidDataException();
            string dir=Path.Combine(root,"versions",v);
            Process.Start(new ProcessStartInfo(Path.Combine(dir,"runtime","pythonw.exe"),"-I -B install.py launch"){
                WorkingDirectory=dir,UseShellExecute=false,CreateNoWindow=true});
        } catch(Exception e) {MessageBox.Show(e.Message,"BREMEN");}
    }
}
