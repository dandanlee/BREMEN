using System;
using System.Drawing;
using System.Windows.Forms;

class BremenUpdate {
    static bool Offer(string current, string next, string notes, int testButton) {
        using (var dialog = new Form()) {
            dialog.Text = "BREMEN 업데이트";
            dialog.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            dialog.Font = SystemFonts.MessageBoxFont;
            dialog.AutoScaleMode = AutoScaleMode.Font;
            dialog.FormBorderStyle = FormBorderStyle.FixedDialog;
            dialog.MaximizeBox = dialog.MinimizeBox = false;
            dialog.StartPosition = FormStartPosition.CenterScreen;
            dialog.AutoSize = true;
            dialog.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            dialog.Padding = new Padding(18, 14, 18, 12);
            var layout = new TableLayoutPanel { ColumnCount=1, AutoSize=true, Dock=DockStyle.Fill };
            var title = new Label { Text="BREMEN "+next+" 업데이트", AutoSize=true, Font=new Font(dialog.Font, FontStyle.Bold) };
            layout.Controls.Add(title);
            var body = new Label { UseMnemonic=false, AutoSize=true, MaximumSize=new Size(430,0), Margin=new Padding(3,10,3,16),
                Text="현재 버전  "+current+(notes.Length==0?"":"\n\n"+notes)+
                    "\n\n설치를 선택하면 새 버전을 내려받고 기존 작업을 백업합니다. ‘나중에’를 선택하면 현재 버전을 열고 다음 실행 때 다시 묻습니다." };
            layout.Controls.Add(body);
            var buttons = new FlowLayoutPanel { AutoSize=true, Anchor=AnchorStyles.Right, WrapContents=false };
            var later = new Button { Text="나중에", AutoSize=true, DialogResult=DialogResult.Cancel, Padding=new Padding(8,3,8,3) };
            var install = new Button { Text="업데이트 설치", AutoSize=true, DialogResult=DialogResult.Yes, Padding=new Padding(8,3,8,3) };
            buttons.Controls.Add(later);
            buttons.Controls.Add(install);
            layout.Controls.Add(buttons);
            dialog.Controls.Add(layout);
            dialog.AcceptButton = dialog.CancelButton = later;
            dialog.Shown += delegate {
                later.Focus();
                if (testButton==0) later.PerformClick();
                if (testButton==1) install.PerformClick();
                if (testButton==2) dialog.Close();
            };
            return dialog.ShowDialog()==DialogResult.Yes;
        }
    }
    [STAThread] static int Main(string[] args) {
        Application.EnableVisualStyles();
        if (args.Length==1 && args[0]=="--self-test")
            return !Offer("1.0.0","1.1.0","시험",0) && Offer("1.0.0","1.1.0","시험",1) && !Offer("1.0.0","1.1.0","시험",2) ? 0 : 1;
        if (args.Length==1 && args[0]=="failed") {
            MessageBox.Show("업데이트를 설치하지 못해 현재 버전으로 엽니다. 인터넷 연결과 GitHub 접근 권한을 확인한 뒤 다시 시도해 주세요.", "BREMEN");
            return 0;
        }
        if (args.Length!=4 || args[0]!="offer") return 1;
        return Offer(args[1],args[2],args[3],-1) ? 10 : 0;
    }
}
