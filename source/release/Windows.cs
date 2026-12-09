using System;
using System.IO;
using System.Text;
using System.Diagnostics;
using System.Collections.Generic;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed class Bremen : Form {
    const string Page="https://bremen.invalid/index.html";
    readonly string dir=AppDomain.CurrentDomain.BaseDirectory;
    readonly string data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"BREMEN");
    readonly WebView2 view=new WebView2();
    readonly JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=128*1024*1024,RecursionLimit=160};
    readonly Dictionary<string,string> pending=new Dictionary<string,string>();
    readonly bool smoke;
    Process worker;
    StreamWriter input;
    bool closing;
    static string Field(Dictionary<string,object> o,string key) {return o.ContainsKey(key)?Convert.ToString(o[key]):"";}
    static bool Trusted(string url) {return url==Page || url.StartsWith(Page+"#",StringComparison.Ordinal);}
    void Reply(string id,object value,string error=null) {
        view.CoreWebView2.PostWebMessageAsJson(json.Serialize(new {id=id,value=value,error=error}));
    }
    void Send(string id,string method,Dictionary<string,object> args) {
        pending[id]=method;
        input.WriteLine(json.Serialize(new {id=id,method=method,@params=args}));
        input.Flush();
    }
    static void Browse(string address) {
        Uri url;
        if(!Uri.TryCreate(address,UriKind.Absolute,out url) || (url.Scheme!="https" && url.Scheme!="http") ||
            url.UserInfo!="" || url.Host=="") throw new InvalidDataException("웹 주소를 확인해 주세요.");
        Process.Start(new ProcessStartInfo(url.AbsoluteUri){UseShellExecute=true});
    }
    string SavePath(string name) {
        using(var d=new SaveFileDialog {FileName=Path.GetFileName(name),InitialDirectory=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),"Downloads"),OverwritePrompt=true}){
            return d.ShowDialog(this)==DialogResult.OK ? d.FileName : null;
        }
    }
    void Receive(object sender,CoreWebView2WebMessageReceivedEventArgs e) {
        if(!Trusted(e.Source)||!Trusted(view.Source.AbsoluteUri))return;
        string id="";
        try {
            var m=json.Deserialize<Dictionary<string,object>>(e.WebMessageAsJson);
            id=Field(m,"id");
            string method=Field(m,"method");
            var p=(Dictionary<string,object>)m["params"];
            if(String.IsNullOrEmpty(id)||id.Length>160||pending.ContainsKey(id))throw new InvalidDataException();
            switch(method) {
                case "nativeProjectFolder":case "close":case "import":case "previewSkillFile":case "export":case "writeArtifact":
                case "officeBackup":case "officeRestore":case "screenStore":case "officeMaintenance":
                case "workOpen":case "workFolder":case "workCopy":case "workPrepare":
                    throw new InvalidOperationException("이 작업은 Windows에서 직접 실행할 수 없습니다.");
                case "hostResources":case "gpuResources":Reply(id,new {});return;
                case "openConsole":case "captureScreen":
                    throw new InvalidOperationException("이 Mac 전용 기능은 Windows에서 지원되지 않습니다.");
                case "openProviderSetup":
                    var guides=new Dictionary<string,string>{{"codex","https://developers.openai.com/codex/cli/"},{"gpt","https://developers.openai.com/codex/cli/"},{"claude","https://code.claude.com/docs/en/setup"},{"gemini","https://antigravity.google/docs/cli/getting-started"},{"cursor","https://cursor.com/docs/cli/installation"},{"ollama","https://ollama.com/download/windows"}};
                    Browse(guides[Field(p,"service")]);Reply(id,true);return;
                case "chooseSources":case "chooseSkill":
                    bool skill=method=="chooseSkill";
                    using(var d=new OpenFileDialog {Multiselect=!skill,CheckFileExists=true}){
                        if(d.ShowDialog(this)!=DialogResult.OK){Reply(id,null);return;}
                        if(skill){p["path"]=d.FileName;method="previewSkillFile";}
                        else{p["paths"]=d.FileNames;method="import";}
                    }break;
                case "chooseDataFolder":case "chooseTerminalFolder":
                    using(var d=new FolderBrowserDialog()){Reply(id,d.ShowDialog(this)==DialogResult.OK?d.SelectedPath:null);}return;
                case "saveBrandLogo":
                    string file=Field(p,"format")=="zip"?"BREMEN-logos.zip":"bremen-1024.png";
                    string logo=SavePath(file);
                    if(logo!=null)File.Copy(Path.Combine(dir,"ui","brand",file),logo,true);
                    Reply(id,logo!=null);return;
                case "saveArtifact":case "backupOrganization":
                    bool backup=method=="backupOrganization";
                    bool packed=!backup && p.ContainsKey("desktopApp") && true.Equals(p["desktopApp"]);
                    string save=SavePath(backup?"BREMEN-backup.zip":packed?"Application.zip":"BREMEN-task.zip");
                    if(save==null){Reply(id,false);return;}
                    p["path"]=save;method=backup?"officeBackup":"export";break;
                case "restoreOrganization":
                    using(var d=new OpenFileDialog()){
                        if(d.ShowDialog(this)!=DialogResult.OK || MessageBox.Show(this,"다음 실행 시 선택한 백업을 복원할까요?","BREMEN",MessageBoxButtons.OKCancel)!=DialogResult.OK){Reply(id,false);return;}
                        p["path"]=d.FileName;method="officeRestore";
                    }break;
                case "previewApprovalArtifact":case "previewArtifact":case "saveOneArtifact":case "previewJobHTML":
                    string target=method=="previewJobHTML"?"htmlPreview":method=="previewApprovalArtifact"?"approvalArtifact":"artifactData";
                    p["preview"]=false;Send(id,target,p);pending[id]="saveCopy";return;
            }
            Send(id,method,p);
        } catch(Exception ex){Reply(id,null,ex.Message);}
    }
    async void Answer(string line) {
        string id="";
        try {
            var m=json.Deserialize<Dictionary<string,object>>(line);
            id=Field(m,"id");
            string method;
            if(!pending.TryGetValue(id,out method))return;
            pending.Remove(id);
            if(!String.IsNullOrEmpty(Field(m,"error"))){Reply(id,null,Field(m,"error"));return;}
            if(method=="openSource"){Browse(Field(m,"value"));Reply(id,true);return;}
            if(method=="saveCopy"){
                var item=(Dictionary<string,object>)m["value"];
                string path=SavePath(Field(item,"name"));
                if(path!=null)File.WriteAllBytes(path,Convert.FromBase64String(Field(item,"data")));
                Reply(id,path!=null);return;
            }
            view.CoreWebView2.PostWebMessageAsJson(line);
            if(smoke && method=="snapshot" && ((Dictionary<string,object>)m["value"]).ContainsKey("profiles")){
                await System.Threading.Tasks.Task.Delay(650);
                if(await view.ExecuteScriptAsync("Boolean(document.querySelector('#appVersion') && typeof window.officeReply==='function' && document.body.innerText.includes('BREMEN'))")=="true"){
                    Console.WriteLine("PASS Windows WebView2 rendered the bundled UI and received a workspace snapshot");
                    Environment.ExitCode=0;Close();
                }
            }
        }catch(Exception ex){if(!closing)Reply(id,null,ex.Message);}
    }
    void StartWorker(){
        var start=new ProcessStartInfo(Path.Combine(dir,"runtime","python.exe"),"-B -u -m office.desktop"){
            WorkingDirectory=dir,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8};
        start.EnvironmentVariables.Remove("PYTHONHOME");start.EnvironmentVariables.Remove("PYTHONPATH");
        start.EnvironmentVariables["PYTHONUTF8"]="1";start.EnvironmentVariables["PYTHONNOUSERSITE"]="1";
        start.EnvironmentVariables["ORCHESTRATOR_DATA_DIR"]=Path.Combine(data,"Office");
        worker=new Process {StartInfo=start,EnableRaisingEvents=true};
        worker.OutputDataReceived+=(s,e)=>{if(e.Data!=null&&!closing)BeginInvoke((Action)(()=>Answer(e.Data)));};
        worker.Exited+=(s,e)=>{if(!closing)BeginInvoke((Action)(()=>{if(!closing){view.ExecuteScriptAsync("window.officeDisconnected && window.officeDisconnected()");Fail("업무 엔진을 열 수 없습니다. 이미 실행 중인 창을 확인해 주세요.");}}));};
        worker.Start();input=new StreamWriter(worker.StandardInput.BaseStream,new UTF8Encoding(false));worker.BeginOutputReadLine();
    }
    void Fail(string message){Environment.ExitCode=2;if(smoke)Console.Error.WriteLine(message);else MessageBox.Show(message,"BREMEN");Close();}
    async void Ready(object sender,EventArgs unused){
        try {
            var environment=await CoreWebView2Environment.CreateAsync(null,Path.Combine(data,"WebView2"));
            await view.EnsureCoreWebView2Async(environment);
            var web=view.CoreWebView2;
            web.Settings.AreHostObjectsAllowed=false;web.Settings.AreDevToolsEnabled=false;
            web.Settings.AreDefaultContextMenusEnabled=false;web.Settings.IsWebMessageEnabled=true;
            web.SetVirtualHostNameToFolderMapping("bremen.invalid",Path.Combine(dir,"ui"),CoreWebView2HostResourceAccessKind.Deny);
            web.NavigationStarting+=(s,e)=>{if(!Trusted(e.Uri))e.Cancel=true;};
            web.FrameNavigationStarting+=(s,e)=>e.Cancel=true;
            web.NewWindowRequested+=(s,e)=>e.Handled=true;
            web.PermissionRequested+=(s,e)=>e.State=CoreWebView2PermissionState.Deny;
            web.DownloadStarting+=(s,e)=>e.Cancel=true;
            web.WebMessageReceived+=Receive;
            string version=Field(json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(dir,"distribution.json"))),"version");
            await web.AddScriptToExecuteOnDocumentCreatedAsync("if(window.top===window && location.href.split('#')[0]==='"+Page+"'){window.bremenWindows=true;window.webkit={messageHandlers:{office:{postMessage:m=>chrome.webview.postMessage(m)}}};chrome.webview.addEventListener('message',e=>window.officeReply(e.data));document.addEventListener('DOMContentLoaded',()=>{document.getElementById('appVersion').textContent="+json.Serialize("v"+version+" · Windows")+";});}");
            StartWorker();web.Navigate(Page);
        } catch(WebView2RuntimeNotFoundException){Fail("Microsoft Edge WebView2 Runtime을 설치한 뒤 다시 실행해 주세요. https://developer.microsoft.com/microsoft-edge/webview2/");}
          catch(Exception ex){Fail(ex.Message);}
    }
    Bremen(bool test) {
        if(test)data=Path.Combine(Path.GetTempPath(),"BremenTest-"+Guid.NewGuid().ToString("N"));
        smoke=test;Text="BREMEN";Width=1350;Height=865;MinimumSize=new System.Drawing.Size(900,620);
        Icon=System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        view.Dock=DockStyle.Fill;Controls.Add(view);Shown+=Ready;
        if(smoke){Environment.ExitCode=3;var timer=new Timer{Interval=60000};timer.Tick+=(s,e)=>Fail("UI startup timeout");timer.Start();}
        FormClosing+=(s,e)=>{closing=true;if(worker!=null){try{if(input!=null)input.Close();worker.WaitForExit(4000);}catch(InvalidOperationException){}worker.Dispose();}};
    }
    [STAThread] static void Main(string[] args){
        Application.EnableVisualStyles();
        Application.Run(new Bremen(Array.IndexOf(args,"--smoke")>=0));
    }
}
