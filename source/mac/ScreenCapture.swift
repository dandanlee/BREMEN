import AppKit
import WebKit

/// A disposable browser for a single reference or a single local demo. Neither has the office bridge.
final class ScreenCapture: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    typealias Finish = ([String:Any]?, String?) -> Void
    private let window: NSWindow
    private let web: WKWebView
    private let origin: String?
    private let html: String?
    private let label = NSTextField(labelWithString:"")
    private let save = NSButton()
    private var finish: Finish?
    private var ready = false
    private var rulesReady = false
    private var setupError: String?
    private var busy = false
    private var captureID:UUID?
    private var scene = ""

    static func localOrigin(_ value: String) -> String? {
        guard value.range(of:#"^http://(127\.0\.0\.1|localhost):[1-9][0-9]{0,4}/?$"#,
                          options:.regularExpression) != nil,
              let url = URL(string:value), let port = url.port, port <= 65535,
              let host = url.host else { return nil }
        return "http://\(host):\(port)"
    }

    init(html: String?, origin: String?) {
        self.html=html
        self.origin=origin
        let conf=WKWebViewConfiguration()
        conf.websiteDataStore = .nonPersistent()
        conf.preferences.javaScriptCanOpenWindowsAutomatically=false
        web=WKWebView(frame:.zero,configuration:conf)
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:1242,height:776),
                        styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        super.init()
        window.isReleasedWhenClosed=false
        window.delegate=self
        window.title=(html == nil ? "실행 화면 · " + (origin ?? "") : "기준 시안") + " · 브레멘"
        window.contentMinSize=NSSize(width:650,height:400)
        window.contentMaxSize=NSSize(width:2200,height:1600)
        web.navigationDelegate=self
        web.uiDelegate=self
        save.title="이 장면 저장"
        save.bezelStyle = .rounded
        save.target=self
        save.action=#selector(capture)
        let resize=NSButton(title:"넓게 / 좁게",target:self,action:#selector(toggleSize))
        let reset=NSButton(title:"다시 열기",target:self,action:#selector(load))
        let cancel=NSButton(title:"닫기",target:self,action:#selector(cancelCapture))
        let hint=NSTextField(labelWithString:"예시 데이터만 사용하세요. 화면 전체가 이 업무에 저장됩니다.")
        hint.font = .systemFont(ofSize:11)
        hint.textColor = .secondaryLabelColor
        label.font = .boldSystemFont(ofSize:13)
        label.lineBreakMode = .byTruncatingTail
        let labels=NSStackView(views:[label,hint])
        labels.orientation = .vertical
        labels.alignment = .leading
        labels.spacing=3
        let bar=NSStackView(views:[labels,NSView(),resize,reset,cancel,save])
        let view=window.contentView!
        for v in [bar,web] { v.translatesAutoresizingMaskIntoConstraints=false; view.addSubview(v) }
        NSLayoutConstraint.activate([
            bar.topAnchor.constraint(equalTo:view.topAnchor),bar.heightAnchor.constraint(equalToConstant:56),
            bar.leadingAnchor.constraint(equalTo:view.leadingAnchor,constant:16),
            bar.trailingAnchor.constraint(equalTo:view.trailingAnchor,constant:-16),
            web.leadingAnchor.constraint(equalTo:view.leadingAnchor),web.trailingAnchor.constraint(equalTo:view.trailingAnchor),
            web.topAnchor.constraint(equalTo:bar.bottomAnchor),web.bottomAnchor.constraint(equalTo:view.bottomAnchor)])
        window.center()
        var rules:[[String:Any]]=[
            ["trigger":["url-filter":".*"],"action":["type":"block"]],
            ["trigger":["url-filter":"^data:"],"action":["type":"ignore-previous-rules"]],
            ["trigger":["url-filter":"^about:blank"],"action":["type":"ignore-previous-rules"]]]
        if let origin=origin {
            let escaped=origin.replacingOccurrences(of:".",with:"\\.")
            for prefix in ["^","^blob:"] {
                rules.append(["trigger":["url-filter":prefix+escaped+"/"],"action":["type":"ignore-previous-rules"]])
            }
        }
        let json=String(data:try! JSONSerialization.data(withJSONObject:rules),encoding:.utf8)!
        let name="BremenScreen-"+UUID().uuidString
        WKContentRuleListStore.default().compileContentRuleList(forIdentifier:name,encodedContentRuleList:json) {
            [weak self] list,_ in
            if let list=list {
                self?.web.configuration.userContentController.add(list)
                WKContentRuleListStore.default().removeContentRuleList(forIdentifier:name) { _ in }
                self?.rulesReady=true
                self?.load()
            } else {
                self?.setupError="화면의 외부 연결 제한을 준비할 수 없습니다."
                self?.end(nil,self?.setupError)
            }
        }
    }

    func show(_ title:String, finish:@escaping Finish) {
        // Returning from the main window should bring this exact scene back to the front.
        if self.finish != nil { end(nil,nil) }
        if let error=setupError { finish(nil,error); return }
        self.finish=finish
        scene=title
        update()
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        if rulesReady && !ready && !web.isLoading { load() }
    }
    func discard() { end(nil,nil); web.stopLoading(); window.close() }
    private func update() {
        label.stringValue="\(scene)   ·   \(Int(web.bounds.width)) × \(Int(web.bounds.height))" +
            (ready ? "" : "   ·   불러오는 중")
        save.isEnabled=ready && !busy && finish != nil
    }
    func windowDidResize(_ notification:Notification) { update() }
    func windowWillClose(_ notification:Notification) { end(nil,nil) }
    @objc private func cancelCapture() { end(nil,nil) }
    private func end(_ result:[String:Any]?,_ error:String?) {
        let done=finish
        finish=nil
        captureID=nil
        busy=false
        window.orderOut(nil)
        done?(result,error)
    }
    @objc private func toggleSize() {
        window.setContentSize(NSSize(width:web.bounds.width>900 ? 760 : 1242,height:776))
        window.center()
        window.contentView?.layoutSubtreeIfNeeded()
        update()
    }
    @objc private func load() {
        guard rulesReady,!busy else { return }
        ready=false
        update()
        if let html=html {
            let policy="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'"
            web.loadHTMLString("<!doctype html><meta charset=utf-8><meta http-equiv=\"Content-Security-Policy\" content=\"\(policy)\">"+html,baseURL:nil)
        } else if let origin=origin,let url=URL(string:origin+"/") {
            web.load(URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:15))
        }
    }
    private func allowed(_ url:URL?) -> Bool {
        guard let u=url else { return false }
        if let origin=origin {
            return u.scheme=="http" && u.user==nil && u.password==nil && u.absoluteString.hasPrefix(origin+"/")
        }
        return u.absoluteString.split(separator:"#").first=="about:blank"
    }
    func webView(_ v:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        decisionHandler(action.targetFrame?.isMainFrame == true && allowed(action.request.url) ? .allow : .cancel)
    }
    func webView(_ v:WKWebView,decidePolicyFor response:WKNavigationResponse,decisionHandler:@escaping(WKNavigationResponsePolicy)->Void) {
        let ok=allowed(response.response.url) && response.canShowMIMEType &&
            ((response.response as? HTTPURLResponse)?.statusCode ?? 200)<400
        decisionHandler(ok ? .allow : .cancel)
        if !ok { ready=false; end(nil,"이 주소의 화면을 열지 못했습니다. 로컬 데모의 실행 상태를 확인하세요.") }
    }
    func webView(_ v:WKWebView,didStartProvisionalNavigation n:WKNavigation!) { ready=false; update() }
    func webView(_ v:WKWebView,didFinish n:WKNavigation!) { ready=allowed(v.url); update() }
    func webView(_ v:WKWebView,didFailProvisionalNavigation n:WKNavigation!,withError e:Error) { failure(e) }
    func webView(_ v:WKWebView,didFail n:WKNavigation!,withError e:Error) { failure(e) }
    func webViewWebContentProcessDidTerminate(_ v:WKWebView) { ready=false; end(nil,"화면을 다시 열어 주세요.") }
    private func failure(_ e:Error) {
        if (e as NSError).code==NSURLErrorCancelled { return }
        ready=false
        end(nil,"화면을 열 수 없습니다. 로컬 데모를 먼저 실행하세요. "+e.localizedDescription)
    }

    @objc private func capture() {
        guard ready,allowed(web.url),!busy else { return }
        busy=true
        let requestID=UUID(); captureID=requestID
        update()
        let size=web.bounds.size
        let cfg=WKSnapshotConfiguration()
        cfg.afterScreenUpdates=true
        web.takeSnapshot(with:cfg) { [weak self] image,_ in
            guard let self=self,self.captureID==requestID else { return }
            self.busy=false
            defer { self.update() }
            let w=Int(size.width),h=Int(size.height)
            guard let image=image, self.ready,self.web.bounds.size==size,
                  let rep=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:w,pixelsHigh:h,bitsPerSample:8,
                    samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0),
                  let ctx=NSGraphicsContext(bitmapImageRep:rep) else { self.end(nil,"화면을 다시 저장하세요."); return }
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current=ctx
            image.draw(in:NSRect(origin:.zero,size:size))
            NSGraphicsContext.restoreGraphicsState()
            guard let data=rep.representation(using:.png,properties:[:]) else { self.end(nil,"이미지 변환 실패"); return }
            var row:[String:Any]=["width":w,"height":h,"image":data.base64EncodedString()]
            if let origin=self.origin { row["origin"]=origin }
            self.end(row,nil)
        }
    }

    func webView(_ v:WKWebView,runJavaScriptAlertPanelWithMessage message:String,initiatedByFrame f:WKFrameInfo,completionHandler:@escaping()->Void) {
        let alert=NSAlert(); alert.messageText="데모 알림"; alert.informativeText=message
        alert.beginSheetModal(for:window) { _ in completionHandler() }
    }
    func webView(_ v:WKWebView,runJavaScriptConfirmPanelWithMessage message:String,initiatedByFrame f:WKFrameInfo,completionHandler:@escaping(Bool)->Void) {
        let alert=NSAlert(); alert.messageText="데모 확인"; alert.informativeText=message
        alert.addButton(withTitle:"확인"); alert.addButton(withTitle:"취소")
        alert.beginSheetModal(for:window) { completionHandler($0 == .alertFirstButtonReturn) }
    }
}
