using System;
using System.IO;
using System.Text;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Collections.Generic;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed class Delivery : Form {
    const string Page="https://project.invalid/index.html";
    readonly string root=AppDomain.CurrentDomain.BaseDirectory;
    readonly WebView2 view=new WebView2();
    readonly JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=16777216};
    readonly System.Threading.SemaphoreSlim queue=new System.Threading.SemaphoreSlim(1);
    string data;
    public Delivery() {
        var meta=json.Deserialize<Dictionary<string,string>>(File.ReadAllText(Path.Combine(root,"project","app.json")));
        string key=meta["id"];
        if(!System.Text.RegularExpressions.Regex.IsMatch(key,@"\A[a-z][a-z0-9-]{2,47}\z"))throw new InvalidDataException();
        data=Directory.CreateDirectory(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"local.generated."+key)).FullName;
        Text=meta["name"];Width=1120;Height=800;StartPosition=FormStartPosition.CenterScreen;
        view.Dock=DockStyle.Fill;Controls.Add(view);
        Shown+=async delegate {
            try {
                var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(data,"view"));
                await view.EnsureCoreWebView2Async(env);
                var web=view.CoreWebView2;
                web.SetVirtualHostNameToFolderMapping("project.invalid",Path.Combine(root,"project"),CoreWebView2HostResourceAccessKind.Deny);
                web.NavigationStarting+=(s,e)=>{if(e.Uri.Split('#')[0]!=Page)e.Cancel=true;};
                web.NewWindowRequested+=(s,e)=>e.Handled=true;
                web.WebMessageReceived+=Receive;
                await web.AddScriptToExecuteOnDocumentCreatedAsync(@"
                if(window===top){
                  let seq=0;const pending=new Map();
                  function call(data,choose){return new Promise((resolve,reject)=>{
                    const id=String(++seq);pending.set(id,{resolve,reject});chrome.webview.postMessage({id,data,choose});
                  });}
                  chrome.webview.addEventListener('message',e=>{
                    const {id,error,value}=e.data,p=pending.get(id);if(!p)return;
                    pending.delete(id);error?p.reject(new Error(error)):p.resolve(value);
                  });
                  window.bremenCall=data=>call(data,false);window.bremenFolder=()=>call({},true);
                }");
                web.Navigate(Page);
            }catch(Exception e){MessageBox.Show(e.Message);Close();}
        };
    }
    async void Receive(object sender,CoreWebView2WebMessageReceivedEventArgs e) {
        if(e.Source.Split('#')[0]!=Page)return;
        string id="";
        var reply=new Dictionary<string,object>();
        try {
            var m=json.Deserialize<Dictionary<string,object>>(e.WebMessageAsJson);
            id=(string)m["id"];
            if((bool)m["choose"]){
                using(var d=new FolderBrowserDialog())reply["value"]=d.ShowDialog(this)==DialogResult.OK?d.SelectedPath:"";
            }else{
                string input=json.Serialize(m["data"]);
                await queue.WaitAsync();
                try {reply=json.Deserialize<Dictionary<string,object>>(await Task.Run(()=>Call(input)));}
                finally{queue.Release();}
            }
        }catch(Exception ex){reply["error"]=ex.Message;}
        reply["id"]=id;
        if(!IsDisposed)view.CoreWebView2.PostWebMessageAsJson(json.Serialize(reply));
    }
    string Call(string input){
        var start=new ProcessStartInfo(Path.Combine(root,"runtime","python.exe"),"-I -B -X utf8 \""+Path.Combine(root,"worker.py")+"\""){
            UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=data,RedirectStandardInput=true,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8};
        using(var p=Process.Start(start)){
            var bytes=Encoding.UTF8.GetBytes(input);p.StandardInput.BaseStream.Write(bytes,0,bytes.Length);p.StandardInput.Close();
            string text=p.StandardOutput.ReadToEnd();p.WaitForExit();return text;
        }
    }
    [STAThread] static void Main(){Application.EnableVisualStyles();Application.Run(new Delivery());}
}
